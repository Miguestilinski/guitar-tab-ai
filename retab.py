#!/usr/bin/env python3
"""
Recalcula la tablatura y los acordes al instante desde song_data.json
sin volver a correr los modelos de IA.
"""
import argparse
import json
from pathlib import Path

from tab_engine import optimize_tab, render_alphatex, render_ultimate_guitar_ascii


def main():
    parser = argparse.ArgumentParser(description="Transponer / cambiar afinación desde song_data.json")
    parser.add_argument("song_data", type=Path, help="Ruta a outputs/<cancion>/song_data.json")
    parser.add_argument("--transpose", type=int, default=0, help="Semitonos (ej. -2, +3)")
    parser.add_argument("--tuning", default="standard", help="standard, drop_d, eb_standard, d_standard, dadgad, open_g o E2,A2,D3,G3,B3,E4")
    parser.add_argument("--capo", type=int, default=0, help="Traste del cejillo")
    args = parser.parse_args()

    data = json.loads(args.song_data.read_text(encoding="utf-8"))
    events, labels, _ = optimize_tab(
        notes=data["notes"],
        transpose=args.transpose,
        tuning_spec=args.tuning,
        capo=args.capo,
    )
    ascii_tab = render_ultimate_guitar_ascii(
        events=events,
        string_labels=labels,
        structure=data["structure"],
        chords=data["chords"],
        title=data["title"],
        transpose=args.transpose,
        tuning_spec=args.tuning,
        capo=args.capo,
    )
    alphatex = render_alphatex(
        events=events,
        tuning_spec=args.tuning,
        bpm=data["structure"]["bpm"],
        title=data["title"],
        capo=args.capo,
    )

    suffix = f"tr{args.transpose:+d}_{args.tuning}_capo{args.capo}"
    out_dir = args.song_data.parent
    tab_file = out_dir / f"{data['title'].replace(' ', '_')}_{suffix}.txt"
    atex_file = out_dir / f"{data['title'].replace(' ', '_')}_{suffix}.alphatex"
    tab_file.write_text(ascii_tab, encoding="utf-8")
    atex_file.write_text(alphatex, encoding="utf-8")

    print(ascii_tab[:1800])
    print(f"\nGuardado en:\n  - {tab_file}\n  - {atex_file}")


if __name__ == "__main__":
    main()