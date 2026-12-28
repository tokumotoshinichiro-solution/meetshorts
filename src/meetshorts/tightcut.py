"""徹底カット（jumpcut.mode: aggressive）。

Claude に区間の文字起こしを単語番号つきで渡し、言い直し・重複・前置き・相づち・本筋でない語句を
フレーズ単位で落として、結論やパンチラインだけを残す「残す単語範囲」を選ばせる。
一番強い一言は冒頭（最初の1〜2秒）に持ってきてよい。

選んだ範囲の中でも、つなぎ言葉と間はさらに詰める（間は約0.07秒）。
AIレビューの指摘（feedback）を渡すと、それを踏まえて選び直す。
"""
from __future__ import annotations

import json
import math
from collections import Counter

from .config import Config
from .jumpcut import compute_segments, word_end
from .transcript import Word, fmt_ts, join_words

SYSTEM = """あなたは YouTube ショートの編集者です。会議録画の一部を、テンポの速い縦型ショート動画に編集します。
渡されるのは、その区間の文字起こしです。単語ごとに番号が付いています（番号:単語）。音声認識なので誤字があります。

使う単語の範囲（from〜to の単語番号）を、再生する順に選んでください。
- 徹底的に削る：話し手（{main}）の言い直し、同じことの繰り返し、前置き、えー・あの・まあ・なんか、
  本筋と関係ない脱線。結論・具体的な数字・意外な事実・パンチラインだけを残す。
- ただし、話し手以外の人の返事・反応（へー・なるほど・確かに・えっ・マジですか・短い質問・笑い など）は、
  1本につき {rmin}〜{rmax} 回、各 {rsec} 秒以内で必ず残す。話の山場（意外な事実・数字・オチ）の直後に置くのを優先する。
  反応は話し手の言葉と混ぜず、反応だけで1つの範囲にする（長い発言なら、反応らしい短い部分だけを選ぶ）。
  反応がまったく無い区間なら無理に作らず、note にそう書く。
- 仕上がりの合計は {min_s}〜{max_s} 秒が目安（各行の秒数を参考に見積もる）。
- 最初の範囲は、一番強い一言（フック）にする。その一言が後半にあるなら、最初の範囲として前に持ってきてよい。
  その場合は、同じ単語を後でもう一度使わないこと。2つ目以降の範囲は時間の順に並べる。
- 範囲どうしは重ならないこと。
- 文の途中で切ってもよいが、つないだときに日本語として意味が通ること。助詞だけ残る、主語と述語がずれる、などは避ける。
- hook は冒頭に大きく出す一言（12文字以内）、title は上部の見出し（15文字以内）。
- emphasis は、テロップで色を変える語（残した部分に出てくる語を2〜5個）。
- note には、どこを削ってどこを残したか、どの反応を残したかを短く書く。
"""

FEEDBACK = """前回の編集案に対して、別のAIレビュアー2人から指摘がありました。妥当な指摘は反映し、
的外れなもの（意味が通らなくなる・事実と違う）は反映しないで、範囲を選び直してください。

<前回の範囲>
{previous}
</前回の範囲>

<指摘>
{feedback}
</指摘>
"""


def _schema() -> dict:
    return {
        "type": "object", "additionalProperties": False,
        "required": ["ranges", "hook", "title", "emphasis", "note"],
        "properties": {
            "ranges": {"type": "array", "items": {
                "type": "object", "additionalProperties": False, "required": ["from", "to"],
                "properties": {"from": {"type": "integer"}, "to": {"type": "integer"}},
            }},
            "hook": {"type": "string"}, "title": {"type": "string"},
            "emphasis": {"type": "array", "items": {"type": "string"}},
            "note": {"type": "string"},
        },
    }


def speaker_label(speaker: str | None) -> str:
    return f"話者{speaker.rsplit(':', 1)[-1]}" if speaker else "-"


def main_speaker(words: list[Word]) -> str | None:
    """区間で一番多く話している人（話し手）。話者情報がなければ None。"""
    c = Counter(w.speaker for w in words if w.speaker)
    return c.most_common(1)[0][0] if c else None


def reaction_cfg(j: dict) -> dict:
    kr = {"enabled": True, "min": 1, "max": 3, "max_seconds": 1.2, "min_seconds": 0.4, "search_after": 3.0}
    kr.update(j.get("keep_reactions") or {})
    return kr


NOT_REACTION = {"えっと", "えーと", "えー", "あの", "ま", "まあ", "で", "なんか"}


