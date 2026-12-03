#!/usr/bin/env python3
"""
Motor de tablatura:
- Transposición en semitonos (sin cambiar afinación o combinada con afinación nueva)
- Afinaciones predefinidas o personalizadas
- Soporte de cejillo (capo)
- Digitación óptima en el mástil (programación dinámica / camino más corto)
- Exportación a tablatura ASCII estilo Ultimate Guitar (secciones + acordes + tabs) y alphaTex
"""
import math
import re
from dataclasses import dataclass

NOTE_NAMES_SHARP = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
NOTE_TO_PC = {
    "C": 0, "B#": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3,
    "E": 4, "Fb": 4, "F": 5, "E#": 5, "F#": 6, "Gb": 6, "G": 7,
    "G#": 8, "Ab": 8, "A": 9, "A#": 10, "Bb": 10, "B": 11, "Cb": 11,
}

# Cuerdas ordenadas de la 6ta (grave) a la 1ra (aguda) en MIDI
TUNING_PRESETS = {
    "standard":    ([40, 45, 50, 55, 59, 64], ["E", "A", "D", "G", "B", "e"]),
    "eb_standard": ([39, 44, 49, 54, 58, 63], ["Eb", "Ab", "Db", "Gb", "Bb", "eb"]),
    "d_standard":  ([38, 43, 48, 53, 57, 62], ["D", "G", "C", "F", "A", "d"]),
    "drop_d":      ([38, 45, 50, 55, 59, 64], ["D", "A", "D", "G", "B", "e"]),
    "drop_c":      ([36, 43, 48, 53, 57, 62], ["C", "G", "C", "F", "A", "d"]),
    "dadgad":      ([38, 45, 50, 55, 57, 62], ["D", "A", "D", "G", "A", "d"]),
    "open_g":      ([38, 43, 50, 55, 59, 62], ["D", "G", "D", "G", "B", "d"]),
}


def parse_tuning(tuning_spec: str) -> tuple[list[int], list[str]]:
    key = tuning_spec.strip().lower()
    if key in TUNING_PRESETS:
        return TUNING_PRESETS[key]

    # Formato personalizado: ej. "E2,A2,D3,G3,B3,E4"
    parts = [p.strip() for p in tuning_spec.split(",")]
    if len(parts) != 6:
        raise ValueError(f"Afinación inválida '{tuning_spec}'. Usa un preset o 6 notas como E2,A2,D3,G3,B3,E4.")

    midis, labels = [], []
    for idx, tok in enumerate(parts):
        m = re.match(r"^([A-Ga-g][#b]?)(-?\d)$", tok)
        if not m:
            raise ValueError(f"Nota inválida en afinación: '{tok}'")
        name = m.group(1)[0].upper() + m.group(1)[1:]
        octave = int(m.group(2))
        midi = (octave + 1) * 12 + NOTE_TO_PC[name]
        midis.append(midi)
        labels.append(name.lower() if idx == 5 else name)
    return midis, labels


def transpose_chord_symbol(chord: str, semitones: int) -> str:
    if not chord or chord == "N" or semitones == 0:
        return chord
    m = re.match(r"^([A-G][#b]?)(.*)$", chord)
    if not m:
        return chord
    root, rest = m.group(1), m.group(2)
    new_pc = (NOTE_TO_PC[root] + semitones) % 12
    # Si hay bajo con barra (ej. G/B), transponerlo también
    if "/" in rest:
        qual, bass = rest.split("/", 1)
        if bass in NOTE_TO_PC:
            new_bass = NOTE_NAMES_SHARP[(NOTE_TO_PC[bass] + semitones) % 12]
            return f"{NOTE_NAMES_SHARP[new_pc]}{qual}/{new_bass}"
    return f"{NOTE_NAMES_SHARP[new_pc]}{rest}"


@dataclass
class TabEvent:
    time: float
    duration: float
    # Lista de (string_idx 0..5 donde 0=6ta cuerda grave, fret 0..24)
    frets: list[tuple[int, int]]


def group_simultaneous_notes(notes: list[dict], window_s: float = 0.055) -> list[list[dict]]:
    """Agrupa notas que suenan juntas (acordes/rasgueos) dentro de una ventana de 45 ms."""
    if not notes:
        return []
    groups = [[notes[0]]]
    for n in notes[1:]:
        if n["start"] - groups[-1][0]["start"] <= window_s:
            groups[-1].append(n)
        else:
            groups.append([n])
    return groups


