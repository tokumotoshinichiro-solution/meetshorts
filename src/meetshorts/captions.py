"""テロップ（字幕）の組み立てと、ASS 字幕ファイルの書き出し。"""
from __future__ import annotations

from .jumpcut import clip_duration
from .transcript import Word, apply_replacements, join_words

BREAK_AFTER = tuple("、。？！?!,，")
STRIP_END = "。、,，"


def build_captions(
    words: list[Word], clip_start: float, clip_end: float, replacements: list[tuple[str, str]],
    chars_per_line: int = 14, max_lines: int = 2, max_seconds: float = 3.5,
) -> list[dict]:
    """クリップ内の単語をテロップ単位にまとめる。時刻はクリップ先頭からの秒。"""
    inside = [w for w in words if w.start >= clip_start - 0.05 and w.end <= clip_end + 0.05]
    max_chars = chars_per_line * max_lines
    groups: list[list[Word]] = []
    cur: list[Word] = []
    for w in inside:
        if cur:
            text_len = len(join_words(cur + [w]))
            gap = w.start - cur[-1].end
            if text_len > max_chars or gap > 0.6 or w.end - cur[0].start > max_seconds:
                groups.append(cur)
                cur = []
        cur.append(w)
        if w.text.endswith(BREAK_AFTER) and len(join_words(cur)) >= chars_per_line * 0.6:
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)

    caps: list[dict] = []
    for g in groups:
        text = apply_replacements(join_words(g), replacements).strip().rstrip(STRIP_END)
        if not text:
            continue
        caps.append({
            "start": round(max(0.0, g[0].start - clip_start), 3),
            "end": round(min(clip_end, g[-1].end) - clip_start, 3),
            "text": text,
        })
    # 次のテロップまで表示を延ばして、ちらつきを防ぐ（最大0.5秒）
    for a, b in zip(caps, caps[1:]):
        if b["start"] - a["end"] < 0.5:
            a["end"] = b["start"]
        else:
            a["end"] = round(a["end"] + 0.3, 3)
    if caps:
        caps[-1]["end"] = round(min(clip_end - clip_start, caps[-1]["end"] + 0.3), 3)
    return caps


PARTICLE_END = ("は", "が", "を", "に", "で", "と", "も", "て", "へ", "から", "けど", "ので", "って", "たら", "ば")


def build_tempo_captions(words: list[Word], replacements: list[tuple[str, str]], length: float, max_chars: int = 8,
                         breaks: list[float] | None = None, main_speaker: str | None = None) -> list[dict]:
    """ショート動画向けの短いテロップ。数語（8文字前後）ずつ、話すのに合わせて切り替える。

    breaks（カットのつなぎ目の時刻）では必ず区切り、別の場面の言葉が1枚に混ざらないようにする。
    2文字以下の切れ端は、同じ場面の前のテロップにくっつける。
    main_speaker を渡すと、話者が替わる所でも区切り、話し手以外のテロップに reaction=True を付ける（色を変える）。
    """

    def other(w: Word) -> bool:
        return bool(main_speaker and w.speaker and w.speaker != main_speaker)

    cuts = sorted(breaks or [])

    def seg_of(t: float) -> int:
        return sum(1 for c in cuts if c <= t + 1e-6)

    groups: list[list[Word]] = []
    cur: list[Word] = []
    for w in words:
        if cur:
            n = len(join_words(cur + [w]))
            if (n > max_chars or w.start - cur[-1].end > 0.25 or w.end - cur[0].start > 1.4
                    or seg_of(w.start) != seg_of(cur[-1].start) or other(w) != other(cur[-1])):
                groups.append(cur)
                cur = []
        cur.append(w)
        t = join_words(cur)
        if w.text.endswith(BREAK_AFTER) or (len(t) >= max_chars * 0.5 and t.endswith(PARTICLE_END)):
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    merged: list[list[Word]] = []
    for g in groups:
        short = len(join_words(g).strip("、。,，?？!！")) <= 2
        if (merged and short and seg_of(g[0].start) == seg_of(merged[-1][-1].start) and other(g[0]) == other(merged[-1][-1])
                and len(join_words(merged[-1] + g)) <= max_chars + 3):
            merged[-1] = merged[-1] + g
        else:
            merged.append(g)
    caps = []
    for g in merged:
        text = apply_replacements(join_words(g), replacements).strip().strip("、。,，")
        if text:
            cap = {"start": round(g[0].start, 3), "end": round(g[-1].end, 3), "text": text}
            if sum(other(w) for w in g) * 2 > len(g):
                cap["reaction"] = True
            caps.append(cap)
    for a, b in zip(caps, caps[1:]):  # 次のテロップまで出しっぱなしにして、空白の瞬間を作らない
        a["end"] = max(a["end"], b["start"]) if b["start"] - a["end"] < 0.6 else round(a["end"] + 0.2, 3)
    if caps:
        caps[-1]["end"] = round(min(length, caps[-1]["end"] + 0.3), 3)
    return caps


