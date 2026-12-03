#!/usr/bin/env python3
"""
Backend FastAPI para Guitar Tab AI:
- Sube canciones y corre el pipeline en segundo plano con progreso y ETA en vivo.
- Escribe logs acumulativos sin sobreescribir en logs/pipeline.log.
- Re-transpone y cambia afinación/cejillo al instante (<100ms).
- Sirve frontend/index.html en "/" y habilita CORS para usar desde Vercel.
"""
import json
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

import librosa
import numpy as np
import soundfile as sf
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from pydantic import BaseModel

from tab_engine import build_structured_tab, optimize_tab, render_alphatex, render_ultimate_guitar_ascii

BASE_DIR = Path(__file__).parent.resolve()
OUTPUTS_DIR = BASE_DIR / "outputs"
UPLOADS_DIR = BASE_DIR / "uploads"
LOGS_DIR = BASE_DIR / "logs"
LOG_FILE = LOGS_DIR / "pipeline.log"
FRONTEND_FILE = BASE_DIR / "frontend" / "index.html"

for d in (OUTPUTS_DIR, UPLOADS_DIR, LOGS_DIR):
    d.mkdir(parents=True, exist_ok=True)

LOG_LOCK = threading.Lock()
JOBS: dict[str, dict] = {}


def append_log(message: str, job_id: str | None = None):
    """Escribe al final de logs/pipeline.log sin sobreescribir nunca."""
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    prefix = f"[{ts}]" + (f" [job:{job_id[:8]}]" if job_id else "")
    line = f"{prefix} {message.rstrip()}\n"
    with LOG_LOCK:
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(line)
    if job_id and job_id in JOBS:
        JOBS[job_id]["recent_logs"].append(line.strip())
        JOBS[job_id]["recent_logs"] = JOBS[job_id]["recent_logs"][-30:]


def find_stem(stems_dir: Path, keyword: str) -> Path | None:
    kw = keyword.lower()
    for f in stems_dir.iterdir():
        if f.suffix.lower() in (".wav", ".flac") and kw in f.name.lower():
            return f
    return None


def combine_wavs(paths: list[Path], out_path: Path):
    arrays, sr = [], None
    for p in paths:
        if p and p.exists():
            data, cur_sr = sf.read(str(p), always_2d=True)
            sr = cur_sr
            arrays.append(data)
    if not arrays:
        raise FileNotFoundError("No se encontraron stems para combinar.")
    max_len = max(a.shape[0] for a in arrays)
    total = np.zeros((max_len, arrays[0].shape[1]), dtype=np.float32)
    for a in arrays:
        total[: a.shape[0]] += a
    sf.write(str(out_path), np.clip(total, -1.0, 1.0), sr)


def run_logged_subprocess(cmd: list[str], job_id: str, stage_progress_cb=None):
    append_log(f"$ {' '.join(cmd)}", job_id)
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        cwd=str(BASE_DIR),
    )
    assert proc.stdout is not None
    for raw_line in proc.stdout:
        line = raw_line.strip()
        if not line:
            continue
        # Evitar inundar el log con el spam interno de Basic Pitch "isfinite/shape/dtype"
        if line in ("isfinite: True", "dtype: float32") or line.startswith("shape: (1,"):
            continue
        append_log(line, job_id)
        if stage_progress_cb:
            stage_progress_cb(line)
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"El subproceso falló con código {rc}: {cmd[0]}")


