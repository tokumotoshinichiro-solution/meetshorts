"""管理画面が使うデータ（状態・除外・人の確認結果・処理履歴・検索）。

元の録画（source.mp4）と文字起こし（transcript.json）は書き換えない。
人が画面で決めたこと（除外・確認・公開OK など）は、AI の結果とは別のファイルに残す。
  work/excluded.json      除外した会議（論理除外）
  work/history.jsonl      処理の履歴
  work/drive_cache.json   Drive の録画一覧（最後に確認したもの）
  <会議>/review.json      要確認の候補を人が確認した日時、作成した動画の確認状態
"""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime
from pathlib import Path

from .meeting import recorded_iso
from .config import Config

STAGES = ["未取り込み", "文字起こし前", "文字起こし済み", "候補あり", "動画作成済み"]
CLIP_STATES = ["確認待ち", "要修正", "公開OK"]
# 公開前チェックは用途で分ける。社内用（既定）は最低限、社外公開用は出演者の同意なども見る
USES = ["社内用", "社外公開用"]
DEFAULT_USE = "社内用"
CHECK_SETS = {
    "社内用": ["機密・顧客情報が出ていない", "意味が変わっていない"],
    "社外公開用": ["意味が変わっていない", "テロップの誤字なし", "人名・社名が正しい", "機密なし", "音とBGM", "元の録画と照合",
                "出演者の同意", "会議名・日時を社外に出してよい"],
}
CHECKS = CHECK_SETS[DEFAULT_USE]  # 互換用（既定の用途のチェック）
ALL_CHECKS = list(dict.fromkeys(k for ks in CHECK_SETS.values() for k in ks))


def checks_for(use: str) -> list[str]:
    return CHECK_SETS.get(use) or CHECK_SETS[DEFAULT_USE]
EXCLUDE_PRESETS = ["雑談のみ", "機密が多い", "音声不良", "社外の方がいる", "その他"]

_lock = threading.Lock()


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def read_json(p: Path, default=None):
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default
    except (OSError, json.JSONDecodeError):
        return default


def write_json(p: Path, data) -> None:
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def root(cfg: Config) -> Path:
    from .pipeline import workdir_root

    return workdir_root(cfg)


# ---------------------------------------------------------------- 履歴

def add_history(cfg: Config, entry: dict) -> None:
    with _lock:
        with open(root(cfg) / "history.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": now(), **entry}, ensure_ascii=False) + "\n")


def history(cfg: Config, limit: int = 200) -> list[dict]:
    p = root(cfg) / "history.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines()[-limit:]:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return out[::-1]


# ---------------------------------------------------------------- 除外

def excluded(cfg: Config) -> dict:
    return read_json(root(cfg) / "excluded.json", {}) or {}


def exclude(cfg: Config, items: list[dict], preset: str, reason: str) -> int:
    with _lock:
        data = excluded(cfg)
        for it in items:
            key = it.get("file_id") or it.get("name")
            if key:
                data[key] = {"title": it.get("title", ""), "name": it.get("name", ""), "file_id": it.get("file_id", ""),
                             "preset": preset, "reason": reason, "at": now()}
        write_json(root(cfg) / "excluded.json", data)
    return len(items)


def restore(cfg: Config, key: str) -> bool:
    with _lock:
        data = excluded(cfg)
        if key not in data:
            return False
        del data[key]
        write_json(root(cfg) / "excluded.json", data)
    return True


def _key(meta: dict, name: str) -> str:
    return meta.get("file_id") or name


# ---------------------------------------------------------------- 人の確認結果

def review_state(d: Path) -> dict:
    data = read_json(d / "review.json", {}) or {}
    data.setdefault("points", {})
    data.setdefault("clips", {})
    return data


def save_review(d: Path, data: dict) -> None:
    with _lock:
        write_json(d / "review.json", data)


def confirm_points(d: Path, ids: list[str]) -> None:
    data = review_state(d)
    for pid in ids:
        data["points"].setdefault(pid, {})["confirmed_at"] = now()
    save_review(d, data)


def clip_review(data: dict, cid: str) -> dict:
    c = data["clips"].get(cid) or {}
    return {"state": c.get("state", "確認待ち"), "use": c.get("use") if c.get("use") in USES else DEFAULT_USE,
            "checks": c.get("checks", {}), "updated": c.get("updated", ""),
            "history": c.get("history", []), "drive_folder": c.get("drive_folder", "")}


