/* 免確認清單（主人 2026-12-26：「同一類指令可以只同意一次嗎，其他之後自動同意」）。
   主人在確認卡片上按過「執行，以後不用再問」的那幾類動作，列在設定面板（齒輪）最下面；按右邊的 × 收回，之後那一類又會問。
   這裡只能收回，不能新增（新增只有在卡片上選）。也可以打 /approvals。 */
(function () {
  const P = document.getElementById("setp"); if (!P) return;
  const esc = (t) => String(t ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  document.head.insertAdjacentHTML("beforeend", `<style>
  #setp { max-height: min(560px, 84vh); }   /* 多了這一塊：面板放高一點，上面的按鈕才不會被擠到要捲 */
  #aokBox { flex: none; max-height: 44%; min-height: 0; overflow: auto; padding: 12px 16px; border-top: 1px solid rgba(var(--ac), .2); }
  #aokBox h4 { margin: 0 0 4px; font: 600 12px var(--sans); color: var(--text); letter-spacing: 0; }
  #aokBox p { margin: 0; color: var(--muted); font-size: 11px; line-height: 1.5; }
  #aokBox .r { display: flex; align-items: center; gap: 8px; padding: 8px 0; border-top: 1px solid rgba(255, 255, 255, .06); margin-top: 8px; }
  #aokBox .r + .r { margin-top: 0; }
  #aokBox .r span { flex: 1; min-width: 0; font-size: 13px; line-height: 1.4; overflow-wrap: anywhere; }
  #aokBox .r small { flex: none; color: var(--muted); font: 11px var(--mono, monospace); }
  #aokBox .r button { flex: none; width: 24px; height: 24px; padding: 0; display: grid; place-items: center; cursor: pointer; background: rgba(255, 255, 255, .05); border: 1px solid rgba(255, 255, 255, .14); border-radius: 8px; color: var(--muted); transition: color .15s, border-color .15s; }
  #aokBox .r button:hover:not(:disabled) { color: #ff8a8a; border-color: rgba(255, 138, 138, .5); }
  #aokBox .r button:disabled { opacity: .4; cursor: default; }
  #aokBox .r svg { width: 12px; height: 12px; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; }
  </style>`);
  P.insertAdjacentHTML("beforeend", '<div id="aokBox"></div>');
  const B = document.getElementById("aokBox");
  function draw(items) {
    B.innerHTML = "<h4>不用再問的動作</h4><p>" + (items.length ? "你在確認卡片上選過「以後不用再問」的。按右邊收回，之後又會問" : "目前沒有。確認卡片上按「執行，以後不用再問」，那一類就會列在這裡")
      + "</p>" + items.map((x) => `<div class="r"><span>${esc(x.label)}</span><small>${x.n ? "用過 " + x.n + " 次" : "還沒用過"}</small><button type="button" data-k="${esc(x.kind)}" aria-label="收回"><svg viewBox="0 0 12 12"><path d="M2.5 2.5l7 7M9.5 2.5l-7 7"/></svg></button></div>`).join("");
  }
  async function load() { try { const r = await fetch("/api/approvals/auto"); if (r.ok) draw((await r.json()).items || []); } catch {} }
  B.addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-k]"); if (!b) return; b.disabled = true;
    try {
      const r = await fetch("/api/approvals/auto", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ remove: b.dataset.k }) });
      if (r.ok) draw((await r.json()).items || []); else b.disabled = false;
    } catch { b.disabled = false; }
  });
  draw([]);
  new MutationObserver(() => { if (!P.hidden) load(); }).observe(P, { attributes: true, attributeFilter: ["hidden"] });
  window.AOK = { load, open() { P.hidden = false; const g = document.getElementById("gearBtn"); if (g) g.classList.add("on"); load().then(() => B.scrollIntoView({ block: "nearest" })); } };
})();