def candidate_fingerings(
    pitches: list[int],
    open_strings: list[int],
    max_fret: int = 22,
    max_span: int = 4,
) -> list[list[tuple[int, int]]]:
    """Encuentra combinaciones ergonómicas de (cuerda, traste) para un grupo simultáneo de notas."""
    # Deduplicar alturas y limitar a máximo 6 notas simultáneas (las de mayor relevancia)
    unique_pitches = sorted(set(pitches))[:6]
    per_note_opts = []
    for p in unique_pitches:
        opts = []
        for s_idx, open_midi in enumerate(open_strings):
            fret = p - open_midi
            if 0 <= fret <= max_fret:
                opts.append((s_idx, fret))
        if opts:
            per_note_opts.append(opts)

    if not per_note_opts:
        return []

    results = []

    def backtrack(idx: int, used_strings: set[int], current: list[tuple[int, int]]):
        if len(results) >= 40:  # Limitar explosión combinatoria en acordes densos
            return
        if idx == len(per_note_opts):
            pressed = [f for _, f in current if f > 0]
            if not pressed or (max(pressed) - min(pressed)) <= max_span:
                results.append(list(current))
            return
        for s_idx, fret in per_note_opts[idx]:
            if s_idx not in used_strings:
                used_strings.add(s_idx)
                current.append((s_idx, fret))
                backtrack(idx + 1, used_strings, current)
                current.pop()
                used_strings.remove(s_idx)

    backtrack(0, set(), [])

    # Si ninguna digitación cumplió max_span, relajar tomando la mejor asignación codiciosa
    if not results:
        used = set()
        fallback = []
        for opts in per_note_opts:
            for s_idx, fret in sorted(opts, key=lambda x: x[1]):
                if s_idx not in used:
                    used.add(s_idx)
                    fallback.append((s_idx, fret))
                    break
        if fallback:
            results.append(fallback)
    return results


def hand_center(fingering: list[tuple[int, int]]) -> float | None:
    pressed = [f for _, f in fingering if f > 0]
    # None = solo cuerdas al aire (la mano izquierda no necesita desplazarse)
    return (sum(pressed) / len(pressed)) if pressed else None


def static_cost(fingering: list[tuple[int, int]], voicing: str = "open") -> float:
    pressed = [f for _, f in fingering if f > 0]
    span = (max(pressed) - min(pressed)) if pressed else 0
    avg_fret = (sum(pressed) / len(pressed)) if pressed else 0.0

    if voicing == "low_mid":
        # Estilo arpegio 6ta-4ta-3ra: penaliza pisar 1ra/2da/5ta y evita 1ra al aire innecesaria
        off_string = 0.0
        for s_idx, f in fingering:
            if s_idx == 5:
                off_string += 8.5 if f > 0 else 6.5
            elif s_idx == 4:
                off_string += 7.5 if f > 0 else 1.5
            elif s_idx == 1:
                off_string += 5.0 if f > 0 else 3.5
        open_drone_bonus = sum(-1.8 for s_idx, f in fingering if f == 0 and s_idx in (0, 2))
        # Evita trastes >=12 en cuerdas graves (6ta-4ta) cuando existen opciones al aire o en 3ra cuerda
        muddy_high_bass = sum(3.5 for s_idx, f in fingering if s_idx in (0, 1, 2) and f >= 12)
        high_penalty = sum(3.0 for f in pressed if f > 14)
        return span * 1.6 + avg_fret * 0.04 + off_string + open_drone_bonus + muddy_high_bass + high_penalty

    if voicing == "mid_neck":
        # Prefiere la zona media del mástil (trastes 5 a 12)
        center_dist = abs(avg_fret - 7.5) if pressed else 2.5
        high_penalty = sum(2.5 for f in pressed if f > 15)
        return span * 1.5 + center_dist * 0.45 + high_penalty

    # voicing == "open" (default): posición abierta 0-5
    if not pressed:
        return 0.0
    high_penalty = sum(2.5 for f in pressed if f > 12)
    return span * 1.6 + avg_fret * 0.35 + high_penalty


