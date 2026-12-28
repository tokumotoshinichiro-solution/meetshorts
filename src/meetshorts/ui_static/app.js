"use strict";
// meetshorts 管理画面。構成は docs/ui-design.md。サーバーは 127.0.0.1 だけで待ち受ける。
// CSP でインラインのスクリプト・スタイルを禁止しているので、イベントは data-act で受け、位置は JS で style に入れる。

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const ts = s => { s = Math.max(0, Math.round(s || 0)); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60;
  return (h ? h + ":" + String(m).padStart(2, "0") : String(m).padStart(2, "0")) + ":" + String(x).padStart(2, "0"); };
const sec = s => (Math.round((s || 0) * 10) / 10).toFixed(1) + "秒";
const day = iso => { if (!iso) return ""; const d = new Date(iso); return isNaN(d) ? iso.slice(0, 16) :
  `${d.getFullYear()}/${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`; };
const pill = (text, cls) => `<span class="pill st-${esc(cls || text)}">${esc(text)}</span>`;
const typing = () => ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName);

async function api(path, body) {
  const r = await fetch(path, body ? {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)} : {});
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || ("エラー " + r.status));
  return j;
}
function toast(msg, ms = 3500) {
  const t = $("#toast"); t.textContent = msg; t.hidden = false;
  clearTimeout(toast._t); toast._t = setTimeout(() => t.hidden = true, ms);
}
async function run(fn) { try { return await fn(); } catch (e) { toast(e.message, 6000); } }

// ------------------------------------------------------------ ルーティング
const R = {view: null, keys: null, cleanup: null};
function route() {
  const h = location.hash.slice(1) || "/";
  const [path, query] = h.split("?");
  const q = Object.fromEntries(new URLSearchParams(query || ""));
  const parts = path.split("/").filter(Boolean).map(decodeURIComponent);
  R.cleanup && R.cleanup(); R.cleanup = null; R.keys = null;
  const nav = parts[0] === "clips" || parts[0] === "c" || parts[0] === "feed" ? "clips" : parts[0] === "excluded" ? "excluded" : parts[0] === "settings" ? "settings" : "list";
  $$("#side a").forEach(a => a.classList.toggle("cur", a.dataset.nav === nav));
  if (parts[0] === "m" && parts[1]) return Workspace(parts[1], q);
  if (parts[0] === "c" && parts[1] && parts[2]) return ClipReview(parts[1], parts[2]);
  if (parts[0] === "clips") return Clips(q);
  if (parts[0] === "feed") return Feed(q);
  if (parts[0] === "excluded") return Excluded();
  if (parts[0] === "settings") return Settings();
  return List(q);
}
window.addEventListener("hashchange", route);
document.addEventListener("keydown", e => { if (!typing() && !e.metaKey && !e.ctrlKey && R.keys) R.keys(e); });

// ------------------------------------------------------------ 処理キュー（画面下）
const Q = {seen: {}, open: false, listeners: []};
async function pollQueue() {
  try {
    const {jobs} = await api("/api/jobs");
    const running = jobs.find(j => j.status === "running");
    const waiting = jobs.filter(j => j.status === "queued").length;
    const errs = jobs.filter(j => j.status === "error").length;
    $("#qline").innerHTML = `<span class="dot ${running ? "run" : ""}"></span><b>処理キュー</b>` +
      (running ? `実行中：${esc(running.title)} <span class="muted">${esc(running.last || "")}</span>` : "実行中の処理はありません") +
      (waiting ? `　／ 待ち ${waiting} 件` : "") + (errs ? `　<span class="err">エラー ${errs} 件</span>` : "") +
      `<span class="spacer"></span><span class="muted">${Q.open ? "閉じる ▼" : "一覧 ▲"}</span>`;
    $("#qlist").innerHTML = jobs.length ? jobs.map(j => `<div class="j"><span>${esc(j.started || j.created)}</span>
      <span class="${j.status === "error" ? "err" : ""}">${{queued: "待ち", running: "実行中", done: "完了", error: "エラー"}[j.status]}</span>
      <span>${esc(j.title)}${j.error ? ` — <span class="err">${esc(j.error)}</span>` : ""}</span></div>`).join("") : '<div class="muted">まだ処理はありません。</div>';
    let changed = false;
    for (const j of jobs) {
      if (Q.seen[j.id] && Q.seen[j.id] !== j.status && (j.status === "done" || j.status === "error")) {
        changed = true;
        toast((j.status === "done" ? "完了：" : "エラー：") + j.title + (j.error ? " — " + j.error : ""));
      }
      Q.seen[j.id] = j.status;
    }
    if (changed) Q.listeners.forEach(f => f());
  } catch (e) { /* サーバー停止中など */ }
}
$("#qline").addEventListener("click", () => { Q.open = !Q.open; $("#qlist").hidden = !Q.open; pollQueue(); });
setInterval(pollQueue, 2000); pollQueue();
function onJobsDone(fn) { Q.listeners.push(fn); return () => Q.listeners = Q.listeners.filter(f => f !== fn); }

// ------------------------------------------------------------ ダイアログ（除外の理由など）
function dialog(html, onOk) {
  const back = document.createElement("div");
  back.className = "dialog-back";
  back.innerHTML = `<div class="dialog">${html}<div class="row"><button data-x="cancel">やめる</button><button class="primary" data-x="ok">決定</button></div></div>`;
  document.body.appendChild(back);
  const close = () => back.remove();
  back.addEventListener("click", async e => {
    if (e.target === back || e.target.dataset.x === "cancel") close();
    if (e.target.dataset.x === "ok") { if (await onOk(back) !== false) close(); }
  });
  return back;
}
function excludeDialog(items, presets, after) {
  dialog(`<h2>除外する（${items.length}件）</h2><div class="muted">元のデータは消しません。「③ 除外済み」から元に戻せます。</div>
    <div class="row"><label>理由 <select id="exPreset">${presets.map(p => `<option>${esc(p)}</option>`).join("")}</select></label></div>
    <textarea id="exReason" placeholder="理由のメモ（「その他」のときは必須）"></textarea>`, async back => {
    const preset = $("#exPreset", back).value, reason = $("#exReason", back).value.trim();
    if (preset === "その他" && !reason) { toast("「その他」のときは理由を書いてください。"); return false; }
    const r = await run(() => api("/api/exclude", {items, preset, reason}));
    if (!r) return false;
    toast(`${r.excluded} 件を除外しました。`); after && after();
  });
}

