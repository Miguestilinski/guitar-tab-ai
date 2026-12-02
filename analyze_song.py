#!/usr/bin/env python3
"""
Pipeline completo (CLI) optimizado para Mac M1 de 8 GB:
1. Separa 6 stems con mlx-audio-separator (BS-RoFormer-SW)
2. Transcribe el stem de guitarra a MIDI (Basic Pitch en subproceso)
3. Analiza secciones + BPM + compases (all-in-one-infer reutilizando stems)
4. Detecta acordes sobre 70% guitarra + 30% bajo/piano/otros
5. Genera tablatura ASCII estilo Ultimate Guitar + .alphatex + song_data.json
"""
import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

from tab_engine import optimize_tab, render_alphatex, render_ultimate_guitar_ascii


def run_cmd(cmd: list[str], label: str) -> float:
    print(f"\n>>> [{label}] Ejecutando: {' '.join(cmd)}")
    t0 = time.perf_counter()
    subprocess.run(cmd, check=True)
    dt = time.perf_counter() - t0
    print(f"<<< [{label}] Completado en {dt:.1f}s")
    return dt


def find_stem(stems_dir: Path, keyword: str) -> Path | None:
    kw = keyword.lower()
    for f in stems_dir.iterdir():
        if f.suffix.lower() in (".wav", ".flac") and kw in f.name.lower():
            return f
    return None


def combine_wavs(paths: list[Path], out_path: Path):
    """Suma guitarra + piano + other en un solo 'other.wav' para reutilizar en all-in-one."""
    arrays = []
    sr = None
    for p in paths:
        if p and p.exists():
            data, cur_sr = sf.read(str(p), always_2d=True)
            sr = cur_sr
            arrays.append(data)
    if not arrays:
        raise FileNotFoundError("No se encontraron stems para combinar en 'other.wav'.")
    max_len = max(a.shape[0] for a in arrays)
    total = np.zeros((max_len, arrays[0].shape[1]), dtype=np.float32)
    for a in arrays:
        total[: a.shape[0]] += a
    sf.write(str(out_path), np.clip(total, -1.0, 1.0), sr)


