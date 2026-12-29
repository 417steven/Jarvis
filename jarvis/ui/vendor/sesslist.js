/* Sessions 清單共用（桌面版、手機版）：按住一列上下拖曳排序（只在同一組 data-g 裡）、按 × 刪除。
   每一列要有 data-id；sessList(清單元素, {api, get, reload, alert}) */
window.modelVers = window.modelVers || {};  // 每一家 Claude 模型現在的版本（伺服器給的：{sonnet: "5.6"…}），只寫「sonnet」的時候補上
window.modelName = (m) => {  // 主人 2026-12-26：顯示模型一律帶版本（Sonnet 5.6，不是 Sonnet）
  m = String(m || ""); if (!m) return "";
  const c = /^claude-([a-z]+)-(\d+)(?:-(\d{1,2})(?!\d))?/.exec(m), up = (s) => s[0].toUpperCase() + s.slice(1);
  if (c) return up(c[1]) + " " + c[2] + (c[3] ? "." + c[3] : "");
  const f = /^(opus|sonnet|haiku|fable)$/i.exec(m.trim());
  return f ? up(f[1].toLowerCase()) + (modelVers[f[1].toLowerCase()] ? " " + modelVers[f[1].toLowerCase()] : "") : up(m);
};
window.modelChip = (m) => {  // 每個 session 用的模型；綠色＝LiteLLM 閘道的模型，不吃 Claude 額度
  if (!m) return "";
  const c = /^(?:claude-)?(opus|sonnet|haiku|fable)\b/i.test(m), t = modelName(m);
  const col = c ? "#b9a48c" : "#5fe3b0", e = (s) => s.replace(/[&<>"]/g, "");
  return `<span class="mdl" style="color:${col};border:1px solid ${col}66;border-radius:4px;padding:0 4px;font:600 11px var(--mono, monospace);white-space:nowrap" title="${e(m)}">${e(t)}</span>`;
};
window.tk = (n) => n >= 1e9 ? (n / 1e9).toFixed(1) + "B" : n >= 1e8 ? Math.round(n / 1e6) + "M" : n >= 1e5 ? (n / 1e6).toFixed(1) + "M" : n >= 1e3 ? Math.round(n / 1e3) + "K" : String(n || 0);
window.tokChip = (t) => t && t[1] ? `<span class="tok" style="white-space:nowrap" title="燒了多少 token（含重讀的對話歷史）\n今天 ${tk(t[0])}\n7 天 ${tk(t[1])}\n30 天 ${tk(t[2])}">${t[0] ? "今天 " + tk(t[0]) : "7 天 " + tk(t[1])}</span>` : "";
/* 按住一列上下拖曳排序（主人 2026-12-23：不要拖曳把手，按住那一列就能拖，按住時那一列浮起來）。Sessions、Projects、待辦共用。
   滑鼠：按住不動 0.16 秒、或按著移動一點，那一列就浮起來跟著走，被擠開的列滑過去；放開就存。沒浮起來就放開 = 點一下。
   手指：還是抓左邊的把手（.sgrip），整列都能拖的話會跟捲動打架。
   rowDrag(清單, { rows: 哪些列可以拖, save(ids): 順序變了, reload(): 放開之後 }) → { dragging } */
window.rowDrag = (box, o = {}) => {
  const S = { dragging: false }, sel = o.rows || "[data-id]", ids = () => [...box.querySelectorAll(sel)].map((x) => x.dataset.id);
  box.addEventListener("pointerdown", (e) => {
    if (e.button || S.dragging) return;
    const grip = e.target.closest(".sgrip"), row = e.target.closest(sel);
    if (!row || !box.contains(row)) return;
    if (!grip && (e.pointerType === "touch" || e.target.closest("button, a, select, input, textarea, label"))) return;
    if (grip) { e.preventDefault(); e.stopPropagation(); }
    const before = ids().join(), x0 = e.clientX, y0 = e.clientY; let up = false, moved = false, grabY = 0, y = y0, timer = 0;
    S.dragging = true;   // 從按下去那一刻就算：清單這時候重畫的話，手上按著的那一列會被換掉
    const quit = () => { clearTimeout(timer); for (const [t, f] of evs) removeEventListener(t, f); S.dragging = false; };
    // 浮起來的那一列跟著滑鼠上下走（不超出清單）
    const follow = () => { row.style.translate = ""; const r = row.getBoundingClientRect(), b = box.getBoundingClientRect(); row.style.translate = `0 ${Math.round(Math.max(b.top - 4, Math.min(b.bottom - r.height + 4, y - grabY)) - r.top)}px`; };
    const lift = () => {
      if (up) return; if (!row.isConnected) return quit();   // 那一列已經不在畫面上了（清單被重畫）：不拖
      up = true; clearTimeout(timer); grabY = y0 - row.getBoundingClientRect().top;
      row.classList.add("sdrag"); box.classList.add("sdragging"); const g = getSelection(); if (g) g.removeAllRanges(); follow();
    };
    const move = (ev) => {
      if (ev.pointerId !== e.pointerId) return; y = ev.clientY;
      if (!up) { if (Math.abs(ev.clientX - x0) + Math.abs(y - y0) < 6) return; lift(); }
      if (Math.abs(y - y0) > 4) moved = true;
      const b = box.getBoundingClientRect();
      if (y < b.top + 18) box.scrollTop -= 8; else if (y > b.bottom - 18) box.scrollTop += 8;
      const mates = [...box.querySelectorAll(sel)].filter((x) => x !== row && x.dataset.g === row.dataset.g);
      if (mates.length) {
        const next = mates.find((x) => { const r = x.getBoundingClientRect(); return y < r.top + r.height / 2; }), at = next || mates[mates.length - 1].nextElementSibling;
        if (at !== row && at !== row.nextElementSibling) {   // 換位置：被擠開的列是滑過去的，不是跳過去
          const was = mates.map((m) => [m, m.getBoundingClientRect().top]);
          box.insertBefore(row, at);
          for (const [m, t] of was) { const d = t - m.getBoundingClientRect().top; if (!d) continue; m.style.transition = "none"; m.style.translate = `0 ${d}px`; void m.offsetHeight; m.style.transition = "translate .18s cubic-bezier(.2, .8, .2, 1)"; m.style.translate = ""; }
        }
      }
      follow();
    };
    const end = async (ev) => {
      if (ev.pointerId !== e.pointerId) return;
      if (!up) return quit();   // 沒浮起來就放開：只是點一下
      clearTimeout(timer); for (const [t, f] of evs) removeEventListener(t, f);
      row.classList.remove("sdrag"); box.classList.remove("sdragging"); for (const r of box.querySelectorAll(sel)) r.style.translate = r.style.transition = "";
      if (moved) { const eat = (c) => { c.stopPropagation(); c.preventDefault(); }; box.addEventListener("click", eat, true); setTimeout(() => box.removeEventListener("click", eat, true), 80); }   // 拖完放開的那一下不算點擊
      const now = ids();
      try { if (ev.type === "pointerup" && now.join() !== before && o.save) await o.save(now); } finally { S.dragging = false; if (o.reload) o.reload(); }
    };
    const evs = [["pointermove", move], ["pointerup", end], ["pointercancel", end]]; for (const [t, f] of evs) addEventListener(t, f);
    timer = setTimeout(lift, grip ? 0 : 160);
  });
  return S;
};
window.plainLine = (t) => String(t || "").replace(/\*\*|__|`/g, "").replace(/^\s*(?:[-*•]\s+|#+\s+)/, "");   // 一行摘要：不顯示 markdown 記號
// 刪掉一個 session（Sessions 清單和專案視窗共用）。回傳 null＝主人按了取消
window.sessRemove = async (x, btn, api = "/api/sessions/board") => {
  const post = async (body) => {
    const r = await fetch(api, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
    if (r.ok) return "";
    try { return (await r.json()).detail || "失敗"; } catch { return "失敗（" + r.status + "）"; }
  };
  const busy = x.state === "working" ? "\n\n⚠ 它正在工作，刪除會中斷！" : "";
  const what = x.kind === "interactive" ? "這是開著的視窗，會把裡面的 Claude 關掉。" : "背景 session 會停止並從清單移除。";
  if (!confirm(`刪除「${x.name}」（${x.host}）？\n${what}對話紀錄會保留，之後可以用 claude --resume 接回。${busy}`)) return null;
  if (btn) { btn.disabled = true; btn.textContent = "…"; }
  const err = await post({ action: "remove", id: x.id });
  if (err && confirm(`刪不掉「${x.name}」：\n${err}\n\n要改成封存嗎？（從清單收起來，之後可以從「已封存」復原）`)) await post({ action: "hide", id: x.id });
  return !err;
};
// 封存（on=true）／復原一個 session：只是從 SESSIONS 和專案的清單收起來，session 本身不動。回傳錯誤訊息，成功是空字串
window.sessArchive = async (id, on, api = "/api/sessions/board") => {
  try {
    const r = await fetch(api, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ action: on ? "hide" : "restore", id }) });
    if (r.ok) return "";
    try { return (await r.json()).detail || "失敗"; } catch { return "失敗（" + r.status + "）"; }
  } catch { return "連不上 JARVIS"; }
};
window.sessList = (box, o) => {
  const post = async (body) => {
    const r = await fetch(o.api, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
    if (r.ok) return "";
    try { return (await r.json()).detail || "失敗"; } catch { return "失敗（" + r.status + "）"; }
  };
  const S = rowDrag(box, { save: async (ids) => { const err = await post({ action: "reorder", ids }); if (err) o.alert("順序存不起來：" + err); }, reload: o.reload });
  S.auto = async () => { await post({ action: "reorder", ids: [] }); o.reload(); };
  box.addEventListener("click", async (e) => {
    const arc = e.target.closest(".sarc");
    if (arc) {   // 封存／復原
      e.stopPropagation(); if (arc.disabled) return; arc.disabled = true;
      const err = await sessArchive(arc.dataset.arc, !("res" in arc.dataset), o.api);
      if (err) o.alert(("res" in arc.dataset ? "復原失敗：" : "封存失敗：") + err);
      o.reload(); if (window.PRJ && PRJ.load) PRJ.load();
      return;
    }
    const btn = e.target.closest(".sdel"); if (!btn) return;
    e.stopPropagation();
    const id = btn.closest("[data-id]").dataset.id, x = o.get().find((i) => i.id === id); if (!x || btn.disabled) return;
    if ((await sessRemove(x, btn, o.api)) !== null) o.reload();
  });
  return S;
};