// ------------------------------------------------------------ ① 録画一覧
const LS = {filter: "要対応", sort: "date", q: "", sel: new Set()};
const STAGE_NEXT = {"未取り込み": "取り込む", "文字起こし前": "文字起こし", "文字起こし済み": "候補を出す", "候補あり": "候補を選ぶ", "動画作成済み": "開く"};
async function List(q) {
  if (q.f) LS.filter = q.f;
  const v = $("#view");
  let data, results = {};
  const load = async () => { data = await api("/api/meetings"); };
  await run(load);
  if (!data) return;
  const presets = ["雑談のみ", "機密が多い", "音声不良", "社外の方がいる", "その他"];
  const counts = ms => ({
    "要対応": ms.filter(m => m.stage === "未取り込み" || m.stage === "候補あり").length,
    "未取り込み": ms.filter(m => m.stage === "未取り込み").length,
    "文字起こし済み": ms.filter(m => m.stage === "文字起こし済み").length,
    "候補あり": ms.filter(m => m.stage === "候補あり").length,
    "動画作成済み": ms.filter(m => m.stage === "動画作成済み").length,
    "要確認あり": ms.filter(m => m.flagged > 0).length,
    "すべて": ms.length,
  });
  const match = m => {
    const f = LS.filter;
    if (f === "要対応" && !(m.stage === "未取り込み" || m.stage === "候補あり")) return false;
    if (["未取り込み", "文字起こし済み", "候補あり", "動画作成済み"].includes(f) && m.stage !== f) return false;
    if (f === "要確認あり" && !(m.flagged > 0)) return false;
    if (LS.q) return (m.name && results[m.name]) || m.title.toLowerCase().includes(LS.q.toLowerCase());
    return true;
  };
  const sorters = {
    date: (a, b) => (b.created || "").localeCompare(a.created || ""),
    score: (a, b) => (b.score || 0) - (a.score || 0) || (b.created || "").localeCompare(a.created || ""),
    unmade: (a, b) => (b.unmade || 0) - (a.unmade || 0) || (b.created || "").localeCompare(a.created || ""),
  };
  const key = m => m.name || "drive:" + m.file_id;
  function hl(text) {
    if (!LS.q) return esc(text);
    const i = text.toLowerCase().indexOf(LS.q.toLowerCase());
    if (i < 0) return esc(text);
    return esc(text.slice(Math.max(0, i - 30), i)) + "<mark>" + esc(text.slice(i, i + LS.q.length)) + "</mark>" + esc(text.slice(i + LS.q.length, i + LS.q.length + 40));
  }
  function draw() {
    const c = counts(data.meetings);
    const rows = data.meetings.filter(match).sort(sorters[LS.sort]);
    const selNot = [...LS.sel].filter(k => k.startsWith("drive:"));
    v.innerHTML = `<h1>① 録画一覧</h1>
      <div class="badges">${Object.entries(c).map(([k, n]) => `<button data-act="filter" data-f="${k}" class="${LS.filter === k ? "on" : ""}">${k}<b>${n}</b></button>`).join("")}</div>
      <div class="toolbar">
        <input type="search" id="q" placeholder="会議名・発言の本文を検索" value="${esc(LS.q)}">
        <label class="muted">並び順 <select id="sort">
          <option value="date" ${LS.sort === "date" ? "selected" : ""}>日時</option>
          <option value="score" ${LS.sort === "score" ? "selected" : ""}>おすすめ度</option>
          <option value="unmade" ${LS.sort === "unmade" ? "selected" : ""}>未作成が多い順</option></select></label>
        <span class="spacer"></span>
        <button data-act="bulk-import" ${selNot.length ? "" : "disabled"}>取り込み＋文字起こし（${selNot.length}）</button>
        <button data-act="bulk-exclude" class="danger" ${LS.sel.size ? "" : "disabled"}>除外（${LS.sel.size}）</button>
        <button data-act="drive">Drive を確認</button>
        <span class="muted">${data.drive_checked ? "Drive 確認：" + day(data.drive_checked) : "Drive 未確認"}${data.excluded_count ? `・除外済み ${data.excluded_count} 件` : ""}</span>
      </div>
      ${rows.length ? `<table><thead><tr><th><input type="checkbox" data-act="selall"></th><th>状態</th><th>会議名・日時・長さ</th><th>話者</th>
        <th>候補／作成</th><th>要確認</th><th>次の操作</th></tr></thead><tbody>
        ${rows.map(m => {
          const r = m.name && results[m.name], k = key(m);
          const next = m.stage === "動画作成済み" && m.pending_review ? "動画を確認" : STAGE_NEXT[m.stage];
          return `<tr class="mrow ${r && r.hits.length ? "withhit" : ""}"><td><input type="checkbox" data-act="sel" data-k="${esc(k)}" ${LS.sel.has(k) ? "checked" : ""}></td>
            <td>${pill(m.stage)}</td>
            <td><div class="${m.name ? "title-link" : ""}" data-act="open" data-name="${esc(m.name)}">${esc(m.title)}</div>
              <div class="muted">${day(m.created)}${m.minutes != null ? "・" + m.minutes + "分" : ""}</div></td>
            <td class="num">${m.speakers ?? "—"}</td>
            <td class="num">${m.imported ? `${m.points}／${m.clips}` : "—"}</td>
            <td class="num">${m.flagged ? `<span class="flag">${m.flagged}</span>` : "0"}</td>
            <td><button class="${next === "開く" ? "" : "primary"}" data-act="next" data-k="${esc(k)}">${esc(next)}</button></td></tr>
            ${r && r.hits.length ? `<tr class="hit"><td></td><td colspan="6">${r.hits.slice(0, 1).map(h =>
              `<span class="hitline" data-act="hit" data-name="${esc(m.name)}" data-t="${h.s}">${ts(h.s)}　${hl(h.t)}</span>`).join("")}
              ${r.count > 1 ? `<span class="muted">　ほか ${r.count - 1} 件</span>` : ""}</td></tr>` : ""}`;
        }).join("")}</tbody></table>`
        : `<div class="empty">${LS.q ? "見つかりませんでした。" : "この状態の録画はありません。"}上のバッジで「すべて」を選ぶと全件が出ます。</div>`}`;
    const qi = $("#q");
    qi.addEventListener("input", () => { clearTimeout(qi._t); qi._t = setTimeout(async () => {
      LS.q = qi.value.trim(); results = LS.q ? (await run(() => api("/api/search?q=" + encodeURIComponent(LS.q))) || {}).results || {} : {};
      const pos = qi.selectionStart; draw(); const n = $("#q"); n.focus(); n.setSelectionRange(pos, pos);
    }, 300); });
    $("#sort").addEventListener("change", e => { LS.sort = e.target.value; draw(); });
  }
  v.onclick = async e => {
    const el = e.target.closest("[data-act]"); if (!el) return;
    const act = el.dataset.act;
    const byKey = k => data.meetings.find(m => key(m) === k);
    if (act === "filter") { LS.filter = el.dataset.f; draw(); }
    if (act === "sel") { el.checked ? LS.sel.add(el.dataset.k) : LS.sel.delete(el.dataset.k); draw(); }
    if (act === "selall") { const rows = data.meetings.filter(match); el.checked ? rows.forEach(m => LS.sel.add(key(m))) : LS.sel.clear(); draw(); }
    if (act === "open" && el.dataset.name) location.hash = "#/m/" + encodeURIComponent(el.dataset.name);
    if (act === "hit") location.hash = `#/m/${encodeURIComponent(el.dataset.name)}?t=${el.dataset.t}`;
    if (act === "drive") { const j = await run(() => api("/api/drive", {days: 30})); j && toast("Drive の録画一覧を確認しています。処理キューを見てください。"); }
    if (act === "bulk-import") {
      const ids = [...LS.sel].filter(k => k.startsWith("drive:")).map(k => k.slice(6));
      const r = await run(() => api("/api/import", {file_ids: ids}));
      if (r) { toast(`${ids.length} 件の取り込み＋文字起こしをキューに入れました。`); ids.forEach(i => LS.sel.delete("drive:" + i)); draw(); }
    }
    if (act === "bulk-exclude") {
      const items = [...LS.sel].map(byKey).filter(Boolean).map(m => ({name: m.name, file_id: m.name ? "" : m.file_id, title: m.title}));
      excludeDialog(items, presets, async () => { LS.sel.clear(); await run(load); draw(); });
    }
    if (act === "next") {
      const m = byKey(el.dataset.k); if (!m) return;
      if (m.stage === "未取り込み") { const r = await run(() => api("/api/import", {file_id: m.file_id})); r && toast("取り込み＋文字起こしをキューに入れました。"); }
      else if (m.stage === "文字起こし前") { const r = await run(() => api("/api/transcribe", {name: m.name})); r && toast("文字起こしをキューに入れました。"); }
      else if (m.stage === "文字起こし済み") { const r = await run(() => api("/api/points", {name: m.name})); r && toast("候補の抽出をキューに入れました。"); }
      else if (m.stage === "動画作成済み" && m.pending_review) location.hash = "#/clips?name=" + encodeURIComponent(m.name);
      else location.hash = "#/m/" + encodeURIComponent(m.name);
    }
  };
  draw();
  R.cleanup = onJobsDone(async () => { await run(load); if (location.hash.slice(1, 3) !== "/m") draw(); });
}

