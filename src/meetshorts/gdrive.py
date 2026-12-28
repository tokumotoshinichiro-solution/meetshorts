"""Google Drive からの録画の一覧と取得。

利用者本人の Google アカウントで OAuth 認証し、本人が見られる録画（自分の録画・共有された録画）だけを扱う。
OAuth クライアントは利用者が自社の Google Cloud で作ったものを使う（ツール側のクライアントは持たない）。
"""
from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCOPES = [
    "https://www.googleapis.com/auth/drive.readonly",
    # 書き出した候補動画を本人のマイドライブに置くため（このアプリが作ったファイルだけを触れる）
    "https://www.googleapis.com/auth/drive.file",
]
FOLDER_MIME = "application/vnd.google-apps.folder"
UPLOAD_ROOT = "meetshorts 候補動画"


def _missing_google() -> RuntimeError:
    return RuntimeError("Google 連携の部品が入っていません。`pip install -e '.[google]'` を実行してください。")


def get_credentials(client_file: Path, token_file: Path, interactive: bool = True):
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as e:  # pragma: no cover
        raise _missing_google() from e

    creds = None
    if token_file.exists():
        import json

        granted = set(json.loads(token_file.read_text(encoding="utf-8")).get("scopes") or [])
        creds = Credentials.from_authorized_user_file(str(token_file), SCOPES)
        if not set(SCOPES) <= granted:
            # 権限が増えたので同意をやり直す
            creds = None
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
    else:
        if not interactive:
            raise RuntimeError("Google にログインしていません。先に `meetshorts auth` を実行してください。")
        if not client_file.exists():
            raise RuntimeError(
                f"OAuth クライアントのファイルがありません: {client_file}\n"
                "Google Cloud コンソールで「OAuth クライアント ID（デスクトップアプリ）」を作り、JSON を置いてください。"
            )
        flow = InstalledAppFlow.from_client_secrets_file(str(client_file), SCOPES)
        creds = flow.run_local_server(port=0)
    token_file.parent.mkdir(parents=True, exist_ok=True)
    token_file.write_text(creds.to_json(), encoding="utf-8")
    try:
        token_file.chmod(0o600)
    except OSError:
        pass
    return creds


def drive_service(creds):
    try:
        from googleapiclient.discovery import build
    except ImportError as e:  # pragma: no cover
        raise _missing_google() from e
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def list_recordings(service, query: str, days: int | None = None, exclude_keywords: list[str] | None = None) -> list[dict]:
    q = query
    if days:
        since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
        q += f" and createdTime > '{since}'"
    files: list[dict] = []
    token = None
    while True:
        resp = service.files().list(
            q=q,
            corpora="allDrives",
            includeItemsFromAllDrives=True,
            supportsAllDrives=True,
            orderBy="createdTime desc",
            pageSize=100,
            pageToken=token,
            fields="nextPageToken, files(id, name, createdTime, size, owners(displayName), videoMediaMetadata(durationMillis))",
        ).execute()
        files.extend(resp.get("files", []))
        token = resp.get("nextPageToken")
        if not token:
            break
    if exclude_keywords:
        files = [f for f in files if not any(k and k in f["name"] for k in exclude_keywords)]
    return files


def get_metadata(service, file_id: str) -> dict:
    return service.files().get(
        fileId=file_id, supportsAllDrives=True, fields="id, name, createdTime, size, owners(displayName)"
    ).execute()


def download(service, file_id: str, out: Path, on_progress=None) -> Path:
    from googleapiclient.http import MediaIoBaseDownload

    tmp = out.with_suffix(out.suffix + ".part")
    request = service.files().get_media(fileId=file_id, supportsAllDrives=True)
    with io.FileIO(tmp, "wb") as fh:
        dl = MediaIoBaseDownload(fh, request, chunksize=64 * 1024 * 1024)
        done = False
        while not done:
            status, done = dl.next_chunk()
            if status and on_progress:
                on_progress(status.progress())
    tmp.rename(out)
    return out


