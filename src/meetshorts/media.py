"""ffmpeg / ffprobe の呼び出し。"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path


class MediaError(RuntimeError):
    pass


def require_ffmpeg() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            raise MediaError(f"{tool} が見つかりません。Mac なら `brew install ffmpeg-full` で入れ、PATH に追加してください（README の「準備」）。")


def run(cmd: list[str]) -> None:
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-15:])
        raise MediaError(f"コマンドが失敗しました: {' '.join(cmd[:4])} ...\n{tail}")


def probe(path: Path) -> dict:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    if proc.returncode != 0:
        raise MediaError(f"動画を読めませんでした: {path}\n{proc.stderr}")
    return json.loads(proc.stdout)


def duration(path: Path) -> float:
    return float(probe(path)["format"]["duration"])


def has_audio(path: Path) -> bool:
    return any(s.get("codec_type") == "audio" for s in probe(path)["streams"])


def extract_audio(video: Path, out: Path) -> Path:
    """文字起こし用に 16kHz モノラル FLAC を作る。"""
    run(["ffmpeg", "-y", "-v", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "flac", str(out)])
    return out


def split_audio(audio: Path, out_dir: Path, chunk_seconds: int) -> list[tuple[Path, float]]:
    """音声を chunk_seconds ごとに分割し、(ファイル, 開始秒) の一覧を返す。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    total = duration(audio)
    chunks: list[tuple[Path, float]] = []
    start = 0.0
    i = 0
    while start < total - 0.05:
        out = out_dir / f"chunk_{i:03d}.flac"
        run([
            "ffmpeg", "-y", "-v", "error", "-ss", f"{start:.3f}", "-t", str(chunk_seconds),
            "-i", str(audio), "-ac", "1", "-ar", "16000", "-c:a", "flac", str(out),
        ])
        chunks.append((out, start))
        start += chunk_seconds
        i += 1
    return chunks