def is_other(w: Word, main: str | None) -> bool:
    return bool(main and w.speaker and w.speaker != main)


def split_by_speaker(words: list[Word], ranges: list[tuple[int, int]], main: str | None) -> list[tuple[int, int, str]]:
    """範囲を話者の切り替わりで分け、話し手以外の部分を "reaction"、それ以外を "main" とする。"""
    out = []
    for a, b in ranges:
        k0 = a
        for k in range(a + 1, b + 2):
            if k > b or is_other(words[k], main) != is_other(words[k0], main):
                out.append((k0, k - 1, "reaction" if is_other(words[k0], main) else "main"))
                k0 = k
    return out


def _trim_reaction(words: list[Word], a: int, b: int, max_s: float) -> tuple[int, int]:
    while b > a and word_end(words[b]) - words[a].start > max_s + 0.1:
        b -= 1
    return a, b


def enforce_reactions(words: list[Word], ranges: list[tuple[int, int]], kr: dict) -> tuple[list[tuple[int, int, str]], str]:
    """相手の反応を 1本に min〜max 回、各 max_seconds 秒以内にそろえる。

    Claude が反応を選ばなかったときは、残した話の直後（search_after 秒以内）にある相手の発言を差し込む。
    反応がまったく無い区間なら差し込まず、その旨を返す。
    """
    main = main_speaker(words)
    runs = split_by_speaker(words, ranges, main)
    if not kr.get("enabled", True):
        return runs, ""
    if not main:
        return runs, "話者情報がないため、反応は判定できませんでした"
    out: list[tuple[int, int, str]] = []
    n = 0
    for a, b, kind in runs:
        if kind == "reaction":
            if n >= kr["max"]:
                continue
            a, b = _trim_reaction(words, a, b, kr["max_seconds"])
            n += 1
        out.append((a, b, kind))
    if n >= kr["min"]:
        return out, ""
    used = {k for a, b, _ in out for k in range(a, b + 1)}
    cands, k = [], 0
    while k < len(words):  # 相手の発言のかたまり（差し込みの候補）
        if is_other(words[k], main) and k not in used:
            a = k
            while k + 1 < len(words) and is_other(words[k + 1], main) and k + 1 not in used:
                k += 1
            text = "".join(w.text for w in words[a : k + 1]).strip("、。,.?？!！ ")
            if text and text not in NOT_REACTION:
                cands.append(_trim_reaction(words, a, k, kr["max_seconds"]))
        k += 1
    scored = []
    for a, b in cands:  # 残した話の直後にある反応ほど優先
        best = None
        for ra, rb, kind in out:
            gap = words[a].start - word_end(words[rb])
            if kind == "main" and -0.05 <= gap <= kr["search_after"] and (best is None or gap < best[0]):
                best = (gap, (ra, rb, kind))
        if best:
            scored.append((best[0], best[1], a, b))
    for gap, anchor, a, b in sorted(scored):
        if n >= kr["min"]:
            break
        pos = out.index(anchor) + 1
        while pos < len(out) and out[pos][2] == "reaction":
            pos += 1
        out.insert(pos, (a, b, "reaction"))
        n += 1
    if n == 0:
        return out, "この区間には残せる相手の反応がありませんでした"
    return out, ""


def format_words(words: list[Word], clip_start: float) -> str:
    """文ごとに1行。先頭に区間内の時刻と長さ、続けて「番号:単語」。"""
    lines, cur = [], []

    def flush():
        if cur:
            i0, w0 = cur[0]
            i1, w1 = cur[-1]
            spk = speaker_label(w0.speaker) if w0.speaker else "-"
            body = " ".join(f"{i}:{w.text}" for i, w in cur)
            lines.append(f"[{fmt_ts(w0.start - clip_start)} {word_end(w1) - w0.start:.1f}秒 {spk}] {body}")
            cur.clear()

    for i, w in enumerate(words):
        if cur:
            prev = cur[-1][1]
            if w.start - word_end(prev) > 0.7 or (w.speaker and prev.speaker and w.speaker != prev.speaker):
                flush()
        cur.append((i, w))
        if w.text.strip().endswith(("。", "？", "?", "！", "!")):
            flush()
    flush()
    return "\n".join(lines)


