/* SKILLS 面板：每個 skill 做什麼、怎麼叫，設定什麼時候啟用、要不要給 session 用。後端：skills.py panel()／set_mode()、skillsync.py */
(function () {
  const esc = (t) => String(t ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const MODES = [["always", "預設開啟", "每句話都套用"], ["auto", "自動", "說到相關的事才用"], ["manual", "手動", "只有打指令才用"]];
  let S = { items: [] }, openName = "", busy = false, note = alert, q = "";
  document.head.insertAdjacentHTML("beforeend", `<style>
  #sklp { position: fixed; inset: 0; margin: auto; width: min(860px, 95vw); height: min(760px, 86vh); z-index: 999; display: flex; flex-direction: column; color: var(--text);
    background: rgba(6, 14, 22, .97); border: 1px solid rgba(var(--ac), .45); border-radius: 12px; box-shadow: 0 0 40px rgba(var(--ac), .22); pointer-events: auto; }
  #sklp[hidden] { display: none; }
  #sklp button { cursor: pointer; background: #0a1621; border: 1px solid rgba(var(--ac), .35); color: var(--cyan); border-radius: 6px; padding: 4px 10px; font: 12px var(--sans); }
  #sklp button:hover { background: rgba(var(--ac), .14); }
  #sklp .whd { display: flex; align-items: center; gap: 12px; padding: 10px 14px; border-bottom: 1px solid rgba(var(--ac), .2); font: 700 11px/1.2 var(--scifi); letter-spacing: .18em; color: var(--cyan); }
  #sklp .whd input { flex: 1; min-width: 0; background: #0a1621; border: 1px solid rgba(var(--ac), .25); color: var(--text); border-radius: 6px; padding: 5px 10px; font: 13px var(--sans); }
  #sklp .sum { padding: 9px 18px; color: var(--muted); font-size: 12.5px; border-bottom: 1px solid rgba(255,255,255,.06); }
  #sklp .ls { flex: 1; min-height: 0; overflow: auto; padding: 2px 18px 20px; }
  #sklp .s { display: grid; grid-template-columns: 1fr auto; gap: 3px 16px; align-items: start; padding: 11px 0; border-bottom: 1px solid rgba(255,255,255,.07); }
  #sklp .nm { cursor: pointer; font-size: 14px; font-weight: 600; background: none; border: 0; color: var(--text); padding: 0; text-align: left; } #sklp .nm:hover { background: none; color: var(--cyan); }
  #sklp .nm i { font: 12px var(--mono); color: var(--cyan); margin-left: 8px; opacity: .85; }
  #sklp .ds { grid-column: 1; color: var(--muted); font-size: 12.5px; line-height: 1.55; }
  #sklp .md { grid-row: 1 / 3; grid-column: 2; display: flex; } #sklp .md button { border-radius: 0; border-color: rgba(var(--ac), .3); color: var(--muted); margin-left: -1px; white-space: nowrap; }
  #sklp .md button:first-child { border-radius: 6px 0 0 6px; } #sklp .md button:last-child { border-radius: 0 6px 6px 0; }
  #sklp .md button[aria-pressed="true"] { background: rgba(var(--ac), .24); color: #ffe2b8; font-weight: 600; } #sklp .md button:disabled { opacity: .5; cursor: default; }
  #sklp .sum { white-space: pre-line; }
  #sklp .ss { grid-column: 1; margin-top: 3px; } #sklp .ss button { padding: 2px 9px; font-size: 11.5px; color: var(--muted); } #sklp .ss button[aria-pressed="true"] { color: #ffe2b8; border-color: rgba(var(--ac), .6); background: rgba(var(--ac), .16); }
  #sklp .more { grid-column: 1 / 3; margin-top: 6px; padding: 10px 14px; background: rgba(var(--ac), .06); border-radius: 8px; font-size: 12.5px; line-height: 1.7; white-space: pre-wrap; overflow-wrap: anywhere; }
  #sklp .more em { font-style: normal; color: var(--muted); }
  #sklp .pony { grid-column: 1 / 3; display: flex; flex-wrap: wrap; align-items: center; gap: 4px 12px; margin-top: 4px; font-size: 12.5px; color: var(--muted); } #sklp .pony .md { grid-row: auto; }
  @media (max-width: 640px) { #sklp .s { grid-template-columns: 1fr; } #sklp .md { grid-row: auto; grid-column: 1; margin-top: 4px; } #sklp .more, #sklp .pony { grid-column: 1; } }
  </style>`);
  document.body.insertAdjacentHTML("beforeend", '<div id="sklp" role="dialog" aria-label="Skills" hidden><div class="whd"><span>SKILLS</span><input type="search" placeholder="找 skill" aria-label="找 skill"><button type="button" data-a="close">close</button></div><div class="sum"></div><div class="ls"></div></div>');
  const D = document.getElementById("sklp"), $q = (s) => D.querySelector(s);
  const seg = (attr, list, now) => `<div class="md" role="group">${list.map(([v, t, tip]) => `<button type="button" ${attr}="${esc(v)}" aria-pressed="${v === now}" title="${esc(tip)}"${busy ? " disabled" : ""}>${esc(t)}</button>`).join("")}</div>`;
  function syncNote() {
    const y = S.sync; if (!y) return "";
    const n = S.items.filter((x) => x.session).length, bad = Object.keys(y.failed || {});
    if (!y.at) return `\nSession 也用 ${n} 個，正在同步到各台主機…`;
    return `\nSession 也用 ${n} 個，已同步到 ${(y.ok || []).join("、") || "—"}` + (bad.length ? `；${bad.join("、")} 連不上，晚點再試` : "") + `（${new Date(y.at * 1000).toTimeString().slice(0, 5)}）`;
  }
  function draw() {
    const on = S.items.filter((x) => x.mode === "always"), n = on.reduce((a, x) => a + x.cost, 0);
    $q(".sum").textContent = `預設開啟 ${on.length} 個（數量不限），每段對話固定多帶約 ${n} 字。「自動」說到相關的事才會帶進去；「手動」只有打指令才用。` + syncNote();
    const top = $q(".ls").scrollTop, ord = { always: 0, auto: 1, manual: 2 };
    const list = S.items.filter((x) => !q || (x.name + x.cmd + x.description + x.keywords.join(" ")).toLowerCase().includes(q)).sort((a, b) => ord[a.mode] - ord[b.mode] || b.used - a.used);
    $q(".ls").innerHTML = list.map((x) => `<div class="s" data-n="${esc(x.name)}"><button type="button" class="nm" data-a="more" aria-expanded="${openName === x.name}">${esc(x.name)}<i>${esc(x.cmd)}</i></button>${seg("data-m", MODES, x.mode)}<div class="ds">${esc(x.description)}</div><div class="ss"><button type="button" data-s="${x.session ? 0 : 1}" aria-pressed="${!!x.session}" title="${esc(x.cmd.length > 1 && /^\/[a-z0-9-]+$/.test(x.cmd) ? "同步到各台主機，所有 Claude Code session（Claude、Qwen、Mistral 開的都算）都能用，也能打 " + x.cmd + " 叫它" : "沒有英文指令，session 叫不到")}"${busy || !/^\/[a-z0-9-]+$/.test(x.cmd) ? " disabled" : ""}>${x.session ? "Session 也用" : "只給 JARVIS"}</button></div>`
      + (x.cmd === "/ponytail" && S.ponyLevels ? `<div class="pony"><span>JARVIS 新開的 session 寫程式時</span>${seg("data-l", Object.entries(S.ponyLevels).map(([k, t]) => [k, { lite: "輕", full: "標準", ultra: "嚴格", off: "關" }[k] || k, t]), S.pony)}<span>${esc(S.ponyLevels[S.pony])}</span></div>` : "")
      + (openName === x.name ? `<div class="more"><em>會觸發的說法：</em>${esc(x.keywords.join("、")) || "沒有"}\n<em>用過：</em>${x.used ? `${x.used} 次，最近 ${esc(x.last)}` : "還沒用過"}\n<em>步驟：</em>\n${esc(x.steps)}</div>` : "") + "</div>").join("") || '<div class="s"><div class="ds">找不到</div></div>';
    $q(".ls").scrollTop = top;
  }
  async function load() { try { const r = await fetch("/api/skills"); if (r.ok) S = await r.json(); draw(); } catch { $q(".sum").textContent = "讀不到，等一下再開一次"; } }
  async function save(body) {
    if (busy) return; busy = true; draw();
    const r = await fetch("/api/skills", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) }).catch(() => null);
    busy = false; if (!r || !r.ok) note("沒有改成功"); await load();
  }
  D.addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    const n = b.closest(".s") && b.closest(".s").dataset.n;
    if (b.dataset.a === "close") close();
    else if (b.dataset.a === "more") { openName = openName === n ? "" : n; draw(); }
    else if (b.dataset.m && b.getAttribute("aria-pressed") !== "true") save({ name: n, mode: b.dataset.m });
    else if (b.dataset.s) save({ name: n, session: b.dataset.s === "1" });
    else if (b.dataset.l && b.getAttribute("aria-pressed") !== "true") save({ pony: b.dataset.l });
  });
  $q("input").addEventListener("input", (e) => { q = e.target.value.trim().toLowerCase(); draw(); });
  function open() { D.hidden = false; q = $q("input").value = ""; load(); $q("input").focus({ preventScroll: true }); }
  function close() { D.hidden = true; }
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !D.hidden && !e.defaultPrevented) { e.preventDefault(); close(); } });
  window.SKL = { open, close, set alert(f) { note = f; } };
})();