def set_clip_state(d: Path, cid: str, state: str, checks: dict, note: str = "", use: str = DEFAULT_USE) -> dict:
    data = review_state(d)
    c = data["clips"].setdefault(cid, {})
    c["use"] = use if use in USES else DEFAULT_USE
    old = c.get("checks") or {}
    c["checks"] = {k: bool(checks.get(k, old.get(k))) for k in ALL_CHECKS}
    if state != c.get("state"):
        c.setdefault("history", []).append({"at": now(), "state": state, **({"note": note} if note else {})})
    c["state"] = state
    c["updated"] = now()
    save_review(d, data)
    return clip_review(data, cid)


def reset_clip_review(d: Path, cid: str) -> None:
    """作り直した動画は、確認をやり直す（チェックを外して確認待ちへ）。"""
    data = review_state(d)
    c = data["clips"].get(cid)
    if c:
        c["checks"] = {}
        if c.get("state") != "確認待ち":
            c.setdefault("history", []).append({"at": now(), "state": "確認待ち", "note": "作り直し"})
        c["state"] = "確認待ち"
        save_review(d, data)


# ---------------------------------------------------------------- 文字起こし（キャッシュ）と機密の検出

_tcache: dict[str, tuple[float, dict]] = {}


def transcript_view(cfg: Config, d: Path) -> dict | None:
    """発言の一覧（話者・時刻・本文・機密の検出）。ファイルが変わるまで覚えておく。"""
    from .sensitive import check_text
    from .transcript import Transcript

    tp = d / "transcript.json"
    if not tp.exists():
        return None
    mt = tp.stat().st_mtime
    hit = _tcache.get(str(d))
    if hit and hit[0] == mt:
        return hit[1]
    terms = cfg.get("sensitive", {}).get("terms") or []
    tr = Transcript.load(tp)
    speakers: dict[str, int] = {}
    rows = []
    for s in tr.sentences():
        # 文字起こしは長い録画を分けて話者を判定するので、ラベルは「chunk_001.flac:2」のようになる。
        # 区切りをまたいで同じ人かは分からないため、番号（:2 の部分）でまとめて表示する。
        spk = (s.speaker or "").rsplit(":", 1)[-1]
        if spk not in speakers:
            speakers[spk] = len(speakers)
        hits = check_text(s.text, terms)
        rows.append({"i": s.index, "s": round(s.start, 2), "e": round(s.end, 2), "k": speakers[spk], "t": s.text,
                     **({"h": hits} if hits else {})})
    view = {"rows": rows, "speakers": [f"話者{n + 1}" for n in range(len(speakers))],
            "duration": rows[-1]["e"] if rows else 0}
    _tcache[str(d)] = (mt, view)
    return view


def detections(view: dict | None, start: float, end: float, ai_notes: list[str]) -> list[dict]:
    """区間に入る機密の検出（種類・語・何秒目）。AI の指摘は時刻なし。"""
    out = []
    if view:
        for r in view["rows"]:
            if r["e"] < start or r["s"] > end or "h" not in r:
                continue
            for h in r["h"]:
                label, _, terms = h.partition(": ")
                out.append({"kind": label, "terms": terms, "t": r["s"], "source": "語句"})
    for n in ai_notes or []:
        out.append({"kind": "AIの指摘", "terms": n, "t": None, "source": "AI"})
    return out


def detection_counts(dets: list[dict]) -> dict:
    c: dict[str, int] = {}
    for x in dets:
        c[x["kind"]] = c.get(x["kind"], 0) + 1
    return c


# ---------------------------------------------------------------- 会議の一覧

