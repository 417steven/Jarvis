/* PROJECTS 面板（左下角）和專案內頁：這個專案的 session、git worktree、摘要。後端：projects.py panel() */
(function () {
  const esc = (t) => String(t ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const ASK = ["waiting", "asking", "blocked", "failed"], PST = { active: "ACTIVE", paused: "PAUSED", done: "DONE" };
  const arcOpen = new Set();   // 哪些專案的「已封存」是打開的
  const ARC = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="2" y="3" width="20" height="5" rx="1"/><path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8M10 12h4"/></svg>';
  const UNARC = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="2" y="3" width="20" height="5" rx="1"/><path d="M4 8v11a2 2 0 0 0 2 2h2M20 8v11a2 2 0 0 1-2 2h-2M9 15l3-3 3 3M12 12v9"/></svg>';
  const arcBtn = (s, res) => `<button type="button" class="sarc bare" data-arc="${esc(s.id)}"${res ? " data-res" : ""} aria-label="${res ? "從封存復原" : "封存這個 session"}">${res ? UNARC : ARC}</button>`;
  const A = {}, draft = {}, more = new Set();   // 每個在等主人的 session：它在問什麼、打到一半的回覆、主人自己點開的
  let P = { items: [], other: { sessions: [], worktrees: [] } }, SP = {}, ago = () => "", note = alert, UI = null;
  const WINS = [];   // 專案視窗（主人 2026-12-23：可以同時開好幾個專案）。每個視窗記自己在看哪個專案（cur）；關掉的留著下次用
  document.head.insertAdjacentHTML("beforeend", `<style>
  #projs { bottom: 56px; left: 14px; width: 260px; max-height: 21vh; min-height: 60px; }
  #projs .bd { padding: 2px 8px 6px; overflow: auto; font-size: 12px; }
  #projs .p { display: grid; grid-template-columns: 1fr auto; gap: 0 8px; align-items: center; padding: 4px 4px; border-bottom: 1px solid rgba(255,255,255,.06); cursor: pointer; border-radius: 4px; }
  #projs .p:hover, #projs .p:focus-visible { background: rgba(var(--ac), .1); outline: none; }
  #projs .p b { font-weight: 500; color: var(--text); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  #projs .p .k { grid-column: 1 / 3; font-size: 11px; color: var(--muted); display: flex; justify-content: space-between; gap: 8px; } #projs .bn { white-space: nowrap; color: #d9b98a; } #projs .p.off b { opacity: .6; }
  .pst { font: 600 11px var(--mono); border: 1px solid; border-radius: 4px; padding: 0 4px; white-space: nowrap; }
  #prjp { position: fixed; inset: 0; margin: auto; width: min(1040px, 95vw); height: min(760px, 86vh); z-index: 999; display: flex; flex-direction: column; color: var(--text);
    background: rgba(6, 14, 22, .97); border: 1px solid rgba(var(--ac), .45); border-radius: 12px; box-shadow: 0 0 40px rgba(var(--ac), .22); pointer-events: auto; }
  #prjp[hidden] { display: none; }
  #prjp button, #prjp select { cursor: pointer; background: #0a1621; border: 1px solid rgba(var(--ac), .35); color: var(--cyan); border-radius: 8px; padding: 4px 10px; font: 12px var(--sans); }
  #prjp button:hover { background: rgba(var(--ac), .14); }
  #prjp .whd { display: flex; align-items: center; gap: 12px; padding: 10px 16px; border-bottom: 1px solid rgba(var(--ac), .2); font: 700 11px/1.2 var(--scifi); letter-spacing: .18em; color: var(--cyan); } #prjp .whd span { flex: 1; }
  #prjp .pbd { flex: 1; min-height: 0; display: flex; }
  #prjp .pls { width: 220px; flex: none; overflow: auto; border-right: 1px solid rgba(var(--ac), .18); padding: 8px; }
  #prjp .pi { padding: 8px; border-radius: 8px; border: 1px solid transparent; cursor: pointer; font-size: 13px; overflow-wrap: anywhere; } #prjp .pi:hover { background: rgba(var(--ac), .08); } #prjp .pi.on { background: rgba(var(--ac), .13); border-color: rgba(var(--ac), .4); }
  #prjp .pmn { flex: 1; min-width: 0; overflow: auto; padding: 16px 20px 24px; }
  #prjp h2 { font: 600 16px/1.3 var(--sans); margin: 0 0 2px; display: flex; align-items: center; gap: 6px; min-height: 28px; } #prjp h2 .ren { display: inline-flex; padding: 4px; border: 0; background: none; border-radius: 4px; color: rgb(var(--ac)); opacity: .8; } #prjp h2 .ren:hover, #prjp h2 .ren:focus-visible { opacity: 1; background: rgba(var(--ac), .14); } #prjp h2 .ren svg { width: 14px; height: 14px; fill: none; stroke: currentColor; stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; display: block; }
  #prjp h2 input { flex: 0 1 320px; min-width: 120px; font: inherit; color: var(--text); background: rgba(0, 0, 0, .35); border: 1px solid rgba(var(--ac), .5); border-radius: 4px; padding: 2px 8px; outline: 0; } #prjp h2 .er { font: 400 12px var(--sans); color: #ff8a8a; } #prjp .sub { color: var(--muted); font-size: 12px; }
  #prjp .bs { display: flex; flex-wrap: wrap; gap: 6px 28px; margin: 12px 0 0; } #prjp .bs b { font: 600 20px/1.2 var(--sans); color: #ffcf8f; } #prjp .bs span { color: var(--muted); font-size: 12px; }
  #prjp h3 { font: 600 13px var(--sans); color: var(--cyan); margin: 20px 0 6px; }
  #prjp h3 .padd { display: inline-flex; align-items: center; gap: 4px; margin-left: 12px; padding: 2px 8px; border-radius: 8px; border: 1px solid rgba(var(--ac), .3); background: none; color: var(--cyan); font: 500 12px/1.5 var(--sans); cursor: pointer; vertical-align: 1px; }
  #prjp h3 .padd:hover { background: rgba(var(--ac), .12); }
  #prjp :is(.padd, .sdel, .sarc, .arcT) svg { width: 12px; height: 12px; flex: none; fill: none; stroke: currentColor; stroke-width: 1.5; stroke-linecap: round; display: block; }
  #prjp .r :is(.sdel, .sarc) { opacity: .4; padding: 4px; } #prjp .r:hover :is(.sdel, .sarc), #prjp .r :is(.sdel, .sarc):focus-visible, #prjp .r.arc .sarc { opacity: 1; }
  #prjp :is(.sarc, .arcT) svg { stroke-linejoin: round; } #prjp .r.arc > :not(.sarc) { opacity: .55; }
  #prjp .arcT { display: flex; align-items: center; gap: 4px; margin: 8px 0 0; padding: 4px 0; border: 0; background: none; color: var(--muted); font: 500 12px/1.5 var(--sans); cursor: pointer; }
  #prjp .arcT:hover, #prjp .arcT:focus-visible { color: var(--text); } #prjp .arcT svg { transition: rotate .15s; } #prjp .arcT[aria-expanded=true] svg { rotate: 90deg; }
  #prjp .r { display: grid; grid-template-columns: 74px 1fr auto auto auto auto; gap: 2px 10px; align-items: center; padding: 8px 0; border-bottom: 1px solid rgba(255,255,255,.07); font-size: 13px; }
  #prjp .r .st { font: 600 11px var(--mono); border: 1px solid; border-radius: 4px; padding: 1px 0; text-align: center; } #prjp .r .nm { overflow-wrap: anywhere; } #prjp .r .h { color: var(--muted); font-size: 11px; }
  #prjp .r .dt { grid-column: 2 / -1; color: var(--muted); font-size: 11px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; } #prjp .r.shut { opacity: .55; } #prjp .r select { padding: 2px 4px; font-size: 11px; max-width: 120px; }
  #prjp .ask { grid-column: 1 / -1; margin: 6px 0 4px; padding: 10px 12px; background: rgba(var(--ac), .06); border: 1px solid rgba(var(--ac), .22); border-radius: 8px; }
  #prjp .ask .wh { color: var(--muted); font-size: 11px; margin-bottom: 4px; } #prjp .ask .tx { max-height: 230px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; font-size: 13px; line-height: 1.65; }
  #prjp .ask .op { display: flex; flex-direction: column; gap: 6px; margin-top: 10px; } #prjp .ask .op button { text-align: left; padding: 8px 12px; font-size: 13px; color: var(--text); white-space: normal; } #prjp .ask .op button small { display: block; color: var(--muted); font-size: 11px; }
  #prjp .ask .rp { display: flex; gap: 8px; margin-top: 10px; align-items: flex-end; } #prjp .ask textarea { flex: 1; min-width: 0; resize: vertical; min-height: 36px; background: #0a1621; border: 1px solid rgba(var(--ac), .3); color: var(--text); border-radius: 8px; padding: 8px 10px; font: 13px/1.5 var(--sans); }
  #prjp .ask .go { background: rgba(var(--ac), .22); color: #ffe2b8; font-weight: 600; } #prjp .ask button:disabled { opacity: .45; cursor: default; } #prjp .ask .er { color: #ff8a8a; font-size: 12px; margin-top: 6px; } #prjp .ask .ok { color: #7dff8a; font-size: 13px; white-space: pre-wrap; }
  #prjp .na { color: var(--muted); font-size: 12px; padding: 6px 0; } #prjp .sm { white-space: pre-wrap; overflow-wrap: anywhere; font-size: 13px; line-height: 1.7; max-width: 76ch; }
  #prjp .tko { margin-top: 16px; padding: 12px; display: flex; flex-direction: column; gap: 8px; border: 1px solid rgba(var(--ac), .22); border-radius: 8px; background: rgba(var(--ac), .04); }
  #prjp .tkh { display: flex; align-items: center; gap: 12px; } #prjp .tkh b { font: 600 13px/1.4 var(--sans); color: var(--text); } #prjp .tkh .tks { flex: 1; color: var(--muted); font-size: 12px; }
  #prjp .tsw { flex: none; width: 32px; height: 16px; padding: 0; border: 0; border-radius: 8px; background: rgba(255, 255, 255, .14); position: relative; cursor: pointer; }
  #prjp .tsw::after { content: ""; position: absolute; top: 2px; left: 2px; width: 12px; height: 12px; border-radius: 50%; background: #9aa7b1; transition: left .15s ease, background-color .15s ease; }
  #prjp .tsw[aria-checked="true"] { background: rgba(var(--ac), .45); } #prjp .tsw[aria-checked="true"]::after { left: 18px; background: rgb(var(--ac)); }
  #prjp .tko :is(textarea, input) { min-width: 0; box-sizing: border-box; background: #0a1621; border: 1px solid rgba(var(--ac), .3); color: var(--text); border-radius: 8px; padding: 4px 8px; font: 13px/1.5 var(--sans); outline: 0; }
  #prjp .tko :is(textarea, input):focus { border-color: rgba(var(--ac), .65); } #prjp .tko textarea { width: 100%; resize: vertical; min-height: 36px; }
  #prjp .tkb { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; justify-content: flex-end; } #prjp .tkb .tkm { flex: 1; }
  #prjp .tkf { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; gap: 8px; align-items: center; }
  #prjp .tko .go { background: rgba(var(--ac), .22); color: #ffe2b8; font-weight: 600; } #prjp .tko button:disabled { opacity: .45; cursor: default; }
  #prjp .tkm { color: var(--muted); font-size: 12px; line-height: 1.6; white-space: pre-wrap; overflow-wrap: anywhere; }
  #prjp .tkr { display: grid; grid-template-columns: minmax(0, 180px) auto 1fr auto; gap: 4px 8px; align-items: center; padding: 8px; border: 1px solid rgba(255, 255, 255, .08); border-radius: 8px; }
  #prjp .tkr .sdel { grid-column: 4; padding: 4px; opacity: .6; } #prjp .tkr .sdel:hover { opacity: 1; } #prjp .tkr :is(textarea, [data-tki=paths]) { grid-column: 1 / -1; } #prjp .tkr [data-tki=role] { font-weight: 600; }
  #prjp .tko .padd { align-self: flex-start; display: inline-flex; align-items: center; gap: 4px; padding: 2px 8px; font-size: 12px; }
  #prjp .tkn { display: flex; flex-direction: column; gap: 8px; } #prjp .tkw { color: #ffcf8f; font-size: 12px; line-height: 1.5; } #prjp .tkw.er { color: #ff8a8a; }
  #prjp .tko .r { grid-template-columns: 74px 1fr auto; padding: 4px 0; } #prjp .tko .r .dt { grid-column: 2 / 4; white-space: normal; } #prjp .tko .r .nm[data-chat] { cursor: pointer; }
  #prjp .tku { display: flex; flex-direction: column; gap: 4px; color: var(--muted); font-size: 12px; } #prjp .tku > i { display: block; height: 4px; border-radius: 2px; background: rgba(255, 255, 255, .1); overflow: hidden; }
  #prjp .tku > i > i { display: block; height: 100%; border-radius: 2px; background: rgb(var(--ac)); } #prjp .tku.over { color: #ff8a8a; } #prjp .tku.over > i > i { background: #ff6b6b; }
  #prjp .tkl { color: var(--muted); font-size: 11px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  #prjp .tka { display: flex; flex-direction: column; gap: 8px; padding-top: 8px; border-top: 1px solid rgba(255, 255, 255, .08); }
  #prjp .tkc { display: grid; grid-template-columns: minmax(0, 1fr) 140px 112px 140px; gap: 8px; align-items: center; } #prjp .tkc .h { color: var(--muted); font-size: 12px; overflow-wrap: anywhere; }
  @media (max-width: 760px) { #prjp .tkf { grid-template-columns: 1fr; } #prjp .tkc { grid-template-columns: 1fr 1fr; } #prjp .tkr { grid-template-columns: minmax(0, 1fr) auto auto; } #prjp .tkr .sdel { grid-column: 3; } }
  @media (max-width: 760px) { #prjp .pbd { flex-direction: column; } #prjp .pls { width: auto; max-height: 28%; border-right: 0; border-bottom: 1px solid rgba(var(--ac), .18); } #prjp .r { grid-template-columns: 74px 1fr auto; } #prjp .r select { grid-column: 2; justify-self: start; } #prjp .r .dt { grid-column: 2 / 4; } }
  </style>`.replace(/#prjp(?![\w-])/g, ":is(#prjp,.prjp)"));
  const box = document.getElementById("projList"), shown = () => WINS.filter((w) => !w.D.hidden);
  const all = () => [...P.items, ...(P.other.sessions.length || P.other.worktrees.length || (P.other.archived || []).length ? [{ id: "", name: "未分類", state: "", summary: "", ...P.other }] : [])];
  const count = (x, f) => x.sessions.filter((s) => f(s.state)).length;
  function chip(x) {
    // 跟 SESSIONS 用同一套字和顏色：最需要主人處理的那個
    const s = ["waiting", "asking", "blocked", "stuck", "failed", "working"].find((v) => count(x, (u) => u === v)), n = s ? count(x, (u) => u === s) : 0;
    const [t, c] = s && SP[s] ? [(n > 1 ? n + " " : "") + SP[s][0], SP[s][1]] : x.state && x.state !== "active" ? [PST[x.state] || x.state, x.state === "done" ? "#7dff8a" : "#9a86c9"] : ["", ""];
    return t ? `<span class="pst" data-s="${esc(s || x.state)}" style="color:${c};border-color:${c}">${t}</span>` : "<span></span>";
  }
  function draw() {
    const n = P.items.length; document.getElementById("projN").textContent = n || "";
    document.getElementById("projAuto").hidden = !P.custom;
    box.innerHTML = all().map((x) => {
      const open = count(x, (s) => !shut(s)), wt = x.worktrees.length;
      return `<div class="p${x.state === "done" || !x.id ? " off" : ""}" tabindex="0" ${x.id ? `data-id="${esc(x.id)}" data-g="p"` : ""} data-p="${esc(x.id)}"><b title="${esc(x.name)}">${esc(x.name)}</b>${chip(x)}<span class="k">${open} 個 session${wt ? `、${wt} 個 worktree` : ""}${x.burn && x.burn.month[0] ? `<span class="bn" title="燒了多少 token（含重讀的對話歷史）\n今天 ${tk(x.burn.day[0])}\n7 天 ${tk(x.burn.week[0])}，佔 Claude 用量 ${x.burn.week[1]}%\n30 天 ${tk(x.burn.month[0])}">7 天 ${tk(x.burn.week[0])}</span>` : ""}</span></div>`;
    }).join("") || '<div class="p"><b>還沒有專案</b></div>';
    for (const w of shown()) detail(w);
  }
  const ORD = ["waiting", "asking", "blocked", "stuck", "working", "finished", "idle", "failed", "shelved", "gone", "offline", "closed"], shut = (v) => v === "closed" || v === "offline";
  function row(s, pid, arc) {
    const [lb, col, zh] = s.state === "closed" ? ["CLOSED", "#6b7a8f", "已關閉，對話紀錄還在"] : SP[s.state] || [s.state, "#888", s.state];
    if (arc) return `<div class="r arc"><span class="st" style="color:${col};border-color:${col}">${esc(lb)}</span><span class="nm">${esc(s.name)} ${window.modelChip ? modelChip(s.model) : ""}</span><span class="h">${esc(s.host)}${s.since ? " · " + ago(s.since) : ""}</span><i></i>${arcBtn(s, true)}`
      + (s.tok && s.tok[2] ? `<span class="dt">今天 ${tk(s.tok[0])}　7 天 ${tk(s.tok[1])}　30 天 ${tk(s.tok[2])} token</span>` : "") + "</div>";
    return `<div class="r${shut(s.state) ? " shut" : ""}"><span class="st" style="color:${col};border-color:${col}" title="${esc(zh)}">${esc(lb)}</span><span class="nm"${shut(s.state) || !window.CHAT ? "" : ` data-chat="${esc(s.id)}" title="打開它的對話"`}>${esc(s.name)} ${window.modelChip ? modelChip(s.model) : ""}</span>`
      + `<span class="h">${esc(s.host)}${s.since ? " · " + ago(s.since) : ""}</span><select data-s="${esc(s.id)}" data-h="${esc(s.host)}" data-n="${esc(s.name)}" aria-label="歸到哪個專案"><option value="${esc(pid)}">歸到…</option>${P.items.filter((x) => x.id !== pid).map((x) => `<option value="${esc(x.id)}">${esc(x.name)}</option>`).join("")}${pid ? '<option value="-">未分類</option>' : ""}</select>${arcBtn(s, s.archived)}${shut(s.state) ? "" : `<button type="button" class="sdel" data-del="${esc(s.id)}" aria-label="刪除這個 session"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button>`}`
      + (s.tok && s.tok[2] ? `<span class="dt">今天 ${tk(s.tok[0])}　7 天 ${tk(s.tok[1])}　30 天 ${tk(s.tok[2])} token</span>` : "")
      + (isAsk(s) ? `<div class="ask" data-q="${esc(s.id)}">${askHtml(s)}</div>` : s.state === "shelved" ? `<span class="dt">${esc(s.detail)} <button type="button" data-more="${esc(s.id)}">回覆</button></span>`
        : s.detail ? `<span class="dt" title="${esc(s.detail)}">${esc(window.plainLine ? plainLine(s.detail) : s.detail)}</span>` : "") + "</div>";
  }
  // ---- 在等主人的 session：直接在這裡選、打字回，或不理它 ----
  const isAsk = (s) => ASK.includes(s.state) || more.has(s.id) || !!(A[s.id] && A[s.id].sent);
  const WH = { waiting: "它在等你選", asking: "它在問你", blocked: "它停在這裡，等你回覆", failed: "它停在這個錯誤", shelved: "它停在這裡" };
  const find = (id) => { for (const x of all()) { const s = x.sessions.find((i) => i.id === id); if (s) return s; } return null; };
  function askHtml(s) {
    const a = A[s.id], d = a && a.d;
    if (a && a.sent) return `<div class="ok">${esc(a.sent)}</div>`;
    if (!d) return `<div class="wh">${a && a.err ? esc(a.err) + ' <button type="button" data-re="' + esc(s.id) + '">再試一次</button>' : "讀取它在等什麼…"}</div>`;
    const dis = a.busy ? " disabled" : "", dlg = d.kind === "dialog";
    return `<div class="wh">${WH[s.state] || "它最後說"}</div><div class="tx">${esc(d.text).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")}</div>`
      + (d.options.length ? `<div class="op">${d.options.map((o) => `<button type="button" data-k="${o.i}"${dis} title="${dlg ? "按下去就直接送出" : "填到下面，可以再改"}">${esc(o.label)}${o.desc ? `<small>${esc(o.desc)}</small>` : ""}</button>`).join("")}</div>` : "")
      + `<div class="rp">${d.free ? `<textarea rows="1" placeholder="${dlg && d.options.length ? "或自己打回覆" : "打你的回覆"}，Enter 送出" aria-label="回覆 ${esc(s.name)}"${dis}>${esc(draft[s.id] || "")}</textarea><button type="button" class="go" data-send${dis}>${a.busy ? "傳送中…" : "送出"}</button>` : ""}`
      + (s.state === "shelved" ? `<button type="button" data-fold${dis}>收起</button>` : `<button type="button" data-ign${dis} title="先不處理：狀態改成 SHELVED，它有新動靜才會再提醒">不理</button>`) + "</div>"
      + (d.note || a.err ? `<div class="er">${esc(a.err || d.note)}</div>` : "");
  }
  function paint(id) {
    const s = find(id); if (!s) return;
    for (const w of shown()) {   // 同一個 session 可能同時出現在兩個視窗裡
      const e = [...w.D.querySelectorAll(".ask")].find((i) => i.dataset.q === id); if (!e) continue;
      const t = e.querySelector("textarea"), on = t && t === document.activeElement, pos = on ? t.selectionStart : 0;
      e.innerHTML = askHtml(s);
      const tx = e.querySelector(".tx"); if (tx) tx.scrollTop = tx.scrollHeight;   // 問題通常在最後面
      const n = e.querySelector("textarea"); if (on && n && !n.disabled) { n.focus({ preventScroll: true }); n.selectionStart = n.selectionEnd = pos; }
    }
  }
  async function loadAsk(s, force) {
    const key = s.state + "|" + (s.since || 0), a = A[s.id];
    if (a && a.sent && s.state !== "working" && a.key !== key && Date.now() - a.at > 8000) delete A[s.id];   // 又在等主人了：重新讀
    else if (a && a.sent) { if (s.state === "working" && Date.now() - a.at > 60000) { delete A[s.id]; more.delete(s.id); } return; }
    if (A[s.id] && A[s.id].key === key && !force) return;
    if (!ASK.includes(s.state) && !more.has(s.id)) return;
    A[s.id] = { key };
    const r = await fetch("/api/sessions/ask?id=" + encodeURIComponent(s.id)).catch(() => null), j = r ? await r.json().catch(() => ({})) : {};
    if (!A[s.id] || A[s.id].key !== key || A[s.id].sent) return;
    if (r && r.ok) A[s.id].d = j; else A[s.id].err = j.detail || "讀不到";
    paint(s.id);
  }
  async function answer(id, body) {
    const a = A[id], s = find(id); if (!a || a.busy || !s) return;
    a.busy = true; a.err = ""; paint(id);
    const r = await fetch("/api/sessions/answer", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ id, stamp: a.d && a.d.stamp, ...body }) }).catch(() => null);
    const j = r ? await r.json().catch(() => ({})) : {};
    a.busy = false;
    if (!r || !r.ok) { a.err = "沒有送成功：" + (j.detail || "連不到 JARVIS"); if (/變了|不一樣/.test(j.detail || "")) { delete A[id]; loadAsk(s, true); return; } paint(id); return; }
    delete draft[id];
    if (body.action === "ignore") { delete A[id]; more.delete(id); } else Object.assign(a, { sent: j.result, at: Date.now() });
    if (document.activeElement && document.activeElement.closest(".prjp")) document.activeElement.blur();
    paint(id); load();
  }
  const sendText = (id) => { const t = (draft[id] || "").trim(); if (t) answer(id, { action: "reply", text: t }); };
  // 名稱旁的筆：改專案名稱（Enter 存、Esc 不改）。舊名稱 JARVIS 會留著當別名
  // ---- Jarvis, take over：把這個專案交給 Jarvis 分工（jarvis/takeover.py）。先擬計畫，主人改好、按開工才開 session ----
  const TK = {}, TKS = { "進行中": "working", "完成": "finished", "卡住": "stuck", "要你決定": "asking", "剛開": "idle" }, PLAN = { pro: "Pro", max5: "Max 5x", max20: "Max 20x" };
  const tkOf = (pid) => TK[pid] || (TK[pid] = { d: null, t: 0 }), tkJoin = (p) => (p || []).join("、"), tkSplit = (v) => v.split(/[,，、\n]+/).map((t) => t.trim()).filter(Boolean);
  const X_ICO = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>', hm = (t) => new Date(t * 1000).toLocaleTimeString("zh-TW", { hour: "2-digit", minute: "2-digit", hour12: false });
  const tkPaint = (pid) => { for (const w of shown()) if (w.cur === pid) detail(w); };
  function tkNotes(k) {
    const n = (k.roles || k.d.roles).length;
    return (k.d.notes || []).map((t) => `<div class="tkw">${esc(t)}</div>`).join("")
      + `<div class="tkb"><button type="button" data-tk="redo"${k.busy ? " disabled" : ""}>重擬</button><button type="button" class="go" data-tk="start"${k.busy || !n ? " disabled" : ""}>${k.busy === "start" ? "正在開 session…" : `開工（${n} 個 session）`}</button></div>`;
  }
  function tkHtml(x) {
    if (!x.id) return "";
    const k = tkOf(x.id), d = k.d, sw = (on, off) => `<button type="button" class="tsw bare" role="switch" aria-checked="${on}" aria-label="Jarvis, take over"${off ? " disabled" : ' data-tk="sw"'}></button><b>Jarvis, take over</b>`;
    if (!d) return `<div class="tko" data-tko="${esc(x.id)}"><div class="tkh">${sw(false, true)}<span class="tks"></span></div></div>`;
    const run = d.state === "running", plan = d.state === "draft" && !k.form, form = !run && !plan && (k.form || k.on), on = run || plan || !!form;
    const say = k.busy === "draft" ? "正在擬計畫…" : k.busy === "start" ? "正在開 session…" : run ? `${d.roles.length} 個 session 分工中` : plan ? "計畫等你同意" : "";
    let h = `<div class="tkh">${sw(on, k.busy)}<span class="tks">${say}</span>${on ? `<button type="button" data-tk="acc" aria-expanded="${!!k.acc}">帳號</button>` : ""}</div>`;
    if (k.err) h += `<div class="tkw er">${esc(k.err)}</div>`;
    if (k.conf) h += `<div class="tkb"><span class="tkm">關掉後各 session 不再受範圍限制，也不會被關掉</span><button type="button" data-tk="keep">不關</button><button type="button" data-tk="off">關掉</button></div>`;
    if (form) {
      const host = k.host || (d.places && d.places[0] ? d.places[0].host : d.hosts[0]), dirs = (d.places || []).filter((p) => p.host === host).map((p) => p.cwd);
      h += `<textarea data-tki="goal" rows="2" aria-label="這次要做什麼" placeholder="這次要做什麼（空著：照摘要裡還沒做完的事）"${k.busy ? " disabled" : ""}>${esc(k.goal ?? d.goal ?? "")}</textarea><div class="tkf">`
        + `<select data-tki="host" aria-label="在哪一台做"${k.busy ? " disabled" : ""}>${d.hosts.map((v) => `<option${v === host ? " selected" : ""}>${esc(v)}</option>`).join("")}</select>`
        + `<input data-tki="root" list="tkd-${esc(x.id)}" value="${esc(k.root ?? "")}" aria-label="專案的資料夾" placeholder="${d.places ? "專案的資料夾，例如 /home/me/shop" : "正在找專案的資料夾…"}" spellcheck="false"${k.busy ? " disabled" : ""}><datalist id="tkd-${esc(x.id)}">${dirs.map((c) => `<option value="${esc(c)}">`).join("")}</datalist>`
        + `<button type="button" class="go" data-tk="draft"${k.busy ? " disabled" : ""}>擬計畫</button></div>`;
    } else if (plan) {
      const roles = k.roles || (k.roles = d.roles.map((r) => ({ ...r })));
      h += `<div class="tkm">${esc(d.goal)}${d.note ? "\n" + esc(d.note) : ""}\n${esc(d.host)}　${esc(d.root)}</div>`
        + roles.map((r, i) => `<div class="tkr" data-i="${i}"><input data-tki="role" value="${esc(r.role)}" maxlength="20" aria-label="角色名稱" placeholder="角色" spellcheck="false"><select data-tki="model" aria-label="模型">${d.models.map((m) => `<option value="${esc(m.id)}"${m.id === r.model ? " selected" : ""}>${esc(m.name)}</option>`).join("")}</select><button type="button" class="sdel" data-tk="rm" aria-label="移除這個角色">${X_ICO}</button>`
          + `<textarea data-tki="job" rows="2" aria-label="要做什麼" placeholder="要做什麼">${esc(r.job)}</textarea><input data-tki="paths" value="${esc(tkJoin(r.paths))}" aria-label="能改的檔案" placeholder="能改的檔案，例如 ui/、README.md" spellcheck="false"></div>`).join("")
        + (roles.length < d.max ? '<button type="button" class="padd" data-tk="add"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>新增角色</button>' : "") + `<div class="tkn">${tkNotes(k)}</div>`;
    } else if (run) {
      h += d.roles.map((r) => {
        const [lb, col] = SP[TKS[r.status] || "working"] || [r.status, "#888"], gone = shut(r.live), more = [r.detail, r.waiting ? `有 ${r.waiting} 則話還沒送到，等它閒下來` : "", gone ? "這個 session 已經關了" : ""].filter(Boolean).join("　");
        return `<div class="r"><span class="st" style="color:${col};border-color:${col}">${esc(lb)}</span><span class="nm"${gone || !window.CHAT ? "" : ` data-chat="${esc(r.sid)}"`}>${esc(r.role)}　<span class="h">${esc(r.name)} · ${esc(r.model)}</span></span><span class="h">${esc(tkJoin(r.paths))}</span>${more ? `<span class="dt">${esc(more)}</span>` : ""}</div>`;
      }).join("")
        + d.usage.map((u) => `<div class="tku${u.over ? " over" : ""}"><span>今天　${esc(u.label)}　約 $${u.usd}${u.limit ? `，一天 $${u.limit}（一週額度的 1/7，${esc(u.how)}）` : `（一週額度${esc(u.how)}）`}</span>${u.limit ? `<i><i style="width:${Math.min(100, u.pct)}%"></i></i>` : ""}</div>`).join("")
        + d.log.slice(-4).map((l) => `<div class="tkl">${hm(l.t)}　${esc(l.text)}</div>`).join("");
    }
    if (k.acc && on) h += `<div class="tka">${d.accounts.map((a) => `<div class="tkc" data-h="${esc(a.host)}"><span class="h">${esc(a.hosts.join("、"))}</span><input data-tki="label" value="${esc(a.label)}" maxlength="20" aria-label="帳號名稱" spellcheck="false"><select data-tki="plan" aria-label="方案"><option value="">方案沒填</option>${d.plans.map((p) => `<option value="${p}"${p === a.plan ? " selected" : ""}>${PLAN[p] || p}</option>`).join("")}</select><input data-tki="week" value="${a.week_usd ?? ""}" inputmode="decimal" aria-label="一週額度（美元）" placeholder="一週 $，可不填"></div>`).join("")}`
      + '<div class="tkm">同一個帳號就填一樣的名稱，沒填的當作跟 JARVIS 同一個。一週額度是估的：Anthropic 只給百分比，而且只查得到 JARVIS 自己的帳號；別的帳號照方案換算，或自己填</div></div>';
    return `<div class="tko" data-tko="${esc(x.id)}">${h}</div>`;
  }
  async function tkLoad(pid, force) {
    const k = tkOf(pid); if (!pid || k.busy || (!force && Date.now() - k.t < 12000)) return;
    k.t = Date.now();
    const r = await fetch("/api/takeover?project=" + encodeURIComponent(pid)).catch(() => null); if (!r || !r.ok || k.busy) return;
    const j = await r.json(), s = JSON.stringify(j); if (s === k.s) return;
    k.s = s; k.d = j; if (j.state !== "draft") k.roles = null; tkPaint(pid);
  }
  // 打開開關才找這個專案的資料夾（要讀它的 session 的紀錄，比較慢）。找到了直接填進欄位，不重畫（主人可能正在打目標）
  async function tkPlaces(pid) {
    const k = tkOf(pid); if (k.finding || (k.d && k.d.places)) return; k.finding = true;
    const r = await fetch(`/api/takeover?project=${encodeURIComponent(pid)}&places=1`).catch(() => null); k.finding = false; if (!r || !r.ok) return;
    const j = await r.json(), p = (j.places || [])[0]; k.d = j; k.s = JSON.stringify(j); k.t = Date.now();
    if (p && !k.root) { k.host = p.host; k.root = p.cwd; }
    for (const w of shown()) if (w.cur === pid) {
      const i = w.D.querySelector(".tko [data-tki=root]"), h = w.D.querySelector(".tko [data-tki=host]");
      if (i) { i.value = k.root || ""; i.placeholder = "專案的資料夾，例如 /home/me/shop"; } if (h && k.host) h.value = k.host;
    }
  }
  async function tkPost(pid, body, busy) {
    const k = tkOf(pid); k.err = ""; k.busy = busy || ""; if (busy) tkPaint(pid);
    const r = await fetch("/api/takeover", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ ...body, project: pid }) }).catch(() => null), j = r ? await r.json().catch(() => ({})) : {};
    k.busy = "";
    if (!r || !r.ok) { k.err = j.detail || "沒有成功，再試一次"; tkPaint(pid); return null; }
    if (j.state) { k.d = j; k.s = JSON.stringify(j); k.t = Date.now(); if (j.error) k.err = j.error; }
    return j;
  }
  // 主人改了計畫：存起來，只更新提醒和按鈕（正在打字的欄位不要重畫）
  async function tkSave(pid) {
    const k = tkOf(pid); if (!k.roles || k.busy) return;
    const j = await tkPost(pid, { action: "save", roles: k.roles }); if (!j) return;
    for (const w of shown()) if (w.cur === pid) { const n = w.D.querySelector(".tkn"); if (n) n.innerHTML = tkNotes(k); }
  }
  async function tkAct(w, el) {
    const pid = el.closest("[data-tko]").dataset.tko, k = tkOf(pid), d = k.d, a = el.dataset.tk; if (!d || k.busy) return;
    k.err = "";
    if (a === "sw") {
      if (d.state === "running") k.conf = !k.conf;
      else if (d.state === "draft") { k.form = k.on = false; k.roles = null; await tkPost(pid, { action: "off" }, "off"); }
      else { k.on = !k.on; k.form = false; if (k.on) tkPlaces(pid); }
    } else if (a === "keep") k.conf = false;
    else if (a === "off") { k.conf = k.on = k.form = false; await tkPost(pid, { action: "off" }, "off"); load(); }
    else if (a === "redo") { k.form = true; k.goal = d.goal; k.host = d.host; k.root = d.root; tkPlaces(pid); }
    else if (a === "draft") { if (await tkPost(pid, { action: "draft", goal: k.goal ?? d.goal ?? "", host: k.host || (d.places && d.places[0] ? d.places[0].host : d.hosts[0]), root: k.root || "" }, "draft")) { k.form = false; k.roles = null; } }
    else if (a === "add") { k.roles.push({ key: "n" + (Date.now() % 1e7), role: "", job: "", paths: [], model: "sonnet" }); tkSave(pid); }
    else if (a === "rm") { k.roles.splice(+el.closest(".tkr").dataset.i, 1); tkSave(pid); }
    else if (a === "start") { if (await tkPost(pid, { action: "start" }, "start")) { k.roles = null; load(); if (typeof loadSess === "function") loadSess(); } }
    else if (a === "acc") k.acc = !k.acc;
    tkPaint(pid);
  }
  // 新增專案時就打開了「Jarvis, take over」（vendor/newsess.js）：直接擬計畫。還是要主人看過、按開工才開 session
  async function tkBegin(pid, o) {
    const k = tkOf(pid); Object.assign(k, { on: true, form: false, goal: o.goal || "", host: o.host, root: o.root });
    await tkLoad(pid, true); if (!k.d) return;
    if (await tkPost(pid, { action: "draft", goal: k.goal, host: k.host, root: k.root }, "draft")) k.roles = null; else tkPlaces(pid);
    tkPaint(pid);
  }
  function tkInput(el, done) {
    const pid = el.closest("[data-tko]").dataset.tko, k = tkOf(pid), f = el.dataset.tki, row = el.closest(".tkr"), acc = el.closest(".tkc");
    if (f === "goal") k.goal = el.value;
    else if (f === "root") k.root = el.value;
    else if (f === "host") { k.host = el.value; if (done) { k.root = ((k.d.places || []).find((p) => p.host === k.host) || {}).cwd || ""; el.blur(); tkPaint(pid); } }
    else if (row && k.roles) { const r = k.roles[+row.dataset.i]; if (!r) return; r[f] = f === "paths" ? tkSplit(el.value) : el.value; if (done) { if (el.tagName === "SELECT") el.blur(); tkSave(pid); } }
    else if (acc && done) {
      const v = (q) => acc.querySelector(`[data-tki=${q}]`).value.trim(), usd = parseFloat(v("week"));
      if (el.tagName === "SELECT") el.blur();
      tkPost(pid, { action: "account", host: acc.dataset.h, label: v("label"), plan: v("plan"), week_usd: usd > 0 ? usd : null }).then(() => tkLoad(pid, true));
    }
  }
  function renEdit(w, pid) {
    const h = w.D.querySelector(".pmn h2"), x = all().find((i) => i.id === pid); if (!h || !x || h.querySelector("input")) return;
    const i = document.createElement("input"); i.value = x.name; i.maxLength = 30; i.spellcheck = false; i.setAttribute("aria-label", "新的專案名稱");
    h.textContent = ""; h.append(i); i.focus(); i.select();
    let over = false; const end = () => { if (over) return; over = true; i.blur(); detail(w); };
    i.addEventListener("blur", () => { if (!over) { over = true; setTimeout(() => detail(w)); } });
    i.addEventListener("keydown", async (e) => {
      e.stopPropagation();
      if (e.key === "Escape") { e.preventDefault(); end(); return; }
      if (e.key !== "Enter" || e.isComposing || e.keyCode === 229) return;
      e.preventDefault(); const v = i.value.trim(); if (!v || v === x.name) { end(); return; }
      over = true; i.disabled = true;
      const r = await fetch("/api/projects", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ action: "rename", project: pid, name: v }) }).catch(() => null), j = r ? await r.json().catch(() => ({})) : {};
      if (r && r.ok) { i.remove(); x.name = j.name || v; detail(w); draw(); load(); return; }
      i.disabled = false; over = false; let m = h.querySelector(".er"); if (!m) { m = document.createElement("span"); m.className = "er"; h.append(m); } m.textContent = j.detail || "沒有改成，再試一次"; i.focus();
    });
  }
  function detail(w) {
    const D = w.D, $q = (s) => D.querySelector(s), list = all(), x = list.find((i) => i.id === w.cur) || list[0]; if (!x) { D.hidden = true; return; }
    if (D.contains(document.activeElement) && /^(SELECT|TEXTAREA|INPUT)$/.test(document.activeElement.tagName)) return;  // 選單開著、正在打字：先不要重畫
    const cur = w.cur = x.id;
    $q(".whd span").textContent = "PROJECT · " + x.name;
    $q(".pls").innerHTML = list.map((i) => `<div class="pi${i.id === cur ? " on" : ""}" tabindex="0" data-p="${esc(i.id)}">${esc(i.name)}</div>`).join("");
    const ss = [...x.sessions].sort((a, b) => ORD.indexOf(a.state) - ORD.indexOf(b.state) || (b.since || 0) - (a.since || 0) || (b.tok ? b.tok[1] : 0) - (a.tok ? a.tok[1] : 0));
    const top = $q(".pmn").dataset.p === cur ? $q(".pmn").scrollTop : 0;
    $q(".pmn").innerHTML = `<h2><span>${esc(x.name)}</span>${x.id ? `<button type="button" class="ren" data-ren="${esc(x.id)}" aria-label="改專案名稱"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4z"/></svg></button>` : ""}</h2><div class="sub">${[PST[x.state], x.updated ? "摘要更新於 " + ago(x.updated).replace(/(分鐘|小時|天)$/, "$1前") : ""].filter(Boolean).join("，")}</div>`
      + (x.burn && x.burn.month[0] ? `<div class="bs" title="含重讀的對話歷史；佔比照 API 價換算，Qwen、Mistral 不算">${[["今天", "day"], ["7 天", "week"], ["30 天", "month"]].map(([t, k]) => `<div><b>${tk(x.burn[k][0])}</b> <span>token，${t}，佔 Claude 用量 ${x.burn[k][1]}%</span></div>`).join("")}</div>` : "")
      + tkHtml(x)
      + `<h3>Session（${ss.length}）${window.NEWS ? `<button type="button" class="padd" data-new="${esc(x.id || "")}" aria-label="在這個專案開新的 session"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>新增</button>` : ""}</h3>${ss.map((s) => row(s, x.id)).join("") || '<div class="na">沒有 session</div>'}${x.old ? `<div class="na">另外 ${x.old.n} 個以前的 session：7 天 ${tk(x.old.tok[1])}、30 天 ${tk(x.old.tok[2])} token</div>` : ""}`
      + (x.archived && x.archived.length ? `<button type="button" class="arcT bare" data-arct aria-expanded="${arcOpen.has(cur)}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 18l6-6-6-6"/></svg>已封存（${x.archived.length}）</button>${arcOpen.has(cur) ? x.archived.map((s) => row(s, x.id, true)).join("") : ""}` : "")
      + `<h3>Git worktree（${x.worktrees.length}）</h3>${x.worktrees.map((w) => `<div class="r"><span class="h">${esc(w.host)}</span><span class="nm">${esc(w.name)}<br><span class="h">${esc(w.branch)} → ${esc(w.base)}，${w.ahead} 個 commit 沒合併${w.dirty ? `，${w.dirty} 個檔案沒 commit` : ""}</span></span><span class="h">${w.files} 個檔案 <span class="wadd">+${w.add}</span> <span class="wdel">−${w.del}</span></span><button type="button" data-w="${esc(w.path)}">看改動</button></div>`).join("") || '<div class="na">沒有 worktree</div>'}`
      + (x.id ? `<h3>摘要</h3><div class="sm">${esc(x.summary || "還沒有摘要")}${x.note ? "\n\n你的補充：" + esc(x.note) : ""}</div>` : '<div class="na">JARVIS 還看不出這些屬於哪個專案。用「歸到…」指定，之後就會記住。</div>');
    $q(".pmn").dataset.p = cur; $q(".pmn").scrollTop = top;
    for (const tx of D.querySelectorAll(".ask .tx")) tx.scrollTop = tx.scrollHeight;
    for (const s of ss) if (isAsk(s)) loadAsk(s);
    tkLoad(cur);
  }
  async function load() {
    try { const r = await fetch("/api/projects"); if (!r.ok || UI.dragging) return; P = await r.json(); draw(); } catch {}
  }
  // 一個專案視窗。第一個由主頁登記成可以拖曳、改大小的視窗；之後開的自己登記，一個比一個往右下偏一點
  function mk() {
    const n = WINS.length, wid = n ? "prjp" + (n + 1) : "prjp";
    document.body.insertAdjacentHTML("beforeend", `<div id="${wid}" class="prjp popw" role="dialog" aria-label="專案" hidden><div class="whd"><span>PROJECT</span><button type="button" data-a="close">close</button></div><div class="pbd"><div class="pls"></div><div class="pmn"></div></div></div>`);
    const D = document.getElementById(wid), w = { D, cur: null }; WINS.push(w);
    D.addEventListener("click", (e) => {
      const wt = e.target.closest("[data-w]"), p = e.target.closest(".pi"), b = e.target.closest("button"), q = e.target.closest(".ask"), id = q && q.dataset.q;
      const tk = e.target.closest("[data-tk]"); if (tk) { tkAct(w, tk); return; }
      if (b && b.dataset.new !== undefined) { NEWS.open({ project: b.dataset.new }); return; }   // 直接在這個專案開新的 session
      if (b && b.dataset.del) { const s = find(b.dataset.del); if (s && window.sessRemove) sessRemove(s, b).then((r) => { if (r !== null) { load(); if (typeof loadSess === "function") loadSess(); } }); return; }
      if (b && b.dataset.arc) {   // 封存／復原
        if (b.disabled || !window.sessArchive) return; b.disabled = true;
        sessArchive(b.dataset.arc, !("res" in b.dataset)).then((err) => { if (err) note(("res" in b.dataset ? "復原失敗：" : "封存失敗：") + err); load(); if (typeof loadSess === "function") loadSess(); });
        return;
      }
      if (b && "arct" in b.dataset) { arcOpen.has(w.cur) ? arcOpen.delete(w.cur) : arcOpen.add(w.cur); detail(w); return; }
      if (b && b.dataset.more) { more.add(b.dataset.more); detail(w); return; }
      if (b && q) {
        const d = A[id] && A[id].d;
        if (b.dataset.re) { delete A[id]; loadAsk(find(id), true); }
        else if (b.dataset.k !== undefined && d.kind === "dialog") answer(id, { action: "pick", index: +b.dataset.k });
        else if (b.dataset.k !== undefined) { draft[id] = d.options.find((o) => o.i === +b.dataset.k).label; paint(id); const t = q.querySelector("textarea"); t.focus(); t.selectionStart = t.selectionEnd = t.value.length; }
        else if ("send" in b.dataset) sendText(id);
        else if ("ign" in b.dataset) answer(id, { action: "ignore" });
        else if ("fold" in b.dataset) { more.delete(id); delete A[id]; for (const x of shown()) detail(x); }
        return;
      }
      const rn = e.target.closest("[data-ren]"); if (rn) { renEdit(w, rn.dataset.ren); return; }
      if (e.target.closest('[data-a="close"]')) D.hidden = true; else if (wt) window.WT && WT.open(wt.dataset.w); else if (p) { w.cur = p.dataset.p; detail(w); }
    });
    D.addEventListener("input", (e) => { if (e.target.dataset.tki) { tkInput(e.target, false); return; } const q = e.target.closest(".ask"); if (!q) return; draft[q.dataset.q] = e.target.value; e.target.style.height = "auto"; e.target.style.height = Math.min(180, e.target.scrollHeight + 2) + "px"; });
    D.addEventListener("keydown", (e) => { if (e.target.dataset.tki) { e.stopPropagation(); if (e.key === "Escape") e.target.blur(); return; } if (e.target.tagName !== "TEXTAREA") return; e.stopPropagation(); if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); sendText(e.target.closest(".ask").dataset.q); } else if (e.key === "Escape") e.target.blur(); });
    D.addEventListener("change", async (e) => {
      const s = e.target; if (s.dataset.tki) { tkInput(s, true); return; } if (s.tagName !== "SELECT") return;
      s.blur();
      const r = await fetch("/api/projects", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ action: "assign", session: s.dataset.s, host: s.dataset.h, name: s.dataset.n, project: s.value === "-" ? "" : s.value }) }).catch(() => null);
      if (!r || !r.ok) note("沒有改成功"); load();
    });
    D.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.classList.contains("pi")) { w.cur = e.target.dataset.p; detail(w); } });
    if (n && window.WIN && WIN.add) { D.style.translate = `${(n % 6) * 30}px ${(n % 6) * 30}px`; WIN.add(wid, D, { head: ".whd", minW: 420, minH: 240 }); }
    return w;
  }
  mk();
  // 點一個專案：已經開著就把那個視窗叫到最上面；沒有就再開一個（手機一次一個）
  function open(id) {
    const w = shown().find((x) => x.cur === id) || (innerWidth <= 760 && shown()[0]) || WINS.find((x) => x.D.hidden) || mk();
    w.cur = id; w.D.hidden = false; detail(w); w.D.querySelector('[data-a="close"]').focus({ preventScroll: true });
    if (window.WIN && WIN.raise) WIN.raise(w.D.id);
  }
  function close() { for (const w of WINS) w.D.hidden = true; }
  box.addEventListener("click", (e) => { const p = e.target.closest("[data-p]"); if (p) open(p.dataset.p); });
  box.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.dataset.p !== undefined) open(e.target.dataset.p); });
  document.addEventListener("keydown", (e) => { const o = shown(); if (e.key === "Escape" && o.length && !e.defaultPrevented && (!document.getElementById("wtp") || document.getElementById("wtp").hidden)) o[o.length - 1].D.hidden = true; });
  window.PRJ = {
    start(o) {
      SP = o.states; ago = o.ago; note = o.alert;
      UI = sessList(box, { api: "/api/projects", get: () => [], reload: load, alert: note });
      document.getElementById("projAuto").onclick = (e) => { e.stopPropagation(); UI.auto(); };
      load(); setInterval(() => { if (document.visibilityState !== "hidden") load(); }, 15000);
    }, open, close, load, show(d) { P = d; draw(); }, takeover: tkBegin,
  };
})();
