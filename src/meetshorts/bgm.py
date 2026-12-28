"""BGM：内容に合うムードを Claude に選ばせ、曲の盛り上がり（サビ）付近から使う。

bgm/<ムード名>/ に音源を置く。ムード名と説明は設定の bgm.moods。
曲ごとの使い始めの位置は音量の推移から推定し、bgm/cues.json に保存する。
cues.json に "start" を手で書くと（"manual": true）、それを優先する。
"""
from __future__ import annotations

import array
import json
import math
import subprocess
from pathlib import Path

from .config import Config

AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}
RATE = 4000  # 音量の推移を見るだけなので低いサンプルレートで十分


def mood_table(cfg: Config) -> dict[str, str]:
    return {str(k): str(v) for k, v in (cfg["bgm"].get("moods") or {}).items()}


def mood_names(cfg: Config) -> list[str]:
    """使えるムード。音源のあるフォルダを優先し、無ければ設定にあるムード全部。"""
    from .render import list_moods

    table = mood_table(cfg)
    have = list_moods(cfg.resolve(cfg["bgm"].get("dir")))
    names = [m for m in table if m in have] or [m for m in have] or list(table)
    return names or ["upbeat", "calm", "comical"]


def describe_moods(cfg: Config, moods: list[str]) -> str:
    table = mood_table(cfg)
    return "・".join(f"{m}（{table[m]}）" if table.get(m) else m for m in moods)


# ------------------------------------------------------------ 盛り上がり位置

