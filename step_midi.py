#!/usr/bin/env python3
"""
Etapa 2 aislada: transcribe el stem de guitarra a notas MIDI usando Basic Pitch.
Se ejecuta como subproceso para liberar la RAM al terminar.
"""
import argparse
import json
from pathlib import Path

from basic_pitch import ICASSP_2022_MODEL_PATH
from basic_pitch.inference import predict


def filter_overtones(notes: list[dict], window_s: float = 0.055) -> list[dict]:
    """Elimina notas muy débiles y armónicos fantasma (+12, +19, +24 st) simultáneos."""
    if not notes:
        return []
    vels = sorted(n["velocity"] for n in notes)
    p90 = vels[int(0.9 * (len(vels) - 1))]
    min_vel = max(0.18, p90 * 0.25)

    strong = [n for n in notes if n["velocity"] >= min_vel]
    cleaned = []
    for n in strong:
        is_harmonic = False
        # Solo sospechar armónico en notas agudas (> G4 / traste 3 de 1ra cuerda)
        if n["pitch"] > 67:
            for other in strong:
                if abs(other["start"] - n["start"]) <= window_s:
                    diff = n["pitch"] - other["pitch"]
                    if diff in (12, 19, 24) and other["velocity"] >= n["velocity"] * 0.75:
                        is_harmonic = True
                        break
        if not is_harmonic:
            cleaned.append(n)
    return cleaned


def transcribe_guitar(
    audio_path: Path,
    out_midi: Path,
    out_json: Path,
    onset_threshold: float = 0.55,
    frame_threshold: float = 0.40,
    min_note_ms: float = 80.0,
    min_freq: float = 70.0,    # ~C#2 (cubre hasta afinaciones graves como Drop C)
    max_freq: float = 1200.0,  # ~D6 (evita falsos armónicos ultra agudos)
):
    _, midi_data, note_events = predict(
        str(audio_path),
        model_or_model_path=ICASSP_2022_MODEL_PATH,
        onset_threshold=onset_threshold,
        frame_threshold=frame_threshold,
        minimum_note_length=min_note_ms,
        minimum_frequency=min_freq,
        maximum_frequency=max_freq,
    )

    midi_data.write(str(out_midi))

    # Filtrar y normalizar eventos: (start_s, end_s, pitch_midi, amplitude, pitch_bends)
    notes = []
    for start_s, end_s, pitch, amplitude, bends in note_events:
        pitch_int = int(pitch)
        if 36 <= pitch_int <= 88:  # Rango razonable de guitarra
            notes.append(
                {
                    "start": round(float(start_s), 4),
                    "end": round(float(end_s), 4),
                    "pitch": pitch_int,
                    "velocity": round(float(amplitude), 3),
                    "has_bend": bool(bends and any(abs(b) >= 1 for b in bends)),
                }
            )

    notes.sort(key=lambda n: (n["start"], n["pitch"]))
    raw_count = len(notes)
    notes = filter_overtones(notes)
    out_json.write_text(json.dumps(notes, indent=2), encoding="utf-8")
    print(f"[step_midi] {len(notes)} notas limpias (filtradas de {raw_count}) -> {out_midi.name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--audio", required=True, type=Path)
    parser.add_argument("--out-midi", required=True, type=Path)
    parser.add_argument("--out-json", required=True, type=Path)
    parser.add_argument("--onset", type=float, default=0.55)
    parser.add_argument("--frame", type=float, default=0.40)
    args = parser.parse_args()

    transcribe_guitar(
        audio_path=args.audio,
        out_midi=args.out_midi,
        out_json=args.out_json,
        onset_threshold=args.onset,
        frame_threshold=args.frame,
    )