// ------------------------------------------------------------ 録画ワークスペース
async function Workspace(name, q) {
  const v = $("#view");
  let M;
  const load = async () => { M = await api("/api/meeting/" + encodeURIComponent(name)); };
  await run(load);
  if (!M) { v.innerHTML = '<div class="empty">会議が見つかりません。</div>'; return; }
  const W = {tab: q.tab || "points", sel: new Set(), adj: {}, mode: {}, confirm: {}, focus: null, follow: true, spk: null, find: "",
             anchor: null, range: null, loop: null, upload: true};
  if (q.p) { W.focus = q.p; W.sel.add(q.p); }
  const rows = () => (M.transcript || {rows: []}).rows;
  const P = id => M.points.find(p => p.id === id);
  const range = p => [p.start + (W.adj[p.id]?.[0] || 0), p.end + (W.adj[p.id]?.[1] || 0)];
  const flaggedNeedsConfirm = p => p.status === "needs_review" && !p.confirmed_at;

  v.innerHTML = `<div class="ws-head"><button data-act="back">← 一覧</button><h1>${esc(M.title)}</h1>
      <span class="muted">${day(M.created)}</span>${pill(M.summary.stage)}${M.summary.flagged ? pill("要確認 " + M.summary.flagged, "要確認") : ""}
      <span class="spacer"></span>
      ${M.folder_url ? `<a href="${esc(M.folder_url)}" target="_blank" rel="noopener">Drive のフォルダ</a>` : ""}
      <button data-act="retranscribe">文字起こしをやり直す</button><button data-act="repoints">候補を出し直す</button>
      <button class="danger" data-act="exclude">この会議を除外</button></div>
    <div class="ws">
      <div class="pane player"><video id="vid" src="/media/${encodeURIComponent(name)}/source.mp4" preload="metadata" controls></video>
        <div class="timeline" id="tl"></div>
        <div class="ctrls">
          <button data-act="rate" data-r="1" class="on">1倍</button><button data-act="rate" data-r="1.5">1.5倍</button><button data-act="rate" data-r="2">2倍</button>
          <button data-act="skip" data-s="-5">−5秒</button><button data-act="skip" data-s="-2">−2秒</button>
          <button data-act="skip" data-s="2">+2秒</button><button data-act="skip" data-s="5">+5秒</button>
          <button data-act="loop" id="loopBtn">区間ループ</button></div>
        <div class="keys"><kbd>Space</kbd> 再生・停止　<kbd>J</kbd>/<kbd>K</kbd> 前／次の候補　<kbd>←</kbd>/<kbd>→</kbd> ±2秒</div>
      </div>
      <div class="pane"><div class="tr-tools">
          <input type="search" id="find" placeholder="文字起こしを検索">
          <span id="spks"></span>
          <button data-act="follow" id="followBtn" class="on">追従 ON</button>
          <button data-act="mkpoint" id="mkBtn" disabled>この範囲で候補を作る</button></div>
        <div class="muted" id="rangeInfo">発言を押すとその時刻から再生します。Shift＋クリックで範囲を選べます。</div>
        <div class="tr" id="tr"></div></div>
      <div class="pane"><div class="tabs"><button data-act="tab" data-t="points">AI候補（${M.points.length}）</button>
          <button data-act="tab" data-t="clips">作成済み動画（${Object.values(M.clips).filter(c => c.rendered).length}）</button></div>
        <div id="side2"></div></div>
    </div>`;
  const vid = $("#vid"), tl = $("#tl"), tr = $("#tr");

  // ---- 文字起こし
  const spkNames = (M.transcript || {}).speakers || [];
  function drawSpk() {
    $("#spks").innerHTML = spkNames.map((s, i) => `<button class="chip spk-f ${W.spk === i ? "on" : ""}" data-act="spk" data-i="${i}"><span class="spk spk${i % 8}">${esc(s)}</span></button>`).join("");
  }
  const sensHtml = (text, hits) => {
    // 機密の語は一度にまとめて置き換える（置き換えた後の title などを二重に置き換えないため）
    const reEsc = s => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const label = {};
    for (const h of hits || []) {
      const [lb, terms] = h.split(": ");
      for (const t of (terms || "").split("、").filter(Boolean)) if (!label[t]) label[t] = lb;
    }
    const terms = Object.keys(label).sort((a, b) => b.length - a.length);
    let out = esc(text);
    if (terms.length) {
      const re = new RegExp(terms.map(t => reEsc(esc(t))).join("|"), "g");
      const byEsc = Object.fromEntries(terms.map(t => [esc(t), label[t]]));
      out = out.replace(re, m => `<span class="sens" title="要確認：${esc(byEsc[m])}">${m}</span>`);
    }
    if (W.find) {
      const f = esc(W.find);
      out = out.replace(new RegExp(f.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "(?![^<]*>)", "gi"), m => `<mark>${m}</mark>`);
    }
    return out;
  };
  function drawTranscript() {
    if (!M.transcript) { tr.innerHTML = `<div class="empty">まだ文字起こしがありません。</div>`; return; }
    const selP = W.focus && P(W.focus);
    const [ps, pe] = selP ? range(selP) : [-1, -1];
    const fl = W.find.toLowerCase();
    tr.innerHTML = rows().map((r, idx) => {
      if (W.spk != null && r.k !== W.spk) return "";
      if (fl && !r.t.toLowerCase().includes(fl)) return "";
      const inR = W.range && idx >= W.range[0] && idx <= W.range[1];
      const inP = r.e >= ps && r.s <= pe;
      return `<div class="utt ${inR ? "rsel" : ""} ${inP ? "inpoint" : ""}" data-idx="${idx}"><span class="t">${ts(r.s)}</span>
        <span><span class="spk spk${r.k % 8}">${esc(spkNames[r.k] || "")}</span></span><span>${sensHtml(r.t, r.h)}</span></div>`;
    }).join("") || `<div class="empty">該当する発言はありません。</div>`;
    W.lastNow = null;
  }
  tr.addEventListener("click", e => {
    const u = e.target.closest(".utt"); if (!u) return;
    const idx = +u.dataset.idx;
    if (e.shiftKey && W.anchor != null) {
      W.range = [Math.min(W.anchor, idx), Math.max(W.anchor, idx)];
      const a = rows()[W.range[0]], b = rows()[W.range[1]];
      $("#rangeInfo").textContent = `選んだ範囲：${ts(a.s)}〜${ts(b.e)}（${sec(b.e - a.s)}）`;
      $("#mkBtn").disabled = b.e - a.s < 3;
      drawTranscript();
    } else {
      W.anchor = idx; W.range = null; $("#mkBtn").disabled = true;
      $("#rangeInfo").textContent = "Shift＋クリックで範囲の終わりを選ぶと、候補を作れます。";
      vid.currentTime = rows()[idx].s; vid.play().catch(() => {});
      $$(".utt.rsel", tr).forEach(x => x.classList.remove("rsel"));
    }
  });
  $("#find").addEventListener("input", e => { clearTimeout(W._ft); W._ft = setTimeout(() => { W.find = e.target.value.trim(); drawTranscript(); }, 250); });
  // 再生中の発言を追いかける（二分探索）
  function nowIndex(t) {
    const rs = rows(); let lo = 0, hi = rs.length - 1, ans = -1;
    while (lo <= hi) { const mid = (lo + hi) >> 1; if (rs[mid].s <= t) { ans = mid; lo = mid + 1; } else hi = mid - 1; }
    return ans;
  }
  vid.addEventListener("timeupdate", () => {
    const t = vid.currentTime;
    if (W.loop && t >= W.loop[1]) vid.currentTime = W.loop[0];
    $(".head", tl) && ($(".head", tl).style.left = (100 * t / dur()) + "%");
    const i = nowIndex(t);
    if (i === W.lastNow) return;
    W.lastNow = i;
    $$(".utt.now", tr).forEach(x => x.classList.remove("now"));
    const el = tr.querySelector(`.utt[data-idx="${i}"]`);
    if (el) { el.classList.add("now"); if (W.follow) {
      const r = el.getBoundingClientRect(), b = tr.getBoundingClientRect();
      if (r.top < b.top || r.bottom > b.bottom) el.scrollIntoView({block: "center"});
    } }
  });

  // ---- タイムライン（候補の帯・要確認のピン）
  const dur = () => vid.duration || (M.transcript || {}).duration || 1;
  function drawTimeline() {
    tl.innerHTML = "";
    const D = dur();
    for (const p of M.points) {
      const [s, e] = range(p);
      const b = document.createElement("div");
      b.className = "band" + (M.clips[p.id]?.rendered ? " made" : "") + (W.focus === p.id ? " sel" : "");
      b.style.left = (100 * s / D) + "%"; b.style.width = Math.max(0.4, 100 * (e - s) / D) + "%";
      b.title = `${p.id} ${p.title}（${ts(s)}〜${ts(e)}）`; b.dataset.pid = p.id;
      tl.appendChild(b);
      for (const d of p.detections || []) {
        if (d.t == null) continue;
        const pin = document.createElement("div"); pin.className = "pin";
        pin.style.left = (100 * d.t / D) + "%"; pin.title = `要確認：${d.kind}（${d.terms}）${ts(d.t)}`;
        tl.appendChild(pin);
      }
    }
    const h = document.createElement("div"); h.className = "head"; tl.appendChild(h);
  }
  vid.addEventListener("loadedmetadata", () => { drawTimeline(); if (q.t) { vid.currentTime = +q.t; } });
  tl.addEventListener("click", e => {
    const band = e.target.closest(".band");
    if (band) return focusPoint(band.dataset.pid, true);
    const r = tl.getBoundingClientRect(); vid.currentTime = dur() * (e.clientX - r.left) / r.width;
  });

  // ---- 右側：AI候補／作成済み動画
  function detHtml(p) {
    const [s, e] = range(p);
    const dets = p.detections || [];
    const ign = (p.sensitive || {}).ignored_notes || [];
    const ignHtml = ign.length ? `<div class="muted">社内の人名だけのため要確認から外した指摘：${ign.map(esc).join("／")}</div>` : "";
    if (!dets.length) return ignHtml;
    return `<div class="dets"><b>要確認の検出</b>（${Object.entries(p.counts || {}).map(([k, n]) => `${esc(k)}${n}`).join("、")}）
      ${dets.map(d => { const out = d.t != null && (d.t < s || d.t > e);
        return `<div class="${out ? "avoided" : ""}">${d.t != null ? ts(d.t) + "　" : ""}${esc(d.kind)}：${esc(d.terms)}${out ? '<span class="avoid-tag">回避済み</span>' : ""}</div>`; }).join("")}
      ${p.confirmed_at ? `<div class="muted">人の確認：${day(p.confirmed_at)}</div>` : ""}${ignHtml}</div>`;
  }
  function adjRow(p, k, label) {
    const val = (k === 0 ? p.start : p.end) + (W.adj[p.id]?.[k] || 0);
    return `<span>${label}</span><button data-act="adj" data-p="${p.id}" data-k="${k}" data-d="-1">−1</button><button data-act="adj" data-p="${p.id}" data-k="${k}" data-d="-0.5">−.5</button>
      <input type="number" step="0.1" data-act="adjnum" data-p="${p.id}" data-k="${k}" value="${val.toFixed(1)}"><button data-act="adj" data-p="${p.id}" data-k="${k}" data-d="0.5">+.5</button><button data-act="adj" data-p="${p.id}" data-k="${k}" data-d="1">+1</button>`;
  }
  function drawSide() {
    $$(".tabs button", v).forEach(b => b.classList.toggle("on", b.dataset.t === W.tab));
    const box = $("#side2");
    if (W.tab === "clips") {
      const cs = Object.values(M.clips).filter(c => c.rendered);
      box.innerHTML = cs.length ? `<div class="cards">${cs.map(c => `<div class="card"><div class="row"><h3>${esc(c.title)}</h3><span class="spacer"></span>${pill(c.review.state)}</div>
        <div class="meta">${esc(c.id)}・${sec(c.seconds)} → ${sec(c.cut_seconds)}・${c.cut_mode === "standard" ? "軽いカット" : "徹底カット"}</div>
        <div class="row"><button data-act="review" data-c="${c.id}">確認する</button><button data-act="srcplay" data-c="${c.id}">元の区間を再生</button>
        ${c.drive ? `<a href="${esc(c.drive)}" target="_blank" rel="noopener">Drive</a>` : ""}</div></div>`).join("")}</div>`
        : `<div class="empty">まだ動画はありません。</div>`;
      return;
    }
    if (!M.points.length) {
      box.innerHTML = `<div class="empty">まだ候補がありません。<br><br><button class="primary" data-act="repoints">候補を出す</button></div>`; return;
    }
    const n = W.sel.size, need = [...W.sel].map(P).filter(p => p && flaggedNeedsConfirm(p) && !W.confirm[p.id]);
    box.innerHTML = `<div class="cards" id="cards">${M.points.map(p => {
      const [s, e] = range(p), made = M.clips[p.id]?.rendered;
      const status = p.status === "needs_review" ? (p.confirmed_at ? pill("確認済み") : pill("要確認")) : pill("指摘なし", "未取り込み");
      return `<div class="card ${W.sel.has(p.id) ? "sel" : ""} ${W.focus === p.id ? "focus" : ""}" data-pid="${p.id}">
        <div class="row"><input type="checkbox" data-act="pick" data-p="${p.id}" ${W.sel.has(p.id) ? "checked" : ""}>
          <h3 data-act="focus" data-p="${p.id}">${esc(p.title)}</h3><span class="spacer"></span>${status}</div>
        <div class="sum">${esc(p.summary || p.reason || "")}</div>
        <div class="meta">${esc(p.id)}・${ts(s)}〜${ts(e)}（${sec(e - s)}）・おすすめ度 ${p.score ?? "—"}${made ? "・<b>作成済み</b>" : ""}</div>
        <div class="adj">${adjRow(p, 0, "開始")}${adjRow(p, 1, "終了")}</div>
        <div class="row"><button data-act="play" data-p="${p.id}">▶ 区間を再生</button>
          <select data-act="mode" data-p="${p.id}"><option value="aggressive" ${W.mode[p.id] !== "standard" ? "selected" : ""}>徹底カット</option>
          <option value="standard" ${W.mode[p.id] === "standard" ? "selected" : ""}>軽いカット</option></select></div>
        ${detHtml(p)}
        ${flaggedNeedsConfirm(p) ? `<label class="confirm"><input type="checkbox" data-act="confirm" data-p="${p.id}" ${W.confirm[p.id] ? "checked" : ""}> 機密箇所を確認した（作成に必須）</label>` : ""}
        ${made ? `<div class="madebox">作成済み：${sec(M.clips[p.id].cut_seconds)}・${esc(M.clips[p.id].review.state)}</div>` : ""}
      </div>`; }).join("")}</div>
      <div class="sticky-foot"><div class="row"><label class="muted"><input type="checkbox" id="upl" ${W.upload ? "checked" : ""}> 作成後に Drive（01_確認待ち）へ格納</label></div>
        ${need.length ? `<div class="confirm">要確認の候補は「機密箇所を確認した」にチェックしてください（${need.map(p => p.id).join("・")}）</div>` : ""}
        <button class="primary" data-act="render" ${n && !need.length ? "" : "disabled"}>選択した ${n} 件を作成</button></div>`;
    $("#upl").addEventListener("change", e => W.upload = e.target.checked);
    if (W.focus) { const c = box.querySelector(`.card[data-pid="${W.focus}"]`); c && c.scrollIntoView({block: "nearest"}); }
  }
  function focusPoint(pid, play) {
    const p = P(pid); if (!p) return;
    W.focus = pid; W.tab = "points";
    const [s, e] = range(p);
    if (W.loop) W.loop = [s, e];
    vid.currentTime = s; if (play) vid.play().catch(() => {});
    drawSide(); drawTimeline(); drawTranscript();
  }
  function redraw() { drawSpk(); drawTranscript(); drawTimeline(); drawSide(); }

  v.onclick = async e => {
    const el = e.target.closest("[data-act]"); if (!el) return;
    const a = el.dataset.act, pid = el.dataset.p;
    if (a === "back") location.hash = "#/";
    if (a === "rate") { vid.playbackRate = +el.dataset.r; $$('[data-act="rate"]', v).forEach(b => b.classList.toggle("on", b === el)); }
    if (a === "skip") vid.currentTime = Math.max(0, vid.currentTime + +el.dataset.s);
    if (a === "loop") {
      const p = W.focus && P(W.focus);
      W.loop = W.loop ? null : (p ? range(p) : W.range ? [rows()[W.range[0]].s, rows()[W.range[1]].e] : null);
      if (!W.loop && !el.classList.contains("on")) toast("先に候補か範囲を選んでください。");
      el.classList.toggle("on", !!W.loop);
      if (W.loop) vid.currentTime = W.loop[0];
    }
    if (a === "follow") { W.follow = !W.follow; el.classList.toggle("on", W.follow); el.textContent = W.follow ? "追従 ON" : "追従 OFF"; }
    if (a === "spk") { const i = +el.dataset.i; W.spk = W.spk === i ? null : i; drawSpk(); drawTranscript(); }
    if (a === "tab") { W.tab = el.dataset.t; drawSide(); }
    if (a === "pick") { el.checked ? W.sel.add(pid) : W.sel.delete(pid); drawSide(); }
    if (a === "focus") focusPoint(pid, false);
    if (a === "play") focusPoint(pid, true);
    if (a === "confirm") { W.confirm[pid] = el.checked; drawSide(); }
    if (a === "adj") {
      const k = +el.dataset.k; W.adj[pid] = W.adj[pid] || [0, 0];
      W.adj[pid][k] = Math.max(-30, Math.min(30, Math.round((W.adj[pid][k] + +el.dataset.d) * 10) / 10));
      W.focus = pid; drawSide(); drawTimeline();
    }
    if (a === "mkpoint" && W.range) {
      const s = rows()[W.range[0]].s, en = rows()[W.range[1]].e;
      dialog(`<h2>この範囲で候補を作る</h2><div class="muted">${ts(s)}〜${ts(en)}（${sec(en - s)}）</div>
        <input type="text" id="ptitle" placeholder="見出し（空欄なら発言の先頭から）" maxlength="20">`, async back => {
        const r = await run(() => api("/api/point_add", {name, start: s, end: en, title: $("#ptitle", back).value}));
        if (!r) return false;
        toast(`候補 ${r.point.id} を足しました。`); await run(load); W.range = null; W.focus = r.point.id; W.sel.add(r.point.id); redraw();
      });
    }
    if (a === "render") {
      const groups = {};
      for (const id of W.sel) {
        const p = P(id); const m = W.mode[id] || "aggressive";
        (groups[m] = groups[m] || []).push({id, start_adj: W.adj[id]?.[0] || 0, end_adj: W.adj[id]?.[1] || 0, confirmed: !!W.confirm[id]});
      }
      for (const [mode, items] of Object.entries(groups)) {
        const r = await run(() => api("/api/render", {name, items, mode, upload: W.upload}));
        if (!r) return;
      }
      toast(`${W.sel.size} 件の作成をキューに入れました。進み具合は画面下の処理キューで見られます。`);
      W.sel.clear(); await run(load); drawSide();
    }
    if (a === "review") location.hash = `#/c/${encodeURIComponent(name)}/${el.dataset.c}`;
    if (a === "srcplay") { const c = M.clips[el.dataset.c]; vid.currentTime = c.start; vid.play().catch(() => {}); W.loop = [c.start, c.end]; $("#loopBtn").classList.add("on"); }
    if (a === "retranscribe") dialog(`<h2>文字起こしをやり直す</h2><div class="muted">今の文字起こしは transcript.json.bak-日時 として残します。費用がかかります（1時間で約200円）。</div>`,
      async () => { const r = await run(() => api("/api/transcribe", {name})); r && toast("文字起こしをキューに入れました。"); });
    if (a === "repoints") dialog(`<h2>候補を出し直す</h2><div class="muted">今の候補一覧を新しい候補で置き換えます（作成済みの動画は残ります）。Claude の費用が少しかかります。</div>`,
      async () => { const r = await run(() => api("/api/points", {name, force: true})); r && toast("候補の抽出をキューに入れました。"); });
    if (a === "exclude") excludeDialog([{name, title: M.title}], M.presets, () => location.hash = "#/");
  };
  v.onchange = e => {
    const el = e.target;
    if (el.dataset.act === "mode") W.mode[el.dataset.p] = el.value;
    if (el.dataset.act === "adjnum") {
      const p = P(el.dataset.p), k = +el.dataset.k, base = k === 0 ? p.start : p.end;
      const val = parseFloat(el.value);
      if (!isNaN(val)) { W.adj[p.id] = W.adj[p.id] || [0, 0]; W.adj[p.id][k] = Math.max(-30, Math.min(30, Math.round((val - base) * 10) / 10)); }
      W.focus = p.id; drawSide(); drawTimeline();
    }
  };
  R.keys = e => {
    if (e.code === "Space") { e.preventDefault(); vid.paused ? vid.play().catch(() => {}) : vid.pause(); }
    if (e.key === "ArrowLeft") { e.preventDefault(); vid.currentTime = Math.max(0, vid.currentTime - 2); }
    if (e.key === "ArrowRight") { e.preventDefault(); vid.currentTime += 2; }
    if (e.key === "j" || e.key === "k") {
      if (!M.points.length) return;
      const i = M.points.findIndex(p => p.id === W.focus);
      const n = e.key === "k" ? Math.min(M.points.length - 1, i + 1) : Math.max(0, i < 0 ? 0 : i - 1);
      focusPoint(M.points[n].id, false);
    }
  };
  R.cleanup = onJobsDone(async () => { const before = JSON.stringify([M.points.length, Object.keys(M.clips)]); await run(load);
    if (JSON.stringify([M.points.length, Object.keys(M.clips)]) !== before || true) { drawSide(); drawTimeline(); } });
  redraw();
  if (q.t) { const t = +q.t; const i = nowIndex(t); const el = tr.querySelector(`.utt[data-idx="${i}"]`); el && el.scrollIntoView({block: "center"}); }
}

