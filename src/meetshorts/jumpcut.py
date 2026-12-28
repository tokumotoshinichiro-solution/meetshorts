"""ジャンプカット。えー・うーんなどのつなぎ言葉と、長い間（無音）を詰める。

切る位置は単語の境目だけにし、書き出し時に各カットへ短い音声フェードを入れて
「プツッ」というノイズ（リップノイズや息の切れ端）が残らないようにする。

結果は、クリップ先頭からの秒で表した「残す区間」の一覧（segments）。
テロップはこの区間をつないだ後の時間軸に付け直す。
"""
from __future__ import annotations

import math
import re
import subprocess
from pathlib import Path

from .transcript import Word

# 常に削る（意味を持たないつなぎ言葉）
DEFAULT_FILLERS = [
    "えー", "えーと", "えーっと", "えっと", "えと", "えーとですね", "えっとですね",
    "あのー", "あのう", "あのぉ", "うーん", "うーむ", "んー", "んーと", "うーんと", "ええと",
]
# 単独で出たとき（直後に読点・間・話者交代があるとき）だけ削る
DEFAULT_STANDALONE = [
    "あの", "あ", "え", "ま", "まあ", "まぁ", "うん", "うんうん", "そうですね", "なんか", "その",
]

MAX_WORD_SECONDS = 2.0  # 音声認識で単語の長さが異常に長いときは、ここまでに丸める


def normalize(text: str) -> str:
    return text.strip().strip("、。，．,.？！?!… 　")


def word_end(w: Word) -> float:
    return min(w.end, w.start + MAX_WORD_SECONDS) if w.end > w.start else w.start + 0.05


def find_fillers(words: list[Word], fillers: list[str], standalone: list[str], pause: float = 0.25) -> set[int]:
    """つなぎ言葉と判定した単語の番号を返す。2〜4語にまたがる言い回しも見る。"""
    fill = {normalize(x) for x in fillers if normalize(x)}
    alone = {normalize(x) for x in standalone if normalize(x)}
    out: set[int] = set()
    n = len(words)
    i = 0
    while i < n:
        hit = 0
        for k in (4, 3, 2, 1):
            if i + k > n:
                continue
            seq = words[i : i + k]
            text = normalize("".join(w.text for w in seq))
            if not text:
                continue
            if text in fill:
                hit = k
                break
            if text in alone and _is_standalone(words, i, i + k - 1, pause):
                hit = k
                break
        if hit:
            out.update(range(i, i + hit))
            i += hit
        else:
            i += 1
    return out


def _is_standalone(words: list[Word], i: int, j: int, pause: float) -> bool:
    last = words[j]
    if last.text.strip()[-1:] in "、。，,？！?!":
        return True
    nxt = words[j + 1] if j + 1 < len(words) else None
    prv = words[i - 1] if i > 0 else None
    if nxt is None or nxt.start - word_end(last) >= pause or (nxt.speaker and last.speaker and nxt.speaker != last.speaker):
        return True
    if prv is not None and words[i].start - word_end(prv) >= pause and (nxt.start - word_end(last) >= pause * 0.6):
        return True
    return False


def _subtract(intervals: list[list[float]], cut: tuple[float, float]) -> list[list[float]]:
    a, b = cut
    out = []
    for s, e in intervals:
        if b <= s or a >= e:
            out.append([s, e])
            continue
        if a > s:
            out.append([s, a])
        if b < e:
            out.append([b, e])
    return out


