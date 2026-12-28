"""管理画面（meetshorts ui）。構成は docs/ui-design.md。

この Mac の中（127.0.0.1）だけで開く Web 画面。外からはつながらない。
  ① 録画一覧（Drive の未取り込みも含む・本文検索・一括取り込み／除外）
  録画ワークスペース（元録画の再生・文字起こし・AI候補・手動候補・作成）
  ② 作成した動画（公開前チェック：確認待ち／要修正／公開OK、Drive のフォルダ移動）
  ③ 除外済み　④ 設定・処理履歴
重い処理（取り込み・文字起こし・候補抽出・書き出し・Drive）は1つずつ順番に裏で動かし、画面は進み具合を見に行く。
画面のファイルは ui_static/ にある。
"""
from __future__ import annotations

import io
import json
import mimetypes
import queue
import re
import shutil
import subprocess
import sys
import threading
import traceback
import uuid
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from .meeting import meeting_label, recorded_iso, short_name
from . import uidata
from .config import Config

MAX_BODY = 64 * 1024
STATIC = Path(__file__).with_name("ui_static")


# ---------------------------------------------------------------- 会議フォルダ

def list_meetings(cfg: Config) -> list[dict]:
    """作業フォルダの会議（除外したものは除く）。"""
    return [m for m in uidata.list_all(cfg)["meetings"] if m["imported"]]


def meeting_dir(cfg: Config, name: str) -> Path | None:
    """画面から来た名前を、作業フォルダ直下の実在するフォルダにだけ対応させる（../ などは通さない）。"""
    from .pipeline import workdir_root

    root = workdir_root(cfg).resolve()
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        return None
    d = (root / name).resolve()
    if d.parent != root or not (d / "meta.json").exists():
        return None
    return d


def _drive_links(d: Path) -> tuple[dict, str]:
    up = _read_json(d / "uploaded.json") or {}
    links = {}
    for k, v in (up.get("files") or {}).items():
        fid = v.get("id") if isinstance(v, dict) else v
        if fid:
            links[k] = f"https://drive.google.com/file/d/{fid}/view"
    return links, up.get("folder_url", "")


def clip_view(d: Path, c: dict, rv: dict, links: dict) -> dict:
    from .jumpcut import clip_duration

    key = f"clips/{c['id']}.mp4"
    return {
        "id": c["id"], "title": c.get("title", ""), "hook": c.get("hook", ""), "start": c["start"], "end": c["end"],
        "seconds": round(c["end"] - c["start"], 1), "cut_seconds": round(clip_duration(c), 1),
        "rendered": (d / key).exists(), "drive": links.get(key, ""), "status": c.get("status", ""),
        "cut_mode": c.get("cut_mode", ""), "ranges": c.get("ranges") or [], "reactions": c.get("reactions") or [],
        "reaction_note": c.get("reaction_note", ""), "min_seconds_note": c.get("min_seconds_note", ""),
        "cut_note": c.get("cut_note", ""), "sensitive": c.get("sensitive") or {},
        "source_map": c.get("source_map") or uidata.source_map(c), "review": uidata.clip_review(rv, c["id"]),
        "mtime": (d / key).stat().st_mtime if (d / key).exists() else 0,
    }


def meeting_detail(cfg: Config, d: Path) -> dict:
    meta = _read_json(d / "meta.json") or {}
    plan = _read_json(d / "plan.json") or {}
    rv = uidata.review_state(d)
    links, folder = _drive_links(d)
    view = uidata.transcript_view(cfg, d)
    points = []
    for p in plan.get("points") or []:
        dets = uidata.detections(view, p["start"], p["end"], (p.get("sensitive") or {}).get("notes") or p.get("sensitive_notes") or [])
        points.append({**p, "detections": dets, "counts": uidata.detection_counts(dets),
                       "confirmed_at": rv["points"].get(p["id"], {}).get("confirmed_at", "")})
    clips = {c["id"]: clip_view(d, c, rv, links) for c in plan.get("clips", [])}
    ex = uidata.excluded(cfg)
    return {
        "name": d.name, "title": meta.get("title", d.name), "file_id": meta.get("file_id", ""),
        "created": meta.get("created", ""), "transcribed": view is not None,
        "transcript": view, "points": points, "points_created": plan.get("points_created", ""),
        "clips": clips, "folder_url": folder, "excluded": (meta.get("file_id") or d.name) in ex,
        "summary": uidata.meeting_summary(cfg, d),
    }


