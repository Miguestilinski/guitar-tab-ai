#!/usr/bin/env python3
"""
Etapa 4 aislada: detecta acordes combinando los stems armónicos sin voz ni batería
(70% guitarra + 30% bajo/piano/otros) y alineándolos a los beats reales.
"""
import argparse
import json
from pathlib import Path

import librosa
import numpy as np
import soundfile as sf

NOTE_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]

# Plantillas de acordes (triadas + séptimas comunes en guitarra)
CHORD_INTERVALS = {
    "": [0, 4, 7],
    "m": [0, 3, 7],
    "7": [0, 4, 7, 10],
    "maj7": [0, 4, 7, 11],
    "m7": [0, 3, 7, 10],
    "sus4": [0, 5, 7],
    "sus2": [0, 2, 7],
    "dim": [0, 3, 6],
}


def build_templates():
    labels = ["N"]
    # Vector de silencio / no-acorde
    templates = [np.ones(12) * 0.15]

    for root in range(12):
        for suffix, intervals in CHORD_INTERVALS.items():
            vec = np.zeros(12, dtype=np.float32)
            for idx, interval in enumerate(intervals):
                # Peso ligeramente mayor a la tónica y quinta
                weight = 1.25 if idx == 0 else (1.05 if interval == 7 else 1.0)
                vec[(root + interval) % 12] = weight
            vec /= np.linalg.norm(vec) + 1e-8
            labels.append(f"{NOTE_NAMES[root]}{suffix}")
            templates.append(vec)

    return labels, np.vstack(templates)


def load_mono(path: Path, sr: int = 22050) -> np.ndarray:
    y, _ = librosa.load(str(path), sr=sr, mono=True)
    return y


def build_harmonic_mix(guitar: Path, bass: Path | None, piano: Path | None, other: Path | None, sr: int = 22050):
    y_guitar = load_mono(guitar, sr)
    max_len = len(y_guitar)

    def pad(arr):
        if len(arr) < max_len:
            return np.pad(arr, (0, max_len - len(arr)))
        return arr[:max_len]

    mix = 0.70 * y_guitar
    aux = np.zeros(max_len, dtype=np.float32)
    count = 0
    for p in (bass, piano, other):
        if p and p.exists():
            aux += pad(load_mono(p, sr))
            count += 1

    if count > 0:
        mix += 0.30 * (aux / count)

    peak = np.max(np.abs(mix))
    if peak > 1e-6:
        mix /= peak
    return mix, sr


def viterbi_decode(scores: np.ndarray, stay_prob: float = 0.75) -> np.ndarray:
    """Suaviza cambios de acordes para evitar saltos erráticos entre beats."""
    n_frames, n_states = scores.shape
    log_stay = np.log(stay_prob)
    log_switch = np.log((1.0 - stay_prob) / max(n_states - 1, 1))

    dp = np.zeros((n_frames, n_states), dtype=np.float64)
    ptr = np.zeros((n_frames, n_states), dtype=np.int32)
    dp[0] = scores[0]

    for t in range(1, n_frames):
        prev = dp[t - 1]
        best_prev_idx = int(np.argmax(prev))
        best_prev_val = prev[best_prev_idx]

        for s in range(n_states):
            stay_val = prev[s] + log_stay
            switch_val = best_prev_val + log_switch
            if stay_val >= switch_val:
                dp[t, s] = scores[t, s] + stay_val
                ptr[t, s] = s
            else:
                dp[t, s] = scores[t, s] + switch_val
                ptr[t, s] = best_prev_idx

    path = np.zeros(n_frames, dtype=np.int32)
    path[-1] = int(np.argmax(dp[-1]))
    for t in range(n_frames - 2, -1, -1):
        path[t] = ptr[t + 1, path[t + 1]]
    return path