def _loudness(path: Path, step: float = 0.5) -> list[float]:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"],
                         capture_output=True, check=True).stdout
    a = array.array("h")
    a.frombytes(raw[: len(raw) // 2 * 2])
    n = int(RATE * step)
    out = []
    for i in range(0, len(a) - n + 1, n):
        chunk = a[i : i + n]
        out.append(math.sqrt(sum(x * x for x in chunk) / n))
    return out


def find_climax(levels: list[float], step: float = 0.5, window: float = 8.0, lead: float = 4.0, ratio: float = 0.9) -> float:
    """音量（なめらかにしたもの）が最大の ratio 倍に最初に届く少し前（lead 秒）を返す。"""
    if not levels:
        return 0.0
    w = max(1, int(window / step))
    sm = [sum(levels[i : i + w]) / len(levels[i : i + w]) for i in range(len(levels))]
    peak = max(sm)
    if peak <= 0:
        return 0.0
    first = next(i for i, x in enumerate(sm) if x >= peak * ratio)
    return max(0.0, first * step - lead)


def _cues_path(path: Path) -> Path:
    return path.parent.parent / "cues.json"


def climax_start(cfg: Config, bgm_file: str | Path) -> float:
    p = Path(bgm_file)
    cues_p = _cues_path(p)
    try:
        cues = json.loads(cues_p.read_text(encoding="utf-8")) if cues_p.exists() else {}
    except (OSError, json.JSONDecodeError):
        cues = {}
    key = f"{p.parent.name}/{p.name}"
    st = p.stat()
    sig = f"{st.st_size}:{int(st.st_mtime)}"
    c = cues.get(key) or {}
    if c.get("manual") and "start" in c:
        return float(c["start"])
    if c.get("sig") == sig and "start" in c:
        return float(c["start"])
    b = cfg["bgm"]
    levels = _loudness(p)
    start = find_climax(levels, lead=float(b.get("climax_lead", 4.0)))
    cues[key] = {"start": round(start, 1), "length": round(len(levels) * 0.5, 1), "sig": sig}
    try:
        cues_p.write_text(json.dumps(cues, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
    return start


def bgm_offset(cfg: Config, bgm_file: str, need: float) -> float:
    """曲のどこから鳴らすか。サビ付近から始め、曲の終わりで途切れないよう前にずらす。"""
    if not cfg["bgm"].get("from_climax", True):
        return 0.0
    start = climax_start(cfg, bgm_file)
    cues = json.loads(_cues_path(Path(bgm_file)).read_text(encoding="utf-8")) if _cues_path(Path(bgm_file)).exists() else {}
    length = float((cues.get(f"{Path(bgm_file).parent.name}/{Path(bgm_file).name}") or {}).get("length") or 0)
    if length and start + need > length:
        start = max(0.0, length - need)
    return round(start, 2)


# ------------------------------------------------------------ ムードの選び直し

MOOD_PROMPT = """あなたは社内向けショート動画のBGMを選ぶ編集者です。
各動画の見出し・冒頭の一言・要約を読んで、内容に一番合うBGMのムードを {moods} から1つ選んでください。
動画を見た人が「いい話だった」と感じられるよう、内容の空気に合わせて選びます。"""


def classify_moods(cfg: Config, items: list[dict], meeting_title: str = "") -> dict[str, str]:
    """items: [{"id", "title", "hook", "summary"}] → {id: mood}。Claude に見出し等だけを渡す。"""
    from .highlights import _client

    moods = mood_names(cfg)
    if not items:
        return {}
    if cfg["llm"].get("provider") == "none":
        return {it["id"]: moods[i % len(moods)] for i, it in enumerate(items)}
    llm = cfg["llm"]
    schema = {
        "type": "object", "additionalProperties": False, "required": ["moods"],
        "properties": {"moods": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "mood"],
            "properties": {"id": {"type": "string"}, "mood": {"type": "string", "enum": moods}}}}},
    }
    lines = [f"- id={it['id']} 見出し「{it.get('title', '')}」 一言「{it.get('hook', '')}」 要約「{it.get('summary', '')}」" for it in items]
    kwargs = dict(
        model=llm["model"], max_tokens=4000,
        system=MOOD_PROMPT.format(moods=describe_moods(cfg, moods)),
        messages=[{"role": "user", "content": f"会議名: {meeting_title}\n\n" + "\n".join(lines)}],
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
    )
    client = _client(cfg)
    if llm["provider"] == "vertex":
        resp = client.messages.create(**kwargs)
    else:
        resp = client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
    if resp.stop_reason in ("refusal", "max_tokens"):
        raise RuntimeError(f"ムードの選択に失敗しました（{resp.stop_reason}）。")
    text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
    return {m["id"]: m["mood"] for m in json.loads(text)["moods"] if m["mood"] in moods}


def assign_bgm(cfg: Config, d: Path, reclassify: bool = True) -> list[tuple[str, str, str]]:
    """会議1件の候補・動画にムードと曲を付け直して plan.json に保存する。戻り値: [(id, mood, 曲)]"""
    from .pipeline import load_plan, save_plan
    from .render import choose_bgm

    plan = load_plan(d)
    if not plan:
        return []
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8")) if (d / "meta.json").exists() else {}
    seen: dict[str, dict] = {}
    for it in (plan.get("points") or []) + (plan.get("clips") or []):
        seen.setdefault(it["id"], it)
    moods = mood_names(cfg)
    if reclassify:
        picked = classify_moods(cfg, [{k: it.get(k, "") for k in ("id", "title", "hook", "summary")} for it in seen.values()],
                                meta.get("title", ""))
    else:
        picked = {}
    bgm_dir = cfg.resolve(cfg["bgm"].get("dir"))
    out = []
    for it in (plan.get("points") or []) + (plan.get("clips") or []):
        mood = picked.get(it["id"]) or (it.get("mood") if it.get("mood") in moods else moods[0])
        it["mood"] = mood
    for c in plan.get("clips") or []:
        c["bgm_file"] = choose_bgm(bgm_dir, c["mood"], f"{d.name}/{c['id']}")
        c.pop("bgm_start", None)
        out.append((c["id"], c["mood"], Path(c["bgm_file"]).name if c["bgm_file"] else "（音源なし）"))
    save_plan(d, plan)
    return out
