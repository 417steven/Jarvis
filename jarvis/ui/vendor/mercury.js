// mercury 模式，第三版「Console」（主人 2026-12-23 選的設計稿 v3）：整個介面換成石墨灰的操作台 ——
// 最上面一條狀態列（名稱、幾個數字），左邊 Sessions、Projects，中間舞台是線織的球（神經網），右邊 Activity、Devices。
// 樣式在 mercury.css（全部掛在 html.mercury 底下），這裡只管開關、狀態列的數字、球要畫在哪。
// 版面另外存一份（jarvis_layout_mercury），不會動到原本排好的。
// 高效能版（主人 2026-12-22）：只留音樂、SESSIONS、PROJECTS、DEVICES、ACTIVITY 和圓環（圓環上寫 MERCURY），其他的框整個不畫；
// 球不轉、平面，訊號一直在神經元之間傳（每秒最多畫 30 張）；看不到的節點圖暫停（它平常一直在背景跑）。大腦模型不變。
window.MERCURY = (() => {
  const H = document.documentElement, $ = (id) => document.getElementById(id);
  const STATS = [["sess", "Sessions"], ["proj", "Projects"], ["gpu", "GPU free"], ["brain", "Brain"], ["nodes", "Nodes"], ["lat", "Latency"]];
  let bar = null, viz = null, timer = 0, gPaused = false;
  const on = () => H.classList.contains("mercury");
  const txt = (sel) => { const e = document.querySelector(sel); return e ? e.textContent.trim() : ""; };
  const nice = (m) => m.toLowerCase().replace(/-(\d+)-(\d+)\b/, " $1.$2").replace(/-/g, " ").replace(/^./, (c) => c.toUpperCase());   // sonnet-5-5 → Sonnet 5.5
  const num = (s, i = 0) => { const m = s.match(/\d[\d,.]*/g); return m && m[i] !== undefined ? m[i] : ""; };

  function build() {
    bar = document.createElement("div"); bar.id = "mcbar";
    bar.innerHTML = `<div class="t"><b></b><i></i></div>` + STATS.map(([k, n]) => `<div class="s" data-k="${k}"><i>${n}</i><b>—</b></div>`).join("") + `<div class="ln"><span></span></div>`;
    viz = document.createElement("div"); viz.id = "mcviz";   // 中間那一塊（看不見）：球的位置和大小照它算
    document.body.append(viz, bar);
    // Jarvis 在聽、在想、在講的時候，標題列那條線走得比較快比較亮
    const hud = $("hud"), st = () => { const c = hud.classList; bar.classList.toggle("act", c.contains("busy") || c.contains("speaking") || c.contains("hearing")); };
    new MutationObserver(st).observe(hud, { attributes: true, attributeFilter: ["class"] }); st();
    new MutationObserver(() => { tick(); ring(); perf(); }).observe(H, { attributes: true, attributeFilter: ["class"] });   // 換成 Rebekah、切神經網時跟著換
    addEventListener("resize", place);
  }
  function tick() {
    if (!bar || !on()) return;
    const rbk = H.classList.contains("rbk"), status = txt("#status");
    bar.querySelector(".t b").textContent = rbk ? "Rebekah" : "Mercury";
    bar.querySelector(".t i").textContent = (status || "OFFLINE") + " · SESSIONS · PROJECTS · DEVICES";
    ring();
    H.classList.toggle("mc-off", /OFFLINE/i.test(status));   // 離線時圓環維持紅色（有意義的顏色）
    const sp = txt("#spN"), gp = txt("#gpuCount"), ct = txt("#counts"), lat = txt("#netV");
    const v = {
      sess: num(sp) ? num(sp) + (num(sp, 1) ? " / " + num(sp, 1) : "") : "",
      gpu: num(gp) ? num(gp) + (num(gp, 1) ? " / " + num(gp, 1) : "") : "",
      proj: num(txt("#projN")), brain: nice(txt("#model").replace(/^—$/, "").split("·").pop().trim()).slice(0, 18), nodes: num(ct),
      lat: /\d/.test(lat) ? lat.replace(/\s+/g, "").replace(/ms$/i, " ms") : "",
    };
    for (const e of bar.querySelectorAll(".s")) { const b = e.lastChild, t = v[e.dataset.k] || "—"; if (b.textContent !== t) b.textContent = t; }
  }
  // 圓環中間的名字：mercury 的 Jarvis 叫 MERCURY（Rebekah 還是 Rebekah）
  function ring() {
    const c = document.querySelector("#hud .core"); if (!c) return;
    const rbk = H.classList.contains("rbk"), t = on() ? (rbk ? "Rebekah" : "Mercury") : rbk ? "R.E.B.E.K.A.H." : "J.A.R.V.I.S.";
    if (c.textContent !== t) c.textContent = t;
  }
  // 看不到的節點圖（神經網模式時它只是被藏起來，其實每一格都還在算、在畫）：mercury 裡暫停，切回粒子／節點圖或離開 mercury 再繼續
  function perf() {
    const pause = on() && H.classList.contains("webmode");
    if (pause === gPaused) return;
    try { if (typeof G !== "undefined") { pause ? G.pauseAnimation() : G.resumeAnimation(); gPaused = pause; } } catch {}
  }
  // mercury 沒有手勢控制（主人 2026-12-23）：按鈕藏起來（mercury.css），開著的關掉，在 mercury 裡也開不起來
  function gest() {
    const g = window.gesture; if (!g || !g.set) return;
    if (!g._mq) { const set0 = g.set; g._mq = 1; g.set = (m) => set0(on() ? "off" : m); }
    if (on() && g.mode !== "off") g.set("off");
  }
  // 球畫在舞台中間偏左一點，整顆看得到；不動
  function place() {
    if (!window.ENTITY) return;
    if (!on() || !viz) { ENTITY.view = null; return; }
    const r = viz.getBoundingClientRect(); if (r.width < 50 || r.height < 50) { ENTITY.view = null; return; }
    const Rs = Math.min(r.height * 0.43, r.width * 0.35);   // Rs = 球的半徑（像素）：整顆球都在舞台裡，右上角留給圓環
    ENTITY.view = { cx: r.left + r.width * 0.46, cy: r.top + r.height * 0.52, R: Rs / 0.8 };
  }
  function set(want, first, keep) {   // keep：只是暫時進出（換成 Rebekah 時先退出，回 Jarvis 再進來），記住的設定不動
    want = !!want;
    H.classList.toggle("mercury", want);
    if (!keep) try { localStorage.setItem("jarvis_mercury", want ? "on" : "off"); } catch {}
    // 伺服器那邊也切（叫 session 變快的部分）。剛打開頁面時只在 mercury 才說：用手機看一下不會把電腦上的關掉
    if (!keep && (!first || want)) fetch("/api/mercury", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ on: want }) }).catch(() => {});
    if (want && !bar) build();
    if (window.ENTITY) ENTITY.merc = want;
    if (window.laySwap) laySwap();
    if (!first && typeof setWeb === "function") { try { setWeb(want); } catch {} }   // 線織的球只有 mercury 用
    clearInterval(timer); if (want) timer = setInterval(tick, 1000);
    place(); tick(); ring(); perf(); gest();
    if (typeof renderHud === "function") renderHud(); if (typeof reGpu === "function") reGpu(); if (typeof tickClock === "function") tickClock();   // 圓環下面那行小字：mercury 不寫 SAY “JARVIS”
    if (window.hudMenuPaint) hudMenuPaint();   // 圓環的扇形選單：mercury 只留選大腦那一瓣
    if (typeof whoPaint === "function") whoPaint();   // 輸入列那顆鈕：mercury 裡寫 MERCURY
    requestAnimationFrame(() => { place(); dispatchEvent(new Event("resize")); });   // 各個框換了位置和大小：讓 CD、拖曳角、節點圖重新量一次
    return want;
  }
  // ---- Last task：上一個任務每一段花了多久（jarvis/timing.py 做完一個任務就送一個 timing 事件；主人 2026-12-23）----
  // 一條細的分段條，下面一列一段（色塊、名稱、時間、佔比）。顏色跟著「種類」固定，不跟名次；
  // 六個顏色照會相鄰的順序兩兩驗過（色弱也分得出來，對底色 #070707 夠亮），「準備」是灰的。字一律用文字的顏色，不用色塊的顏色。
  const TK = { stt: ["Voice to text", "#d28e05"], skill: ["Skill", "#e24d8b"], think: ["Thinking", "#338ced"], tool: ["Tool", "#e76624"], wait: ["Waiting for you", "#9887ef"], answer: ["Answer", "#00a888"], prep: ["Prepare", "#6f6f73"] };
  const esc = (t) => String(t ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const sec = (s) => s < 0.0005 ? "<1 ms" : s < 0.9995 ? Math.round(s * 1000) + " ms" : s < 60 ? s.toFixed(1) + " s" : Math.floor(s / 60) + " m " + Math.round(s % 60) + " s";
  function timing(ev) {
    const box = $("lastList"); if (!box) return;
    if (!ev || !ev.rows || !ev.rows.length) { box.innerHTML = '<div class="none">還沒有任務。下一件交代的事做完後，每一步花的時間會顯示在這裡。</div>'; $("lastN").textContent = ""; return; }
    const tot = ev.total || 0.001, pct = (s) => { const p = s / tot * 100; return p < 0.5 ? "<1%" : Math.round(p) + "%"; };
    const rows = ev.rows.map((r, i) => { const k = TK[r.k] || TK.prep; return { i, c: k[1], nm: k[0] + (r.name ? " · " + r.name : ""), n: r.k === "tool" && r.n > 1 ? r.n : 0, s: r.s || 0 }; });
    const d = new Date((ev.at || ev.t || 0) * 1000), hm = String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0");
    box.innerHTML = `<div class="tq" title="${esc(ev.text)}">${esc(ev.text)}</div>`
      + `<div class="tm">${[ev.role === "voice" ? "Voice" : "Typed", ev.who === "rebekah" ? "Rebekah" : ev.model, hm].filter(Boolean).map(esc).join(" · ")}</div>`
      + `<div class="tbar" role="img" aria-label="${esc("Time by step: " + rows.map((r) => r.nm + " " + sec(r.s)).join(", "))}">`
      + rows.filter((r) => r.s / tot >= 0.004).map((r) => `<i data-i="${r.i}" tabindex="0" style="flex:${(r.s / tot * 100).toFixed(2)} 1 0;background:${r.c}" title="${esc(r.nm + " — " + sec(r.s) + " (" + pct(r.s) + ")")}"></i>`).join("") + "</div>"
      + "<ul>" + rows.map((r) => `<li data-i="${r.i}"><i style="background:${r.c}"></i><span class="nm" title="${esc(r.nm)}">${esc(r.nm)}${r.n ? ` <small>×${r.n}</small>` : ""}</span><b>${sec(r.s)}</b><em>${pct(r.s)}</em></li>`).join("") + "</ul>"
      + (ev.speech ? `<div class="tsp" title="合成語音花的時間：跟寫回覆同時進行，所以不算在總時間裡"><span>Speech synthesis <small>not in total</small></span><b>${sec(ev.speech)}</b></div>` : "");
    $("lastN").textContent = sec(tot);
  }
  // 滑到條上的一段或下面的一列（鍵盤移過去也算）：兩邊一起亮，其他段變淡
  const hov = (e) => {
    const box = $("lastList"), t = e.type === "mouseover" || e.type === "focusin" ? e.target.closest("[data-i]") : null;
    box.querySelectorAll(".hi").forEach((x) => x.classList.remove("hi")); box.classList.toggle("dim", !!t);
    if (t) box.querySelectorAll(`[data-i="${t.dataset.i}"]`).forEach((x) => x.classList.add("hi"));
  };
  if ($("lastList")) { for (const n of ["mouseover", "mouseout", "focusin", "focusout"]) $("lastList").addEventListener(n, hov); timing(window._lastTiming); }

  if (on()) set(true, true);
  return { set, timing, toggle: () => set(!on()), get on() { return on(); } };
})();