def all_clips(cfg: Config) -> list[dict]:
    out = []
    root = uidata.root(cfg)
    for d in root.iterdir() if root.exists() else []:
        if not (d.is_dir() and (d / "plan.json").exists()):
            continue
        plan = _read_json(d / "plan.json") or {}
        meta = _read_json(d / "meta.json") or {}
        rv = uidata.review_state(d)
        links, _ = _drive_links(d)
        for c in plan.get("clips", []):
            if (d / "clips" / f"{c['id']}.mp4").exists():
                v = clip_view(d, c, rv, links)
                out.append({**{k: v[k] for k in ("id", "title", "cut_seconds", "seconds", "drive", "status", "review", "mtime")},
                            "name": d.name, "meeting": meta.get("title", d.name), "created": meta.get("created", ""),
                            "meeting_name": short_name(meta.get("title", d.name)), "recorded": recorded_iso(meta),
                            "label": meeting_label(meta), "start": c.get("start", 0)})
    # 元の録画の日時が新しい順。同じ会議の中は元の録画での時刻順
    out.sort(key=lambda c: (c["start"], c["id"]))
    out.sort(key=lambda c: c["recorded"] or c["created"], reverse=True)
    return out


def _read_json(p: Path):
    return uidata.read_json(p)


# ---------------------------------------------------------------- 裏で動かす処理

class Jobs:
    """重い処理を1つずつ順番に実行する。print の出力はその処理のログに入る。終わったら履歴に残す。"""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.q: queue.Queue = queue.Queue()
        self.jobs: dict[str, dict] = {}
        self.lock = threading.Lock()
        self.current: dict | None = None
        self.worker = threading.Thread(target=self._run, name="meetshorts-worker", daemon=True)
        self.worker.start()

    def submit(self, kind: str, title: str, fn, *args, target: str = "") -> dict:
        job = {"id": uuid.uuid4().hex[:10], "kind": kind, "title": title, "status": "queued", "target": target,
               "log": [], "result": None, "error": "", "created": datetime.now().strftime("%H:%M:%S")}
        with self.lock:
            self.jobs[job["id"]] = job
        self.q.put((job, fn, args))
        return job

    def get(self, job_id: str) -> dict | None:
        with self.lock:
            j = self.jobs.get(job_id)
            return json.loads(json.dumps(j, ensure_ascii=False, default=str)) if j else None

    def recent(self, n: int = 12) -> list[dict]:
        with self.lock:
            out = []
            for j in list(self.jobs.values())[-n:][::-1]:
                x = {k: v for k, v in j.items() if k not in ("log", "result")}
                x["last"] = j["log"][-1] if j["log"] else ""
                out.append(x)
            return out

    def log(self, text: str) -> None:
        job = self.current
        if not job:
            return
        for line in re.split(r"[\r\n]+", text):
            line = line.rstrip()
            if line:
                with self.lock:
                    job["log"].append(line)
                    del job["log"][:-200]

    def _run(self):
        while True:
            job, fn, args = self.q.get()
            self.current = job
            job["status"] = "running"
            job["started"] = datetime.now().strftime("%H:%M:%S")
            try:
                job["result"] = fn(*args)
                job["status"] = "done"
            except Exception as e:  # 画面に出して、次の処理は続ける
                job["status"] = "error"
                job["error"] = str(e) or e.__class__.__name__
                self.log(traceback.format_exc(limit=3))
            finally:
                self.current = None
                try:
                    uidata.add_history(self.cfg, {"kind": job["kind"], "title": job["title"], "target": job["target"],
                                                  "status": job["status"], "error": job["error"][:300]})
                except OSError:
                    pass