// ------------------------------------------------------------ ② 作成した動画
// 元の録画の日時の順（既定は新しい順）。同じ会議の中は元の録画での時刻順
function sortClips(arr, order) {
  const dir = order === "old" ? 1 : -1;
  return arr.slice().sort((a, b) => {
    const ra = a.recorded || a.created || "", rb = b.recorded || b.created || "";
    if (ra !== rb) return (ra < rb ? -1 : 1) * dir;
    if (a.name !== b.name) return a.name < b.name ? -1 : 1;
    return (a.start - b.start) || (a.id < b.id ? -1 : 1);
  });
}
const clipFilter = (clips, q) => sortClips(clips.filter(c => ((q.state || "確認待ち") === "すべて" || c.review.state === (q.state || "確認待ち"))
  && (!q.name || c.name === q.name)), q.order);

async function Clips(q) {
  const v = $("#view");
  const data = await run(() => api("/api/clips"));
  if (!data) return;
  const state = q.state || "確認待ち";
  const list = clipFilter(data.clips, q);
  const cnt = s => data.clips.filter(c => (s === "すべて" || c.review.state === s) && (!q.name || c.name === q.name)).length;
  let html = "", last = null;
  for (const c of list) {
    if (c.name !== last) { if (last !== null) html += "</div>";
      html += `<h2 class="mhead">${esc(c.label)}</h2><div class="grid">`; last = c.name; }
    html += `<div class="vcard" data-act="open" data-n="${esc(c.name)}" data-c="${c.id}">
      <img loading="lazy" alt="" src="/media/${encodeURIComponent(c.name)}/thumb/${c.id}.jpg?v=${Math.round(c.mtime)}">
      <div class="b">${pill(c.review.state)} ${c.status === "needs_review" ? pill("要確認") : ""}<b>${esc(c.title)}</b>
      <div class="muted">${esc(c.label)}<br>${sec(c.cut_seconds)}・${esc(c.id)}</div></div></div>`;
  }
  if (last !== null) html += "</div>";
  v.innerHTML = `<h1>② 作成した動画（公開前チェック）</h1>
    <div class="badges">${["確認待ち", "要修正", "公開OK", "すべて"].map(s => `<button data-act="st" data-s="${s}" class="${s === state ? "on" : ""}">${s}<b>${cnt(s)}</b></button>`).join("")}
    ${q.name ? `<button data-act="allm">会議の絞り込みを外す</button>` : ""}
    <span class="spacer"></span>
    <button data-act="order">${q.order === "old" ? "録画の古い順" : "録画の新しい順"} ⇅</button>
    ${list.length ? `<button class="primary" data-act="feed">▶ 連続再生（${list.length}本）</button>` : ""}</div>
    ${list.length ? html : `<div class="empty">この状態の動画はありません。</div>`}`;
  v.onclick = e => {
    const el = e.target.closest("[data-act]"); if (!el) return;
    const qs = new URLSearchParams(q);
    if (el.dataset.act === "st") { qs.set("state", el.dataset.s); location.hash = "#/clips?" + qs; }
    if (el.dataset.act === "allm") { qs.delete("name"); location.hash = "#/clips?" + qs; }
    if (el.dataset.act === "order") { qs.set("order", q.order === "old" ? "new" : "old"); location.hash = "#/clips?" + qs; }
    if (el.dataset.act === "feed") { qs.set("state", state); location.hash = "#/feed?" + qs; }
    if (el.dataset.act === "open") location.hash = `#/c/${encodeURIComponent(el.dataset.n)}/${el.dataset.c}`;
  };
  R.cleanup = onJobsDone(() => {});
}