def _q(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def ensure_folder(service, name: str, parent: str = "root") -> str:
    """parent の直下に name のフォルダを探し、無ければ作る。共有設定は変えない（本人のみ）。"""
    q = f"name = '{_q(name)}' and mimeType = '{FOLDER_MIME}' and '{parent}' in parents and trashed = false"
    found = service.files().list(q=q, spaces="drive", fields="files(id, name)", pageSize=1).execute().get("files", [])
    if found:
        return found[0]["id"]
    body = {"name": name, "mimeType": FOLDER_MIME, "parents": [parent]}
    return service.files().create(body=body, fields="id").execute()["id"]


def upload_file(service, path: Path, folder_id: str, mime: str, name: str | None = None) -> str:
    from googleapiclient.http import MediaFileUpload

    media = MediaFileUpload(str(path), mimetype=mime, resumable=True)
    body = {"name": name or path.name, "parents": [folder_id]}
    return service.files().create(body=body, media_body=media, fields="id").execute()["id"]


def update_file(service, file_id: str, path: Path, mime: str, name: str | None = None) -> str:
    """作り直したファイルで、Drive 上の同じファイルの中身を置き換える（リンクは変わらない）。"""
    from googleapiclient.http import MediaFileUpload

    media = MediaFileUpload(str(path), mimetype=mime, resumable=True)
    body = {"name": name} if name else {}
    return service.files().update(fileId=file_id, body=body, media_body=media, fields="id").execute()["id"]


PENDING_FOLDER = "01_確認待ち"
APPROVED_FOLDER = "02_公開OK"


def move_file(service, file_id: str, new_parent: str) -> None:
    """ファイルを別のフォルダへ移す（今の親フォルダからは外す）。"""
    meta = service.files().get(fileId=file_id, fields="parents").execute()
    old = ",".join(meta.get("parents") or [])
    service.files().update(fileId=file_id, addParents=new_parent, removeParents=old, fields="id, parents").execute()


def file_url(file_id: str) -> str:
    return f"https://drive.google.com/file/d/{file_id}/view"


def upload_workdir(service, d: Path, title: str, uploader=upload_file, updater=update_file,
                   names: dict[str, str] | None = None, only: list[str] | None = None) -> dict:
    """候補動画（clips/*.mp4）と review.html を「meetshorts 候補動画/<録画名>」に置く。

    アップロード済みのものは d/uploaded.json に記録し、二度は上げない。
    ただし書き出し直したもの（前回より新しいもの）は、同じファイルの中身を置き換える。
    names: {"clips/p03.mp4": "p03_見出し.mp4"} のように Drive 上の名前を指定できる。
    新しく上げる動画は、会議フォルダの中の「01_確認待ち」に入れる（公開OK にすると管理画面が「02_公開OK」へ移す）。
    only: このキーだけを対象にする（review.html は常に対象）。
    """
    import json

    record_path = d / "uploaded.json"
    record = json.loads(record_path.read_text(encoding="utf-8")) if record_path.exists() else {"files": {}}
    legacy_time = record_path.stat().st_mtime if record_path.exists() else 0
    folder_id = record.get("folder_id")
    if not folder_id:
        root_id = ensure_folder(service, UPLOAD_ROOT)
        folder_id = ensure_folder(service, title, root_id)
        record["folder_id"] = folder_id
        record["folder_url"] = f"https://drive.google.com/drive/folders/{folder_id}"
    targets = sorted((d / "clips").glob("*.mp4")) if (d / "clips").exists() else []
    if only is not None:
        targets = [p for p in targets if str(p.relative_to(d)) in only]
    if (d / "review.html").exists():
        targets.append(d / "review.html")
    names = names or {}
    uploaded, updated, links = [], [], {}

    def save():
        record_path.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")

    for p in targets:
        key = str(p.relative_to(d))
        mime = "video/mp4" if p.suffix == ".mp4" else "text/html"
        mtime = p.stat().st_mtime
        name = names.get(key)
        kw = {"name": name} if name else {}
        prev = record["files"].get(key)
        if prev is None:
            target = folder_id
            if p.suffix == ".mp4":
                if not record.get("pending_folder_id"):
                    record["pending_folder_id"] = ensure_folder(service, PENDING_FOLDER, folder_id)
                target = record["pending_folder_id"]
            fid = uploader(service, p, target, mime, **kw)
            uploaded.append(key)
        else:
            fid = prev["id"] if isinstance(prev, dict) else prev
            prev_time = prev.get("mtime", 0) if isinstance(prev, dict) else legacy_time
            if mtime > prev_time + 1:
                updater(service, fid, p, mime, **kw)
                updated.append(key)
        record["files"][key] = {"id": fid, "mtime": mtime, **({"name": name} if name else {})}
        links[key] = file_url(fid)
        save()
    save()
    return {
        "folder_url": record["folder_url"], "uploaded": uploaded, "updated": updated,
        "skipped": len(targets) - len(uploaded) - len(updated), "links": links,
    }
