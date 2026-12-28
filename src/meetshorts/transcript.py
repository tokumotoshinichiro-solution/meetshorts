"""文字起こしのデータ形式と、文への区切り・辞書による修正。

transcript.json の形:
{"language": "ja-JP", "engine": "...", "words": [{"start": 1.2, "end": 1.5, "text": "今日", "speaker": "1"}, ...]}
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

SENTENCE_END = tuple("。？！?!")
PAUSE_SPLIT_SEC = 0.9
MAX_SENTENCE_SEC = 20.0


@dataclass
class Word:
    start: float
    end: float
    text: str
    speaker: str = ""


@dataclass
class Sentence:
    index: int
    start: float
    end: float
    text: str
    speaker: str
    words: list[Word] = field(default_factory=list)


@dataclass
class Transcript:
    words: list[Word]
    language: str = "ja-JP"
    engine: str = ""

    def save(self, path: Path) -> None:
        data = {"language": self.language, "engine": self.engine, "words": [asdict(w) for w in self.words]}
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "Transcript":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        words = [Word(float(w["start"]), float(w["end"]), str(w["text"]), str(w.get("speaker", ""))) for w in data["words"]]
        return cls(words=words, language=data.get("language", "ja-JP"), engine=data.get("engine", ""))

    def sentences(self) -> list[Sentence]:
        return split_sentences(self.words)


def join_words(words: list[Word]) -> str:
    """日本語はスペースなしで連結する。英単語どうしの間だけ空白を入れる。"""
    out = ""
    for w in words:
        t = w.text.strip()
        if not t:
            continue
        if out and out[-1].isascii() and out[-1].isalnum() and t[0].isascii() and t[0].isalnum():
            out += " "
        out += t
    return out


def split_sentences(words: list[Word]) -> list[Sentence]:
    sentences: list[Sentence] = []
    cur: list[Word] = []

    def flush() -> None:
        if not cur:
            return
        sentences.append(
            Sentence(
                index=len(sentences),
                start=cur[0].start,
                end=cur[-1].end,
                text=join_words(cur),
                speaker=cur[0].speaker,
                words=list(cur),
            )
        )
        cur.clear()

    for w in words:
        if cur:
            gap = w.start - cur[-1].end
            speaker_change = w.speaker and cur[-1].speaker and w.speaker != cur[-1].speaker
            too_long = w.end - cur[0].start > MAX_SENTENCE_SEC
            if gap >= PAUSE_SPLIT_SEC or speaker_change or too_long:
                flush()
        cur.append(w)
        if w.text.strip().endswith(SENTENCE_END):
            flush()
    flush()
    return sentences


def load_dictionary(path: Path | None) -> tuple[list[tuple[str, str]], list[str]]:
    """辞書ファイルを読む。

    1行1件。「誤 <TAB> 正」は置き換え、「語」だけの行は認識のヒント（正しい表記）として扱う。
    # で始まる行は無視。
    """
    replacements: list[tuple[str, str]] = []
    hints: list[str] = []
    if not path or not Path(path).exists():
        return replacements, hints
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "\t" in line:
            wrong, right = line.split("\t", 1)
            replacements.append((wrong.strip(), right.strip()))
            hints.append(right.strip())
        else:
            hints.append(line)
    return replacements, sorted(set(hints))


def apply_replacements(text: str, replacements: list[tuple[str, str]]) -> str:
    for wrong, right in replacements:
        if wrong:
            text = text.replace(wrong, right)
    return text


def fmt_ts(sec: float) -> str:
    sec = max(0, int(sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"