// 公開前チェック：用途（社内用＝最低限／社外公開用）ごとの項目
const useSel = (uses, use, attrs = "") => `<select class="use" ${attrs}>${uses.map(u => `<option ${u === use ? "selected" : ""}>${esc(u)}</option>`).join("")}</select>`;
const checkBoxes = (keys, checks, attrs = "") => keys.map(k => `<label><input type="checkbox" ${attrs} data-k="${esc(k)}" ${checks?.[k] ? "checked" : ""}> ${esc(k)}</label>`).join("");

// ------------------------------------------------------------ ② 連続再生（ショート動画アプリのように1本ずつ）
async function Feed(q) {
  const v = $("#view");
  const data = await run(() => api("/api/clips"));
  if (!data) return;
  const list = clipFilter(data.clips, q);
  const back = () => { const qs = new URLSearchParams(q); qs.delete("i"); location.hash = "#/clips?" + qs; };
  if (!list.length) { v.innerHTML = '<div class="empty">この状態の動画はありません。</div>'; return; }
  const F = {i: Math.min(Math.max(0, +q.i || 0), list.length - 1), muted: true};
  const side = (c, i) => `<div class="fside">
      <div class="fmeet"><b>${esc(c.meeting_name)}</b><span>${esc((c.label || "").replace(c.meeting_name, "").replace(/^[｜|\s]+/, ""))}</span></div>
      <div class="ftitle">${esc(c.title)}<span class="muted">${sec(c.cut_seconds)}・${esc(c.id)}</span></div>
      <div class="fstate" id="fst${i}">${pill(c.review.state)} ${c.status === "needs_review" ? pill("要確認") : ""}</div>
      <div class="fuse">用途 ${useSel(data.uses, c.review.use, `data-i="${i}"`)}</div>
      <div class="checks" id="fck${i}">${checkBoxes(data.checks[c.review.use], c.review.checks, `data-i="${i}"`)}</div>
      <button class="primary" data-act="ok" data-i="${i}">公開OK（A）</button>
      <button class="danger" data-act="fix" data-i="${i}">要修正（R）</button>
      ${c.drive ? `<a href="${esc(c.drive)}" target="_blank" rel="noopener">Drive で開く（D）</a>` : '<span class="muted">Drive 未格納</span>'}
      <a href="#/c/${encodeURIComponent(c.name)}/${c.id}">詳しく見る</a></div>`;
  v.innerHTML = `<div class="feedbar"><button data-act="back">← 動画一覧</button>
      <b id="fpos"></b><span class="muted">${esc(q.state || "確認待ち")}・${q.order === "old" ? "録画の古い順" : "録画の新しい順"}</span>
      <span class="spacer"></span><button data-act="mute" id="fmute">🔇 音声オフ</button>
      <span class="muted keys"><kbd>↑</kbd><kbd>↓</kbd> 前・次　<kbd>Space</kbd> 停止　<kbd>M</kbd> 音声</span></div>
    <div class="feed" id="feed">${list.map((c, i) => `<section class="slide" data-i="${i}">
      <div class="phone"><video playsinline loop muted preload="none" data-src="/media/${encodeURIComponent(c.name)}/clips/${c.id}.mp4?v=${Math.round(c.mtime)}"
          poster="/media/${encodeURIComponent(c.name)}/thumb/${c.id}.jpg?v=${Math.round(c.mtime)}"></video>
</div>
      ${side(c, i)}</section>`).join("")}</div>`;
  const feed = $("#feed"), slides = $$(".slide", feed), vids = slides.map(s => $("video", s));
  const load = i => { const vd = vids[i]; if (vd && !vd.src) vd.src = vd.dataset.src; };
  function activate(i) {
    F.i = i; $("#fpos").textContent = `${i + 1} / ${list.length}`;
    [i - 1, i, i + 1].forEach(load);
    vids.forEach((vd, k) => { if (k === i) { vd.muted = F.muted; vd.currentTime = 0; vd.play().catch(() => {}); } else vd.pause(); });
    const qs = new URLSearchParams(q); qs.set("i", i); history.replaceState(null, "", "#/feed?" + qs);
  }
  const io = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) activate(+e.target.dataset.i); }), {root: feed, threshold: 0.6});
  slides.forEach(s => io.observe(s));
  const go = i => { if (i >= 0 && i < list.length) slides[i].scrollIntoView({behavior: "smooth", block: "start"}); };
  slides[F.i].scrollIntoView({block: "start"}); activate(F.i);
  const checksOf = i => ({...list[i].review.checks, ...Object.fromEntries($$(`.checks input[data-i="${i}"]`, feed).map(x => [x.dataset.k, x.checked]))});
  const useOf = i => $(`select.use[data-i="${i}"]`, feed).value;
  feed.addEventListener("change", e => {
    if (!e.target.matches("select.use")) return;
    const i = +e.target.dataset.i; list[i].review.checks = checksOf(i);
    $("#fck" + i).innerHTML = checkBoxes(data.checks[e.target.value], list[i].review.checks, `data-i="${i}"`);
  });
  async function setState(i, state) {
    const c = list[i], checks = checksOf(i), use = useOf(i);
    if (state === "公開OK" && !data.checks[use].every(k => checks[k])) { toast("チェックリストをすべて確認してください。"); return; }
    const r = await run(() => api("/api/clip_state", {name: c.name, id: c.id, state, checks, use}));
    if (!r) return;
    c.review = {...c.review, state, checks, use};
    $("#fst" + i).innerHTML = `${pill(state)} ${c.status === "needs_review" ? pill("要確認") : ""}`;
    toast(`「${state}」にしました。` + (r.job ? "Drive のフォルダを移動しています。" : ""));
    go(i + 1);
  }
  v.onclick = e => {
    const el = e.target.closest("[data-act]"); if (!el) return;
    const a = el.dataset.act;
    if (a === "back") back();
    if (a === "mute") { F.muted = !F.muted; vids[F.i].muted = F.muted; if (!F.muted) vids[F.i].play().catch(() => {});
      el.textContent = F.muted ? "🔇 音声オフ" : "🔊 音声オン"; }
    if (a === "ok") setState(+el.dataset.i, "公開OK");
    if (a === "fix") setState(+el.dataset.i, "要修正");
  };
  feed.addEventListener("click", e => { if (e.target.tagName === "VIDEO") { const vd = e.target; vd.paused ? vd.play() : vd.pause(); } });
  R.keys = e => {
    if (e.key === "ArrowDown" || e.key === "j") { e.preventDefault(); go(F.i + 1); }
    if (e.key === "ArrowUp" || e.key === "k") { e.preventDefault(); go(F.i - 1); }
    if (e.code === "Space") { e.preventDefault(); const vd = vids[F.i]; vd.paused ? vd.play() : vd.pause(); }
    if (e.key === "m") $("#fmute").click();
    if (e.key === "a") setState(F.i, "公開OK");
    if (e.key === "r") setState(F.i, "要修正");
    if (e.key === "d" && list[F.i].drive) window.open(list[F.i].drive, "_blank", "noopener");
  };
  R.cleanup = () => { io.disconnect(); vids.forEach(vd => { vd.pause(); vd.removeAttribute("src"); vd.load(); }); };
}