class _Router(io.TextIOBase):
    """作業用スレッドの print だけを処理のログに回す。"""

    def __init__(self, orig, jobs: Jobs):
        self.orig, self.jobs = orig, jobs

    def write(self, s):
        if threading.current_thread() is self.jobs.worker:
            self.jobs.log(s)
            return len(s)
        return self.orig.write(s)

    def flush(self):
        self.orig.flush()


def job_points(cfg: Config, d: Path, force: bool) -> dict:
    from .pipeline import extract_points

    plan = extract_points(cfg, d, force=force)
    return {"points": len(plan.get("points", []))}


def job_transcribe(cfg: Config, d: Path) -> dict:
    """文字起こしをやり直す。前の文字起こしは transcript.json.bak-日時 として残す（上書きしない）。"""
    from .pipeline import ensure_transcript

    tp = d / "transcript.json"
    if tp.exists():
        bak = d / f"transcript.json.bak-{datetime.now():%Y%m%d%H%M%S}"
        shutil.copy2(tp, bak)
        print(f"  前の文字起こしを {bak.name} として残しました。")
    tr = ensure_transcript(cfg, d, force=True)
    return {"sentences": len(tr.sentences())}


def job_import(cfg: Config, file_id: str) -> dict:
    from .cli import _drive, _mark_processed
    from .pipeline import extract_points, prepare_drive

    d = prepare_drive(cfg, _drive(cfg, interactive=False), file_id)
    extract_points(cfg, d)
    _mark_processed(cfg, file_id, d)
    return {"name": d.name}


def job_render(cfg: Config, d: Path, items: list[dict], upload: bool, mode: str | None = None) -> dict:
    from .cli import upload_dir
    from .jumpcut import clip_duration
    from .pipeline import render_points

    made = render_points(cfg, d, items, mode=mode)
    for c in made:
        uidata.reset_clip_review(d, c["id"])
    result = {"clips": [{"id": c["id"], "title": c["title"], "seconds": round(c["end"] - c["start"], 1),
                         "cut_seconds": round(clip_duration(c), 1)} for c in made]}
    if upload:
        print("  Drive に格納しています...")
        try:
            up = upload_dir(cfg, d, only=[f"clips/{c['id']}.mp4" for c in made])
            result["folder_url"] = up["folder_url"]
            for c in result["clips"]:
                c["drive"] = up["links"].get(f"clips/{c['id']}.mp4", "")
            print("  Drive への格納が終わりました。")
        except Exception as e:
            result["upload_error"] = f"Drive への格納に失敗しました（動画は手元にあります）: {e}"
            print(result["upload_error"])
    return result


def job_drive_list(cfg: Config, days: int) -> list[dict]:
    from .cli import _drive, _processed_path
    from .gdrive import list_recordings

    g = cfg["google"]
    files = list_recordings(_drive(cfg, interactive=False), g["recording_query"], days, g["exclude_name_keywords"])
    done = _read_json(_processed_path(cfg)) or {}
    out = [{
        "id": f["id"], "name": f["name"], "created": f.get("createdTime", ""),
        "minutes": round(int(f.get("videoMediaMetadata", {}).get("durationMillis", 0)) / 60000),
        "imported": f["id"] in done,
    } for f in files]
    uidata.save_drive_cache(cfg, out)
    return out


def job_drive_move(cfg: Config, d: Path, cid: str, state: str) -> dict:
    """公開OK なら「02_公開OK」へ、それ以外は「01_確認待ち」へ、Drive の動画を移す。"""
    from .cli import _drive
    from .gdrive import APPROVED_FOLDER, PENDING_FOLDER, ensure_folder, move_file

    up = _read_json(d / "uploaded.json") or {}
    rec = (up.get("files") or {}).get(f"clips/{cid}.mp4")
    fid = rec.get("id") if isinstance(rec, dict) else rec
    if not fid or not up.get("folder_id"):
        print("  Drive にまだ格納していないので、移動はしません。")
        return {"moved": False}
    svc = _drive(cfg, interactive=False)
    folder = APPROVED_FOLDER if state == "公開OK" else PENDING_FOLDER
    move_file(svc, fid, ensure_folder(svc, folder, up["folder_id"]))
    data = uidata.review_state(d)
    data["clips"].setdefault(cid, {})["drive_folder"] = folder
    uidata.save_review(d, data)
    print(f"  Drive の「{folder}」へ移しました。")
    return {"moved": True, "folder": folder}


