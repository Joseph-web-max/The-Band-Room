from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent
WORK = ROOT / "work"
OUTPUTS = ROOT / "outputs"
WORK.mkdir(exist_ok=True)
OUTPUTS.mkdir(exist_ok=True)
MAX_UPLOAD_BYTES = 300 * 1024 * 1024
MODEL = os.getenv("SEBEN_DEMUCS_MODEL", "htdemucs_6s")

app = FastAPI(title="Seben Groove Studio - Local Stem Engine", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)
app.mount("/files", StaticFiles(directory=str(OUTPUTS)), name="files")


def _has_demucs() -> bool:
    try:
        result = subprocess.run(
            [sys.executable, "-m", "demucs", "--help"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        return result.returncode == 0
    except Exception:
        return False


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "ready": _has_demucs() and shutil.which("ffmpeg") is not None,
        "model": MODEL,
        "demucs_installed": _has_demucs(),
        "ffmpeg_installed": shutil.which("ffmpeg") is not None,
        "message": "Install the local dependencies and FFmpeg to enable separation.",
    }


@app.post("/api/separate")
async def separate(file: UploadFile = File(...)) -> dict[str, Any]:
    if not file.filename:
        raise HTTPException(status_code=400, detail="Please select an audio or video file.")
    if not shutil.which("ffmpeg"):
        raise HTTPException(status_code=503, detail="FFmpeg is not installed. Install FFmpeg and restart the engine.")
    if not _has_demucs():
        raise HTTPException(status_code=503, detail="Demucs is not installed. Install backend/requirements.txt first.")

    job_id = uuid.uuid4().hex[:12]
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(file.filename).name).strip("._") or "upload"
    source_path = WORK / f"{job_id}_{safe_name}"
    wav_path = WORK / f"{job_id}_audio.wav"
    job_output = OUTPUTS / job_id
    job_output.mkdir(parents=True, exist_ok=True)

    try:
        total = 0
        with source_path.open("wb") as target:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="File is larger than the 300 MB upload limit.")
                target.write(chunk)

        # FFmpeg extracts the soundtrack from video files and normalizes audio for Demucs.
        convert_cmd = [
            "ffmpeg", "-y", "-i", str(source_path), "-vn", "-ac", "2",
            "-ar", "44100", "-sample_fmt", "s16", str(wav_path),
        ]
        convert = subprocess.run(convert_cmd, capture_output=True, text=True, timeout=600)
        if convert.returncode != 0 or not wav_path.exists():
            detail = (convert.stderr or "Could not read this media file.")[-1200:]
            raise HTTPException(status_code=422, detail=f"FFmpeg could not decode the upload: {detail}")

        demucs_cmd = [
            sys.executable, "-m", "demucs", "-n", MODEL, "-d", "cpu",
            "--out", str(job_output), str(wav_path),
        ]
        try:
            result = subprocess.run(demucs_cmd, capture_output=True, text=True, timeout=3600)
        except subprocess.TimeoutExpired:
            raise HTTPException(status_code=504, detail="Separation exceeded the one-hour limit.")
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "Demucs failed.")[-1800:]
            raise HTTPException(status_code=500, detail=f"Demucs could not separate this file: {detail}")

        # Demucs writes: <job>/<model>/<track-stem>/<stem-name>.wav
        song_dirs = list(job_output.glob(f"{MODEL}/*"))
        if not song_dirs:
            raise HTTPException(status_code=500, detail="Demucs finished but no output folder was found.")
        song_dir = song_dirs[0]
        pretty = {
            "drums": "Drums",
            "bass": "Bass",
            "guitar": "Guitar",
            "piano": "Piano / Keys",
            "vocals": "Vocals",
            "other": "Other instruments",
        }
        stems = []
        for stem_path in sorted(song_dir.glob("*.wav")):
            key = stem_path.stem.lower()
            stems.append({
                "name": pretty.get(key, key.title()),
                "key": key,
                "url": f"/files/{job_id}/{MODEL}/{song_dir.name}/{stem_path.name}",
            })
        if not stems:
            raise HTTPException(status_code=500, detail="No separated WAV files were created.")
        return {"job_id": job_id, "model": MODEL, "stems": stems}
    finally:
        try:
            await file.close()
        except Exception:
            pass
        for path in (source_path, wav_path):
            try:
                path.unlink(missing_ok=True)
            except Exception:
                pass
