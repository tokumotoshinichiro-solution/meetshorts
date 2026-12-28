"""見どころの抽出。文字起こしを文に区切って LLM に渡し、30〜60秒で完結する区間を選ばせる。"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field

from .config import Config
from .transcript import Sentence, fmt_ts

DEFAULT_MOODS = ["upbeat", "calm", "comical"]

SYSTEM_PROMPT = """あなたは会議録画からSNS向けの縦型ショート動画を切り出す編集者です。
渡される文字起こしは文ごとに [番号] 時刻 話者: 本文 の形で並んでいます。音声認識なので誤字があります。

次の条件で、ショート動画にする区間を選んでください。
- 1本は {min_s}〜{max_s} 秒。その区間だけ見て話が完結し、前後の文脈がなくても分かること。
- 選ぶ基準：結論や気づきがある／具体的な数字が出る／意外性や笑いがある／強い言い切りがある。
- 雑談の始まり、接続の確認、画面共有の操作だけの区間は選ばない。
- 区間どうしは重ならないこと。良い順に {count} 本まで。
- title は動画の上部に出す見出しで、15文字以内。見た人が続きを見たくなる言い方にする。
- hook は冒頭2秒に大きく出す一言で、12文字以内。
- summary はその区間で言っていることの一言要約で、40文字以内。
- emphasis はテロップで色を変えて目立たせる語。本文にそのまま出てくる語を区間ごとに2〜5個。
- sensitive_notes には、ID・パスワード・メールアドレス・電話番号・顧客名・社外秘の数字・個人の評価など、
  公開前に人が確認すべき内容があれば具体的に書く。なければ空の配列。{internal}
