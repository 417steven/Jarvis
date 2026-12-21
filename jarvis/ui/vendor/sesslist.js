/* Sessions 清單共用（桌面版、手機版）：按住 ⋮⋮ 上下拖曳排序（只在同一組 data-g 裡）、按 × 刪除。
   每一列要有 data-id；sessList(清單元素, {api, get, reload, alert}) */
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