def ask_ranges(cfg: Config, words: list[Word], clip_start: float, title: str, feedback: str = "", previous: dict | None = None) -> dict:
    from .highlights import _client

    llm = cfg["llm"]
    j = cfg["render"]["jumpcut"]
    kr = reaction_cfg(j)
    main = main_speaker(words)
    system = SYSTEM.format(min_s=j.get("target_min", 15), max_s=j.get("target_max", 30),
                           main=speaker_label(main) if main else "主に話している人",
                           rmin=kr["min"] if kr["enabled"] else 0, rmax=kr["max"] if kr["enabled"] else 0,
                           rsec=kr["max_seconds"])
    user = f"元の見出し: {title}\n\n<文字起こし>\n{format_words(words, clip_start)}\n</文字起こし>"
    if feedback:
        prev = "\n".join(f"{r['from']}〜{r['to']}: {join_words(words[r['from']:r['to'] + 1])}" for r in (previous or {}).get("ranges", []))
        user += "\n\n" + FEEDBACK.format(previous=prev, feedback=feedback)
    kwargs = dict(
        model=llm["model"], max_tokens=16000, system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"effort": llm.get("effort", "high"), "format": {"type": "json_schema", "schema": _schema()}},
    )
    client = _client(cfg)
    if llm["provider"] == "vertex":
        with client.messages.stream(**kwargs) as st:
            resp = st.get_final_message()
    else:
        with client.beta.messages.stream(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs) as st:
            resp = st.get_final_message()
    if resp.stop_reason == "refusal":
        raise RuntimeError("LLM が処理を断りました。")
    text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
    return json.loads(text)


def clean_ranges(raw: list[dict], n: int) -> list[tuple[int, int]]:
    """番号を範囲内に収め、重なりを取り除く（先に出た範囲を優先）。"""
    used: set[int] = set()
    out = []
    for r in raw:
        a, b = max(0, int(r["from"])), min(n - 1, int(r["to"]))
        if b < a:
            continue
        idx = [i for i in range(a, b + 1) if i not in used]
        if not idx:
            continue
        # 重なりで欠けたら、残った連続部分のうち一番長いものを使う
        runs, cur = [], [idx[0]]
        for i in idx[1:]:
            if i == cur[-1] + 1:
                cur.append(i)
            else:
                runs.append(cur)
                cur = [i]
        runs.append(cur)
        best = max(runs, key=len)
        used.update(best)
        out.append((best[0], best[-1]))
    return out


def reaction_segment(words: list[Word], a: int, b: int, clip_start: float, clip_end: float, kr: dict) -> tuple[float, float]:
    """相手の反応1つ分の区間（元動画の秒）。短い返事は min_seconds まで後ろを延ばす（次の発言には食い込ませない）。"""
    lo = max(clip_start, words[a].start - 0.05)
    we = word_end(words[b])
    nxt = next((w.start for w in words[b + 1 :] if w.start > we - 1e-6), clip_end)
    hi = min(max(we + 0.15, lo + kr["min_seconds"]), nxt - 0.02, lo + kr["max_seconds"] + 0.15, clip_end)
    if hi - lo < 0.3:
        hi = min(clip_end, lo + 0.3)
    return lo, max(hi, we)


def segments_from_ranges(
    words: list[Word], ranges: list[tuple], clip_start: float, clip_end: float, j: dict,
    silences: list[tuple[float, float]] | None = None, fps: float = 30.0,
) -> tuple[list[list[float]], set[int]]:
    """残す単語範囲を、再生順の区間（クリップ先頭からの秒）にする。範囲内のつなぎ言葉と間も詰める。

    ranges の要素は (from, to) か (from, to, kind)。kind が "reaction"（相手の反応）の範囲は、
    つなぎ言葉の削除をせずそのまま残し、前後の区間ともつなげない（場面の切り替わりとして寄り引きも変わる）。
    """
    kr = reaction_cfg(j)
    jj = {**j, "max_gap": j.get("aggressive_gap", 0.15), "pad_before": j.get("aggressive_pad_before", 0.03),
          "pad_after": j.get("aggressive_pad_after", 0.04), "min_segment": 0.1}
    segs: list[list[float]] = []
    removed: set[int] = set(range(len(words)))
    prev_kind = None
    for r in ranges:
        a, b = r[0], r[1]
        kind = r[2] if len(r) > 2 else "main"
        if kind == "reaction":
            lo, hi = reaction_segment(words, a, b, clip_start, clip_end, kr)
            removed.difference_update(range(a, b + 1))
            rs = math.floor((lo - clip_start) * fps) / fps
            re_ = math.ceil((hi - clip_start) * fps) / fps
            if segs and rs < segs[-1][1] and segs[-1][0] < re_:  # 前の区間と重なったら、重ならない所から
                rs = segs[-1][1]
            if re_ - rs >= 0.05:
                segs.append([rs, re_])
            prev_kind = "reaction"
            continue
        boundary = prev_kind == "reaction"
        prev_kind = "main"
        sub = words[a : b + 1]
        lo = max(clip_start, sub[0].start - jj["pad_before"])
        hi = min(clip_end, word_end(sub[-1]) + jj["pad_after"])
        rel, rem, inside = compute_segments(sub, lo, hi, jj, silences, fps=1000)
        keep_ids = {id(w) for k, w in enumerate(inside) if k not in rem}
        for k in range(a, b + 1):
            if id(words[k]) in keep_ids:
                removed.discard(k)
        for s, e in rel:
            s_abs, e_abs = lo + s, lo + e
            rs = math.floor((s_abs - clip_start) * fps) / fps
            re_ = math.ceil((e_abs - clip_start) * fps) / fps
            if segs and boundary and rs < segs[-1][1]:
                rs = segs[-1][1]
            if segs and not boundary and abs(rs - segs[-1][1]) < 1e-6:
                segs[-1][1] = re_
            elif segs and segs[-1][0] < re_ and rs < segs[-1][1]:  # 丸めで重なったら前の終わりに合わせる
                if re_ > segs[-1][1]:
                    segs.append([segs[-1][1], re_])
            elif re_ - rs >= 0.05:
                segs.append([rs, re_])
            boundary = False
    return [[round(s, 3), round(e, 3)] for s, e in segs], removed