- mood はBGMの雰囲気で、内容に合うものを {moods} から1つ（括弧内は説明。値は括弧の前の名前）。
"""


@dataclass
class Clip:
    id: str
    start: float
    end: float
    start_index: int
    end_index: int
    title: str
    hook: str
    reason: str
    score: int
    mood: str
    summary: str = ""
    emphasis: list[str] = field(default_factory=list)
    sensitive_notes: list[str] = field(default_factory=list)

    @property
    def duration(self) -> float:
        return self.end - self.start

    def to_dict(self) -> dict:
        return asdict(self)


def _schema(moods: list[str]) -> dict:
    clip = {
        "type": "object",
        "additionalProperties": False,
        "required": ["start_index", "end_index", "title", "hook", "summary", "reason", "score", "mood", "emphasis", "sensitive_notes"],
        "properties": {
            "start_index": {"type": "integer"},
            "end_index": {"type": "integer"},
            "title": {"type": "string"},
            "hook": {"type": "string"},
            "summary": {"type": "string"},
            "reason": {"type": "string"},
            "score": {"type": "integer", "description": "1〜10"},
            "mood": {"type": "string", "enum": moods},
            "emphasis": {"type": "array", "items": {"type": "string"}},
            "sensitive_notes": {"type": "array", "items": {"type": "string"}},
        },
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["clips"],
        "properties": {"clips": {"type": "array", "items": clip}},
    }


def format_sentences(sentences: list[Sentence]) -> str:
    lines = []
    for s in sentences:
        spk = f"話者{s.speaker.rsplit(':', 1)[-1]}" if s.speaker else "-"
        lines.append(f"[{s.index}] {fmt_ts(s.start)} {spk}: {s.text}")
    return "\n".join(lines)


def _client(cfg: Config):
    import anthropic

    llm = cfg["llm"]
    if llm["provider"] == "vertex":
        from anthropic import AnthropicVertex

        if not llm["vertex_project_id"]:
            raise RuntimeError("llm.vertex_project_id を設定してください。")
        return AnthropicVertex(project_id=llm["vertex_project_id"], region=llm["vertex_region"])
    return anthropic.Anthropic()


def ask_llm(cfg: Config, sentences: list[Sentence], moods: list[str], meeting_title: str, count: int | None = None) -> list[dict]:
    llm = cfg["llm"]
    h = cfg["highlights"]
    count = count or h["count"]
    sc = cfg["sensitive"]
    names = [str(n) for n in sc.get("internal_names") or [] if n] if sc.get("ignore_internal_names", True) else []
    internal = (f"\n  ただし社内メンバー（{'、'.join(names)}）の名前が出るだけで、評価・指摘など他の懸念がないなら書かない。"
                if names else "")
    from .bgm import describe_moods

    system = SYSTEM_PROMPT.format(min_s=h["min_seconds"], max_s=h["max_seconds"], count=count, moods=describe_moods(cfg, moods), internal=internal)
    user = f"会議名: {meeting_title}\n\n<transcript>\n{format_sentences(sentences)}\n</transcript>"
    kwargs = dict(
        model=llm["model"],
        max_tokens=32000,
        system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"effort": llm.get("effort", "high"), "format": {"type": "json_schema", "schema": _schema(moods)}},
    )
    client = _client(cfg)
    # 出力が長くなりうるのでストリーミングで受け取り、SDK に最終結果を組み立てさせる
    if llm["provider"] == "vertex":
        with client.messages.stream(**kwargs) as stream:
            resp = stream.get_final_message()
    else:
        # Anthropic API では、安全上の判定で断られたときに別モデルで続ける仕組みを有効にしておく
        with client.beta.messages.stream(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs) as stream:
            resp = stream.get_final_message()
    if resp.stop_reason == "refusal":
        raise RuntimeError("LLM が処理を断りました。録画の内容を確認してください。")
    if resp.stop_reason == "max_tokens":
        raise RuntimeError("LLM の出力が途中で切れました。highlights.count を減らして再実行してください。")
    text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
    return json.loads(text)["clips"]


def heuristic_pick(cfg: Config, sentences: list[Sentence], moods: list[str], count: int | None = None) -> list[dict]:
    """LLM を使わない簡易選定（動作確認用）。文字数が多い区間を重ならないように選ぶ。"""
    h = cfg["highlights"]
    count = count or h["count"]
    target = (h["min_seconds"] + h["max_seconds"]) / 2
    candidates = []
    for i, s in enumerate(sentences):
        j = i
        while j + 1 < len(sentences) and sentences[j + 1].end - s.start <= target:
            j += 1
        dur = sentences[j].end - s.start
        if dur < h["min_seconds"] * 0.8:
            continue
        chars = sum(len(x.text) for x in sentences[i : j + 1])
        candidates.append((chars / max(dur, 1), i, j))
    picked: list[tuple[int, int]] = []
    for _, i, j in sorted(candidates, reverse=True):
        if all(j < a or i > b for a, b in picked):
            picked.append((i, j))
        if len(picked) >= count:
            break
    out = []
    for n, (i, j) in enumerate(sorted(picked)):
        text = sentences[i].text
        out.append({
            "start_index": i, "end_index": j, "title": text[:15], "hook": text[:12], "summary": text[:40],
            "reason": "簡易選定（LLMなし）", "score": 5, "mood": moods[n % len(moods)],
            "emphasis": [], "sensitive_notes": [],
        })
    return out


def snap(raw: dict, sentences: list[Sentence], min_s: float, max_s: float) -> tuple[int, int]:
    """番号を範囲内に収め、長さが min_s〜max_s になるよう文単位で前後を調整する。"""
    n = len(sentences)
    i = max(0, min(int(raw["start_index"]), n - 1))
    j = max(i, min(int(raw["end_index"]), n - 1))
    while j > i and sentences[j].end - sentences[i].start > max_s:
        j -= 1
    while sentences[j].end - sentences[i].start < min_s and j + 1 < n and sentences[j + 1].end - sentences[i].start <= max_s:
        j += 1
    while sentences[j].end - sentences[i].start < min_s and i > 0 and sentences[j].end - sentences[i - 1].start <= max_s:
        i -= 1
    return i, j


def pick_highlights(
    cfg: Config, sentences: list[Sentence], moods: list[str], meeting_title: str, media_duration: float,
    count: int | None = None, id_prefix: str = "clip",
) -> list[Clip]:
    if not sentences:
        return []
    moods = moods or DEFAULT_MOODS
    count = count or cfg["highlights"]["count"]
    if cfg["llm"]["provider"] == "none":
        raw_clips = heuristic_pick(cfg, sentences, moods, count)
    else:
        raw_clips = ask_llm(cfg, sentences, moods, meeting_title, count)
    h = cfg["highlights"]
    clips: list[Clip] = []
    used: list[tuple[int, int]] = []
    for raw in raw_clips:
        i, j = snap(raw, sentences, h["min_seconds"], h["max_seconds"])
        if any(not (j < a or i > b) for a, b in used):
            continue
        used.append((i, j))
        start = max(0.0, sentences[i].start - 0.15)
        end = min(media_duration, sentences[j].end + 0.35)
        clips.append(Clip(
            id=f"{id_prefix}{len(clips) + 1:02d}", start=round(start, 3), end=round(end, 3),
            start_index=i, end_index=j, title=raw["title"][:20], hook=raw["hook"][:16],
            reason=raw["reason"], score=int(raw["score"]), summary=raw.get("summary", "")[:60],
            mood=raw["mood"] if raw["mood"] in moods else moods[0],
            emphasis=[e for e in raw["emphasis"] if e], sensitive_notes=list(raw["sensitive_notes"]),
        ))
        if len(clips) >= count:
            break
    return clips