def detect_chords(
    guitar: Path,
    bass: Path | None,
    piano: Path | None,
    other: Path | None,
    structure_json: Path | None,
    notes_json: Path | None,
    out_json: Path,
):
    y, sr = build_harmonic_mix(guitar, bass, piano, other)
    hop_length = 512
    chroma = librosa.feature.chroma_cqt(y=y, sr=sr, hop_length=hop_length)
    # Chroma enfocado en registro grave (E2-E4) para detectar la fundamental real del acorde
    bass_chroma = librosa.feature.chroma_cqt(
        y=y, sr=sr, hop_length=hop_length, fmin=librosa.note_to_hz("C2"), n_octaves=2
    )
    rms = librosa.feature.rms(y=y, hop_length=hop_length)[0]

    # Usar los beats reales de all-in-one si existen; si no, beat_track de librosa
    beats_sec = []
    if structure_json and structure_json.exists():
        struct = json.loads(structure_json.read_text(encoding="utf-8"))
        beats_sec = struct.get("beats", [])

    if not beats_sec:
        _, beat_frames = librosa.beat.beat_track(y=y, sr=sr, hop_length=hop_length)
        beats_sec = librosa.frames_to_time(beat_frames, sr=sr, hop_length=hop_length).tolist()

    beat_frames = librosa.time_to_frames(beats_sec, sr=sr, hop_length=hop_length)
    beat_frames = np.unique(np.clip(beat_frames, 0, chroma.shape[1] - 1))

    if len(beat_frames) < 2:
        out_json.write_text("[]", encoding="utf-8")
        return

    # Promediar el chroma dentro de cada beat (pad=False genera exactamente len(beat_frames)-1 intervalos)
    sync_chroma = librosa.util.sync(chroma, beat_frames, aggregate=np.median, pad=False)
    sync_bass = librosa.util.sync(bass_chroma, beat_frames, aggregate=np.median, pad=False)
    sync_rms = librosa.util.sync(rms[np.newaxis, :], beat_frames, aggregate=np.mean, pad=False)[0]

    labels, templates = build_templates()
    norms = np.linalg.norm(sync_chroma, axis=0, keepdims=True) + 1e-8
    norm_chroma = sync_chroma / norms
    bass_norms = np.linalg.norm(sync_bass, axis=0, keepdims=True) + 1e-8
    norm_bass = sync_bass / bass_norms

    # Similitud coseno por beat
    sim = norm_chroma.T @ templates.T  # (n_beats, n_chords)

    # Mapear cada etiqueta a su pitch class fundamental (0..11)
    root_pcs = [-1]
    for lab in labels[1:]:
        root_tok = lab[:2] if len(lab) > 1 and lab[1] in ("#", "b") else lab[0]
        root_pcs.append(NOTE_NAMES.index(root_tok))

    # Bonus fuerte cuando la fundamental coincide con la nota grave del audio
    for idx, pc in enumerate(root_pcs):
        if pc >= 0:
            sim[:, idx] += 0.35 * norm_bass[pc, :]

    beat_times = librosa.frames_to_time(beat_frames, sr=sr, hop_length=hop_length)

    # Si tenemos las notas MIDI de la guitarra, usar la nota más grave tocada en cada beat
    if notes_json and notes_json.exists():
        midi_notes = json.loads(notes_json.read_text(encoding="utf-8"))
        for i in range(len(beat_times) - 1):
            t0, t1 = float(beat_times[i]), float(beat_times[i + 1])
            low_pitches = [
                n["pitch"] for n in midi_notes
                if n["start"] < t1 and n["end"] > t0 and n["pitch"] <= 57  # hasta A3 (cuerdas graves)
            ]
            if low_pitches:
                lowest_pc = min(low_pitches) % 12
                for idx, pc in enumerate(root_pcs):
                    if pc == lowest_pc:
                        sim[i, idx] += 0.28

    # Penalizar acordes cuando el volumen es casi silencio
    silence_thresh = np.percentile(sync_rms, 10) * 1.2
    for i, e in enumerate(sync_rms):
        if e < max(silence_thresh, 0.008):
            sim[i, 0] += 1.5  # favorecer "N" (sin acorde)

    # Evitar falsos sus2/sus4/dim/7 cuando hay notas pedal agudas
    for idx, lab in enumerate(labels):
        if "sus" in lab or "dim" in lab:
            sim[:, idx] -= 0.14
        elif "7" in lab:
            sim[:, idx] -= 0.05

    path = viterbi_decode(sim * 6.0, stay_prob=0.62)
    duration = len(y) / sr

    # Agrupar beats consecutivos con el mismo acorde
    chords = []
    for i, state_idx in enumerate(path):
        start = float(beat_times[i])
        end = float(beat_times[i + 1]) if i + 1 < len(beat_times) else duration
        label = labels[int(state_idx)]
        if chords and chords[-1]["chord"] == label:
            chords[-1]["end"] = round(end, 3)
        else:
            chords.append({"start": round(start, 3), "end": round(end, 3), "chord": label})

    out_json.write_text(json.dumps(chords, indent=2), encoding="utf-8")
    print(f"[step_chords] {len(chords)} segmentos de acordes detectados -> {out_json.name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--guitar", required=True, type=Path)
    parser.add_argument("--bass", type=Path, default=None)
    parser.add_argument("--piano", type=Path, default=None)
    parser.add_argument("--other", type=Path, default=None)
    parser.add_argument("--structure", type=Path, default=None)
    parser.add_argument("--notes", type=Path, default=None)
    parser.add_argument("--out-json", required=True, type=Path)
    args = parser.parse_args()

    detect_chords(
        guitar=args.guitar,
        bass=args.bass,
        piano=args.piano,
        other=args.other,
        structure_json=args.structure,
        notes_json=args.notes,
        out_json=args.out_json,
    )