def process_song_job(job_id: str, audio_path: Path, title: str, separator: str, keep_stems: bool):
    job = JOBS[job_id]
    t0 = time.perf_counter()
    py = sys.executable
    slug = re.sub(r"[^A-Za-z0-9_\-áéíóúÁÉÍÓÚñÑ]+", "_", title).strip("_") or f"song_{job_id[:6]}"
    work_dir = OUTPUTS_DIR / slug
    stems_dir = work_dir / "_tmp_stems"
    work_dir.mkdir(parents=True, exist_ok=True)
    stems_dir.mkdir(parents=True, exist_ok=True)

    try:
        try:
            dur_s = float(librosa.get_duration(path=str(audio_path)))
        except Exception:
            dur_s = 180.0

        # Estimaciones empíricas en MacBook Air M1 8GB
        if separator == "htdemucs_6s":
            est_sep = dur_s * 0.14
            sep_label = "htdemucs_6s MLX"
        elif separator == "bs_roformer_hq":
            est_sep = dur_s * 2.35
            sep_label = "BS-RoFormer-SW (overlap 4)"
        else:
            est_sep = dur_s * 1.15
            sep_label = "BS-RoFormer-SW (overlap 8)"

        est_other = 38.0
        est_total = max(30.0, est_sep + est_other)
        job["audio_duration_s"] = round(dur_s, 1)
        job["eta_s"] = round(est_total)

        append_log(f"=== Inicio análisis: '{title}' ({dur_s:.1f}s, separator={separator}) ===", job_id)

        # ETAPA 1: Separación de guitarra (0% -> 65%)
        job.update(stage=f"1/5 Separando guitarra ({sep_label})", stage_index=1, progress=3)
        if find_stem(stems_dir, "guitar"):
            append_log("Reutilizando stems existentes en _tmp_stems", job_id)
            job.update(progress=65, eta_s=round(est_other))
        else:
            last_chunk_ts = [time.perf_counter()]
            recent_chunk_dts: list[float] = []

            def on_sep_line(line: str):
                # [^|]* acepta espacios dentro de la barra de tqdm
                m = re.search(r"(\d+)%\|[^|]*\|\s*(\d+)/(\d+)", line)
                if m:
                    done, total = int(m.group(2)), max(int(m.group(3)), 1)
                    frac = done / total
                    job["progress"] = min(64, int(5 + frac * 60))
                    now = time.perf_counter()
                    dt = now - last_chunk_ts[0]
                    last_chunk_ts[0] = now
                    # Ignorar pausas largas (ej. si el Mac se suspendió)
                    if done > 0 and 0.2 < dt < 60.0:
                        recent_chunk_dts.append(dt)
                        recent_chunk_dts[:] = recent_chunk_dts[-8:]
                    if recent_chunk_dts:
                        avg_dt = sum(recent_chunk_dts) / len(recent_chunk_dts)
                        rem_sep = avg_dt * (total - done)
                        job["eta_s"] = max(1, round(rem_sep + est_other))

            if separator == "htdemucs_6s":
                sep_cmd = [
                    "mlx-audio-separator",
                    str(audio_path),
                    "--model_filename",
                    "htdemucs_6s.yaml",
                    "--output_dir",
                    str(stems_dir),
                    "--output_format",
                    "WAV",
                ]
            else:
                # En MDXC/RoFormer: mayor overlap = menos chunks (8 = rápido ~31 chunks, 4 = ~62 chunks)
                overlap = 4 if separator == "bs_roformer_hq" else 8
                sep_cmd = [
                    "mlx-audio-separator",
                    str(audio_path),
                    "--model_filename",
                    "BS-Roformer-SW.ckpt",
                    "--mdxc_overlap",
                    str(overlap),
                    "--output_dir",
                    str(stems_dir),
                    "--output_format",
                    "WAV",
                ]

            run_logged_subprocess(sep_cmd, job_id, stage_progress_cb=on_sep_line)
            job.update(progress=65, eta_s=round(est_other))

        guitar_wav = find_stem(stems_dir, "guitar")
        bass_wav = find_stem(stems_dir, "bass")
        drums_wav = find_stem(stems_dir, "drums")
        vocals_wav = find_stem(stems_dir, "vocals")
        piano_wav = find_stem(stems_dir, "piano")
        other_wav = find_stem(stems_dir, "other")
        if not guitar_wav:
            raise RuntimeError("No se encontró el stem de guitarra.")

        # ETAPA 2: Basic Pitch (65% -> 78%)
        job.update(stage="2/5 Transcribiendo notas de guitarra (Basic Pitch)", stage_index=2, progress=68, eta_s=28)
        midi_path = work_dir / f"{slug}_guitar.mid"
        notes_json = work_dir / "_notes.json"
        run_logged_subprocess(
            [
                py,
                str(BASE_DIR / "step_midi.py"),
                "--audio",
                str(guitar_wav),
                "--out-midi",
                str(midi_path),
                "--out-json",
                str(notes_json),
            ],
            job_id,
        )
        job.update(progress=78, eta_s=18)

        # ETAPA 3: Estructura musical (78% -> 90%)
        job.update(stage="3/5 Detectando secciones y compases (all-in-one)", stage_index=3, progress=80, eta_s=16)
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
            slug,
            "--stems-other",
            str(combined_other),
        ]
        if bass_wav:
            struct_cmd += ["--stems-bass", str(bass_wav)]
        if drums_wav:
            struct_cmd += ["--stems-drums", str(drums_wav)]
        if vocals_wav:
            struct_cmd += ["--stems-vocals", str(vocals_wav)]

        run_logged_subprocess(struct_cmd, job_id)
        struct_files = list(struct_dir.glob("*.json"))
        structure_json = struct_files[0] if struct_files else None
        job.update(progress=90, eta_s=6)

        # ETAPA 4: Acordes (90% -> 96%)
        job.update(stage="4/5 Detectando acordes armónicos", stage_index=4, progress=92, eta_s=5)
        chords_json = work_dir / "_chords.json"
        chord_cmd = [
            py,
            str(BASE_DIR / "step_chords.py"),
            "--guitar",
            str(guitar_wav),
            "--notes",
            str(notes_json),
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
        run_logged_subprocess(chord_cmd, job_id)

        # ETAPA 5: Generar song_data.json y tab inicial (96% -> 100%)
        job.update(stage="5/5 Generando tablatura óptima", stage_index=5, progress=97, eta_s=1)
        notes = json.loads(notes_json.read_text(encoding="utf-8"))
        chords = json.loads(chords_json.read_text(encoding="utf-8"))
        structure = json.loads(structure_json.read_text(encoding="utf-8")) if structure_json else {}

        song_data = {
            "slug": slug,
            "title": title,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "notes": notes,
            "chords": chords,
            "structure": {
                "bpm": structure.get("bpm", 120),
                "beats": structure.get("beats", []),
                "downbeats": structure.get("downbeats", []),
                "segments": structure.get("segments", []),
            },
        }
        (work_dir / "song_data.json").write_text(json.dumps(song_data, indent=2), encoding="utf-8")

        events, labels, meta = optimize_tab(notes, transpose=0, tuning_spec="standard", capo=0, mode="redesign")
        ascii_tab = render_ultimate_guitar_ascii(events, labels, song_data["structure"], chords, title)
        alphatex = render_alphatex(events, "standard", song_data["structure"]["bpm"], title, capo=0)
        (work_dir / f"{slug}_tab.txt").write_text(ascii_tab, encoding="utf-8")
        (work_dir / f"{slug}.alphatex").write_text(alphatex, encoding="utf-8")

        # Limpieza temporales
        for tmp in (notes_json, chords_json):
            if tmp.exists():
                tmp.unlink()
        if struct_dir.exists():
            shutil.rmtree(struct_dir)
        if not keep_stems and stems_dir.exists():
            shutil.rmtree(stems_dir)

        total_s = round(time.perf_counter() - t0, 1)
        append_log(f"=== Completado '{title}' en {total_s}s ({len(notes)} notas, {len(chords)} acordes) ===", job_id)
        job.update(status="completed", stage="¡Listo!", progress=100, eta_s=0, elapsed_s=total_s, slug=slug)

    except Exception as exc:
        total_s = round(time.perf_counter() - t0, 1)
        append_log(f"ERROR en '{title}': {exc}", job_id)
        job.update(status="error", error=str(exc), elapsed_s=total_s, eta_s=0)


app = FastAPI(title="Guitar Tab AI")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


class RetabRequest(BaseModel):
    transpose: int = 0
    tuning: str = "standard"
    capo: int = 0
    mode: str = "redesign"     # "redesign" o "shift"
    voicing: str = "open"      # "open", "low_mid" (6ta-3ra), "mid_neck" (5-12)
    min_velocity: float = 0.50 # Limpieza de resonancias fantasma (0.35 - 0.65)


@app.get("/", response_class=HTMLResponse)
def serve_home():
    if FRONTEND_FILE.exists():
        return FRONTEND_FILE.read_text(encoding="utf-8")
    return "<h3>Crea frontend/index.html para ver la interfaz.</h3>"


@app.get("/api/health")
def health():
    return {"ok": True, "service": "guitar-tab-ai"}


@app.post("/api/analyze")
async def start_analysis(
    file: UploadFile = File(...),
    separator: str = Form("htdemucs_6s"),
    keep_stems: bool = Form(False),
):
    if not file.filename:
        raise HTTPException(400, "Archivo inválido.")
    ext = Path(file.filename).suffix.lower() or ".mp3"
    title = Path(file.filename).stem
    job_id = uuid.uuid4().hex
    saved_audio = UPLOADS_DIR / f"{job_id}_{Path(file.filename).name}"

    with saved_audio.open("wb") as out:
        shutil.copyfileobj(file.file, out)

    JOBS[job_id] = {
        "job_id": job_id,
        "title": title,
        "status": "running",
        "stage": "Iniciando...",
        "stage_index": 0,
        "progress": 1,
        "started_at": time.perf_counter(),
        "elapsed_s": 0.0,
        "eta_s": 90,
        "slug": None,
        "error": None,
        "recent_logs": [],
    }

    t = threading.Thread(
        target=process_song_job,
        args=(job_id, saved_audio, title, separator, keep_stems),
        daemon=True,
    )
    t.start()
    return {"job_id": job_id, "title": title}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    if job_id not in JOBS:
        raise HTTPException(404, "Job no encontrado.")
    job = dict(JOBS[job_id])
    if job["status"] == "running":
        job["elapsed_s"] = round(time.perf_counter() - job["started_at"], 1)
    job.pop("started_at", None)
    return job


@app.get("/api/songs")
def list_songs():
    songs = []
    for d in sorted(OUTPUTS_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        data_file = d / "song_data.json"
        if d.is_dir() and data_file.exists():
            data = json.loads(data_file.read_text(encoding="utf-8"))
            songs.append(
                {
                    "slug": d.name,
                    "title": data.get("title", d.name),
                    "bpm": round(data.get("structure", {}).get("bpm", 120)),
                    "notes_count": len(data.get("notes", [])),
                    "chords_count": len(data.get("chords", [])),
                    "created_at": data.get("created_at", ""),
                }
            )
    return {"songs": songs}


@app.post("/api/songs/{slug}/retab")
def retab_song(slug: str, req: RetabRequest):
    data_file = OUTPUTS_DIR / slug / "song_data.json"
    if not data_file.exists():
        raise HTTPException(404, f"No existe song_data.json para '{slug}'.")
    data = json.loads(data_file.read_text(encoding="utf-8"))

    try:
        events, labels, meta = optimize_tab(
            notes=data["notes"],
            transpose=req.transpose,
            tuning_spec=req.tuning,
            capo=req.capo,
            mode=req.mode,
            voicing=req.voicing,
            min_velocity=req.min_velocity,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))

    ascii_tab = render_ultimate_guitar_ascii(
        events=events,
        string_labels=labels,
        structure=data["structure"],
        chords=data["chords"],
        title=data["title"],
        transpose=req.transpose,
        tuning_spec=req.tuning,
        capo=req.capo,
    )
    alphatex = render_alphatex(
        events=events,
        tuning_spec=req.tuning,
        bpm=data["structure"].get("bpm", 120),
        title=data["title"],
        capo=req.capo,
    )
    structured = build_structured_tab(
        events=events,
        string_labels=labels,
        structure=data["structure"],
        chords=data["chords"],
        transpose=req.transpose,
        tuning_spec=req.tuning,
        capo=req.capo,
    )
    return {
        "slug": slug,
        "title": data["title"],
        "bpm": round(data["structure"].get("bpm", 120)),
        "tuning_labels": labels,
        "meta": meta,
        "ascii_tab": ascii_tab,
        "alphatex": alphatex,
        "structured": structured,
    }


@app.get("/api/logs/tail", response_class=PlainTextResponse)
def tail_logs(lines: int = 80):
    if not LOG_FILE.exists():
        return "Aún no hay registros en pipeline.log."
    content = LOG_FILE.read_text(encoding="utf-8").splitlines()
    return "\n".join(content[-lines:])


@app.get("/api/logs/download")
def download_logs():
    if not LOG_FILE.exists():
        LOG_FILE.write_text("", encoding="utf-8")
    return FileResponse(LOG_FILE, filename="pipeline.log", media_type="text/plain")