def thumbnail(d: Path, cid: str) -> Path | None:
    """作成した動画の縦型サムネイル（1秒目）。動画が新しくなったら作り直す。"""
    src = d / "clips" / f"{cid}.mp4"
    out = d / "clips" / f"{cid}.thumb.jpg"
    if not src.exists():
        return None
    if not out.exists() or out.stat().st_mtime < src.stat().st_mtime:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", "1", "-i", str(src), "-frames:v", "1",
                        "-vf", "scale=270:-2", str(out)], check=False)
    return out if out.exists() else None


def settings_view(cfg: Config) -> dict:
    from .tightcut import reaction_cfg

    r = cfg["render"]
    j = r.get("jumpcut") or {}
    t = r.get("tempo") or {}
    kr = reaction_cfg(j)
    return {
        "候補の数（1会議）": cfg["highlights"].get("points_count"),
        "カット": {"aggressive": "徹底カット", "standard": "軽いカット"}.get(j.get("mode"), j.get("mode")),
        "仕上がりの目安（秒）": f"{j.get('target_min')}〜{j.get('target_max')}",
        "最低の長さ（秒）": j.get("min_seconds"),
        "詰める間（秒）": j.get("aggressive_gap"),
        "相手の反応": f"{kr['min']}〜{kr['max']}回・1回{kr['max_seconds']}秒まで" if kr["enabled"] else "オフ",
        "Claude の自己レビュー": "オン" if cfg.get("self_review", {}).get("enabled", True) else "オフ",
        "見た目": r.get("style"),
        "寄り（倍率）": t.get("zoom"),
        "テロップ（文字数）": t.get("caption_chars"),
        "反応テロップの色": t.get("reaction_color"),
        "文字起こし": cfg["transcribe"].get("engine"),
        "モデル": cfg["llm"].get("model"),
        "録画名の除外語": "、".join(cfg["google"].get("exclude_name_keywords") or []),
    }


# ---------------------------------------------------------------- HTTP

POINT_RE = re.compile(r"p\d{2,3}|m\d{2,3}")
CSP = ("default-src 'self'; media-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
       "connect-src 'self'; frame-ancestors 'none'")


