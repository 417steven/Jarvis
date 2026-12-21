/* Sessions 清單共用（桌面版、手機版）：按住 ⋮⋮ 上下拖曳排序（只在同一組 data-g 裡）、按 × 刪除。
   每一列要有 data-id；sessList(清單元素, {api, get, reload, alert}) */
window.modelChip = (m) => {  // 每個 session 用的模型；綠色＝LiteLLM 閘道的模型，不吃 Claude 額度
  if (!m) return "";
  const c = /^claude-([a-z]+)-(\d+)(?:-(\d{1,2})(?!\d))?/.exec(m), t = c ? c[1][0].toUpperCase() + c[1].slice(1) + " " + c[2] + (c[3] ? "." + c[3] : "") : m[0].toUpperCase() + m.slice(1);
  const col = c ? "#b9a48c" : "#5fe3b0", e = (s) => s.replace(/[&<>"]/g, "");
  return `<span class="mdl" style="color:${col};border:1px solid ${col}66;border-radius:3px;padding:0 4px;font:600 9.5px var(--mono, monospace);white-space:nowrap" title="${e(m)}">${e(t)}</span>`;
};
window.tk = (n) => n >= 1e9 ? (n / 1e9).toFixed(1) + "B" : n >= 1e8 ? Math.round(n / 1e6) + "M" : n >= 1e5 ? (n / 1e6).toFixed(1) + "M" : n >= 1e3 ? Math.round(n / 1e3) + "K" : String(n || 0);
window.tokChip = (t) => t && t[1] ? `<span class="tok" style="white-space:nowrap" title="燒了多少 token（含重讀的對話歷史）\n今天 ${tk(t[0])}\n7 天 ${tk(t[1])}\n30 天 ${tk(t[2])}">${t[0] ? "今天 " + tk(t[0]) : "7 天 " + tk(t[1])}</span>` : "";
window.sessList = (box, o) => {
  const S = { dragging: false };
  const post = async (body) => {
    const r = await fetch(o.api, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
    if (r.ok) return "";
    try { return (await r.json()).detail || "失敗"; } catch { return "失敗（" + r.status + "）"; }
  };
  S.auto = async () => { await post({ action: "reorder", ids: [] }); o.reload(); };
  box.addEventListener("pointerdown", (e) => {
    const grip = e.target.closest(".sgrip"); if (!grip || e.button) return;
    e.preventDefault(); e.stopPropagation();
    const row = grip.closest("[data-id]"), before = [...box.querySelectorAll("[data-id]")].map((x) => x.dataset.id).join();
    S.dragging = true; row.classList.add("sdrag");
    const move = (ev) => {
      if (ev.pointerId !== e.pointerId) return;
      const b = box.getBoundingClientRect();
      if (ev.clientY < b.top + 18) box.scrollTop -= 8; else if (ev.clientY > b.bottom - 18) box.scrollTop += 8;
      const mates = [...box.querySelectorAll("[data-id]:not(.sdrag)")].filter((x) => x.dataset.g === row.dataset.g);
      if (!mates.length) return;
      const next = mates.find((x) => { const r = x.getBoundingClientRect(); return ev.clientY < r.top + r.height / 2; });
      const at = next || mates[mates.length - 1].nextElementSibling;
      if (at !== row && at !== row.nextElementSibling) box.insertBefore(row, at);
    };
    const end = async (ev) => {
      if (ev.pointerId !== e.pointerId) return;
      removeEventListener("pointermove", move); removeEventListener("pointerup", end); removeEventListener("pointercancel", end);
      row.classList.remove("sdrag");
      const ids = [...box.querySelectorAll("[data-id]")].map((x) => x.dataset.id);
      if (ev.type === "pointerup" && ids.join() !== before) { const err = await post({ action: "reorder", ids }); if (err) o.alert("順序存不起來：" + err); }
      S.dragging = false; o.reload();
    };
    addEventListener("pointermove", move); addEventListener("pointerup", end); addEventListener("pointercancel", end);
  });
  box.addEventListener("click", async (e) => {
    const btn = e.target.closest(".sdel"); if (!btn) return;
    e.stopPropagation();
    const id = btn.closest("[data-id]").dataset.id, x = o.get().find((i) => i.id === id); if (!x || btn.disabled) return;
    const busy = x.state === "working" ? "\n\n⚠ 它正在工作，刪除會中斷！" : "";
    const what = x.kind === "interactive" ? "這是開著的視窗，會把裡面的 Claude 關掉。" : "背景 session 會停止並從清單移除。";
    if (!confirm(`刪除「${x.name}」（${x.host}）？\n${what}對話紀錄會保留，之後可以用 claude --resume 接回。${busy}`)) return;
    btn.disabled = true; btn.textContent = "…";
    const err = await post({ action: "remove", id });
    if (err && confirm(`刪不掉「${x.name}」：\n${err}\n\n要改成只從面板隱藏嗎？（它再次動起來時會自動出現）`)) await post({ action: "hide", id });
    o.reload();
  });
  return S;
};