def optimize_tab(
    notes: list[dict],
    transpose: int = 0,
    tuning_spec: str = "standard",
    capo: int = 0,
    mode: str = "redesign",
    voicing: str = "open",
    min_velocity: float = 0.50,
) -> tuple[list[TabEvent], list[str], dict]:
    """
    Convierte notas MIDI a eventos de tablatura optimizados.
    - mode="redesign": rediseña todo el arreglo con Viterbi para la nueva tonalidad/afinación.
    - mode="shift": intenta sumar/restar `transpose` directo a los trastes originales;
      si algún traste queda < 0 (por cuerdas al aire 0) o > 22, rediseña automáticamente.
    - voicing: "open" (trastes 0-5), "low_mid" (cuerdas 6ta-3ra), "mid_neck" (trastes 5-12).
    """
    base_strings, string_labels = parse_tuning(tuning_spec)
    effective_open = [m + capo for m in base_strings]

    if mode == "shift" and transpose != 0 and tuning_spec == "standard" and capo == 0:
        base_events, _, base_meta = optimize_tab(
            notes, transpose=0, tuning_spec="standard", capo=0, mode="redesign", voicing=voicing, min_velocity=min_velocity
        )
        can_pure_shift = True
        shifted_events = []
        for ev in base_events:
            new_frets = []
            for s_idx, fret in ev.frets:
                nf = fret + transpose
                if fret == 0 or nf < 0 or nf > 22:
                    can_pure_shift = False
                    break
                new_frets.append((s_idx, nf))
            if not can_pure_shift:
                break
            shifted_events.append(TabEvent(time=ev.time, duration=ev.duration, frets=new_frets))

        if can_pure_shift:
            return shifted_events, string_labels, {
                "out_of_range": base_meta["out_of_range"],
                "strategy_used": "pure_shift",
                "note": "Transposición directa sumando/restando trastes (sin cuerdas al aire).",
            }
        events, labels, meta = optimize_tab(
            notes, transpose=transpose, tuning_spec=tuning_spec, capo=capo, mode="redesign", voicing=voicing, min_velocity=min_velocity
        )
        meta["strategy_used"] = "auto_redesigned"
        meta["note"] = "Había cuerdas al aire (0) o trastes fuera de rango: se rediseñó el arreglo completo."
        return events, labels, meta

    # 1) Umbral adaptativo por ventana local (±2.5s): respeta secciones suaves (Intro) y limpia fuerte en Coro
    ratio = 0.45 + max(0.0, (min_velocity - 0.35) / 0.25) * 0.35
    strong_notes = []
    for n in notes:
        t = n["start"]
        dur = n["end"] - n["start"]
        vel = n.get("velocity", 0.5)
        local_vels = sorted(x.get("velocity", 0.5) for x in notes if abs(x["start"] - t) <= 2.5)
        local_p90 = local_vels[int(0.9 * (len(local_vels) - 1))] if local_vels else 0.6
        local_thresh = max(0.32, local_p90 * ratio)
        if vel < local_thresh:
            continue
        if dur < 0.085 and vel < local_p90 * 0.85:
            continue
        strong_notes.append(n)
    if not strong_notes:
        strong_notes = notes

    # 2) Filtrar armónicos simpáticos +12 (octava) y +19 (octava + quinta, ej. D2 -> A3) de cuerdas graves
    cleaned_notes = []
    for n in strong_notes:
        is_bass_overtone = False
        for other in strong_notes:
            if abs(other["start"] - n["start"]) <= 0.065:
                diff = n["pitch"] - other["pitch"]
                if diff in (12, 19) and other["pitch"] <= 52:
                    if other.get("velocity", 0.5) >= n.get("velocity", 0.5) * 1.02:
                        is_bass_overtone = True
                        break
        if not is_bass_overtone:
            cleaned_notes.append(n)

    # Aplicar transposición a las notas MIDI
    shifted_notes = []
    out_of_range = 0
    low_bound = min(effective_open)
    high_bound = max(effective_open) + 22

    for n in cleaned_notes:
        p = n["pitch"] + transpose
        # Si alguna nota se sale por debajo de la afinación/capo, subirla una octava para no perderla
        while p < low_bound:
            p += 12
            out_of_range += 1
        while p > high_bound:
            p -= 12
            out_of_range += 1
        shifted_notes.append({**n, "pitch": p})

    groups = group_simultaneous_notes(shifted_notes)
    all_candidates = []
    kept_groups = []
    for g in groups:
        cands = candidate_fingerings([x["pitch"] for x in g], effective_open)
        if cands:
            all_candidates.append(cands)
            kept_groups.append(g)

    if not all_candidates:
        return [], string_labels, out_of_range

    # Programación dinámica (Viterbi) para minimizar saltos de mano a lo largo de la canción
    dp = [[static_cost(c, voicing) for c in all_candidates[0]]]
    ptr = [[0] * len(all_candidates[0])]

    for i in range(1, len(all_candidates)):
        prev_cands = all_candidates[i - 1]
        curr_cands = all_candidates[i]
        dt = max(kept_groups[i][0]["start"] - kept_groups[i - 1][0]["start"], 0.05)
        jump_weight = 0.25 if dt > 0.8 else (0.6 if voicing == "low_mid" else 1.5)

        row_dp = []
        row_ptr = []
        for curr in curr_cands:
            c_center = hand_center(curr)
            c_stat = static_cost(curr, voicing)
            best_cost = math.inf
            best_j = 0
            for j, prev in enumerate(prev_cands):
                p_center = hand_center(prev)
                if c_center is None or p_center is None:
                    move = 0.0
                else:
                    dist = abs(c_center - p_center)
                    move = dist * jump_weight
                    # Restricción física: saltar >4 trastes en <180ms es imposible con la mano izquierda
                    if dt < 0.18 and dist > 4:
                        move += 18.0 + (dist - 4) * 3.0
                total = dp[i - 1][j] + move + c_stat
                if total < best_cost:
                    best_cost = total
                    best_j = j
            row_dp.append(best_cost)
            row_ptr.append(best_j)
        dp.append(row_dp)
        ptr.append(row_ptr)

    # Reconstruir camino óptimo
    best_idx = min(range(len(dp[-1])), key=lambda k: dp[-1][k])
    chosen = [None] * len(all_candidates)
    for i in range(len(all_candidates) - 1, -1, -1):
        chosen[i] = all_candidates[i][best_idx]
        best_idx = ptr[i][best_idx]

    events = []
    for g, fingering in zip(kept_groups, chosen):
        start = g[0]["start"]
        dur = max(x["end"] - x["start"] for x in g)
        events.append(TabEvent(time=start, duration=dur, frets=fingering))

    return events, string_labels, {
        "out_of_range": out_of_range,
        "strategy_used": "redesign",
        "note": "Arreglo optimizado para la tonalidad, afinación y cejillo seleccionados.",
    }