def meeting_summary(cfg: Config, d: Path) -> dict:
    meta = read_json(d / "meta.json", {}) or {}
    plan = read_json(d / "plan.json", {}) or {}
    rv = review_state(d)
    view = transcript_view(cfg, d)
    points = plan.get("points") or []
    clips = [c for c in plan.get("clips") or [] if (d / "clips" / f"{c['id']}.mp4").exists()]
    made_ids = {c["id"] for c in clips}
    flagged = [p for p in points if p.get("status") == "needs_review" and p["id"] not in made_ids
               and not rv["points"].get(p["id"], {}).get("confirmed_at")]
    if clips:
        stage = "動画作成済み"
    elif points:
        stage = "候補あり"
    elif view:
        stage = "文字起こし済み"
    else:
        stage = "文字起こし前"
    states = [clip_review(rv, c["id"])["state"] for c in clips]
    return {
        "name": d.name, "title": meta.get("title", d.name), "created": meta.get("created") or "",
        "recorded": recorded_iso(meta),
        "file_id": meta.get("file_id", ""), "stage": stage, "imported": True,
        "minutes": round((view or {}).get("duration", 0) / 60) if view else None,
        "speakers": len(view["speakers"]) if view else None,
        "points": len(points), "clips": len(clips), "unmade": len([p for p in points if p["id"] not in made_ids]),
        "flagged": len(flagged), "score": max([p.get("score") or 0 for p in points], default=0),
        "pending_review": states.count("確認待ち") + states.count("要修正"),
    }


def list_all(cfg: Config) -> dict:
    """作業フォルダの会議と、Drive にあってまだ取り込んでいない録画。除外したものは別に返す。"""
    r = root(cfg)
    ex = excluded(cfg)
    rows, seen = [], set()
    for d in r.iterdir() if r.exists() else []:
        if not (d.is_dir() and (d / "meta.json").exists()):
            continue
        s = meeting_summary(cfg, d)
        seen.add(s["file_id"])
        s["excluded"] = _key(s, d.name) in ex
        rows.append(s)
    cache = read_json(r / "drive_cache.json", {}) or {}
    for f in cache.get("files", []):
        if f["id"] in seen:
            continue
        rows.append({"name": "", "title": f["name"], "created": f.get("created", ""), "file_id": f["id"],
                     "recorded": recorded_iso({"title": f["name"], "created": f.get("created", "")}),
                     "stage": "未取り込み", "imported": False, "minutes": f.get("minutes"), "speakers": None,
                     "points": 0, "clips": 0, "unmade": 0, "flagged": 0, "score": 0, "pending_review": 0,
                     "excluded": f["id"] in ex})
    rows.sort(key=lambda x: x.get("recorded") or x["created"] or "", reverse=True)   # 録画した日時の新しい順
    return {"meetings": [x for x in rows if not x["excluded"]], "excluded_count": sum(1 for x in rows if x["excluded"]),
            "drive_checked": cache.get("at", "")}


def save_drive_cache(cfg: Config, files: list[dict]) -> None:
    write_json(root(cfg) / "drive_cache.json", {"at": now(), "files": files})


# ---------------------------------------------------------------- 検索

def search(cfg: Config, q: str, limit: int = 3) -> dict:
    """会議名と文字起こし本文を横断して探す。会議ごとにヒット数と最初の数件を返す。"""
    q = q.strip()
    if not q:
        return {}
    ql = q.lower()
    out = {}
    for d in root(cfg).iterdir():
        if not (d.is_dir() and (d / "meta.json").exists()):
            continue
        view = transcript_view(cfg, d)
        hits = [r for r in (view or {}).get("rows", []) if ql in r["t"].lower()]
        title = (read_json(d / "meta.json", {}) or {}).get("title", "")
        if hits or ql in title.lower():
            out[d.name] = {"count": len(hits), "hits": [{"s": h["s"], "t": h["t"]} for h in hits[:limit]]}
    return out


# ---------------------------------------------------------------- 動画と元の区間の対応表

def source_map(clip: dict) -> list[dict]:
    """仕上がりの何秒目が、元の録画の何秒目か（徹底カットの複数区間）。"""
    segs = clip.get("segments") or [[0.0, clip["end"] - clip["start"]]]
    out, acc = [], 0.0
    for s, e in segs:
        out.append({"out_start": round(acc, 3), "out_end": round(acc + e - s, 3),
                    "src_start": round(clip["start"] + s, 3), "src_end": round(clip["start"] + e, 3)})
        acc += e - s
    return out


def safe_float(v, lo: float, hi: float) -> float:
    f = float(v)
    if f != f:  # NaN
        raise ValueError
    return max(lo, min(hi, f))


NAME_RE = re.compile(r"[A-Za-z0-9_\-]{10,}")