async function ClipReview(name, cid) {
  const v = $("#view");
  const [M, all] = await Promise.all([run(() => api("/api/meeting/" + encodeURIComponent(name))), run(() => api("/api/clips"))]);
  if (!M || !M.clips[cid]) { v.innerHTML = '<div class="empty">動画が見つかりません。</div>'; return; }
  const c = M.clips[cid], p = M.points.find(x => x.id === cid);
  const checks = {...c.review.checks};
  const me = all.clips.find(x => x.name === name && x.id === cid) || {};
  const nextClip = () => { const order = sortClips(all.clips, "new"), at = order.findIndex(x => x.name === name && x.id === cid);
    const pend = order.filter((x, k) => x.review.state === "確認待ち" && k !== at);
    return pend.find(x => order.indexOf(x) > at) || pend[0]; };
  let use = c.review.use || M.uses[0];
  const allOk = () => M.checks[use].every(k => checks[k]);
  v.innerHTML = `<div class="ws-head"><button data-act="back">← 動画一覧</button><h1>${esc(c.title)}</h1>${pill(c.review.state)}
      ${c.status === "needs_review" ? pill("要確認") : ""}<span class="mlabel">${esc(me.label || M.title)}</span>
      <span class="spacer"></span><a href="#/feed?state=すべて&name=${encodeURIComponent(name)}">▶ この会議を連続再生</a></div>
    <div class="review">
      <div><video id="cv" src="/media/${encodeURIComponent(name)}/clips/${cid}.mp4?v=${Math.round(c.mtime)}" controls loop autoplay muted></video>
        <div class="keys"><kbd>Space</kbd> 再生・停止　<kbd>A</kbd> 公開OK→次へ　<kbd>R</kbd> 要修正→元の候補へ　<kbd>D</kbd> Drive を開く</div></div>
      <div class="pane">
        <h2>カットの設定</h2><div class="kv">
          <div>カット</div><div>${c.cut_mode === "standard" ? "軽いカット" : "徹底カット"}</div>
          <div>長さ</div><div>${sec(c.seconds)} → ${sec(c.cut_seconds)}</div>
          <div>元の区間</div><div>${ts(c.start)}〜${ts(c.end)}</div>
          <div>相手の反応</div><div>${c.reactions.length ? c.reactions.map(r => `「${esc(r.text)}」${sec(r.seconds)}`).join("、") : esc(c.reaction_note || "なし")}</div>
          ${c.min_seconds_note ? `<div>最低の長さ</div><div>${esc(c.min_seconds_note)}</div>` : ""}
          ${c.cut_note ? `<div>Claude のメモ</div><div>${esc(c.cut_note)}</div>` : ""}</div>
        <h2>使った発言（再生順）</h2>
        ${c.ranges.length ? c.ranges.map(r => `<div class="rng"><span class="k ${r.kind === "reaction" ? "k-reaction" : "k-main"}">${r.kind === "reaction" ? "相手の反応" : "話し手"}</span><span>${esc(r.text)}</span></div>`).join("") : '<div class="muted">（軽いカットのため区間全体）</div>'}
        <h2>動画と元の区間の対応</h2>
        ${c.source_map.map(m => `<div class="rng"><span class="k k-main">${sec(m.out_start)}〜${sec(m.out_end)}</span><span>元の ${ts(m.src_start)}〜${ts(m.src_end)}</span>
          <a href="#/m/${encodeURIComponent(name)}?t=${m.src_start}&p=${cid}">元の発言を見る</a></div>`).join("")}
        <h2>要確認の検出履歴</h2>
        ${(c.sensitive.hits || []).concat(c.sensitive.notes || []).map(h => `<div class="rng"><span class="k k-reaction">検出</span><span>${esc(h)}</span></div>`).join("") || '<div class="muted">検出なし</div>'}
        ${(c.sensitive.ignored_notes || []).map(h => `<div class="rng"><span class="k k-main">対象外</span><span class="muted">${esc(h)}（社内の人名だけのため要確認にしない）</span></div>`).join("")}
        ${p && p.confirmed_at ? `<div class="rng"><span class="k k-main">人の確認</span><span>${day(p.confirmed_at)} に「機密箇所を確認した」</span></div>` : ""}
        ${c.review.history.map(h => `<div class="rng"><span class="k k-main">${day(h.at)}</span><span>${esc(h.state)}${h.note ? "（" + esc(h.note) + "）" : ""}</span></div>`).join("")}
      </div>
      <div class="pane"><h2>公開前チェック</h2><div class="fuse">用途 ${useSel(M.uses, use, 'id="useSel"')}
        <span class="muted">社内用は最低限の確認だけ。社外に出すときは「社外公開用」に切り替えてください。</span></div>
        <div class="checks" id="ckBox">${checkBoxes(M.checks[use], checks)}</div>
        <div class="row"><button class="primary" data-act="ok" id="okBtn">公開OK</button><button class="danger" data-act="fix">要修正</button>
          <button data-act="pending">確認待ちに戻す</button></div>
        <div class="row">${c.drive ? `<a href="${esc(c.drive)}" target="_blank" rel="noopener">Drive で開く</a>` : '<span class="muted">Drive 未格納</span>'}
          <a href="#/m/${encodeURIComponent(name)}?p=${cid}&t=${c.start}">元の候補へ</a></div>
        <div class="muted">公開OK にすると、Drive の「02_公開OK」フォルダへ移します。</div></div>
    </div>`;
  const okBtn = $("#okBtn");
  const sync = () => { okBtn.disabled = !allOk(); };
  sync();
  $("#ckBox").addEventListener("change", e => { if (e.target.dataset.k) { checks[e.target.dataset.k] = e.target.checked; sync(); } });
  $("#useSel").addEventListener("change", e => { use = e.target.value; $("#ckBox").innerHTML = checkBoxes(M.checks[use], checks); sync(); });
  async function setState(state, then) {
    if (state === "公開OK" && !allOk()) { toast("チェックリストをすべて確認してください。"); return; }
    const r = await run(() => api("/api/clip_state", {name, id: cid, state, checks, use}));
    if (!r) return;
    toast(`「${state}」にしました。` + (r.job ? "Drive のフォルダを移動しています。" : ""));
    then && then();
  }
  v.onclick = e => {
    const el = e.target.closest("[data-act]"); if (!el) return;
    const a = el.dataset.act;
    if (a === "back") location.hash = "#/clips";
    if (a === "ok") setState("公開OK", () => { const n = nextClip(); location.hash = n ? `#/c/${encodeURIComponent(n.name)}/${n.id}` : "#/clips"; });
    if (a === "fix") setState("要修正", () => location.hash = `#/m/${encodeURIComponent(name)}?p=${cid}&t=${c.start}`);
    if (a === "pending") setState("確認待ち", () => ClipReview(name, cid));
  };
  const cv = $("#cv");
  R.keys = e => {
    if (e.code === "Space") { e.preventDefault(); cv.paused ? cv.play() : cv.pause(); }
    if (e.key === "a") $('[data-act="ok"]', v).click();
    if (e.key === "r") $('[data-act="fix"]', v).click();
    if (e.key === "d" && c.drive) window.open(c.drive, "_blank", "noopener");
  };
}

