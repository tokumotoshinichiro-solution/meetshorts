"""会議の名前と録画日時。動画に常時出す表示・管理画面の並び順に使う。"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))
# 「2026/12/25 11:56」「2026_12_25_11_56」など（タイトル・ファイル名の日時）
DATE_RE = re.compile(r"(\d{4})[/_\-.](\d{1,2})[/_\-.](\d{1,2})[\s_T]+(\d{1,2})[:_](\d{2})")
NOISE_RE = re.compile(r"[～~〜]?\s*[_\-]?Recording.*$|(?<![A-Za-z])(?:JST|GMT[+\-\d:]*)(?![A-Za-z])", re.I)
TRIM = " 　-_｜|～~〜・:："


def recorded_at(meta: dict) -> datetime | None:
    """録画を始めた日時（日本時間）。タイトルの日時を優先し、無ければ Drive の作成日時。"""
    m = DATE_RE.search(str(meta.get("title") or ""))
    if m:
        try:
            y, mo, d, h, mi = (int(x) for x in m.groups())
            return datetime(y, mo, d, h, mi, tzinfo=JST)
        except ValueError:
            pass
    c = str(meta.get("created") or "")
    if c:
        try:
            return datetime.fromisoformat(c.replace("Z", "+00:00")).astimezone(JST)
        except ValueError:
            return None
    return None


def short_name(title: str) -> str:
    """「週次定例 - 2026/12/25 11:56 JST～Recording」→「週次定例」。"""
    t = DATE_RE.sub(" ", str(title or ""))
    t = NOISE_RE.sub(" ", t)
    t = re.sub(r"[\s_]+", " ", t).strip(TRIM).strip()
    t = re.sub(r"\s*[-_｜|]\s*$", "", t).strip(TRIM)
    return t or str(title or "").strip()


def meeting_label(meta: dict, fmt: str = "{name}｜{date}", date_format: str = "%Y/%m/%d %H:%M") -> str:
    when = recorded_at(meta)
    date = when.strftime(date_format) if when else ""
    label = fmt.format(name=short_name(meta.get("title", "")), date=date)
    return label.strip(TRIM) if not date else label


def recorded_iso(meta: dict) -> str:
    when = recorded_at(meta)
    return when.isoformat(timespec="minutes") if when else ""
