/* MCP 面板：外部 MCP server 的清單、新增、開關、刪除。齒輪裡的「MCP」或打 /mcp 開。設定存在 server 的 data/mcp.json，下一則訊息就生效。
   桌面程式：有開「光球」的 server 接上時，叫桌面程式在螢幕右下角顯示 JARVIS 光球（按住說話＝Alt+J），並把目前的狀態傳過去。 */
(function () {
  const esc = (t) => String(t ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  document.head.insertAdjacentHTML("beforeend", `<style>
  #mcpp { position: fixed; inset: 0; margin: auto; width: min(560px, 95vw); height: min(620px, 86vh); z-index: 999; display: flex; flex-direction: column; color: var(--text);
    background: rgba(6, 14, 22, .97); border: 1px solid rgba(var(--ac), .45); border-radius: var(--wr, 12px); box-shadow: 0 0 40px rgba(var(--ac), .22); pointer-events: auto; }
  #mcpp[hidden] { display: none; }
  #mcpp button { cursor: pointer; background: #0a1621; border: 1px solid rgba(var(--ac), .35); color: var(--cyan); border-radius: 8px; padding: 4px 10px; font: 12px var(--sans); }
  #mcpp button:hover { background: rgba(var(--ac), .14); }
  #mcpp button.del { color: #ff8a80; border-color: rgba(255, 110, 100, .4); } #mcpp button.del.sure { background: rgba(255, 80, 70, .25); color: #fff; }
  #mcpp .whd { display: flex; align-items: center; gap: 8px; padding: 10px 16px; border-bottom: 1px solid rgba(var(--ac), .2); font: 700 11px/1.2 var(--scifi); letter-spacing: .18em; color: var(--cyan); }
  #mcpp .whd span { flex: 1; }
  #mcpp .sum { padding: 8px 16px; color: var(--muted); font-size: 12px; line-height: 1.55; border-bottom: 1px solid rgba(255,255,255,.06); }
  #mcpp .ls { flex: 1; min-height: 0; overflow: auto; padding: 6px 12px; }
  #mcpp .it { padding: 10px 6px; border-bottom: 1px solid rgba(255,255,255,.07); }
  #mcpp .t1 { display: flex; align-items: center; gap: 8px; } #mcpp .t1 b { font: 600 14px var(--sans); flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  #mcpp .dot { width: 9px; height: 9px; border-radius: 50%; flex: none; background: #59636b; } #mcpp .dot.up { background: #4be08a; box-shadow: 0 0 8px #4be08a; } #mcpp .dot.down { background: #e8a33a; }
  #mcpp .st { font-size: 12px; color: var(--muted); } #mcpp .st.up { color: #4be08a; } #mcpp .st.bad { color: #ff8a80; }
  #mcpp .url { color: var(--muted); font: 12px var(--mono, monospace); margin: 4px 0 8px 20px; word-break: break-all; }
  #mcpp .tag { font: 11px var(--mono, monospace); padding: 1px 6px; border: 1px solid rgba(var(--ac), .35); border-radius: 4px; color: var(--cyan); }
  #mcpp .sw { display: flex; flex-wrap: wrap; gap: 16px; margin-left: 20px; align-items: center; }
  #mcpp label { display: flex; align-items: center; gap: 6px; font-size: 12px; cursor: pointer; }
  #mcpp input[type=checkbox] { appearance: none; flex: none; width: 30px; height: 16px; border-radius: 8px; background: rgba(255,255,255,.12); position: relative; cursor: pointer; margin: 0; }
  #mcpp input[type=checkbox]::after { content: ""; position: absolute; top: 2px; left: 2px; width: 12px; height: 12px; border-radius: 50%; background: #9aa7b1; transition: left .15s; }
  #mcpp input[type=checkbox]:checked { background: rgba(var(--ac), .45); } #mcpp input[type=checkbox]:checked::after { left: 16px; background: rgb(var(--ac)); }
  #mcpp .sw .del { margin-left: auto; }
  #mcpp .none { padding: 24px 8px; color: var(--muted); font-size: 13px; text-align: center; }
  #mcpp form { display: grid; grid-template-columns: 1fr 2fr auto auto; gap: 6px; padding: 10px 12px 12px; border-top: 1px solid rgba(var(--ac), .2); }
  #mcpp form .hd { grid-column: 1 / -1; font: 700 11px var(--scifi); letter-spacing: .16em; color: var(--cyan); }
  #mcpp form input, #mcpp form select { min-width: 0; background: #08121b; border: 1px solid rgba(var(--ac), .3); color: var(--text); border-radius: 8px; padding: 6px 8px; font: 12px var(--sans); outline: none; }
  #mcpp form input:focus { border-color: rgba(var(--ac), .8); }
  #mcpp .err { grid-column: 1 / -1; color: #ff8a80; font-size: 12px; min-height: 0; }
  @media (max-width: 560px) { #mcpp form { grid-template-columns: 1fr 1fr; } }
  </style>`);
  document.body.insertAdjacentHTML("beforeend", '<div id="mcpp" role="dialog" aria-label="MCP" hidden><div class="whd"><span>MCP</span><button type="button" data-a="re">重新檢查</button><button type="button" data-a="close">close</button></div>'
    + '<div class="sum">外部工具（MCP server）：接上後 JARVIS 就能用它的工具。只接 http／sse；設定改了下一則訊息就生效。開著的 server 會把工具說明帶進每一輪，用不到的就關掉省 token。</div>'
    + '<div class="ls"></div><form autocomplete="off"><div class="hd">新增 MCP</div><input name="name" placeholder="名字（英數、- 、_）" required><input name="url" placeholder="網址，例如 http://127.0.0.1:8765/mcp" required>'
    + '<select name="type"><option value="http">http</option><option value="sse">sse</option></select><button type="submit">新增</button><div class="err"></div></form></div>');
  const D = document.getElementById("mcpp"), $q = (s) => D.querySelector(s), F = D.querySelector("form");
  let items = [], sure = "", orb = false;
  async function api(body) {
    const r = await fetch("/api/mcp", body ? { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) } : {});
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.detail || "失敗（" + r.status + "）");
    items = j.items || []; setOrb(!!j.orb); return j;
  }
  function draw() {
    const L = $q(".ls");
    if (!items.length) { L.innerHTML = '<div class="none">還沒有接任何 MCP。在下面填名字和網址新增。</div>'; return; }
    L.innerHTML = items.map((x) => {
      const st = !x.enabled ? ["", "已關閉"] : !x.ok ? ["bad", "設定不能用"] : x.up ? ["up", "已接上"] : ["", "沒在跑（開了會自動接上）"];
      return `<div class="it" data-n="${esc(x.name)}"><div class="t1"><span class="dot ${x.enabled ? (x.up ? "up" : "down") : ""}"></span><b>${esc(x.name)}</b>`
        + `${x.windows ? '<span class="tag">WINDOWS</span>' : ""}<span class="tag">${esc(x.type)}</span><span class="st ${st[0]}">${st[1]}</span></div>`
        + `<div class="url">${esc(x.url)}</div><div class="sw">`
        + `<label title="關掉＝JARVIS 不接這個 server"><input type="checkbox" data-k="enabled"${x.enabled ? " checked" : ""}>啟用</label>`
        + `<label title="接上時桌面程式在螢幕右下角顯示 JARVIS 光球，按住說話"><input type="checkbox" data-k="orb"${x.orb ? " checked" : ""}>光球</label>`
        + `<label title="每次用它的工具前先跳核准卡片（建議開著）"><input type="checkbox" data-k="approve"${x.approve ? " checked" : ""}>每次核准</label>`
        + `<button type="button" class="del${sure === x.name ? " sure" : ""}" data-a="del">${sure === x.name ? "確定刪除？" : "刪除"}</button></div></div>`;
    }).join("");
  }
  const err = (t) => { $q(".err").textContent = t || ""; };
  async function load() { try { await api(); err(""); } catch (e) { err(e.message); } draw(); }
  D.addEventListener("change", async (e) => {
    const k = e.target.dataset && e.target.dataset.k, it = e.target.closest(".it"); if (!k || !it) return;
    if (k === "approve" && !e.target.checked && !confirm("關掉之後，JARVIS 用這個 server 的工具不會再先問你。確定嗎？")) { e.target.checked = true; return; }
    try { await api({ action: "edit", name: it.dataset.n, [k]: e.target.checked }); err(""); } catch (x) { err(x.message); } draw();
  });
  D.addEventListener("click", async (e) => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.a === "close") close();
    else if (b.dataset.a === "re") { b.disabled = true; await load(); b.disabled = false; }
    else if (b.dataset.a === "del") {
      const n = b.closest(".it").dataset.n;
      if (sure !== n) { sure = n; draw(); setTimeout(() => { if (sure === n) { sure = ""; draw(); } }, 4000); return; }
      sure = ""; try { await api({ action: "remove", name: n }); err(""); } catch (x) { err(x.message); } draw();
    }
  });
  F.addEventListener("submit", async (e) => {
    e.preventDefault(); const b = F.querySelector("button"); b.disabled = true; b.textContent = "連線中…";
    try { await api({ action: "add", name: F.name.value, url: F.url.value, type: F.type.value }); F.reset(); err(""); } catch (x) { err(x.message); }
    b.disabled = false; b.textContent = "新增"; draw();
  });
  function open() { D.hidden = false; draw(); load(); }
  function close() { D.hidden = true; sure = ""; }
  function toggle() { D.hidden ? open() : close(); }
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !D.hidden && !e.defaultPrevented) { e.preventDefault(); close(); } });

  // ---- 桌面程式的光球 ----
  const desk = () => window.pywebview && window.pywebview.api && window.pywebview.api.mcp_orb;
  function setOrb(on) {
    if (on === orb) return; orb = on;
    if (desk()) try { window.pywebview.api.mcp_orb(on, document.documentElement.classList.contains("rbk") ? "rbk" : ""); } catch {}
  }
  let last = "";
  function state() {   // 給光球的狀態：hold（按住說話）、listen、think、speak、idle
    const h = document.getElementById("hud"), c = h ? h.className : "";
    return /\bptt\b/.test(c) || (window.ptt && ptt.on) ? "hold" : /speaking/.test(c) ? "speak" : /busy|thinking|working/.test(c) ? "think" : /hearing|listening/.test(c) ? "listen" : "idle";
  }
  setInterval(() => {
    if (!orb && !window.ctlOn || !window.pywebview || !window.pywebview.api || !window.pywebview.api.orb_state) return;
    const s = state(); if (s !== last) { last = s; try { window.pywebview.api.orb_state(s); } catch {} }
  }, 250);
  const poll = () => { if (!desk() || (typeof DEMO !== "undefined" && DEMO)) return; api().then(() => { if (!D.hidden) draw(); }).catch(() => {}); };
  addEventListener("pywebviewready", poll); setTimeout(poll, 3000); setInterval(poll, 15000);
  window.MCPP = { open, close, toggle };
})();