// ------------------------------------------------------------ ③ 除外済み
async function Excluded() {
  const v = $("#view");
  const data = await run(() => api("/api/excluded"));
  if (!data) return;
  const items = Object.entries(data.excluded).sort((a, b) => b[1].at.localeCompare(a[1].at));
  v.innerHTML = `<h1>③ 除外済み</h1><div class="muted">論理除外です。元のデータは消していません。「元に戻す」で一覧に戻ります。</div><br>
    ${items.length ? `<table><thead><tr><th>会議名</th><th>理由</th><th>メモ</th><th>除外した日時</th><th></th></tr></thead><tbody>
    ${items.map(([k, x]) => `<tr><td>${esc(x.title || x.name || k)}</td><td>${esc(x.preset)}</td><td>${esc(x.reason !== x.preset ? x.reason : "")}</td>
      <td>${day(x.at)}</td><td><button data-act="restore" data-k="${esc(k)}">元に戻す</button></td></tr>`).join("")}</tbody></table>`
    : `<div class="empty">除外した録画はありません。</div>`}`;
  v.onclick = async e => {
    const el = e.target.closest("[data-act=restore]"); if (!el) return;
    const r = await run(() => api("/api/restore", {key: el.dataset.k}));
    if (r) { toast("元に戻しました。"); Excluded(); }
  };
}

// ------------------------------------------------------------ ④ 設定
async function Settings() {
  const v = $("#view");
  const data = await run(() => api("/api/settings"));
  if (!data) return;
  v.innerHTML = `<h1>④ 設定</h1><div class="muted">変更は会議フォルダの config.yaml で行い、管理画面を起動し直してください。</div>
    <h2>今の主な設定</h2><table><tbody>${Object.entries(data.settings).map(([k, x]) => `<tr><th>${esc(k)}</th><td>${esc(x ?? "—")}</td></tr>`).join("")}</tbody></table>
    <h2>処理の履歴</h2>${data.history.length ? `<table><thead><tr><th>日時</th><th>処理</th><th>結果</th></tr></thead><tbody>
      ${data.history.map(h => `<tr><td>${day(h.at)}</td><td>${esc(h.title)}</td><td>${h.status === "error" ? `<span class="flag">エラー</span> ${esc(h.error || "")}` : "完了"}</td></tr>`).join("")}</tbody></table>`
      : '<div class="empty">まだ履歴はありません。</div>'}`;
}

route();