def main():
    parser = argparse.ArgumentParser(description="Audio -> Tablatura de guitarra + Acordes + Secciones")
    parser.add_argument("audio", type=Path, help="Ruta al archivo .mp3 o .wav")
    parser.add_argument("--out-dir", type=Path, default=Path("outputs"), help="Carpeta de salida")
    parser.add_argument("--model", default="BS-Roformer-SW.ckpt", help="Modelo 6-stems para mlx-audio-separator")
    parser.add_argument("--transpose", type=int, default=0, help="Semitonos a transponer (ej. -2, +2)")
    parser.add_argument("--tuning", default="standard", help="Afinación: standard, drop_d, eb_standard, etc.")
    parser.add_argument("--capo", type=int, default=0, help="Traste del cejillo (0 = sin cejillo)")
    parser.add_argument("--overlap", type=int, default=2, help="Overlap MDXC (2 = ~2x más rápido, 4 = máxima calidad)")
    parser.add_argument("--keep-stems", action="store_true", help="Conservar los stems temporales para inspección")
    args = parser.parse_args()

    audio_path = args.audio.resolve()
    if not audio_path.exists():
        sys.exit(f"Error: no existe el archivo {audio_path}")

    song_slug = audio_path.stem.replace(" ", "_")
    work_dir = args.out_dir.resolve() / song_slug
    stems_dir = work_dir / "_tmp_stems"
    work_dir.mkdir(parents=True, exist_ok=True)
    stems_dir.mkdir(parents=True, exist_ok=True)

    py = sys.executable
    here = Path(__file__).parent.resolve()
    timings = {}
    t_total = time.perf_counter()

    # 1. Separación de 6 stems en MLX (reutiliza si ya existe el stem de guitarra)
    if find_stem(stems_dir, "guitar"):
        print("\n>>> [1/4 Separación] Reutilizando stems existentes en _tmp_stems")
        timings["1_stems_mlx"] = 0.0
    else:
        timings["1_stems_mlx"] = run_cmd(
            [
                "mlx-audio-separator",
                str(audio_path),
                "--model_filename",
                args.model,
                "--mdxc_overlap",
                str(args.overlap),
                "--output_dir",
                str(stems_dir),
                "--output_format",
                "WAV",
            ],
            "1/4 Separación BS-RoFormer-SW (MLX)",
        )

    guitar_wav = find_stem(stems_dir, "guitar")
    bass_wav = find_stem(stems_dir, "bass")
    drums_wav = find_stem(stems_dir, "drums")
    vocals_wav = find_stem(stems_dir, "vocals")
    piano_wav = find_stem(stems_dir, "piano")
    other_wav = find_stem(stems_dir, "other")

    if not guitar_wav:
        sys.exit(f"No se encontró el stem de guitarra en {stems_dir}. Archivos: {[p.name for p in stems_dir.iterdir()]}")

    # 2. Transcripción de guitarra -> MIDI (subproceso Basic Pitch)
    midi_path = work_dir / f"{song_slug}_guitar.mid"
    notes_json = work_dir / "_notes.json"
    timings["2_midi_basic_pitch"] = run_cmd(
        [
            py,
            str(here / "step_midi.py"),
            "--audio",
            str(guitar_wav),
            "--out-midi",
            str(midi_path),
            "--out-json",
            str(notes_json),
        ],
        "2/4 Guitarra -> MIDI (Basic Pitch)",
    )

    # 3. Estructura musical (secciones + BPM + downbeats) reutilizando los stems ya separados
    struct_dir = work_dir / "_struct"
    struct_dir.mkdir(exist_ok=True)
    combined_other = stems_dir / "_combined_other.wav"
    combine_wavs([guitar_wav, piano_wav, other_wav], combined_other)

    struct_cmd = [
        "all-in-one-infer",
        "--model",
        "harmonix-fold0",
        "--device",
        "cpu",
        "--out-dir",
        str(struct_dir),
        "--stems-id",
        song_slug,
        "--stems-other",
        str(combined_other),
    ]
    if bass_wav:
        struct_cmd += ["--stems-bass", str(bass_wav)]
    if drums_wav:
        struct_cmd += ["--stems-drums", str(drums_wav)]
    if vocals_wav:
        struct_cmd += ["--stems-vocals", str(vocals_wav)]

    timings["3_structure_allin1"] = run_cmd(struct_cmd, "3/4 Secciones + Compases (all-in-one-infer)")
    struct_files = list(struct_dir.glob("*.json"))
    structure_json = struct_files[0] if struct_files else None

    # 4. Detección de acordes (70% guitarra + 30% bajo/piano/otros)
    chords_json = work_dir / "_chords.json"
    chord_cmd = [
        py,
        str(here / "step_chords.py"),
        "--guitar",
        str(guitar_wav),
        "--out-json",
        str(chords_json),
    ]
    if bass_wav:
        chord_cmd += ["--bass", str(bass_wav)]
    if piano_wav:
        chord_cmd += ["--piano", str(piano_wav)]
    if other_wav:
        chord_cmd += ["--other", str(other_wav)]
    if structure_json:
        chord_cmd += ["--structure", str(structure_json)]
    chord_cmd += ["--notes", str(notes_json)]

    timings["4_chords"] = run_cmd(chord_cmd, "4/4 Acordes armónicos")

    # 5. Consolidar song_data.json liviano (<100 KB) y generar Tab + alphaTex
    t5 = time.perf_counter()
    notes = json.loads(notes_json.read_text(encoding="utf-8"))
    chords = json.loads(chords_json.read_text(encoding="utf-8"))
    structure = json.loads(structure_json.read_text(encoding="utf-8")) if structure_json else {}

    song_data = {
        "title": audio_path.stem,
        "notes": notes,
        "chords": chords,
        "structure": {
            "bpm": structure.get("bpm", 120),
            "beats": structure.get("beats", []),
            "downbeats": structure.get("downbeats", []),
            "segments": structure.get("segments", []),
        },
    }
    song_data_path = work_dir / "song_data.json"
    song_data_path.write_text(json.dumps(song_data, indent=2), encoding="utf-8")

    events, string_labels, shifted_oct = optimize_tab(
        notes=notes,
        transpose=args.transpose,
        tuning_spec=args.tuning,
        capo=args.capo,
    )
    ascii_tab = render_ultimate_guitar_ascii(
        events=events,
        string_labels=string_labels,
        structure=song_data["structure"],
        chords=chords,
        title=audio_path.stem,
        transpose=args.transpose,
        tuning_spec=args.tuning,
        capo=args.capo,
    )
    alphatex = render_alphatex(
        events=events,
        tuning_spec=args.tuning,
        bpm=song_data["structure"]["bpm"],
        title=audio_path.stem,
        capo=args.capo,
    )

    tab_path = work_dir / f"{song_slug}_tab.txt"
    atex_path = work_dir / f"{song_slug}.alphatex"
    tab_path.write_text(ascii_tab, encoding="utf-8")
    atex_path.write_text(alphatex, encoding="utf-8")
    timings["5_tab_engine"] = time.perf_counter() - t5

    # Limpieza de archivos temporales pesados
    for tmp in (notes_json, chords_json):
        if tmp.exists():
            tmp.unlink()
    if struct_dir.exists():
        shutil.rmtree(struct_dir)
    if not args.keep_stems and stems_dir.exists():
        shutil.rmtree(stems_dir)

    total_s = time.perf_counter() - t_total
    print("\n================ RESUMEN DE TIEMPOS ================")
    for k, v in timings.items():
        print(f"  {k:<22}: {v:5.1f} s")
    print(f"  {'TOTAL':<22}: {total_s:5.1f} s")
    if shifted_oct:
        print(f"  Nota: {shifted_oct} notas fueron ajustadas de octava para caber en la afinación/capo.")
    print(f"\nTablatura lista en : {tab_path}")
    print(f"alphaTex listo en  : {atex_path}")
    print(f"Datos reusables en : {song_data_path}")


if __name__ == "__main__":
    main()