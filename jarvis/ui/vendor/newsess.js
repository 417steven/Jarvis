/* SESSIONS 面板的「＋」：開新 session（桌面版、手機版共用）。後端：newsession.py。NEWS.button(標題列, 插在誰前面)；NEWS.open()
   PROJECTS 面板的「＋」：新增專案，用同一個視窗的另一張表單。後端：projects.create。NEWS.project(標題列, 插在誰前面) */
(function () {
  const esc = (t) => String(t ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const API = "api/sessions/new", MN = { opus: "Opus", sonnet: "Sonnet", haiku: "Haiku", fable: "Fable", qwen: "QWEN4", mistral: "MISTRAL-5-NANO" };
  let O = null, busy = false, autoDir = "", done = () => {};
  document.head.insertAdjacentHTML("beforeend", `<style>
  .spAdd { position: relative; width: 21px; height: 21px; padding: 0; margin-left: 8px; background: none; border: 1px solid rgba(var(--ac), .45); border-radius: 4px; color: var(--cyan); cursor: pointer; }
  .spAdd[hidden] { display: none; } #shead .spAdd { width: 40px; height: 40px; border-radius: 12px; margin: 0 8px 0 auto; } #shead .spAdd { --pl: 8px; --pw: 1px; }
  .spAdd:hover { background: rgba(var(--ac), .16); }
  /* 加號：橫、直兩筆都從按鈕正中心往兩邊畫。用圖示的話 Edge 會把它對齊到整數像素，跟外框差 1px，看起來歪。
     線粗 1.5px（--pw 是一半）、長 9px，跟其他線條圖示一樣（主人 2026-12-24：原本 2px、12px 太粗太大）。按鈕裡面要是單數寬高，線才不會糊成兩格 */
  .spAdd::before, .spAdd::after { content: ""; position: absolute; inset: 0; --d: 90deg; --e: 180deg; background: linear-gradient(var(--d), #0000 calc(50% - var(--pw, .75px)), currentColor 0 calc(50% + var(--pw, .75px)), #0000 0); mask: linear-gradient(var(--e), #0000 calc(50% - var(--pl, 4.5px)), #000 0 calc(50% + var(--pl, 4.5px)), #0000 0); }
  .spAdd::after { --d: 180deg; --e: 90deg; }
  #nsp { position: fixed; inset: 0; margin: auto; width: min(560px, 95vw); height: fit-content; max-height: 92vh; display: flex; flex-direction: column; z-index: 1000; color: var(--text); pointer-events: auto; box-sizing: border-box;
    background: rgba(6, 14, 22, .98); border: 1px solid rgba(var(--ac), .45); border-radius: 12px; box-shadow: 0 0 40px rgba(var(--ac), .22); }
  #nsp[hidden], #nsp [hidden] { display: none !important; } #nsp * { box-sizing: border-box; }
  #nsp .whd { display: flex; align-items: center; justify-content: space-between; padding: 10px 16px 10px 20px; border-bottom: 1px solid rgba(var(--ac), .2); font: 700 11px/1.2 var(--scifi, sans-serif); letter-spacing: .18em; color: var(--cyan); }
  #nsp button { cursor: pointer; background: #0a1621; border: 1px solid rgba(var(--ac), .35); color: var(--cyan); border-radius: 8px; padding: 6px 12px; font: 13px var(--sans, sans-serif); } #nsp button:hover { background: rgba(var(--ac), .14); } #nsp button:disabled { opacity: .5; cursor: default; }
  #nsp .whd { flex: none; } #nsp form { flex: 1; min-height: 0; overflow: auto; align-content: start; display: grid; grid-template-columns: 1fr 1fr; gap: 16px 16px; padding: 16px 20px 20px; }
  #nsp label { display: grid; gap: 4px; min-width: 0; font: 12px/1.4 var(--sans, sans-serif); color: var(--text); align-content: start; } #nsp .w { grid-column: 1 / 3; } #nsp label i { font-style: normal; color: var(--muted, #8a97a5); }
  #nsp select, #nsp input, #nsp textarea { width: 100%; min-width: 0; background-color: #0a1621; border: 1px solid rgba(var(--ac), .3); color: var(--text); border-radius: 8px; padding: 8px 10px; font: 14px/1.4 var(--sans, sans-serif); } @supports not (appearance: base-select) { #nsp option { background: #0a1621; color: #e8eef4; } }
  #nsp select:focus, #nsp input:focus, #nsp textarea:focus { outline: 2px solid rgba(var(--ac), .7); outline-offset: 0; } #nsp textarea { resize: vertical; min-height: 84px; }
  #nsp .nmr { display: flex; gap: 8px; } #nsp .nmr button { white-space: nowrap; }
  #nsp .er { color: #ff8f8f; font-size: 13px; line-height: 1.5; white-space: pre-wrap; overflow-wrap: anywhere; } #nsp .ft { display: flex; justify-content: flex-end; gap: 10px; } #nsp .go { background: rgba(var(--ac), .24) !important; color: #ffe2b8 !important; font-weight: 600 !important; }
  #nsp .tkrow { display: flex; align-items: center; gap: 12px; font: 13px/1.4 var(--sans, sans-serif); color: var(--text); } #nsp .tkrow i { font-style: normal; font-size: 12px; color: var(--muted, #8a97a5); }
  #nsp .tsw, #nsp .tsw:hover { flex: none; width: 32px; height: 16px; padding: 0; border: 0; border-radius: 8px; background: rgba(255, 255, 255, .14); position: relative; }
  #nsp .tsw::after { content: ""; position: absolute; top: 2px; left: 2px; width: 12px; height: 12px; border-radius: 50%; background: #9aa7b1; transition: left .15s ease, background-color .15s ease; }
  #nsp .tsw[aria-checked="true"] { background: rgba(var(--ac), .45); } #nsp .tsw[aria-checked="true"]::after { left: 18px; background: rgb(var(--ac)); }
  #nsp input::-webkit-calendar-picker-indicator { display: none !important; }   /* 資料夾建議的小三角是瀏覽器自己畫的字元，不要 */
  #nsp.wsz { container-type: size; } #nsp.wsz textarea { height: max(84px, 100cqh - 530px); }
  @media (max-width: 520px) { #nsp select, #nsp input, #nsp textarea { font-size: 16px; } }
  </style>`);
  document.body.insertAdjacentHTML("beforeend", `<div id="nsp" role="dialog" aria-label="新增 session" hidden><div class="whd"><span>NEW SESSION</span><button type="button" data-a="close">close</button></div><form autocomplete="off">
    <label>專案 <i>選填</i><select name="project"></select></label><label>裝置 <i>必填</i><select name="host" required></select></label>
    <label class="w" id="nspNew" hidden>新專案的名稱<input name="new_project" maxlength="30"></label>
    <label>模型<select name="model"></select></label><label>Effort<select name="effort"></select></label>
    <label class="w" id="nspAcct" hidden>帳號 <i>這台有不只一個 Claude 帳號：選這個 session 要用哪一個，開了之後不能換</i><select name="acct"></select></label>
    <label class="w">Session 名稱 <i>選填，空著按 Tab 讓 Jarvis 取</i><span class="nmr"><input name="name" maxlength="64" spellcheck="false"><button type="button" data-a="name">幫我取</button></span></label>
    <label class="w">任務 <i>選填，不填就先待命，之後再叫 Jarvis 傳給它</i><textarea name="task" rows="3" maxlength="8000"></textarea></label>
    <label class="w">資料夾 <i id="nspDirTip"></i><input name="cwd" list="nspDirs" spellcheck="false" maxlength="400"><datalist id="nspDirs"></datalist></label>
    <div class="er w" role="alert" hidden></div><div class="ft w"><button type="submit" class="go">開始</button></div></form>
    <form class="pj" autocomplete="off" hidden><label class="w">專案名稱 <i>必填</i><input name="name" maxlength="30" required spellcheck="false"></label>
    <label class="w">目標 <i>選填，讓 Jarvis 知道這個專案要做什麼</i><textarea name="goal" rows="3" maxlength="300"></textarea></label>
    <div class="w tkrow" hidden><button type="button" class="tsw bare" role="switch" aria-checked="false" data-a="tko" aria-label="Jarvis, take over"></button><span>Jarvis, take over</span><i>建立後先擬分工計畫給你看，按開工才會開 session</i></div>
    <label class="w tkx" hidden>裝置<select name="host"></select></label>
    <label class="w tkx" hidden>專案的資料夾 <i>必填，要是那台已經有的資料夾</i><input name="root" list="nspRoots" spellcheck="false" maxlength="400"><datalist id="nspRoots"></datalist></label>
    <div class="er w" role="alert" hidden></div><div class="ft w"><button type="submit" class="go">新增</button></div></form></div>`);
  const D = document.getElementById("nsp"), F = D.querySelector("form"), G = D.querySelector(".pj"), f = (n) => F.elements[n], $q = (s) => D.querySelector(s);
  const opt = (v, t, dis) => `<option value="${esc(v)}"${dis ? " disabled" : ""}>${esc(t)}</option>`;
  const err = (t, form = F) => { const e = form.querySelector(".er"); e.textContent = t || ""; e.hidden = !t; if (t) e.scrollIntoView({ block: "nearest" }); };
  const host = () => O && O.hosts.find((h) => h.id === f("host").value), proj = () => O && O.projects.find((p) => p.id === f("project").value);
  function fill() {  // 裝置或專案變了：更新能選的模型、資料夾
    const h = host(), p = proj(), m = f("model").value, e = f("effort").value;
    f("model").innerHTML = opt("", "照那台的設定") + (h ? h.models : []).filter((x) => x.id).map((x) => opt(x.id, (MN[x.id] || x.name) + ((O.vers || {})[x.id] ? " " + O.vers[x.id] : ""))).join("");
    f("model").value = [...f("model").options].some((x) => x.value === m) ? m : "";
    const no = O.no_effort[f("model").value] || [];
    f("effort").innerHTML = opt("", "預設") + O.efforts.map((x) => opt(x, x + (no.includes(x) ? "（這個模型不支援）" : ""), no.includes(x))).join("");
    f("effort").value = no.includes(e) ? "" : e;
    $q("#nspNew").hidden = f("project").value !== "+";
    // 帳號：那台另外加過帳號（session 視窗打 /login 加的）才有這一欄；還沒登入的不能選
    const ac = (h && h.accts) || [], av = f("acct").value, mail = (m) => /[?&]demo\b/.test(location.search) ? String(m).replace(/^(.)[^@]*/, "$1***") : m;
    $q("#nspAcct").hidden = ac.length < 2;
    f("acct").innerHTML = ac.map((a) => opt(a.name, (a.name || "預設") + " · " + (a.in == null ? "查不到登入狀態" : a.in ? (a.email ? mail(a.email) : "已登入") + (a.plan ? "（" + a.plan + "）" : "") : "還沒登入"), a.in === false)).join("");
    f("acct").value = ac.some((a) => a.name === av && a.in !== false) ? av : "";
    $q("#nspDirs").innerHTML = (h ? h.dirs : []).map((d) => `<option value="${esc(d)}">`).join("");
    const dir = (h && p && p.dirs[h.id]) || "";
    if (!f("cwd").value || f("cwd").value === autoDir) f("cwd").value = dir;  // 主人自己填的不要蓋掉
    autoDir = dir;
    $q("#nspDirTip").textContent = h && h.windows ? "必填，要是那台已經信任過的資料夾" : dir ? "這個專案在這台用的位置" : "選填，空著就用家目錄";
  }
  const post = async (b, url = API) => {
    const r = await fetch(url, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(b) });
    let j = {}; try { j = await r.json(); } catch {}
    if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : "失敗（" + r.status + "）");
    return j;
  };
  const pname = () => (f("project").value === "+" ? f("new_project").value : (proj() || {}).name || "").trim();
  async function name() {
    const b = $q('[data-a="name"]'), n = f("name"); if (b.disabled) return;
    b.disabled = true; b.textContent = "取名中…"; err("");
    try { const j = await post({ action: "name", project: pname(), task: f("task").value, host: f("host").value, cwd: f("cwd").value }); if (!n.value) { n.value = j.name; n.focus(); n.select(); } } catch (e) { err("取不了名稱：" + e.message); }
    b.disabled = false; b.textContent = "幫我取";
  }
  f("name").addEventListener("keydown", (e) => { if (e.key === "Tab" && !e.shiftKey && !e.isComposing && !f("name").value.trim()) { e.preventDefault(); f("name").value = ""; name(); } });
  F.addEventListener("change", (e) => { if (["project", "host", "model"].includes(e.target.name)) { fill(); if (e.target.value === "+") f("new_project").focus(); } });
  F.addEventListener("submit", async (e) => {
    e.preventDefault(); if (busy) return;
    if (f("project").value === "+" && !f("new_project").value.trim()) { err("新專案要給名稱"); f("new_project").focus(); return; }
    if (host() && host().windows && !f("cwd").value.trim()) { err("這台是 Windows，要填資料夾"); f("cwd").focus(); return; }
    const b = Object.fromEntries(["host", "model", "effort", "name", "task", "cwd"].map((k) => [k, f(k).value.trim()]));
    if (f("project").value === "+") b.new_project = f("new_project").value.trim(); else b.project = f("project").value;
    if (!$q("#nspAcct").hidden && f("acct").value) b.acct = f("acct").value;
    busy = true; const g = $q(".go"); g.disabled = true; g.textContent = "開啟中…"; err("");
    try { await post(b); F.reset(); const re = () => { if (done) done(); if (window.PRJ && PRJ.load) PRJ.load(); }; close(); re(); [2500, 6000].forEach((t) => setTimeout(re, t)); } catch (x) { err(x.message); }
    busy = false; g.disabled = false; g.textContent = "開始";
  });
  D.addEventListener("click", (e) => { const a = e.target.closest("[data-a]"); if (!a) return; if (a.dataset.a === "close") close(); else if (a.dataset.a === "tko") tko(a.getAttribute("aria-checked") !== "true"); else { f("name").value = ""; name(); } });
  // 新增專案時就交給 Jarvis 分工（vendor/projects.js 的 PRJ.takeover）：多填在哪一台、哪個資料夾
  const tkOn = () => G.querySelector(".tsw").getAttribute("aria-checked") === "true", tkHosts = () => (O ? O.hosts : []).filter((h) => !h.windows);
  const tkDirs = () => { const h = tkHosts().find((x) => x.id === G.elements.host.value); $q("#nspRoots").innerHTML = (h ? h.dirs : []).map((d) => `<option value="${esc(d)}">`).join(""); };
  async function tko(on) {
    G.querySelector(".tsw").setAttribute("aria-checked", String(on)); for (const x of G.querySelectorAll(".tkx")) x.hidden = !on;
    if (!on) return;
    try { if (!O) { const r = await fetch(API); if (!r.ok) throw new Error(r.status); O = await r.json(); } } catch (x) { err("讀不到有哪些裝置：" + x.message, G); return; }
    const h = G.elements.host, was = h.value; h.innerHTML = tkHosts().map((x) => opt(x.id, x.id === "local" ? "local（這台）" : x.id)).join(""); if (was) h.value = was;
    tkDirs(); G.elements.root.focus({ preventScroll: true });
  }
  G.addEventListener("change", (e) => { if (e.target.name === "host") tkDirs(); });
  G.addEventListener("submit", async (e) => {
    e.preventDefault(); if (busy) return;
    const tk = tkOn() ? { goal: G.elements.goal.value.trim(), host: G.elements.host.value, root: G.elements.root.value.trim() } : null;
    if (tk && !tk.root) { err("要交給 Jarvis 分工，得先填專案的資料夾", G); G.elements.root.focus(); return; }
    const b = G.querySelector(".go"); busy = b.disabled = true; b.textContent = "新增中…"; err("", G);
    try { const j = await post({ action: "new", name: G.elements.name.value, goal: G.elements.goal.value }, "api/projects"); G.reset(); tko(false); close(); await PRJ.load(); PRJ.open(j.id); if (tk) PRJ.takeover(j.id, tk); }
    catch (x) { err(x.message === "不認得的 action" ? "JARVIS 重啟一次之後，才能新增專案" : x.message, G); }
    busy = b.disabled = false; b.textContent = "新增";
  });
  function show(p) { G.querySelector(".tkrow").hidden = !(window.PRJ && PRJ.takeover); F.hidden = p; G.hidden = !p; $q(".whd span").textContent = p ? "NEW PROJECT" : "NEW SESSION"; D.setAttribute("aria-label", p ? "新增專案" : "新增 session"); D.hidden = false; err("", p ? G : F); }
  async function open(o) {   // o.project：先選好這個專案（從專案視窗按「新增」）
    show(false);
    try {
      const r = await fetch(API); if (!r.ok) throw new Error(r.status); O = await r.json();
      const p = f("project").value, h = f("host").value;  // 上次填到一半關掉的還在
      f("project").innerHTML = opt("", "不指定") + O.projects.map((x) => opt(x.id, x.name)).join("") + opt("+", "新專案…"); f("project").value = o && typeof o.project === "string" ? o.project : p;
      f("host").innerHTML = '<option value="" disabled selected hidden>選一台</option>' + O.hosts.map((x) => opt(x.id, x.id === "local" ? "local（這台）" : x.id)).join(""); if (h) f("host").value = h;
      fill(); f("project").focus({ preventScroll: true });
    } catch (x) { err("讀不到選項：" + x.message); }
  }
  function close() { D.hidden = true; }
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !D.hidden && !e.defaultPrevented) { e.preventDefault(); e.stopPropagation(); close(); } });
  function plus(box, before, label, fn) {
    const b = document.createElement("button"); b.type = "button"; b.className = "spAdd"; b.title = label; b.setAttribute("aria-label", label);
    b.onclick = (e) => { e.stopPropagation(); fn(); }; box.insertBefore(b, before); return b;
  }
  window.NEWS = { open, close, button(box, before, reload) { done = reload; return plus(box, before, "開新的 session", () => open()); },
    project: (box, before) => plus(box, before, "新增專案", () => { show(true); G.elements.name.focus({ preventScroll: true }); }) };
})();
