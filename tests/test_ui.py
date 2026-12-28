"""管理画面：ポイント候補 → 選んで動画を作成、までを HTTP 越しに通す（LLM・Google なし）。"""
import http.client
import json
import shutil
import threading
import time
from urllib.parse import quote
from http.server import ThreadingHTTPServer

import pytest

from meetshorts.config import load_config
from meetshorts.pipeline import prepare_local
from meetshorts.ui import Jobs, make_handler

from test_e2e import make_fixture

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg がない")


@pytest.fixture()
def server(tmp_path):
    video = make_fixture(tmp_path)
    cfg = load_config(str(tmp_path / "config.yaml"))
    d = prepare_local(cfg, video)
    jobs = Jobs(cfg)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), None)
    port = httpd.server_address[1]
    httpd.RequestHandlerClass = make_handler(cfg, jobs, port)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield port, d
    httpd.shutdown()


def req(port, method, path, body=None, host=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    h = {"Host": host or f"127.0.0.1:{port}", **(headers or {})}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    c.request(method, quote(path, safe="/%?=&"), body=data, headers=h)
    r = c.getresponse()
    raw = r.read()
    return r.status, (json.loads(raw) if r.getheader("Content-Type", "").startswith("application/json") else raw), r


def wait(port, job_id):
    for _ in range(240):
        _, j, _ = req(port, "GET", f"/api/jobs/{job_id}")
        if j["status"] in ("done", "error"):
            return j
        time.sleep(0.5)
    raise AssertionError("時間切れ")


def test_security_checks(server):
    port, d = server
    assert req(port, "GET", "/", host="evil.example:80")[0] == 403          # 別名のホスト（DNS rebinding）は断る
    assert req(port, "GET", "/api/meeting/..")[0] == 404
    assert req(port, "GET", "/media/..%2F..%2Fetc/source.mp4")[0] == 404
    st, _, _ = req(port, "POST", "/api/points", {"name": d.name}, headers={"Origin": "http://evil.example"})
    assert st == 400
    assert req(port, "POST", "/api/render", {"name": d.name, "items": [{"id": "../x"}]})[0] == 400


def test_points_then_render_selected(server):
    port, d = server
    st, page, _ = req(port, "GET", "/")
    assert st == 200 and "meetshorts 管理画面".encode() in page
    _, data, _ = req(port, "GET", "/api/meetings")
    assert [m["name"] for m in data["meetings"]] == [d.name]

    _, j, _ = req(port, "POST", "/api/points", {"name": d.name})
    assert wait(port, j["id"])["status"] == "done"
    _, m, _ = req(port, "GET", f"/api/meeting/{d.name}")
    assert len(m["points"]) >= 2 and all(p["id"].startswith("p") for p in m["points"])

    # 元の録画を途中から再生できる（Range）
    st, body, r = req(port, "GET", f"/media/{d.name}/source.mp4", headers={"Range": "bytes=100-199"})
    assert st == 206 and len(body) == 100 and r.getheader("Content-Range").startswith("bytes 100-199/")

    pid = m["points"][1]["id"]
    flagged = m["points"][1]["status"] == "needs_review"
    if flagged:  # 要確認の候補は「機密箇所を確認した」が無いと断る
        st, err, _ = req(port, "POST", "/api/render", {"name": d.name, "upload": False, "items": [{"id": pid}]})
        assert st == 400 and "要確認" in err["error"]
    _, j, _ = req(port, "POST", "/api/render", {"name": d.name, "upload": False,
                                                "items": [{"id": pid, "start_adj": -1, "end_adj": 1.5, "confirmed": True}]})
    res = wait(port, j["id"])
    assert res["status"] == "done", res
    clip = res["result"]["clips"][0]
    assert clip["id"] == pid and clip["cut_seconds"] < clip["seconds"]
    assert (d / "clips" / f"{pid}.mp4").exists()
    _, m2, _ = req(port, "GET", f"/api/meeting/{d.name}")
    p = next(x for x in m2["points"] if x["id"] == pid)
    made = m2["clips"][pid]
    assert made["rendered"] and abs(made["start"] - (p["start"] - 1)) < 0.01 and abs(made["end"] - (p["end"] + 1.5)) < 0.01

    if flagged:
        assert next(x for x in m2["points"] if x["id"] == pid)["confirmed_at"]   # 確認した日時が残る
    # 動画と元の区間の対応表
    sm = made["source_map"]
    assert sm[0]["out_start"] == 0 and abs(sm[-1]["out_end"] - made["cut_seconds"]) < 0.1
    # 公開前チェック：全部チェックしないと公開OKにできない
    st, err, _ = req(port, "POST", "/api/clip_state", {"name": d.name, "id": pid, "state": "公開OK", "checks": {}})
    assert st == 400
    from meetshorts.uidata import CHECK_SETS
    # 社外公開用は、社内用の最低限のチェックだけでは公開OKにできない
    st, _, _ = req(port, "POST", "/api/clip_state", {"name": d.name, "id": pid, "state": "公開OK", "use": "社外公開用",
                                                     "checks": {k: True for k in CHECK_SETS["社内用"]}, "move_drive": False})
    assert st == 400
    # 社内用（既定）は最低限の2項目で公開OKにできる
    assert len(CHECK_SETS["社内用"]) <= 3
    st, r, _ = req(port, "POST", "/api/clip_state", {"name": d.name, "id": pid, "state": "公開OK",
                                                     "checks": {k: True for k in CHECK_SETS["社内用"]}, "move_drive": False})
    assert st == 200 and r["review"]["state"] == "公開OK" and r["review"]["use"] == "社内用"
    _, cl, _ = req(port, "GET", "/api/clips")
    assert cl["clips"][0]["review"]["state"] == "公開OK"
    c0 = cl["clips"][0]
    assert c0["meeting_name"] and c0["label"].startswith(c0["meeting_name"]) and "start" in c0 and "recorded" in c0
    # 作った動画の字幕ファイルに会議名が全編で入っている
    assert ",Meta," in (d / "clips" / f"{pid}.ass").read_text(encoding="utf-8")
    st, img, r = req(port, "GET", f"/media/{d.name}/thumb/{pid}.jpg")
    assert st == 200 and r.getheader("Content-Type") == "image/jpeg"


def test_static_search_exclude_restore_and_manual_point(server):
    port, d = server
    st, page, r = req(port, "GET", "/")
    assert "script-src 'self'" in r.getheader("Content-Security-Policy")
    assert req(port, "GET", "/static/app.js")[0] == 200 and req(port, "GET", "/static/../ui.py")[0] == 404
    # 本文の検索
    _, s, _ = req(port, "GET", "/api/search?q=" + "朝会の時間")
    assert s["results"][d.name]["count"] >= 1 and s["results"][d.name]["hits"][0]["s"] >= 0
    # 文字起こしと機密の検出（時刻つき）
    _, m, _ = req(port, "GET", f"/api/meeting/{d.name}")
    rows = m["transcript"]["rows"]
    assert rows and any("h" in r for r in rows)
    # 手動の候補
    st, r, _ = req(port, "POST", "/api/point_add", {"name": d.name, "start": rows[0]["s"], "end": rows[2]["e"], "title": "手動"})
    assert st == 200 and r["point"]["id"] == "m01"
    assert req(port, "POST", "/api/point_add", {"name": d.name, "start": 1, "end": 2})[0] == 400
    # 除外（理由が必須）→ 一覧から消える → 元に戻す
    assert req(port, "POST", "/api/exclude", {"items": [{"name": d.name}], "preset": "その他", "reason": ""})[0] == 400
    st, r, _ = req(port, "POST", "/api/exclude", {"items": [{"name": d.name, "title": "t"}], "preset": "雑談のみ"})
    assert st == 200 and r["excluded"] == 1
    _, ms, _ = req(port, "GET", "/api/meetings")
    assert ms["meetings"] == [] and ms["excluded_count"] == 1
    assert (d / "source.mp4").exists() and (d / "transcript.json").exists()   # 元データは消さない
    _, ex, _ = req(port, "GET", "/api/excluded")
    key = next(iter(ex["excluded"]))
    assert req(port, "POST", "/api/restore", {"key": key})[1]["restored"] is True
    _, ms, _ = req(port, "GET", "/api/meetings")
    assert [x["name"] for x in ms["meetings"]] == [d.name]
    _, st_, _ = req(port, "GET", "/api/settings")
    assert any("除外" in h["title"] for h in st_["history"])