def compute_segments(
    words: list[Word], clip_start: float, clip_end: float, j: dict,
    silences: list[tuple[float, float]] | None = None, fps: float = 30.0,
) -> tuple[list[list[float]], set[int], list[Word]]:
    """残す区間（クリップ先頭からの秒）・削った単語の番号・クリップ内の単語 を返す。"""
    inside = [w for w in words if w.start >= clip_start - 0.05 and w.end <= clip_end + 0.05]
    if not inside:
        return [[0.0, round(clip_end - clip_start, 3)]], set(), inside
    fillers = find_fillers(inside, j.get("fillers") or DEFAULT_FILLERS, j.get("standalone_fillers") or DEFAULT_STANDALONE) \
        if j.get("remove_fillers", True) else set()
    max_gap = float(j.get("max_gap", 0.35))
    pad_before = float(j.get("pad_before", 0.05))
    pad_after = float(j.get("pad_after", 0.07))

    kept = [w for k, w in enumerate(inside) if k not in fillers]
    if not kept:
        return [[0.0, round(clip_end - clip_start, 3)]], set(), inside
    iv: list[list[float]] = []
    for w in kept:
        s = max(clip_start, w.start - pad_before)
        e = min(clip_end, word_end(w) + pad_after)
        if iv and s - iv[-1][1] <= max_gap - pad_before - pad_after:  # 単語間の間が max_gap 以下ならそのまま残す
            iv[-1][1] = max(iv[-1][1], e)
        else:
            iv.append([s, e])

    # 単語の時刻では拾えない間（息つぎ・物音だけの区間）を、無音検出の結果で削る。話している単語の上は削らない
    # 単語の長さは、文字数から見て長すぎる分（認識の時刻が伸びている分）は信用しない
    cores = [(w.start, min(word_end(w), w.start + 0.18 * max(len(normalize(w.text)), 1) + 0.3)) for w in kept]
    for a, b in silences or []:
        if b - a <= max_gap:
            continue
        ca, cb = a + pad_after, b - pad_before
        for s, e in cores:
            if s < cb and e > ca:  # 単語と重なる部分は残す
                if s <= ca:
                    ca = max(ca, e)
                else:
                    cb = min(cb, s)
        if cb - ca > 0.05:
            iv = _subtract(iv, (ca, cb))

    # クリップ先頭からの秒にし、フレーム単位にそろえる（音と映像のずれを防ぐ）
    min_len = float(j.get("min_segment", 0.15))
    segs: list[list[float]] = []
    for s, e in iv:
        rs = math.floor((s - clip_start) * fps) / fps
        re_ = math.ceil((e - clip_start) * fps) / fps
        re_ = min(re_, math.floor((clip_end - clip_start) * fps) / fps)
        if segs and rs <= segs[-1][1]:
            segs[-1][1] = max(segs[-1][1], re_)
        elif re_ - rs >= min_len:
            segs.append([rs, re_])
    segs = [[round(s, 3), round(e, 3)] for s, e in segs if e > s]
    if not segs:
        segs = [[0.0, round(clip_end - clip_start, 3)]]
    return segs, fillers, inside


def total(segments: list[list[float]]) -> float:
    return round(sum(e - s for s, e in segments), 3)


def _offsets(segments: list[list[float]]) -> list[float]:
    acc, out = 0.0, []
    for s, e in segments:
        out.append(acc)
        acc += e - s
    return out


def map_time(t_rel: float, segments: list[list[float]]) -> float | None:
    """元のクリップ内の時刻を、詰めた後の時刻に直す。削った区間内なら None。

    区間は再生順に並ぶ（徹底カットでは、強い一言を冒頭に持ってくるため時刻順でないことがある）。
    """
    for off, (s, e) in zip(_offsets(segments), segments):
        if s <= t_rel <= e:
            return off + (t_rel - s)
    return None


def remap_words(inside: list[Word], removed: set[int], clip_start: float, segments: list[list[float]]) -> list[Word]:
    """残した単語の時刻を、詰めた後の時間軸（0始まり）に直す。再生順に並べて返す。"""
    offs = _offsets(segments)
    out = []
    for k, w in enumerate(inside):
        if k in removed:
            continue
        mid = (w.start + word_end(w)) / 2 - clip_start
        idx = next((i for i, (s, e) in enumerate(segments) if s <= mid <= e), None)
        if idx is None:
            continue
        s, e = segments[idx]
        a = off = offs[idx]
        a = off + max(0.0, w.start - clip_start - s)
        b = off + min(e - s, word_end(w) - clip_start - s)
        out.append(Word(round(a, 3), round(max(a, b), 3), w.text, w.speaker))
    out.sort(key=lambda w: w.start)
    return out


_SIL = re.compile(r"silence_(start|end): (-?[\d.]+)")


def detect_silences(audio: Path, start: float, duration: float, noise_db: float = -35, min_seconds: float = 0.35) -> list[tuple[float, float]]:
    """ffmpeg silencedetect で、音のない区間（元動画の秒）を返す。"""
    proc = subprocess.run(
        ["ffmpeg", "-v", "info", "-nostats", "-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(audio),
         "-af", f"silencedetect=n={noise_db}dB:d={min_seconds}", "-f", "null", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    out: list[tuple[float, float]] = []
    cur = None
    for kind, val in _SIL.findall(proc.stderr):
        t = float(val)
        if kind == "start":
            cur = max(0.0, t)
        elif cur is not None:
            out.append((start + cur, start + t))
            cur = None
    if cur is not None:
        out.append((start + cur, start + duration))
    return out


def clip_duration(clip: dict) -> float:
    """書き出す動画の長さ。ジャンプカットがあれば詰めた後の長さ。"""
    segs = clip.get("segments")
    return total(segs) if segs else clip["end"] - clip["start"]