def make_handler(cfg: Config, jobs: Jobs, port: int):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        server_version = "meetshorts"

        def log_message(self, fmt, *args):  # アクセスログは出さない
            pass

        # -- 共通
        def _host_ok(self) -> bool:
            return self.headers.get("Host", "") in allowed_hosts

        def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, obj, code: int = 200):
            self._send(code, json.dumps(obj, ensure_ascii=False, default=str).encode(), "application/json; charset=utf-8")

        def _error(self, code: int, msg: str):
            self._json({"error": msg}, code)

        def _body(self) -> dict | None:
            if "application/json" not in self.headers.get("Content-Type", ""):
                return None
            origin = self.headers.get("Origin")
            if origin and urlparse(origin).netloc not in allowed_hosts:
                return None
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > MAX_BODY:
                return None
            try:
                data = json.loads(self.rfile.read(n))
            except json.JSONDecodeError:
                return None
            return data if isinstance(data, dict) else None

        # -- GET
        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            if not self._host_ok():
                return self._error(403, "この画面は http://127.0.0.1 から開いてください。")
            u = urlparse(self.path)
            path = unquote(u.path)
            qs = parse_qs(u.query)
            if path == "/":
                return self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8",
                                  {"Content-Security-Policy": CSP})
            m = re.fullmatch(r"/static/(app\.js|app\.css)", path)
            if m:
                ctype = "text/javascript; charset=utf-8" if m.group(1).endswith(".js") else "text/css; charset=utf-8"
                return self._send(200, (STATIC / m.group(1)).read_bytes(), ctype)
            if path == "/api/meetings":
                return self._json({**uidata.list_all(cfg), "jobs": jobs.recent()})
            if path == "/api/jobs":
                return self._json({"jobs": jobs.recent()})
            if path == "/api/search":
                return self._json({"results": uidata.search(cfg, (qs.get("q") or [""])[0][:100])})
            if path == "/api/clips":
                return self._json({"clips": all_clips(cfg), "states": uidata.CLIP_STATES, "checks": uidata.CHECK_SETS, "uses": uidata.USES})
            if path == "/api/excluded":
                return self._json({"excluded": uidata.excluded(cfg)})
            if path == "/api/settings":
                return self._json({"settings": settings_view(cfg), "history": uidata.history(cfg),
                                   "presets": uidata.EXCLUDE_PRESETS})
            m = re.fullmatch(r"/api/meeting/([^/]+)", path)
            if m:
                d = meeting_dir(cfg, m.group(1))
                if not d:
                    return self._error(404, "会議が見つかりません。")
                return self._json({**meeting_detail(cfg, d), "checks": uidata.CHECK_SETS, "uses": uidata.USES, "presets": uidata.EXCLUDE_PRESETS})
            m = re.fullmatch(r"/api/jobs/([0-9a-f]+)", path)
            if m:
                j = jobs.get(m.group(1))
                return self._json(j) if j else self._error(404, "処理が見つかりません。")
            m = re.fullmatch(r"/media/([^/]+)/thumb/([A-Za-z0-9_\-]+)\.jpg", path)
            if m:
                d = meeting_dir(cfg, m.group(1))
                t = thumbnail(d, m.group(2)) if d and POINT_RE.fullmatch(m.group(2)) else None
                return self._file(t) if t else self._error(404, "サムネイルがありません。")
            m = re.fullmatch(r"/media/([^/]+)/(source\.mp4|clips/[A-Za-z0-9_\-]+\.mp4)", path)
            if m:
                d = meeting_dir(cfg, m.group(1))
                if not d:
                    return self._error(404, "会議が見つかりません。")
                return self._file(d / m.group(2))
            return self._error(404, "ページが見つかりません。")

        def _file(self, p: Path):
            if not p.exists():
                return self._error(404, "ファイルがありません。")
            size = p.stat().st_size
            ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            rng = self.headers.get("Range", "")
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", rng.strip())
            if m and (m.group(1) or m.group(2)):
                if m.group(1):
                    start = int(m.group(1))
                    end = int(m.group(2)) if m.group(2) else size - 1
                else:
                    start, end = max(0, size - int(m.group(2))), size - 1
                end = min(end, size - 1, start + 8 * 1024 * 1024 - 1)  # 1回に返すのは最大8MB
                if start >= size or start > end:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                code, length = 206, end - start + 1
            else:
                start, end, code, length = 0, size - 1, 200, size
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-store")
            if code == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            if self.command == "HEAD":
                return
            try:
                with open(p, "rb") as f:
                    f.seek(start)
                    left = length
                    while left > 0:
                        chunk = f.read(min(1024 * 1024, left))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass

        # -- POST
        def do_POST(self):
            if not self._host_ok():
                return self._error(403, "この画面は http://127.0.0.1 から開いてください。")
            path = urlparse(self.path).path
            data = self._body()
            if data is None:
                return self._error(400, "リクエストの形式が正しくありません。")
            if path == "/api/drive":
                days = max(1, min(int(data.get("days") or 30), 365))
                return self._json(jobs.submit("drive", "Drive の録画一覧を確認", job_drive_list, cfg, days))
            if path == "/api/import":
                ids = [str(x) for x in (data.get("file_ids") or [data.get("file_id", "")])]
                if not ids or not all(re.fullmatch(r"[A-Za-z0-9_\-]{10,}", fid) for fid in ids):
                    return self._error(400, "ファイルIDが正しくありません。")
                out = [jobs.submit("import", f"取り込み＋文字起こし {fid[:8]}", job_import, cfg, fid, target=fid) for fid in ids[:50]]
                return self._json(out[0] if len(out) == 1 else {"jobs": out})
            if path == "/api/exclude":
                return self._exclude(data)
            if path == "/api/restore":
                ok = uidata.restore(cfg, str(data.get("key", "")))
                if ok:
                    uidata.add_history(cfg, {"kind": "restore", "title": "除外を元に戻す", "status": "done"})
                return self._json({"restored": ok}) if ok else self._error(404, "見つかりません。")
            d = meeting_dir(cfg, str(data.get("name", "")))
            if not d:
                return self._error(404, "会議が見つかりません。")
            title = (_read_json(d / "meta.json") or {}).get("title", d.name)[:30]
            if path == "/api/points":
                return self._json(jobs.submit("points", f"候補を出す: {title}", job_points, cfg, d, bool(data.get("force")), target=d.name))
            if path == "/api/transcribe":
                return self._json(jobs.submit("transcribe", f"文字起こしをやり直す: {title}", job_transcribe, cfg, d, target=d.name))
            if path == "/api/point_add":
                return self._point_add(d, data)
            if path == "/api/render":
                return self._render(d, data, title)
            if path == "/api/clip_state":
                return self._clip_state(d, data, title)
            return self._error(404, "ページが見つかりません。")

        def _exclude(self, data: dict):
            preset = str(data.get("preset", ""))
            reason = str(data.get("reason", "")).strip()[:300]
            if preset not in uidata.EXCLUDE_PRESETS:
                return self._error(400, "除外の理由を選んでください。")
            if preset == "その他" and not reason:
                return self._error(400, "「その他」のときは理由を書いてください。")
            items = []
            for it in data.get("items") or []:
                name, fid = str(it.get("name", "")), str(it.get("file_id", ""))
                if name and not meeting_dir(cfg, name):
                    return self._error(404, "会議が見つかりません。")
                if fid and not re.fullmatch(r"[A-Za-z0-9_\-]{10,}", fid):
                    return self._error(400, "ファイルIDが正しくありません。")
                if name or fid:
                    items.append({"name": name, "file_id": fid, "title": str(it.get("title", ""))[:200]})
            if not items:
                return self._error(400, "除外する録画を選んでください。")
            n = uidata.exclude(cfg, items, preset, reason or preset)
            uidata.add_history(cfg, {"kind": "exclude", "title": f"除外 {n} 件（{preset}）", "status": "done"})
            return self._json({"excluded": n})

        def _point_add(self, d: Path, data: dict):
            """文字起こしで選んだ範囲を、手動の候補（m01…）として足す。"""
            from .pipeline import _sensitive, ensure_transcript, load_plan, save_plan

            try:
                start = uidata.safe_float(data.get("start"), 0, 1e6)
                end = uidata.safe_float(data.get("end"), 0, 1e6)
            except (TypeError, ValueError):
                return self._error(400, "秒数の指定が正しくありません。")
            if end - start < 3 or end - start > 300:
                return self._error(400, "範囲は3秒〜5分にしてください。")
            plan = load_plan(d) or {"points": [], "clips": []}
            n = 1 + max([int(p["id"][1:]) for p in plan.get("points") or [] if p["id"].startswith("m")], default=0)
            tr = ensure_transcript(cfg, d)
            text = "".join(w.text for w in tr.words if start <= w.start <= end)
            point = {"id": f"m{n:02d}", "start": round(start, 2), "end": round(end, 2),
                     "title": (str(data.get("title") or "").strip() or text[:15] or "手動の候補")[:20],
                     "hook": "", "reason": "手動で追加", "score": None, "mood": "", "summary": text[:60],
                     "emphasis": [], "sensitive_notes": [], "manual": True}
            point["sensitive"] = _sensitive(cfg, tr, start, end, [], (uidata.read_json(d / "meta.json") or {}).get("title", ""))
            point["status"] = "needs_review" if point["sensitive"]["hits"] else "unchecked"
            plan.setdefault("points", []).append(point)
            save_plan(d, plan)
            uidata.add_history(cfg, {"kind": "point_add", "title": f"手動の候補を追加 {point['id']}", "target": d.name, "status": "done"})
            return self._json({"point": point})

        def _render(self, d: Path, data: dict, title: str):
            from .pipeline import load_plan

            points = {p["id"]: p for p in (load_plan(d) or {}).get("points") or []}
            rv = uidata.review_state(d)
            items, confirm = [], []
            for it in data.get("items") or []:
                pid = str(it.get("id", ""))
                if not POINT_RE.fullmatch(pid):
                    return self._error(400, f"ポイントIDが正しくありません: {pid}")
                try:
                    sa = uidata.safe_float(it.get("start_adj") or 0, -30.0, 30.0)
                    ea = uidata.safe_float(it.get("end_adj") or 0, -30.0, 30.0)
                except (TypeError, ValueError):
                    return self._error(400, "秒数の指定が正しくありません。")
                p = points.get(pid)
                if p and p.get("status") == "needs_review" and not rv["points"].get(pid, {}).get("confirmed_at"):
                    if it.get("confirmed") is not True:
                        return self._error(400, f"{pid} は要確認です。機密箇所を確認してから、チェックを付けて作成してください。")
                    confirm.append(pid)
                items.append({"id": pid, "start_adj": sa, "end_adj": ea})
            if not items:
                return self._error(400, "ポイントを1つ以上選んでください。")
            if confirm:
                uidata.confirm_points(d, confirm)  # 確認した日時を残す
            mode = data.get("mode") if data.get("mode") in ("aggressive", "standard") else None
            j = jobs.submit("render", f"動画を作成: {title} " + "・".join(i["id"] for i in items), job_render, cfg, d, items,
                            data.get("upload", True) is not False, mode, target=d.name)
            return self._json(j)

        def _clip_state(self, d: Path, data: dict, title: str):
            cid = str(data.get("id", ""))
            state = str(data.get("state", ""))
            checks = data.get("checks") or {}
            if not POINT_RE.fullmatch(cid) or not (d / "clips" / f"{cid}.mp4").exists():
                return self._error(404, "動画が見つかりません。")
            if state not in uidata.CLIP_STATES or not isinstance(checks, dict):
                return self._error(400, "状態の指定が正しくありません。")
            use = str(data.get("use") or uidata.DEFAULT_USE)
            if use not in uidata.USES:
                return self._error(400, "用途の指定が正しくありません。")
            if state == "公開OK" and not all(checks.get(k) for k in uidata.checks_for(use)):
                return self._error(400, "チェックリストをすべて確認してから「公開OK」にしてください。")
            before = uidata.clip_review(uidata.review_state(d), cid)["state"]
            rv = uidata.set_clip_state(d, cid, state, checks, str(data.get("note", ""))[:200], use)
            job = None
            if (state == "公開OK") != (before == "公開OK") and data.get("move_drive", True) is not False:
                job = jobs.submit("drive_move", f"Drive のフォルダ移動: {title} {cid}", job_drive_move, cfg, d, cid, state, target=d.name)
            return self._json({"review": rv, "job": job})

    return Handler


def serve(cfg: Config, port: int | None = None, open_browser: bool = False) -> None:
    host = "127.0.0.1"  # 外部には公開しない（設定で変えられないようにしている）
    port = port or int(cfg.get("ui", {}).get("port", 8766))
    jobs = Jobs(cfg)
    sys.stdout = _Router(sys.stdout, jobs)
    httpd = ThreadingHTTPServer((host, port), make_handler(cfg, jobs, port))
    httpd.daemon_threads = True
    url = f"http://{host}:{port}/"
    print(f"管理画面: {url}  （止めるときは Ctrl+C）", file=sys.stderr)
    if open_browser:
        import webbrowser

        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
