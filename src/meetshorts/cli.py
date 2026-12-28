"""meetshorts コマンド。

  meetshorts auth                       Google にログイン（初回のみ）
  meetshorts list --days 14             見られる録画の一覧
  meetshorts process <DriveのID|MP4>    1本処理して候補を書き出す
  meetshorts batch --days 7             まだ処理していない録画をまとめて処理
  meetshorts render <作業フォルダ>       plan.json を直したあとに再書き出し
  meetshorts approve <作業フォルダ> clip01   公開OKにして exports/ にコピー
  meetshorts upload <作業フォルダ>       候補動画と review.html をマイドライブに置く
  meetshorts points <DriveのID|MP4|作業フォルダ>  ポイント候補（8〜12個）を出す（動画にはしない）
  meetshorts ui                         管理画面を開く（http://127.0.0.1:8766、この Mac の中だけ）
  meetshorts terms                      利用規約を読み、同意する（初回のみ）
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from .config import load_config


def _drive(cfg, interactive=True):
    from .gdrive import drive_service, get_credentials

    g = cfg["google"]
    creds = get_credentials(cfg.resolve(g["oauth_client_file"]), cfg.resolve(g["token_file"]), interactive=interactive)
    return drive_service(creds)


def _processed_path(cfg) -> Path:
    from .pipeline import workdir_root

    return workdir_root(cfg) / "processed.json"


def _mark_processed(cfg, file_id: str, d: Path) -> None:
    p = _processed_path(cfg)
    data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    data[file_id] = str(d)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def cmd_auth(cfg, args):
    _drive(cfg, interactive=True)
    print("Google へのログインが完了しました。")


def cmd_list(cfg, args):
    from .gdrive import list_recordings

    files = list_recordings(_drive(cfg), cfg["google"]["recording_query"], args.days, cfg["google"]["exclude_name_keywords"])
    done = json.loads(_processed_path(cfg).read_text(encoding="utf-8")) if _processed_path(cfg).exists() else {}
    for f in files:
        mins = int(f.get("videoMediaMetadata", {}).get("durationMillis", 0)) / 60000
        owner = (f.get("owners") or [{}])[0].get("displayName", "")
        mark = "済" if f["id"] in done else "  "
        print(f"{mark} {f['createdTime'][:10]}  {mins:4.0f}分  {f['id']}  {f['name']}  ({owner})")
    print(f"\n{len(files)} 本")


def _run_one(cfg, target: str, force: bool) -> Path:
    from .pipeline import prepare_drive, prepare_local, process

    p = Path(target).expanduser()
    if p.exists():
        d = prepare_local(cfg, p)
    else:
        d = prepare_drive(cfg, _drive(cfg, interactive=False), target)
    print(f"作業フォルダ: {d}")
    review = process(cfg, d, force=force)
    if not p.exists():
        _mark_processed(cfg, target, d)
    print(f"完了。確認ページ: {review}")
    return d


def cmd_process(cfg, args):
    _run_one(cfg, args.target, args.force)


def cmd_batch(cfg, args):
    from .gdrive import list_recordings

    files = list_recordings(_drive(cfg, interactive=False), cfg["google"]["recording_query"], args.days, cfg["google"]["exclude_name_keywords"])
    done = json.loads(_processed_path(cfg).read_text(encoding="utf-8")) if _processed_path(cfg).exists() else {}
    todo = [f for f in files if f["id"] not in done][: args.limit]
    print(f"未処理 {len(todo)} 本を処理します。")
    failed = []
    for f in todo:
        print(f"\n== {f['name']}")
        try:
            _run_one(cfg, f["id"], False)
        except Exception as e:  # 1本の失敗で全体を止めない
            print(f"  失敗: {e}", file=sys.stderr)
            failed.append(f["name"])
    if failed:
        print("\n失敗した録画:\n  " + "\n  ".join(failed), file=sys.stderr)
        sys.exit(1)


def cmd_render(cfg, args):
    from .pipeline import render_all

    d = Path(args.workdir).expanduser().resolve()
    render_all(cfg, d, only=args.clip or None)
    print(f"確認ページ: {d / 'review.html'}")


def upload_names(d: Path) -> dict[str, str]:
    """Drive 上のファイル名を「p03_見出し.mp4」にする。"""
    import re

    plan_path = d / "plan.json"
    if not plan_path.exists():
        return {}
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    out = {}
    for c in plan.get("clips", []):
        safe = re.sub(r'[\\/:*?"<>|\n]+', "_", c.get("title", "")).strip()[:30]
        out[f"clips/{c['id']}.mp4"] = f"{c['id']}_{safe}.mp4" if safe else f"{c['id']}.mp4"
    return out


def upload_dir(cfg, d: Path, only: list[str] | None = None, service=None) -> dict:
    from .gdrive import upload_workdir

    meta = json.loads((d / "meta.json").read_text(encoding="utf-8")) if (d / "meta.json").exists() else {}
    title = meta.get("title") or d.name
    return upload_workdir(service or _drive(cfg, interactive=False), d, title, names=upload_names(d), only=only)


def cmd_upload(cfg, args):
    from .gdrive import UPLOAD_ROOT

    d = Path(args.workdir).expanduser().resolve()
    if not (d / "clips").exists():
        sys.exit(f"{d / 'clips'} がありません。先に書き出してください。")
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8")) if (d / "meta.json").exists() else {}
    print(f"マイドライブの「{UPLOAD_ROOT}/{meta.get('title') or d.name}」にアップロードします。")
    result = upload_dir(cfg, d)
    for name in result["uploaded"]:
        print(f"  アップロード: {name}")
    for name in result["updated"]:
        print(f"  置き換え: {name}")
    if result["skipped"]:
        print(f"  アップロード済みのため飛ばした: {result['skipped']} 件")
    print(f"フォルダ: {result['folder_url']}")


def cmd_points(cfg, args):
    from .pipeline import extract_points, prepare_drive, prepare_local

    p = Path(args.target).expanduser()
    if p.is_dir():
        d = p.resolve()
    elif p.exists():
        d = prepare_local(cfg, p)
    else:
        d = prepare_drive(cfg, _drive(cfg, interactive=False), args.target)
    print(f"作業フォルダ: {d}")
    plan = extract_points(cfg, d, force=args.force)
    for pt in plan["points"]:
        mark = "要確認" if pt["status"] == "needs_review" else "      "
        print(f"  {pt['id']} {mark} {pt['end'] - pt['start']:4.0f}秒  おすすめ{pt['score']}  {pt['title']}")
    print("管理画面（meetshorts ui）で選んで動画にできます。")


def cmd_rejudge(cfg, args):
    """取り込み済みの全会議の候補で、要確認を今の設定で判定し直す（候補の出し直し・動画の作成はしない）。"""
    from .pipeline import rejudge_sensitive

    work = cfg.resolve(cfg["workdir"])
    for d in sorted(x for x in work.iterdir() if (x / "plan.json").exists()):
        r = rejudge_sensitive(cfg, d)
        print(f"{d.name}: 要確認でない候補 {r['before']} → {r['after']}（候補 {r['points']} 件）")


def cmd_bgm(cfg, args):
    """作成済みの動画のBGMを、今の音源と設定で付け直す（--render で書き出し直しまで）。"""
    from .bgm import assign_bgm
    from .pipeline import render_all

    work = cfg.resolve(cfg["workdir"])
    dirs = [Path(x).expanduser().resolve() for x in args.workdir] or sorted(
        x for x in work.iterdir() if (x / "plan.json").exists())
    for d in dirs:
        rows = assign_bgm(cfg, d, reclassify=not args.keep_mood)
        if not rows:
            continue
        print(f"== {d.name}")
        for cid, mood, song in rows:
            print(f"  {cid}  {mood:<10} {song}")
        if args.render:
            render_all(cfg, d)


def cmd_ui(cfg, args):
    from .ui import serve

    serve(cfg, port=args.port)


def cmd_terms(args):
    from . import terms

    if args.accept:
        terms.accept()
        print(f"利用規約（版 {terms.TERMS_VERSION}）への同意を記録しました。")
        return
    print(terms.text(args.lang))
    if terms.is_accepted():
        print(f"版 {terms.TERMS_VERSION} に同意済みです。")
    elif sys.stdin.isatty():
        terms.require_acceptance()


def _set_status(cfg, args, status):
    from .review import write_review

    d = Path(args.workdir).expanduser().resolve()
    plan_path = d / "plan.json"
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    exports = cfg.resolve(args.to) if getattr(args, "to", None) else d.parent.parent / "exports"
    for clip in plan["clips"]:
        if clip["id"] in args.clips:
            clip["status"] = status
            if status == "approved":
                src = d / "clips" / f"{clip['id']}.mp4"
                if not src.exists():
                    sys.exit(f"{src} がありません。先に書き出してください。")
                exports.mkdir(parents=True, exist_ok=True)
                dst = exports / f"{d.name}_{clip['id']}.mp4"
                shutil.copy2(src, dst)
                print(f"公開OK: {dst}")
            else:
                print(f"{clip['id']}: {status}")
    plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    write_review(d, plan)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="meetshorts", description="会議録画から縦型ショート動画の候補を作る")
    ap.add_argument("--config", help="config.yaml の場所（環境変数 MEETSHORTS_CONFIG でも可）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("auth", help="Google にログイン")
    p = sub.add_parser("list", help="録画の一覧")
    p.add_argument("--days", type=int, default=30)
    p = sub.add_parser("process", help="録画を1本処理")
    p.add_argument("target", help="Drive のファイルID、またはMP4のパス")
    p.add_argument("--force", action="store_true", help="文字起こしからやり直す")
    p = sub.add_parser("batch", help="未処理の録画をまとめて処理")
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--limit", type=int, default=10)
    p = sub.add_parser("render", help="plan.json から再書き出し")
    p.add_argument("workdir")
    p.add_argument("--clip", action="append", help="この候補だけ（複数可）")
    for name, help_ in (("approve", "公開OKにして exports にコピー"), ("reject", "不採用にする")):
        p = sub.add_parser(name, help=help_)
        p.add_argument("workdir")
        p.add_argument("clips", nargs="+")
        if name == "approve":
            p.add_argument("--to", help="コピー先（既定は work/../exports）")
    p = sub.add_parser("upload", help="候補動画と review.html をマイドライブに置く")
    p.add_argument("workdir")
    p = sub.add_parser("points", help="ポイント候補を出す（動画にはしない）")
    p.add_argument("target", help="Drive のファイルID、MP4のパス、または作業フォルダ")
    p.add_argument("--force", action="store_true", help="ポイントを選び直す")
    sub.add_parser("rejudge", help="全会議の候補の要確認を、今の設定で判定し直す")
    p = sub.add_parser("bgm", help="作成済みの動画のムードとBGMを付け直す")
    p.add_argument("workdir", nargs="*", help="作業フォルダ（省略時は全会議）")
    p.add_argument("--keep-mood", action="store_true", help="ムードは選び直さず、曲だけ付け直す")
    p.add_argument("--render", action="store_true", help="付け直したあと書き出し直す")
    p = sub.add_parser("ui", help="管理画面を開く（この Mac の中だけ）")
    p.add_argument("--port", type=int, default=None)
    p = sub.add_parser("terms", help="利用規約を読み、同意する")
    p.add_argument("--accept", action="store_true", help="利用規約に同意したことを記録する")
    p.add_argument("--lang", choices=["ja", "en"], default="ja", help="表示する言語")
    args = ap.parse_args(argv)

    if args.cmd == "terms":
        return cmd_terms(args)
    from .terms import require_acceptance

    require_acceptance()

    from .media import require_ffmpeg

    cfg = load_config(args.config)
    try:
        require_ffmpeg()
        {
            "auth": cmd_auth, "list": cmd_list, "process": cmd_process, "batch": cmd_batch, "render": cmd_render, "upload": cmd_upload,
            "points": cmd_points, "ui": cmd_ui, "rejudge": cmd_rejudge, "bgm": cmd_bgm,
            "approve": lambda c, a: _set_status(c, a, "approved"),
            "reject": lambda c, a: _set_status(c, a, "rejected"),
        }[args.cmd](cfg, args)
    except (RuntimeError, ValueError) as e:
        sys.exit(f"エラー: {e}")


if __name__ == "__main__":
    main()
