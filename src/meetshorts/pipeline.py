"""録画1本を処理する流れ。各段の結果を作業フォルダに保存し、途中からやり直せるようにする。

work/<録画ID>/
  meta.json         録画の名前・取得元
  source.mp4        元の録画
  audio.flac        文字起こし用の音声
  transcript.json   文字起こし（単語ごとの時刻つき）
  plan.json         編集計画（points: ポイント候補、clips: 書き出す動画。直して `meetshorts render` で再書き出し）
  clips/clipNN.mp4  書き出した縦型動画
  review.html       確認用の一覧ページ
"""
from __future__ import annotations

import json
import re
import shutil
from datetime import datetime
from pathlib import Path

from . import media
from .captions import build_captions
from .config import Config
from .highlights import DEFAULT_MOODS, pick_highlights
from .jumpcut import clip_duration
from .bgm import mood_names
from .render import choose_bgm, list_moods, render_clip
from .review import write_review
from .sensitive import check_text, split_internal_name_notes
from .meeting import short_name
from .transcript import Transcript, join_words, load_dictionary


def slugify(name: str) -> str:
    s = re.sub(r"[^\w\-]+", "_", name, flags=re.UNICODE).strip("_")
    return s[:60] or "recording"


def workdir_root(cfg: Config) -> Path:
    root = cfg.resolve(cfg["workdir"])
    root.mkdir(parents=True, exist_ok=True)
    return root


def prepare_local(cfg: Config, video: Path) -> Path:
    video = video.expanduser().resolve()
    d = workdir_root(cfg) / slugify(video.stem)
    d.mkdir(parents=True, exist_ok=True)
    src = d / "source.mp4"
    if not src.exists():
        try:
            src.symlink_to(video)
        except OSError:
            shutil.copy2(video, src)
    meta = {"title": video.stem, "origin": "local", "path": str(video)}
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return d