def chord_at_time(chords: list[dict], t: float, transpose: int, capo: int) -> str:
    # Los acordes mostrados para tocar con cejillo van en forma relativa (transpose - capo)
    chord_shift = transpose - capo
    for c in chords:
        if c["start"] <= t < c["end"]:
            return transpose_chord_symbol(c["chord"], chord_shift)
    return ""


def render_ultimate_guitar_ascii(
    events: list[TabEvent],
    string_labels: list[str],
    structure: dict,
    chords: list[dict],
    title: str,
    transpose: int = 0,
    tuning_spec: str = "standard",
    capo: int = 0,
    slots_per_bar: int = 16,
    bars_per_line: int = 4,
) -> str:
    """Genera una tablatura ASCII estilo Ultimate Guitar agrupada por secciones y compases."""
    bpm = structure.get("bpm", 120)
    downbeats = structure.get("downbeats", [])
    segments = structure.get("segments", [])

    # Fallback si no hubo downbeats
    if len(downbeats) < 2:
        total_dur = max((e.time for e in events), default=10.0) + 2.0
        bar_len = (60.0 / max(bpm, 40)) * 4.0
        downbeats = [i * bar_len for i in range(int(total_dur / bar_len) + 2)]

    # Construir compases
    bars = []
    for idx in range(len(downbeats) - 1):
        b_start, b_end = downbeats[idx], downbeats[idx + 1]
        bar_events = [e for e in events if b_start <= e.time < b_end]
        bars.append({"index": idx, "start": b_start, "end": b_end, "events": bar_events})

    # Mapear compases a secciones (Intro, Verse, Chorus, etc.)
    if not segments:
        segments = [{"start": 0.0, "end": downbeats[-1] + 1.0, "label": "Tablatura"}]

    lines = [
        f"=== {title} ===",
        f"BPM: ~{round(bpm)} | Afinación: {tuning_spec} ({' '.join(string_labels)}) | "
        f"Transposición: {transpose:+d} st | Cejillo (Capo): traste {capo}",
        "",
    ]

    for seg in segments:
        s_start, s_end = seg["start"], seg["end"]
        label = seg.get("label", "section").capitalize()
        seg_bars = [b for b in bars if s_start - 0.15 <= b["start"] < s_end - 0.15]
        if not seg_bars:
            continue

        lines.append(f"[{label}] ({s_start:.1f}s - {s_end:.1f}s)")

        # Renderizar bloques de `bars_per_line` compases
        for chunk_start in range(0, len(seg_bars), bars_per_line):
            chunk = seg_bars[chunk_start : chunk_start + bars_per_line]
            chord_header = "   "
            # 6 filas: de 1ra cuerda (índice 5) arriba a 6ta cuerda (índice 0) abajo
            tab_rows = [f"{string_labels[s]:<2}|" for s in range(5, -1, -1)]

            for bar in chunk:
                b_dur = max(bar["end"] - bar["start"], 0.1)
                slot_w = 3  # 3 caracteres por casilla evita que trastes de 2 dígitos se peguen
                grid = [["---" for _ in range(slots_per_bar)] for _ in range(6)]
                bar_chords = ["" for _ in range(slots_per_bar)]

                # Ubicar acordes en el primer y tercer tiempo del compás
                for slot in (0, slots_per_bar // 2):
                    t_slot = bar["start"] + (slot / slots_per_bar) * b_dur
                    ch = chord_at_time(chords, t_slot, transpose, capo)
                    if ch and ch != "N":
                        if slot == 0 or ch != bar_chords[0]:
                            bar_chords[slot] = ch

                slot_pressed: list[list[int]] = [[] for _ in range(slots_per_bar)]
                for ev in bar["events"]:
                    rel = (ev.time - bar["start"]) / b_dur
                    slot = min(slots_per_bar - 1, max(0, int(round(rel * slots_per_bar))))
                    ev_pressed = [f for _, f in ev.frets if f > 0]
                    # Si al combinar con lo que ya cayó en este slot el estiramiento supera 4 trastes, mover al slot vecino
                    combined = slot_pressed[slot] + ev_pressed
                    if slot_pressed[slot] and combined and (max(combined) - min(combined) > 4):
                        if slot + 1 < slots_per_bar:
                            slot += 1
                    for s_idx, fret in ev.frets:
                        grid[s_idx][slot] = f"{fret}-" if fret >= 10 else f"{fret}--"
                    slot_pressed[slot].extend(ev_pressed)

                # Construir línea de acordes alineada (3 caracteres por slot)
                bar_chars = [" "] * (slots_per_bar * slot_w)
                for slot, ch in enumerate(bar_chords):
                    if ch:
                        pos = slot * slot_w
                        for k, char in enumerate(ch):
                            if pos + k < len(bar_chars):
                                bar_chars[pos + k] = char
                chord_header += "".join(bar_chars) + " "

                for row_i, s_idx in enumerate(range(5, -1, -1)):
                    tab_rows[row_i] += "".join(grid[s_idx]) + "|"

            if chord_header.strip():
                lines.append(chord_header.rstrip())
            lines.extend(tab_rows)
            lines.append("")

    return "\n".join(lines)


def render_alphatex(
    events: list[TabEvent],
    tuning_spec: str,
    bpm: float,
    title: str,
    capo: int = 0,
) -> str:
    """Exporta un archivo básico .alphatex listo para cargar en alphaTab."""
    open_midis, _ = parse_tuning(tuning_spec)
    # alphaTex pide afinación de 1ra (aguda) a 6ta (grave)
    tuning_names = []
    for m in reversed(open_midis):
        octave = (m // 12) - 1
        tuning_names.append(f"{NOTE_NAMES_SHARP[m % 12]}{octave}")

    header = [
        f'\\title "{title}"',
        f"\\tempo {int(round(bpm))}",
        "\\instrument 25",
        f"\\tuning {' '.join(tuning_names)}",
        f"\\capo {capo}",
        ".",
    ]
    tokens = []
    for idx, ev in enumerate(events):
        # En alphaTex cuerda 1 = aguda (nuestro índice 5), cuerda 6 = grave (nuestro índice 0)
        if len(ev.frets) == 1:
            s_idx, fret = ev.frets[0]
            tokens.append(f"{fret}.{6 - s_idx}.8")
        else:
            chord_str = " ".join(f"{fret}.{6 - s_idx}" for s_idx, fret in ev.frets)
            tokens.append(f"({chord_str}).8")
        if (idx + 1) % 8 == 0:
            tokens.append("|")

    return "\n".join(header) + "\n" + " ".join(tokens) + "\n"


def build_structured_tab(
    events: list[TabEvent],
    string_labels: list[str],
    structure: dict,
    chords: list[dict],
    transpose: int = 0,
    tuning_spec: str = "standard",
    capo: int = 0,
    slots_per_bar: int = 16,
) -> dict:
    """Devuelve secciones y compases estructurados para el editor interactivo estilo TabMaker."""
    base_strings, _ = parse_tuning(tuning_spec)
    effective_open = [m + capo for m in base_strings]  # 6ta (índice 0) a 1ra (índice 5)
    bpm = structure.get("bpm", 120)
    downbeats = structure.get("downbeats", [])
    segments = structure.get("segments", [])

    if len(downbeats) < 2:
        total_dur = max((e.time for e in events), default=10.0) + 2.0
        bar_len = (60.0 / max(bpm, 40)) * 4.0
        downbeats = [i * bar_len for i in range(int(total_dur / bar_len) + 2)]

    bars = []
    for idx in range(len(downbeats) - 1):
        b_start, b_end = downbeats[idx], downbeats[idx + 1]
        b_dur = max(b_end - b_start, 0.1)
        bar_events = [e for e in events if b_start <= e.time < b_end]

        # 6 cuerdas ordenadas de 1ra (arriba, índice 0 en UI) a 6ta (abajo, índice 5 en UI)
        cols = [["" for _ in range(6)] for _ in range(slots_per_bar)]
        slot_pressed: list[list[int]] = [[] for _ in range(slots_per_bar)]
        bar_chords = ["" for _ in range(slots_per_bar)]

        for slot in (0, slots_per_bar // 2):
            t_slot = b_start + (slot / slots_per_bar) * b_dur
            ch = chord_at_time(chords, t_slot, transpose, capo)
            if ch and ch != "N":
                if slot == 0 or ch != bar_chords[0]:
                    bar_chords[slot] = ch

        for ev in bar_events:
            rel = (ev.time - b_start) / b_dur
            slot = min(slots_per_bar - 1, max(0, int(round(rel * slots_per_bar))))
            ev_pressed = [f for _, f in ev.frets if f > 0]
            combined = slot_pressed[slot] + ev_pressed
            if slot_pressed[slot] and combined and (max(combined) - min(combined) > 4):
                if slot + 1 < slots_per_bar:
                    slot += 1
            for s_idx, fret in ev.frets:
                ui_row = 5 - s_idx  # fila 0 = 1ra cuerda aguda, fila 5 = 6ta cuerda grave
                cols[slot][ui_row] = str(fret)
            slot_pressed[slot].extend(ev_pressed)

        bars.append({"start": round(b_start, 2), "end": round(b_end, 2), "chords": bar_chords, "cols": cols})

    if not segments:
        segments = [{"start": 0.0, "end": downbeats[-1] + 1.0, "label": "Tablatura"}]

    out_sections = []
    for seg in segments:
        s_start, s_end = seg["start"], seg["end"]
        seg_bars = [b for b in bars if s_start - 0.15 <= b["start"] < s_end - 0.15]
        if seg_bars:
            out_sections.append({
                "label": seg.get("label", "section").capitalize(),
                "start": round(s_start, 1),
                "end": round(s_end, 1),
                "bars": seg_bars,
            })

    return {
        "bpm": round(bpm),
        "slots_per_bar": slots_per_bar,
        "string_labels": list(reversed(string_labels)),   # de 1ra (arriba) a 6ta (abajo)
        "open_midis": list(reversed(effective_open)),     # MIDI de cada fila para el sintetizador
        "sections": out_sections,
    }