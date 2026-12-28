"""文字起こしエンジン。設定の transcribe.engine で選ぶ。"""
from __future__ import annotations

from pathlib import Path

from ..config import Config
from ..transcript import Transcript


def transcribe(cfg: Config, audio: Path, workdir: Path, hints: list[str]) -> Transcript:
    engine = cfg["transcribe"]["engine"]
    if engine == "chirp3":
        from .chirp3 import transcribe_chirp3

        return transcribe_chirp3(cfg, audio, workdir, hints)
    if engine == "whisper":
        from .whisper import transcribe_whisper

        return transcribe_whisper(cfg, audio, hints)
    if engine == "import":
        raise RuntimeError("engine: import のときは、作業フォルダに transcript.json を置いてから実行してください。")
    raise ValueError(f"不明な文字起こしエンジン: {engine}")