def prepare_drive(cfg: Config, service, file_id: str) -> Path:
    from .gdrive import download, get_metadata

    meta = get_metadata(service, file_id)
    d = workdir_root(cfg) / f"{slugify(meta['name'])}_{file_id[:8]}"
    d.mkdir(parents=True, exist_ok=True)
    src = d / "source.mp4"
    if not src.exists():
        size_mb = int(meta.get("size", 0)) / 1e6
        print(f"  ダウンロード中: {meta['name']}（{size_mb:.0f}MB）")
        download(service, file_id, src, on_progress=lambda p: print(f"    {p * 100:.0f}%", end="\r"))
        print()
    info = {"title": meta["name"], "origin": "drive", "file_id": file_id, "created": meta.get("createdTime")}
    (d / "meta.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    return d


def ensure_transcript(cfg: Config, d: Path, force: bool = False) -> Transcript:
    """文字起こしが無ければ作る（あれば読み込むだけ）。"""
    _, hints = load_dictionary(cfg.resolve(cfg.get("dictionary_file")))
    tpath = d / "transcript.json"
    if force or not tpath.exists():
        if cfg["transcribe"]["engine"] == "import":
            raise RuntimeError(f"{tpath} がありません（engine: import）。")
        audio = d / "audio.flac"
        if force or not audio.exists():
            print("  音声を取り出しています...")
            media.extract_audio(d / "source.mp4", audio)
        from .transcribe import transcribe

        print(f"  文字起こし中（{cfg['transcribe']['engine']}）...")
        transcribe(cfg, audio, d, hints).save(tpath)
    transcript = Transcript.load(tpath)
    if not transcript.sentences():
        raise RuntimeError("文字起こしが空でした。音声が入っているか確認してください。")
    return transcript


def load_plan(d: Path) -> dict | None:
    p = d / "plan.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def save_plan(d: Path, plan: dict) -> None:
    (d / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")


def _new_plan(d: Path, transcript: Transcript) -> dict:
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    return {"meeting": meta, "created": datetime.now().isoformat(timespec="seconds"), "engine": transcript.engine, "clips": []}


def internal_names(cfg: Config) -> list[str]:
    """要確認の判定から外す社内の人名。ignore_internal_names: false で無効（元の判定に戻る）。"""
    sc = cfg["sensitive"]
    if not sc.get("ignore_internal_names", True):
        return []
    return [str(n) for n in sc.get("internal_names") or [] if n]


def _meeting_title(d: Path) -> str:
    p = d / "meta.json"
    return (json.loads(p.read_text(encoding="utf-8")).get("title") or "") if p.exists() else ""


def _sensitive(cfg: Config, transcript: Transcript, start: float, end: float, notes: list[str], meeting: str = "") -> dict:
    words = [w for w in transcript.words if w.start >= start - 0.05 and w.end <= end + 0.05]
    terms = cfg["sensitive"].get("terms") or []
    hits = check_text(join_words(words), terms)
    # 動画に会議名を出すので、会議名に顧客名などの登録語が入っていれば要確認にする
    hits += [f"会議名に登録語: {t}" for t in terms if t and t in short_name(meeting)]
    keep, ignored = split_internal_name_notes(list(notes), internal_names(cfg))
    return {"hits": hits, "notes": keep, "ignored_notes": ignored}


def sensitive_status(sens: dict) -> str:
    return "needs_review" if (sens.get("hits") or sens.get("notes")) else "unchecked"


def rejudge_sensitive(cfg: Config, d: Path) -> dict:
    """候補・作成済み動画の要確認を、今の設定で判定し直す（候補は出し直さない）。

    AI の指摘は notes と ignored_notes を合わせた元の全件から判定し直すので、設定を戻せば元の判定に戻る。
    """
    plan = load_plan(d)
    if not plan:
        return {"points": 0, "before": 0, "after": 0}
    transcript = ensure_transcript(cfg, d)
    title = _meeting_title(d)
    before = sum(1 for p in plan.get("points") or [] if p.get("status") != "needs_review")
    for item in (plan.get("points") or []) + (plan.get("clips") or []):
        old = item.get("sensitive") or {}
        base = old["notes"] if "notes" in old else (item.get("sensitive_notes") or [])
        notes = list(dict.fromkeys(list(base) + list(old.get("ignored_notes") or [])))
        item["sensitive"] = _sensitive(cfg, transcript, item["start"], item["end"], notes, title)
        item["status"] = sensitive_status(item["sensitive"])
    save_plan(d, plan)
    after = sum(1 for p in plan.get("points") or [] if p.get("status") != "needs_review")
    return {"points": len(plan.get("points") or []), "before": before, "after": after}


def reactions_in(words, ranges, segs, clip_start) -> list[dict]:
    """残した相手の反応（文言・仕上がりでの位置と長さ）。報告と管理画面用。"""
    from .jumpcut import _offsets, word_end

    out, offs = [], _offsets(segs)
    for a, b, kind in ranges:
        if kind != "reaction":
            continue
        mid = (words[a].start + word_end(words[b])) / 2 - clip_start
        idx = next((i for i, (s, e) in enumerate(segs) if s <= mid <= e), None)
        if idx is None:
            continue
        s, e = segs[idx]
        out.append({"text": join_words(words[a : b + 1]), "at": round(offs[idx], 2), "seconds": round(e - s, 2)})
    return out


def build_clip(cfg: Config, d: Path, transcript: Transcript, base: dict, clip_id: str, start: float, end: float,
               mode: str | None = None, feedback: str = "", previous: dict | None = None) -> dict:
    """見どころ1件（見出し・区間など）から、書き出し用の編集計画1本分を作る。ジャンプカットもここで決める。

    mode: "aggressive"（徹底カット。Claude がフレーズ単位で残す所を選ぶ）| "standard"（つなぎ言葉と間だけ詰める）
    feedback / previous: AIレビューの指摘と前回の案（徹底カットの選び直しに使う）
    """
    from .captions import build_tempo_captions
    from .jumpcut import compute_segments, detect_silences, remap_words, total

    replacements, _ = load_dictionary(cfg.resolve(cfg.get("dictionary_file")))
    r = cfg["render"]
    bgm_dir = cfg.resolve(cfg["bgm"].get("dir"))
    j = r.get("jumpcut") or {}
    mode = mode or j.get("mode", "standard")
    clip = {k: v for k, v in base.items() if k not in ("captions", "segments", "status", "sensitive", "cut_seconds", "ranges", "cut_note", "review", "reactions", "reaction_note", "min_seconds_note")}
    clip.update({"id": clip_id, "start": round(start, 3), "end": round(end, 3), "layout": base.get("layout") or r["layout"]})
    clip["bgm_file"] = base.get("bgm_file") or choose_bgm(bgm_dir, clip.get("mood", ""), f"{d.name}/{clip_id}")
    clip["style"] = r.get("style", "standard")
    cap_kw = dict(chars_per_line=r["caption_chars_per_line"], max_lines=r["caption_max_lines"])

    def captions_for(words, length, segs=None, main=None):
        if clip["style"] == "tempo":
            from .jumpcut import _offsets

            return build_tempo_captions(words, replacements, length, r.get("tempo", {}).get("caption_chars", 8),
                                        breaks=_offsets(segs)[1:] if segs else None, main_speaker=main)
        return build_captions(words, 0.0, length, replacements, **cap_kw)

    if j.get("enabled"):
        silences = []
        audio = d / "audio.flac" if (d / "audio.flac").exists() else d / "source.mp4"
        if j.get("silence_detect", True):
            silences = detect_silences(audio, start, end - start, j.get("silence_db", -35), 0.12 if mode == "aggressive" else float(j.get("max_gap", 0.35)))
        inside = [w for w in transcript.words if w.start >= start - 0.05 and w.end <= end + 0.05]
        main = None
        if mode == "aggressive" and inside:
            from .tightcut import ask_ranges, clean_ranges, enforce_reactions, main_speaker, reaction_cfg, segments_from_ranges

            def cut(inside, start, end, silences, plan):
                rs, note = enforce_reactions(inside, clean_ranges(plan["ranges"], len(inside)), reaction_cfg(j))
                sg, rm = segments_from_ranges(inside, rs, start, end, j, silences)
                return rs, note, sg, rm

            min_s = float(j.get("min_seconds", 0) or 0)
            if cfg["llm"]["provider"] == "none":
                plan = {"ranges": [{"from": 0, "to": len(inside) - 1}], "note": "LLMなし（つなぎ言葉と間だけ詰める）"}
            else:
                print(f"  {clip_id}: 残す所を Claude が選んでいます...")
                plan = ask_ranges(cfg, inside, start, clip.get("title", ""), feedback, previous)
                if cfg.get("self_review", {}).get("enabled", True) and not feedback:
                    from .tightcut import self_review

                    print(f"  {clip_id}: Claude が編集案を見直しています...")
                    issues = self_review(cfg, inside, plan)
                    clip["review"] = issues
                    if issues:
                        fb = "\n".join(f"- [{i['aspect']}] {i['detail']}" for i in issues)
                        plan = ask_ranges(cfg, inside, start, clip.get("title", ""), fb, plan)
            ranges, reaction_note, segs, removed = cut(inside, start, end, silences, plan)
            if min_s and total(segs) < min_s and cfg["llm"]["provider"] != "none":
                # 最低の長さに満たない：まず同じ区間の中で発言を足し、それでも足りなければ前後に広げて足す
                short = total(segs)
                widen = float(j.get("min_extend", 20))
                for attempt, (s2, e2) in enumerate([(start, end), (max(0.0, start - widen), end + widen)]):
                    ins2 = [w for w in transcript.words if w.start >= s2 - 0.05 and w.end <= e2 + 0.05]
                    if attempt == 1:
                        if len(ins2) <= len(inside):
                            break
                        sil2 = detect_silences(audio, s2, e2 - s2, j.get("silence_db", -35), 0.12) if j.get("silence_detect", True) else []
                    else:
                        sil2 = silences
                    kept = "\n".join(f"- {join_words(inside[a:b + 1])}" for a, b, _ in ranges)
                    fb = (f"- [長さ] 仕上がりが約{total(segs):.1f}秒で、最低の{min_s:.0f}秒に足りません。"
                          f"今残している言葉は生かしたまま、その前後の発言（意味が通る範囲）を足して{min_s:.0f}秒以上にしてください。"
                          f"相手の反応を残すルールは守ってください。\n今残している言葉:\n{kept}")
                    print(f"  {clip_id}: {total(segs):.1f}秒で短いので、発言を足しています（{'前後に広げて' if attempt else '同じ区間で'}）...")
                    plan2 = ask_ranges(cfg, ins2, s2, clip.get("title", ""), fb, None)
                    r2, n2, sg2, rm2 = cut(ins2, s2, e2, sil2, plan2)
                    if total(sg2) > total(segs):
                        plan, ranges, reaction_note, segs, removed = plan2, r2, n2, sg2, rm2
                        inside, start, end, silences = ins2, s2, e2, sil2
                        clip["start"], clip["end"] = round(s2, 3), round(e2, 3)
                    if total(segs) >= min_s:
                        break
                clip["min_seconds_note"] = (f"{short:.1f}秒 → {total(segs):.1f}秒に延ばしました" if total(segs) >= min_s
                                            else f"{min_s:.0f}秒に足りません（足せる発言がない）: {total(segs):.1f}秒")
            if cfg["llm"]["provider"] != "none":
                for k in ("hook", "title"):
                    if plan.get(k):
                        clip[k] = plan[k][: 16 if k == "hook" else 20]
                if plan.get("emphasis"):
                    clip["emphasis"] = [e for e in plan["emphasis"] if e]
            main = main_speaker(inside)
            clip["ranges"] = [{"from": a, "to": b, "kind": k, "text": join_words(inside[a : b + 1])} for a, b, k in ranges]
            clip["reactions"] = reactions_in(inside, ranges, segs, start)
            clip["reaction_note"] = reaction_note
            clip["cut_note"] = plan.get("note", "")
        else:
            segs, removed, inside = compute_segments(transcript.words, start, end, j, silences)
        words = remap_words(inside, removed, start, segs)
        clip["cut_mode"] = mode
        clip["segments"] = segs
        clip["cut_seconds"] = total(segs)
        clip["captions"] = captions_for(words, total(segs), segs, main)
    else:
        clip["captions"] = build_captions(transcript.words, start, end, replacements, **cap_kw)
    _bs = base.get("sensitive") or {}
    notes = list(_bs.get("notes") or base.get("sensitive_notes") or []) + list(_bs.get("ignored_notes") or [])
    clip["sensitive"] = _sensitive(cfg, transcript, start, end, notes, _meeting_title(d))
    clip["status"] = sensitive_status(clip["sensitive"])
    from .uidata import source_map

    clip["source_map"] = source_map(clip)  # 仕上がりの何秒目が元の何秒目か
    return clip


def analyze(cfg: Config, d: Path, force: bool = False) -> dict:
    """文字起こし → 見どころ抽出 → 機密チェック → 編集計画（plan.json）まで。"""
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    transcript = ensure_transcript(cfg, d, force)
    plan = load_plan(d)
    if plan and plan.get("clips") and not force:
        return plan
    sentences = transcript.sentences()
    bgm_dir = cfg.resolve(cfg["bgm"].get("dir"))
    moods = mood_names(cfg)
    print(f"  見どころを選んでいます（{cfg['llm']['provider']}）...")
    clips = pick_highlights(cfg, sentences, moods, meta["title"], media.duration(d / "source.mp4"))
    plan = plan if plan and not force else _new_plan(d, transcript)
    plan["clips"] = [build_clip(cfg, d, transcript, c.to_dict(), c.id, c.start, c.end) for c in clips]
    save_plan(d, plan)
    return plan


def extract_points(cfg: Config, d: Path, force: bool = False) -> dict:
    """会議の中のポイント候補（既定10個）を選んで plan.json の points に保存する。動画にはしない。"""
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    transcript = ensure_transcript(cfg, d)
    plan = load_plan(d) or _new_plan(d, transcript)
    if plan.get("points") and not force:
        return plan
    bgm_dir = cfg.resolve(cfg["bgm"].get("dir"))
    moods = mood_names(cfg)
    n = cfg["highlights"].get("points_count", 10)
    print(f"  ポイント候補を {n} 個選んでいます（{cfg['llm']['provider']}）...")
    points = pick_highlights(cfg, transcript.sentences(), moods, meta["title"], media.duration(d / "source.mp4"), count=n, id_prefix="p")
    out = []
    for p in points:
        item = p.to_dict()
        item["sensitive"] = _sensitive(cfg, transcript, p.start, p.end, p.sensitive_notes, meta.get("title", ""))
        item["status"] = sensitive_status(item["sensitive"])
        out.append(item)
    plan["points"] = out
    plan["points_created"] = datetime.now().isoformat(timespec="seconds")
    save_plan(d, plan)
    return plan


def render_points(cfg: Config, d: Path, selections: list[dict], mode: str | None = None) -> list[dict]:
    """選んだポイントを動画にする。selections は [{"id": "p03", "start_adj": -1.0, "end_adj": 2.0}, ...]。

    出来た動画は plan.json の clips に、ポイントと同じ id で入る（作り直すと上書き）。
    """
    plan = load_plan(d)
    if not plan or not plan.get("points"):
        raise RuntimeError("ポイント候補がありません。先にポイントを出してください。")
    transcript = ensure_transcript(cfg, d)
    total_len = media.duration(d / "source.mp4")
    points = {p["id"]: p for p in plan["points"]}
    made = []
    for sel in selections:
        p = points.get(sel["id"])
        if not p:
            raise RuntimeError(f"ポイント {sel['id']} が見つかりません。")
        start = max(0.0, p["start"] + float(sel.get("start_adj") or 0))
        end = min(total_len, p["end"] + float(sel.get("end_adj") or 0))
        if end - start < 3:
            raise RuntimeError(f"{sel['id']} の区間が短すぎます（{end - start:.1f}秒）。")
        clip = build_clip(cfg, d, transcript, p, p["id"], start, end, mode=mode)
        plan["clips"] = [c for c in plan.get("clips", []) if c["id"] != clip["id"]] + [clip]
        save_plan(d, plan)
        print(f"  書き出し中: {clip['id']}（{end - start:.0f}秒 → {clip.get('cut_seconds', end - start):.1f}秒）{clip['title']}")
        render_clip(cfg, d / "source.mp4", clip, d / "clips")
        made.append(clip)
    write_review(d, plan)
    return made


def render_all(cfg: Config, d: Path, only: list[str] | None = None) -> list[Path]:
    plan = json.loads((d / "plan.json").read_text(encoding="utf-8"))
    outs = []
    for clip in plan["clips"]:
        if only and clip["id"] not in only:
            continue
        if clip.get("status") == "rejected":
            continue
        local_cfg = cfg
        if clip.get("layout") and clip["layout"] != cfg["render"]["layout"]:
            from copy import deepcopy

            local_cfg = type(cfg)(deepcopy(dict(cfg)))
            local_cfg.base_dir = cfg.base_dir
            local_cfg["render"]["layout"] = clip["layout"]
        print(f"  書き出し中: {clip['id']}（{clip_duration(clip):.0f}秒）{clip['title']}")
        outs.append(render_clip(local_cfg, d / "source.mp4", clip, d / "clips"))
    write_review(d, plan)
    return outs


def process(cfg: Config, d: Path, force: bool = False) -> Path:
    analyze(cfg, d, force=force)
    render_all(cfg, d)
    return d / "review.html"
