"""faster-whisper で手元のPCだけで文字起こしする（キー不要・音声を外に出さない）。"""
from __future__ import annotations

from pathlib import Path

from ..config import Config
from ..transcript import Transcript, Word


def transcribe_whisper(cfg: Config, audio: Path, hints: list[str]) -> Transcript:
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:  # pragma: no cover
        raise RuntimeError("`pip install -e '.[whisper]'` を実行してください。") from e

    w = cfg["transcribe"]["whisper"]
    model = WhisperModel(w["model"], device=w["device"], compute_type=w["compute_type"])
    lang = cfg["transcribe"]["language"].split("-")[0]
    prompt = "、".join(hints[:100]) if hints else None
    segments, _ = model.transcribe(
        str(audio), language=lang, word_timestamps=True, vad_filter=True, initial_prompt=prompt
    )
    words: list[Word] = []
    for seg in segments:
        for wd in seg.words or []:
            if wd.word.strip():
                words.append(Word(float(wd.start), float(wd.end), wd.word.strip()))
    return Transcript(words=words, language=cfg["transcribe"]["language"], engine=f"whisper:{w['model']}")