REVIEW = """あなたは YouTube ショートの厳しい編集チェック担当です。会議録画から作った縦型ショートの編集案を批評してください。
観点：テンポ（だれる所がないか）／カットの甘さ（まだ削れる話し手の言い直し・前置き・つなぎ言葉）／フック（最初の1〜2秒で引き込めるか）／
テロップ・見出し（短く強いか）／意味の通り（つなぎ目で意味が崩れていないか、事実が変わっていないか）／
相手の反応（話し手以外の返事・相づち・短い質問・笑いが {rmin} 回以上、話の山場の直後に入っているか。長すぎないか。
区間に反応がまったく無いなら指摘しない）。
直すべき点だけを、どの範囲のどの言葉をどうするか具体的に書いてください。問題がなければ issues は空にしてください。
"""


def _review_schema() -> dict:
    return {
        "type": "object", "additionalProperties": False, "required": ["issues"],
        "properties": {"issues": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["aspect", "detail"],
            "properties": {"aspect": {"type": "string", "enum": ["テンポ", "カット", "フック", "テロップ", "意味", "反応"]},
                           "detail": {"type": "string"}},
        }}},
    }


def self_review(cfg: Config, words: list[Word], plan: dict) -> list[dict]:
    """編集案を Claude に批評させ、直すべき点を返す。"""
    from .highlights import _client

    llm = cfg["llm"]
    rows, tot = [], 0.0
    main = main_speaker(words)
    kr = reaction_cfg(cfg["render"]["jumpcut"])
    for a, b, kind in split_by_speaker(words, clean_ranges(plan["ranges"], len(words)), main):
        sec = word_end(words[b]) - words[a].start
        tot += sec
        who = f"相手の反応・{speaker_label(words[a].speaker)}" if kind == "reaction" else "話し手"
        rows.append(f"{a}〜{b}（{who}・約{sec:.1f}秒）: {join_words(words[a:b + 1])}")
    user = (f"見出し: {plan.get('title', '')}\n冒頭の一言: {plan.get('hook', '')}\n"
            f"合計 約{tot:.0f}秒（目標 {cfg['render']['jumpcut'].get('target_min', 15)}〜{cfg['render']['jumpcut'].get('target_max', 30)}秒）\n\n"
            "<再生順の範囲>\n" + "\n".join(rows) + "\n</再生順の範囲>")
    kwargs = dict(model=llm["model"], max_tokens=8000, system=REVIEW.format(rmin=kr["min"] if kr["enabled"] else 0), messages=[{"role": "user", "content": user}],
                  output_config={"effort": llm.get("effort", "high"), "format": {"type": "json_schema", "schema": _review_schema()}})
    client = _client(cfg)
    if llm["provider"] == "vertex":
        with client.messages.stream(**kwargs) as st:
            resp = st.get_final_message()
    else:
        with client.beta.messages.stream(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs) as st:
            resp = st.get_final_message()
    if resp.stop_reason != "end_turn":
        return []
    return json.loads("".join(b.text for b in resp.content if getattr(b, "type", "") == "text")).get("issues", [])
