import json

from meetshorts.gdrive import UPLOAD_ROOT, upload_workdir


class _Exec:
    def __init__(self, value):
        self.value = value

    def execute(self):
        return self.value


class FakeFiles:
    def __init__(self):
        self.folders = {}  # (parent, name) -> id
        self.n = 0

    def list(self, q, **kw):
        for (parent, name), fid in self.folders.items():
            if f"name = '{name}'" in q and f"'{parent}' in parents" in q:
                return _Exec({"files": [{"id": fid, "name": name}]})
        return _Exec({"files": []})

    def create(self, body, fields, media_body=None):
        self.n += 1
        fid = f"id{self.n}"
        if media_body is None:
            self.folders[(body["parents"][0], body["name"])] = fid
        return _Exec({"id": fid})


class FakeService:
    def __init__(self):
        self.f = FakeFiles()

    def files(self):
        return self.f


def test_upload_workdir_creates_folders_and_skips_uploaded(tmp_path):
    d = tmp_path / "w"
    (d / "clips").mkdir(parents=True)
    for n in ("clip01.mp4", "clip02.mp4"):
        (d / "clips" / n).write_bytes(b"x")
    (d / "review.html").write_text("<html></html>", encoding="utf-8")
    calls = []

    def uploader(service, path, folder_id, mime):
        calls.append((path.name, folder_id, mime))
        return f"file-{path.name}"

    svc = FakeService()
    r1 = upload_workdir(svc, d, "週次定例 12/18", uploader=uploader)
    assert ("root", UPLOAD_ROOT) in svc.f.folders
    sub_id = svc.f.folders[(svc.f.folders[("root", UPLOAD_ROOT)], "週次定例 12/18")]
    assert r1["uploaded"] == ["clips/clip01.mp4", "clips/clip02.mp4", "review.html"]
    pending = svc.f.folders[(sub_id, "01_確認待ち")]
    assert {c[1] for c in calls if c[0].endswith(".mp4")} == {pending}   # 動画は「01_確認待ち」へ
    assert calls[-1][2] == "text/html" and calls[-1][1] == sub_id
    assert r1["folder_url"].endswith(sub_id)

    # 2回目は何も上げない。新しい候補だけ上げる
    (d / "clips" / "clip03.mp4").write_bytes(b"x")
    r2 = upload_workdir(svc, d, "週次定例 12/18", uploader=uploader)
    assert r2["uploaded"] == ["clips/clip03.mp4"]
    assert r2["skipped"] == 3
    rec = json.loads((d / "uploaded.json").read_text(encoding="utf-8"))
    assert rec["folder_id"] == sub_id and len(rec["files"]) == 4


def test_upload_workdir_replaces_rerendered_files(tmp_path):
    import os
    import time

    d = tmp_path / "w"
    (d / "clips").mkdir(parents=True)
    (d / "clips" / "p01.mp4").write_bytes(b"x")
    svc = FakeService()
    up = upload_workdir(svc, d, "会議", uploader=lambda s, p, f, m, **kw: f"id-{p.name}-{kw.get('name')}",
                        updater=lambda *a, **kw: None, names={"clips/p01.mp4": "p01_見出し.mp4"})
    assert up["links"]["clips/p01.mp4"].endswith("id-p01.mp4-p01_見出し.mp4/view")
    later = time.time() + 10
    os.utime(d / "clips" / "p01.mp4", (later, later))
    calls = []
    r = upload_workdir(svc, d, "会議", uploader=lambda *a, **kw: "new", updater=lambda s, fid, p, m, **kw: calls.append(fid))
    assert r["updated"] == ["clips/p01.mp4"] and r["uploaded"] == []
    assert calls == ["id-p01.mp4-p01_見出し.mp4"]