def wrap_lines(text: str, chars_per_line: int, max_lines: int) -> list[str]:
    """1行の文字数で折り返す。句読点の直後で折れる場所があればそこを優先する。"""
    lines: list[str] = []
    rest = text
    while rest and len(lines) < max_lines:
        if len(rest) <= chars_per_line:
            lines.append(rest)
            rest = ""
            break
        cut = chars_per_line
        for k in range(chars_per_line, max(chars_per_line // 2, 1), -1):
            if rest[k - 1] in BREAK_AFTER:
                cut = k
                break
        lines.append(rest[:cut].rstrip(STRIP_END))
        rest = rest[cut:]
    if rest and lines:
        lines[-1] = lines[-1] + rest  # はみ出す分は最後の行に寄せる（編集画面で直す）
    # 2行のとき、1行目が長く2行目が極端に短いなら均等に割り直す
    if len(lines) == 2 and len(lines[1]) <= 3 and len(text) <= chars_per_line * 2:
        half = (len(text) + 1) // 2
        lines = [text[:half], text[half:]]
    return lines


def ass_color(hex_rgb: str, alpha: int = 0) -> str:
    h = hex_rgb.lstrip("#")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def _ts(sec: float) -> str:
    sec = max(0.0, sec)
    cs = int(round(sec * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _esc(text: str) -> str:
    return text.replace("\\", "＼").replace("{", "｛").replace("}", "｝")


def _emphasize(line: str, terms: list[str], color: str, base: str) -> str:
    out = _esc(line)
    for t in sorted({t for t in terms if t}, key=len, reverse=True):
        et = _esc(t)
        if et in out:
            out = out.replace(et, f"{{\\c{color}}}{et}{{\\c{base}}}")
    return out


def write_ass(path, clip: dict, r: dict, layout: dict) -> None:
    """clip（編集計画の1本分）から ASS ファイルを書く。layout は render 側で決めた座標。"""
    W, H = r["width"], r["height"]
    font = r["font_name"]
    white = ass_color(r["caption_text_color"])
    outline = ass_color(r["caption_outline_color"])
    emph = ass_color(r["emphasis_color"])
    title_c = ass_color(r["title_text_color"])
    cs = layout["caption_size"]
    ml = r.get("meeting_label") or {}
    meta_size = int(ml.get("size", 42) * W / 1080)
    meta_c = ass_color(ml.get("color", "#FFFFFF"))
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,{font},{cs},{white},{white},{outline},&H80000000,-1,0,0,0,100,100,0,0,1,{max(4, cs // 12)},2,8,40,40,0,1
Style: Title,{font},{layout['title_size']},{title_c},{title_c},&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,0,0,5,40,40,0,1
Style: Meta,{font},{meta_size},{meta_c},{meta_c},&H5A000000,&H5A000000,-1,0,0,0,100,100,1,0,3,{max(6, meta_size // 4)},0,5,40,40,0,1
Style: Hook,{font},{layout['hook_size']},{ass_color('#111111')},{ass_color('#111111')},{ass_color(r['emphasis_color'])},{ass_color(r['emphasis_color'])},-1,0,0,0,100,100,0,0,3,18,0,5,60,60,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events: list[str] = []
    dur = clip_duration(clip)
    cx = W // 2
    # 見出し（上部の帯、全編）
    title_lines = wrap_lines(clip["title"], 10, 2)
    events.append(
        f"Dialogue: 1,{_ts(0)},{_ts(dur)},Title,,0,0,0,,{{\\pos({cx},{layout['title_y']})}}" + r"\N".join(_esc(x) for x in title_lines)
    )
    # 会議名と録画日時（全編。見出し帯の上の余白に小さく。テロップ・フックとは重ならない）
    if clip.get("meeting_label"):
        my = max(meta_size, layout["band_y"] - int(meta_size * 1.2))
        events.append(f"Dialogue: 0,{_ts(0)},{_ts(dur)},Meta,,0,0,0,,{{\\pos({cx},{my})}}" + _esc(clip["meeting_label"]))
    # 冒頭のフック
    hook_s = r.get("tempo", {}).get("hook_seconds", 1.5) if clip.get("style") == "tempo" else r["hook_seconds"]
    if clip.get("hook") and hook_s > 0:
        hook_end = min(dur, hook_s)
        hook_lines = wrap_lines(clip["hook"], 8, 2)
        longest = max(len(x) for x in hook_lines)
        size = min(layout["hook_size"], int((W - 200) / max(longest, 1)))
        events.append(
            f"Dialogue: 3,{_ts(0)},{_ts(hook_end)},Hook,,0,0,0,,{{\\pos({cx},{layout['hook_y']})\\fs{size}\\fad(0,200)}}"
            + r"\N".join(_esc(x) for x in hook_lines)
        )
    # テロップ
    if clip.get("style") == "tempo":
        t = r.get("tempo", {})
        size = int(cs * t.get("caption_scale", 1.45))
        y = layout.get("tempo_caption_y", layout["caption_y"])
        pop = t.get("pop", True)
        react = ass_color(t.get("reaction_color", "#7FD8FF"))
        for c in clip["captions"]:
            lines = wrap_lines(c["text"], max(6, int((W - 120) / size)), 2)
            base = react if c.get("reaction") else white
            body = (r"{\c" + base + "}" if c.get("reaction") else "") + r"\N".join(
                _emphasize(x, clip.get("emphasis", []), emph, base) for x in lines)
            anim = r"\fscx118\fscy118\t(0,90,\fscx100\fscy100)" if pop else ""
            events.append(
                f"Dialogue: 2,{_ts(c['start'])},{_ts(c['end'])},Caption,,0,0,0,,{{\\pos({cx},{y})\\fs{size}{anim}}}{body}"
            )
        path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
        return
    for c in clip["captions"]:
        lines = wrap_lines(c["text"], r["caption_chars_per_line"], r["caption_max_lines"])
        body = r"\N".join(_emphasize(x, clip.get("emphasis", []), emph, white) for x in lines)
        events.append(
            f"Dialogue: 2,{_ts(c['start'])},{_ts(c['end'])},Caption,,0,0,0,,{{\\pos({cx},{layout['caption_y']})}}{body}"
        )
    path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
