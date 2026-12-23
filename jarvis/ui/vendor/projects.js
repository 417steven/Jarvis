/* PROJECTS 面板（左下角）和專案內頁：這個專案的 session、git worktree、摘要。後端：projects.py panel() */
(function () {
  const esc = (t) => String(t ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const ASK = ["waiting", "asking", "blocked", "failed"], PST = { active: "ACTIVE", paused: "PAUSED", done: "DONE" };
  const T = {};   // 每個專案的資料夾選了 project tree 還是 git worktree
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
  #prjp h2 { font: 600 16px/1.3 var(--sans); margin: 0 0 2px; } #prjp .sub { color: var(--muted); font-size: 12px; }
  #prjp .bs { display: flex; flex-wrap: wrap; gap: 6px 28px; margin: 12px 0 0; } #prjp .bs b { font: 600 20px/1.2 var(--sans); color: #ffcf8f; } #prjp .bs span { color: var(--muted); font-size: 12px; }
  #prjp h3 { font: 600 13px var(--sans); color: var(--cyan); margin: 20px 0 6px; }
  #prjp h3 .padd { display: inline-flex; align-items: center; gap: 4px; margin-left: 12px; padding: 2px 8px; border-radius: 8px; border: 1px solid rgba(var(--ac), .3); background: none; color: var(--cyan); font: 500 12px/1.5 var(--sans); cursor: pointer; vertical-align: 1px; }
  #prjp h3 .padd:hover { background: rgba(var(--ac), .12); }
  #prjp :is(.padd, .sdel) svg { width: 12px; height: 12px; flex: none; fill: none; stroke: currentColor; stroke-width: 1.5; stroke-linecap: round; display: block; }
  #prjp .r .sdel { opacity: .4; padding: 4px; } #prjp .r:hover .sdel, #prjp .r .sdel:focus-visible { opacity: 1; }
  #prjp .r { display: grid; grid-template-columns: 74px 1fr auto auto auto; gap: 2px 10px; align-items: center; padding: 8px 0; border-bottom: 1px solid rgba(255,255,255,.07); font-size: 13px; }
  #prjp .r .st { font: 600 11px var(--mono); border: 1px solid; border-radius: 4px; padding: 1px 0; text-align: center; } #prjp .r .nm { overflow-wrap: anywhere; } #prjp .r .h { color: var(--muted); font-size: 11px; }
  #prjp .r .dt { grid-column: 2 / 6; color: var(--muted); font-size: 11px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; } #prjp .r.shut { opacity: .55; } #prjp .r select { padding: 2px 4px; font-size: 11px; max-width: 120px; }
  #prjp .ask { grid-column: 1 / 6; margin: 6px 0 4px; padding: 10px 12px; background: rgba(var(--ac), .06); border: 1px solid rgba(var(--ac), .22); border-radius: 8px; }
  #prjp .ask .wh { color: var(--muted); font-size: 11px; margin-bottom: 4px; } #prjp .ask .tx { max-height: 230px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; font-size: 13px; line-height: 1.65; }
  #prjp .ask .op { display: flex; flex-direction: column; gap: 6px; margin-top: 10px; } #prjp .ask .op button { text-align: left; padding: 8px 12px; font-size: 13px; color: var(--text); white-space: normal; } #prjp .ask .op button small { display: block; color: var(--muted); font-size: 11px; }
  #prjp .ask .rp { display: flex; gap: 8px; margin-top: 10px; align-items: flex-end; } #prjp .ask textarea { flex: 1; min-width: 0; resize: vertical; min-height: 36px; background: #0a1621; border: 1px solid rgba(var(--ac), .3); color: var(--text); border-radius: 8px; padding: 8px 10px; font: 13px/1.5 var(--sans); }
  #prjp .ask .go { background: rgba(var(--ac), .22); color: #ffe2b8; font-weight: 600; } #prjp .ask button:disabled { opacity: .45; cursor: default; } #prjp .ask .er { color: #ff8a8a; font-size: 12px; margin-top: 6px; } #prjp .ask .ok { color: #7dff8a; font-size: 13px; white-space: pre-wrap; }
  #prjp .tm .r { grid-template-columns: minmax(0, 1fr) minmax(0, 1.3fr); } #prjp .tm .r select { max-width: none; width: 100%; padding: 4px 6px; font-size: 12px; grid-column: auto; }
  #prjp .na { color: var(--muted); font-size: 12px; padding: 6px 0; } #prjp .sm { white-space: pre-wrap; overflow-wrap: anywhere; font-size: 13px; line-height: 1.7; max-width: 76ch; }
  @media (max-width: 760px) { #prjp .pbd { flex-direction: column; } #prjp .pls { width: auto; max-height: 28%; border-right: 0; border-bottom: 1px solid rgba(var(--ac), .18); } #prjp .r { grid-template-columns: 74px 1fr auto; } #prjp .r select { grid-column: 2; justify-self: start; } #prjp .r .dt { grid-column: 2 / 4; } }
  </style>`.replace(/#prjp(?![\w-])/g, ":is(#prjp,.prjp)"));
  const box = document.getElementById("projList"), shown = () => WINS.filter((w) => !w.D.hidden);
  const all = () => [...P.items, ...(P.other.sessions.length || P.other.worktrees.length ? [{ id: "", name: "未分類", state: "", summary: "", ...P.other }] : [])];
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
      const open = count(x, (s) => s !== "closed"), wt = x.worktrees.length;
      return `<div class="p${x.state === "done" || !x.id ? " off" : ""}" tabindex="0" ${x.id ? `data-id="${esc(x.id)}" data-g="p"` : ""} data-p="${esc(x.id)}"><b title="${esc(x.name)}">${esc(x.name)}</b>${chip(x)}<span class="k">${open} 個 session${wt ? `、${wt} 個 worktree` : ""}${x.burn && x.burn.month[0] ? `<span class="bn" title="燒了多少 token（含重讀的對話歷史）\n今天 ${tk(x.burn.day[0])}\n7 天 ${tk(x.burn.week[0])}，佔 Claude 用量 ${x.burn.week[1]}%\n30 天 ${tk(x.burn.month[0])}">7 天 ${tk(x.burn.week[0])}</span>` : ""}</span></div>`;
    }).join("") || '<div class="p"><b>還沒有專案</b></div>';
    for (const w of shown()) detail(w);
  }
  const ORD = ["waiting", "asking", "blocked", "stuck", "working", "finished", "idle", "failed", "shelved", "gone", "closed"];
  function row(s, pid) {
    const [lb, col, zh] = s.state === "closed" ? ["CLOSED", "#6b7a8f", "已關閉，對話紀錄還在"] : SP[s.state] || [s.state, "#888", s.state];
    return `<div class="r${s.state === "closed" ? " shut" : ""}"><span class="st" style="color:${col};border-color:${col}" title="${esc(zh)}">${esc(lb)}</span><span class="nm"${s.state === "closed" || !window.CHAT ? "" : ` data-chat="${esc(s.id)}" title="打開它的對話"`}>${esc(s.name)} ${window.modelChip ? modelChip(s.model) : ""}</span>`
      + `<span class="h">${esc(s.host)}${s.since ? " · " + ago(s.since) : ""}</span><select data-s="${esc(s.id)}" data-h="${esc(s.host)}" data-n="${esc(s.name)}" aria-label="歸到哪個專案"><option value="${esc(pid)}">歸到…</option>${P.items.filter((x) => x.id !== pid).map((x) => `<option value="${esc(x.id)}">${esc(x.name)}</option>`).join("")}${pid ? '<option value="-">未分類</option>' : ""}</select>${s.state === "closed" ? "" : `<button type="button" class="sdel" data-del="${esc(s.id)}" aria-label="刪除這個 session"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button>`}`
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
  function detail(w) {
    const D = w.D, $q = (s) => D.querySelector(s), list = all(), x = list.find((i) => i.id === w.cur) || list[0]; if (!x) { D.hidden = true; return; }
    if (D.contains(document.activeElement) && /^(SELECT|TEXTAREA)$/.test(document.activeElement.tagName)) return;  // 選單開著、正在打字：先不要重畫
    const cur = w.cur = x.id;
    $q(".whd span").textContent = "PROJECT · " + x.name;
    $q(".pls").innerHTML = list.map((i) => `<div class="pi${i.id === cur ? " on" : ""}" tabindex="0" data-p="${esc(i.id)}">${esc(i.name)}</div>`).join("");
    const ss = [...x.sessions].sort((a, b) => ORD.indexOf(a.state) - ORD.indexOf(b.state) || (b.since || 0) - (a.since || 0) || (b.tok ? b.tok[1] : 0) - (a.tok ? a.tok[1] : 0));
    const top = $q(".pmn").dataset.p === cur ? $q(".pmn").scrollTop : 0;
    $q(".pmn").innerHTML = `<h2>${esc(x.name)}</h2><div class="sub">${[PST[x.state], x.updated ? "摘要更新於 " + ago(x.updated).replace(/(分鐘|小時|天)$/, "$1前") : ""].filter(Boolean).join("，")}</div>`
      + (x.burn && x.burn.month[0] ? `<div class="bs" title="含重讀的對話歷史；佔比照 API 價換算，Qwen、Mistral 不算">${[["今天", "day"], ["7 天", "week"], ["30 天", "month"]].map(([t, k]) => `<div><b>${tk(x.burn[k][0])}</b> <span>token，${t}，佔 Claude 用量 ${x.burn[k][1]}%</span></div>`).join("")}</div>` : "")
      + `<h3>Session（${ss.length}）${window.NEWS ? `<button type="button" class="padd" data-new="${esc(x.id || "")}" aria-label="在這個專案開新的 session"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>新增</button>` : ""}</h3>${ss.map((s) => row(s, x.id)).join("") || '<div class="na">沒有 session</div>'}${x.old ? `<div class="na">另外 ${x.old.n} 個以前的 session：7 天 ${tk(x.old.tok[1])}、30 天 ${tk(x.old.tok[2])} token</div>` : ""}`
      + `<h3>Git worktree（${x.worktrees.length}）</h3>${x.worktrees.map((w) => `<div class="r"><span class="h">${esc(w.host)}</span><span class="nm">${esc(w.name)}<br><span class="h">${esc(w.branch)} → ${esc(w.base)}，${w.ahead} 個 commit 沒合併${w.dirty ? `，${w.dirty} 個檔案沒 commit` : ""}</span></span><span class="h">${w.files} 個檔案 <span class="wadd">+${w.add}</span> <span class="wdel">−${w.del}</span></span><button type="button" data-w="${esc(w.path)}">看改動</button></div>`).join("") || '<div class="na">沒有 worktree</div>'}`
      + (x.id ? `<h3>兩個 session 同時改時</h3><div class="tm" data-tm="${esc(x.id)}">${treeHtml(x.id)}</div><h3>摘要</h3><div class="sm">${esc(x.summary || "還沒有摘要")}${x.note ? "\n\n你的補充：" + esc(x.note) : ""}</div>` : '<div class="na">JARVIS 還看不出這些屬於哪個專案。用「歸到…」指定，之後就會記住。</div>');
    $q(".pmn").dataset.p = cur; $q(".pmn").scrollTop = top;
    for (const tx of D.querySelectorAll(".ask .tx")) tx.scrollTop = tx.scrollHeight;
    for (const s of ss) if (isAsk(s)) loadAsk(s);
    if (x.id) loadTree(x.id);
  }
  // ---- 每個資料夾自己選：project tree、git worktree、或不檢查 ----
  const TM = [["off", "未選擇（不檢查）"], ["tree", "project tree：共用資料夾，撞到同一個檔案才分開，做完自動合併"], ["wt", "git worktree：每個 session 各改各的，合併由你決定"]];
  function treeHtml(id) {
    const t = T[id];
    if (!t || !t.d) return `<div class="na">${t && t.err ? esc(t.err) : "正在找這個專案的資料夾…"}</div>`;
    return t.d.rows.map((r, i) => `<div class="r"><span class="nm" title="${esc(r.root)}">${esc(r.root.replace(/^\/home\/(?!nas)[^/]+/, "~"))}<br><span class="h">${r.group === "local" ? "這台電腦" : esc(r.group)}</span></span><select data-tmi="${i}" aria-label="${esc(r.root)} 兩個 session 同時改時怎麼分開"${t.busy ? " disabled" : ""}>${TM.map(([v, n]) => `<option value="${v}"${v === r.mode ? " selected" : ""}>${n}</option>`).join("")}</select></div>`).join("")
      + (t.d.rows.length ? "" : '<div class="na">找不到這個專案的 git 資料夾</div>') + [t.msg, t.err, ...t.d.notes].filter(Boolean).map((n) => `<div class="na">${esc(n)}</div>`).join("");
  }
  const paintTree = (id) => { for (const w of shown()) { const e = w.D.querySelector(".tm"); if (e && e.dataset.tm === id && !e.contains(document.activeElement)) e.innerHTML = treeHtml(id); } };
  async function loadTree(id, force) {
    const t = T[id]; if (t && !force && (t.busy || Date.now() - t.at < 60000)) return;
    T[id] = { ...t, at: Date.now() };
    const r = await fetch("/api/projects/tree?id=" + encodeURIComponent(id)).catch(() => null), j = r && r.ok ? await r.json().catch(() => null) : null;
    if (j) Object.assign(T[id], { d: j, err: "" }); else T[id].err = "讀不到這個專案的資料夾";
    paintTree(id);
  }
  async function pickTree(id, i, mode) {
    const t = T[id], row = t.d.rows[i]; Object.assign(t, { busy: true, err: "", msg: "" }); paintTree(id);
    const r = await fetch("/api/projects", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ action: "tree", project: id, group: row.group, root: row.root, mode }) }).catch(() => null);
    const j = r ? await r.json().catch(() => ({})) : {};
    t.busy = false;
    if (r && r.ok) { row.mode = mode; t.msg = "已切換，正在跑的 session 下一次改檔就會照這個。"; } else t.err = "沒有切換：" + (j.detail || "連不到 JARVIS");
    paintTree(id);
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
      if (b && b.dataset.new !== undefined) { NEWS.open({ project: b.dataset.new }); return; }   // 直接在這個專案開新的 session
      if (b && b.dataset.del) { const s = find(b.dataset.del); if (s && window.sessRemove) sessRemove(s, b).then((r) => { if (r !== null) { load(); if (typeof loadSess === "function") loadSess(); } }); return; }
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
      if (e.target.closest('[data-a="close"]')) D.hidden = true; else if (wt) window.WT && WT.open(wt.dataset.w); else if (p) { w.cur = p.dataset.p; detail(w); }
    });
    D.addEventListener("input", (e) => { const q = e.target.closest(".ask"); if (!q) return; draft[q.dataset.q] = e.target.value; e.target.style.height = "auto"; e.target.style.height = Math.min(180, e.target.scrollHeight + 2) + "px"; });
    D.addEventListener("keydown", (e) => { if (e.target.tagName !== "TEXTAREA") return; e.stopPropagation(); if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); sendText(e.target.closest(".ask").dataset.q); } else if (e.key === "Escape") e.target.blur(); });
    D.addEventListener("change", async (e) => {
      const s = e.target; if (s.tagName !== "SELECT") return;
      s.blur();
      if (s.dataset.tmi !== undefined) { pickTree(s.closest(".tm").dataset.tm, +s.dataset.tmi, s.value); return; }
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
    }, open, close, load, show(d) { P = d; draw(); },
  };
})();
