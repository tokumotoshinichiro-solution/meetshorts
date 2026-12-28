"""確認用の一覧ページ（review.html）を作る。ブラウザで開くだけで候補を見比べられる。"""
from __future__ import annotations

import html
from pathlib import Path

from .transcript import fmt_ts

STATUS_LABEL = {
    "needs_review": ("要確認", "#d93025"),
    "unchecked": ("未確認", "#5f6368"),
    "approved": ("公開OK", "#188038"),
    "rejected": ("不採用", "#9aa0a6"),
}


def write_review(d: Path, plan: dict) -> Path:
    e = html.escape
    cards = []
    for c in plan["clips"]:
        label, color = STATUS_LABEL.get(c.get("status", "unchecked"), ("未確認", "#5f6368"))
        video = d / "clips" / f"{c['id']}.mp4"
        player = f'<video src="clips/{e(c["id"])}.mp4" controls preload="metadata"></video>' if video.exists() else "<div class='nov'>未書き出し</div>"
        sens = c.get("sensitive", {})
        flags = "".join(f"<li>{e(x)}</li>" for x in sens.get("hits", []) + sens.get("notes", []))
        caps = "".join(f"<li><span>{c2['start']:.1f}s</span>{e(c2['text'])}</li>" for c2 in c.get("captions", []))
        cards.append(f"""
<section class="card">
  {player}
  <div class="body">
    <div class="row"><b class="id">{e(c['id'])}</b><span class="badge" style="background:{color}">{label}</span>
      <span class="muted">{fmt_ts(c['start'])}〜{fmt_ts(c['end'])}（{c['end'] - c['start']:.0f}秒）・スコア {c.get('score', '-')}・BGM {e(c.get('mood', ''))}</span></div>
    <h2>{e(c['title'])}</h2>
    <p class="hook">冒頭：{e(c.get('hook', ''))}</p>
    <p>{e(c.get('reason', ''))}</p>
    {f'<div class="warn"><b>公開前に確認</b><ul>{flags}</ul></div>' if flags else ''}
    <details><summary>テロップ（{len(c.get('captions', []))}件）</summary><ul class="caps">{caps}</ul></details>
  </div>
</section>""")
    title = e(plan["meeting"].get("title", ""))
    page = f"""<!DOCTYPE html>
<html lang="ja"><head><meta charset="utf-8"><title>{title} の候補</title>
<style>
body{{font-family:-apple-system,"Hiragino Sans","Noto Sans JP",sans-serif;margin:0;background:#f6f7f9;color:#202124}}
header{{padding:24px 32px;background:#fff;border-bottom:1px solid #e3e5e8}}
h1{{font-size:20px;margin:0 0 6px}} .muted{{color:#5f6368;font-size:13px}}
main{{display:grid;grid-template-columns:repeat(auto-fill,minmax(560px,1fr));gap:20px;padding:24px 32px}}
.card{{display:flex;gap:16px;background:#fff;border:1px solid #e3e5e8;border-radius:10px;padding:16px}}
video,.nov{{width:216px;height:384px;background:#000;border-radius:6px;flex:none}} .nov{{color:#aaa;display:grid;place-items:center}}
.body{{min-width:0}} .row{{display:flex;gap:8px;align-items:center;flex-wrap:wrap}}
.badge{{color:#fff;font-size:12px;padding:2px 8px;border-radius:10px}} h2{{font-size:18px;margin:8px 0}}
.hook{{font-weight:600}} .warn{{background:#fce8e6;border-radius:6px;padding:8px 12px;font-size:13px}}
.warn ul{{margin:4px 0 0;padding-left:18px}} .caps{{font-size:13px;padding-left:0;list-style:none;max-height:220px;overflow:auto}}
.caps span{{display:inline-block;width:48px;color:#5f6368}} code{{background:#eef0f3;padding:1px 5px;border-radius:4px}}
</style></head><body>
<header><h1>{title}</h1>
<div class="muted">文字起こし: {e(plan.get('engine', ''))}・作成 {e(plan.get('created', ''))}・
直すときは <code>plan.json</code> のタイトルやテロップを書き換えて <code>meetshorts render {e(str(d))}</code>。
採用は <code>meetshorts approve {e(str(d))} clip01</code>。画面の映り込みは自動では確認していないので、必ず動画を目で見てください。</div>
</header><main>{''.join(cards)}</main></body></html>"""
    out = d / "review.html"
    out.write_text(page, encoding="utf-8")
    return out
