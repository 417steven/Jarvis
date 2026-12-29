// 手勢控制：MediaPipe Hand Landmarker，全部在本機跑（模型和 wasm 都在 /ui/vendor，不連外）
// 兩隻手：左手 = 移動游標；右手 = 動作。只有一隻手時，那隻手兩樣都做。
// 動作：拇指捏食指 = 左鍵；拇指捏中指 = 右鍵；握拳 = 抓住拖曳（張開放開）；伸食指＋中指上下移動 = 捲動；
//       伸食指＋中指左右揮 = 上一頁（往右揮）／下一頁（往左揮），跟觸控板一樣；兩隻手都捏食指，拉開／靠近 = 放大／縮小
// 模式：off｜ui（只控制 JARVIS 介面，畫面上有自己的游標）｜desktop（桌面版 App 才有：移動 Windows 真正的滑鼠）
(() => {
  const G = (window.gesture = { mode: "off" });
  const hasDesk = () => !!(window.pywebview && window.pywebview.api && window.pywebview.api.mouse);
  // 自己畫的手（介面會把 emoji 拿掉，所以不用 emoji）：open 張開｜fist 握拳｜pinch 捏住
  const HAND = {
    open: '<path d="M7 12.6V6.4a1.4 1.4 0 0 1 2.8 0V11M9.8 11V4.6a1.4 1.4 0 0 1 2.8 0V11M12.6 11V5.4a1.4 1.4 0 0 1 2.8 0v6.1M15.4 11.5V7.6a1.4 1.4 0 0 1 2.8 0v6.9c0 4-2.4 6.7-6 6.7-2.7 0-4.3-1.2-5.7-3.5l-2.7-4.3a1.4 1.4 0 0 1 2.3-1.5L7 13.2"/>',
    fist: '<path d="M6 11.6V9.2a1.5 1.5 0 0 1 3 0v1.6M9 10.6V8.2a1.5 1.5 0 0 1 3 0v2.4M12 10.6V8.4a1.5 1.5 0 0 1 3 0v2.4M15 10.8V9.4a1.5 1.5 0 0 1 3 0v5c0 3.7-2.3 6.1-6 6.1s-6-2.2-6-5.7v-3.2h6.3a1.8 1.8 0 0 1 0 3.6H9.6"/>',
    pinch: '<circle cx="7.8" cy="11.6" r="3.3"/><path d="M11 10.4V4.8a1.4 1.4 0 0 1 2.8 0V11M13.8 11V5.8a1.4 1.4 0 0 1 2.8 0v6M16.6 11.8V8.2a1.4 1.4 0 0 1 2.8 0v5.5c0 4.3-2.4 7-6 7-2.8 0-4.6-2-5.2-5.8"/>',
  };
  G.icon = (k) => `<svg viewBox="0 0 24 24">${HAND[k]}</svg>`;
  let lookNow = "";
  function look(k) { if (k === lookNow) return; lookNow = k; if (HAND[k]) cur.innerHTML = G.icon(k); else cur.textContent = k; }   // 游標上的圖示：有變才重畫
  const PW = 200, PH = 150;
  let lm = null, video = null, stream = null, timer = 0, cur = null, box = null, ctx = null, stat = null, busy = false;
  let sx = 0.5, sy = 0.5, ox = 0, oy = 0, moverKey = "", centered = false, lastSeen = 0, lastSent = 0, lastHover = 0;
  // 動作手的狀態
  const A = { pin: null, pinAt: 0, used: false, fistN: 0, openN: 0, twoN: 0, dragging: false, scrollY: null, scrollAcc: 0 };
  // 連續縮放：兩手距離取 log、平滑後，每一格送一點點（不是一格一格跳）
  let zoomRef = null, zoomS = 0, zoomN = 0, zoomOn = false, zoomDesk = 0, zoomVel = 0, zoomCoast = 0, lastAct = "";
  // 慣性：手在做縮放／捲動時很快離開鏡頭 → 照最後的速度繼續，再慢慢停（約 1 秒）
  // 兩指左右揮：h = 最近的指尖位置；cand = 揮得夠遠、等它停下來；dir／at = 上一次換頁的方向和時間
  const SW = { h: [], n: 0, miss: 0, cand: 0, candAt: 0, peak: 0, dir: 0, at: -1e9, show: "", showAt: 0 };
  // 靈敏度 0.4～1.6（預覽框右上角的 − ＋ 調，會記住）：影響游標速度、捲動和縮放
  let sens = Math.min(1.6, Math.max(0.4, parseFloat(localStorage.getItem("jarvis_gest_sens")) || 0.8));

  function ui() {
    if (cur) return;
    const st = document.createElement("style");
    st.textContent = `#gCur{position:fixed;left:0;top:0;width:34px;height:34px;margin:-17px 0 0 -17px;border-radius:50%;border:2px solid rgb(var(--ac,255,155,66));
      background:rgba(var(--ac,255,155,66),.18);box-shadow:0 0 16px rgb(var(--ac,255,155,66)),inset 0 0 8px rgb(var(--ac,255,155,66));pointer-events:none;z-index:2147483647;display:none;
      font:16px/30px sans-serif;text-align:center;will-change:transform}
      #gCur svg{width:21px;height:21px;margin-top:4.5px;fill:none;stroke:#fff;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round;filter:drop-shadow(0 0 2px #000)}#gCur.pinch svg{stroke:#1a1206;filter:none}
      #gCur.pinch{background:rgba(255,255,255,.6)}#gCur.grab{border-color:#ffb43c;background:rgba(255,180,60,.45);box-shadow:0 0 16px #ffb43c}
      #gCur.scroll{border-color:#7dff8a;background:rgba(125,255,138,.3);box-shadow:0 0 16px #7dff8a}
      #gBox{position:fixed;left:12px;bottom:12px;width:${PW}px;height:${PH + 18}px;z-index:2147483646;border:1px solid rgba(var(--ac,255,155,66),.4);border-radius:8px;overflow:hidden;
      background:#000c;pointer-events:auto;cursor:default;display:none;touch-action:none;user-select:none}#gBox canvas{display:block;pointer-events:none}
      #gBox i{position:absolute;top:2px;font:bold 12px/16px monospace;font-style:normal;width:18px;height:16px;text-align:center;color:rgb(var(--ac,255,155,66));
      background:#0008;border:1px solid rgba(var(--ac,255,155,66),.4);border-radius:4px;cursor:pointer}#gBox i:hover{background:rgba(var(--ac,255,155,66),.2)}
      #gBox em{position:absolute;top:3px;right:48px;font:11px monospace;font-style:normal;color:#cfefff;pointer-events:none}
      #gBox span{position:absolute;left:6px;top:3px;font:11px monospace;color:rgb(var(--ac,255,155,66));text-shadow:0 0 3px #000}
      #gBox b{position:absolute;left:0;right:0;bottom:0;height:18px;font:11px/18px monospace;color:#cfefff;padding:0 6px;font-weight:normal;white-space:nowrap;overflow:hidden}`;
    document.head.append(st);
    cur = document.createElement("div"); cur.id = "gCur"; look("open"); document.body.append(cur);
    box = document.createElement("div"); box.id = "gBox"; box.innerHTML = `<canvas width=${PW} height=${PH}></canvas><span></span><em></em><i data-d="-1" style="right:26px" title="降低靈敏度">−</i><i data-d="1" style="right:4px" title="提高靈敏度">+</i><b></b>`;
    document.body.append(box);
    ctx = box.querySelector("canvas").getContext("2d"); stat = box.querySelector("b");
    const showSens = () => { box.querySelector("em").textContent = "×" + sens.toFixed(1); };
    showSens();
    box.querySelectorAll("i").forEach((b) => b.addEventListener("click", (e) => {
      e.stopPropagation();
      sens = Math.round(Math.min(1.6, Math.max(0.4, sens + 0.1 * +b.dataset.d)) * 10) / 10;
      localStorage.setItem("jarvis_gest_sens", sens); showSens();
    }));
    // 拖曳預覽框（滑鼠或手勢都可以），位置會記住
    const place = (x, y) => {
      x = Math.min(innerWidth - PW - 4, Math.max(4, x)); y = Math.min(innerHeight - PH - 22, Math.max(4, y));
      Object.assign(box.style, { left: x + "px", top: y + "px", bottom: "auto" }); return [x, y];
    };
    try { const p = JSON.parse(localStorage.getItem("jarvis_gest_box") || "null"); if (p) place(p[0], p[1]); } catch {}
    box.addEventListener("pointerdown", (e) => {
      if (e.target.tagName === "I") return;
      e.preventDefault(); e.stopPropagation();
      const r = box.getBoundingClientRect(), dx = e.clientX - r.left, dy = e.clientY - r.top;
      let last = null; box.classList.add("lifted");
      const mv = (m) => { last = place(m.clientX - dx, m.clientY - dy); };
      const up = () => { box.classList.remove("lifted"); removeEventListener("pointermove", mv); removeEventListener("pointerup", up); if (last) localStorage.setItem("jarvis_gest_box", JSON.stringify(last)); };
      addEventListener("pointermove", mv); addEventListener("pointerup", up);
    });
    addEventListener("resize", () => { const r = box.getBoundingClientRect(); place(r.left, r.top); });
  }

  async function init() {
    if (lm) return;
    const { FilesetResolver, HandLandmarker } = await import("/ui/vendor/vision_bundle.mjs");
    const fs = await FilesetResolver.forVisionTasks("/ui/vendor");
    const opts = { baseOptions: { modelAssetPath: "/ui/vendor/hand_landmarker.task", delegate: "GPU" }, runningMode: "VIDEO",
      numHands: 2, minHandDetectionConfidence: 0.6, minHandPresenceConfidence: 0.6, minTrackingConfidence: 0.5 };
    try { lm = await HandLandmarker.createFromOptions(fs, opts); }
    catch { opts.baseOptions.delegate = "CPU"; lm = await HandLandmarker.createFromOptions(fs, opts); }
  }

  // ---- One Euro 濾波：手不動時濾得很重（不抖），手快速移動時幾乎不延遲 ----
  function euro(minCut, beta, dCut = 1) {
    let x = null, dx = 0, t0 = 0;
    const al = (cut, dt) => 1 / (1 + 1 / (2 * Math.PI * cut * dt));
    return { reset(v) { x = v; dx = 0; t0 = 0; }, step(v, t) {
      if (x === null || !t0) { x = v; t0 = t; return v; }
      const dt = Math.max(0.001, (t - t0) / 1000); t0 = t;
      const d = (v - x) / dt; dx += al(dCut, dt) * (d - dx);
      x += al(minCut + beta * Math.abs(dx), dt) * (v - x); return x;
    } };
  }
  const fx = euro(0.5, 2.5), fy = euro(0.5, 2.5);

  // ---- 介面模式：送出事件 ----
  function fire(type, x, y, el, extra) {
    const t = el || document.elementFromPoint(x, y);
    if (!t) return null;
    const up = type === "pointerup" || type === "mouseup";
    const o = { bubbles: true, cancelable: true, composed: true, clientX: x, clientY: y, screenX: x, screenY: y, button: type === "contextmenu" ? 2 : 0,
      buttons: up ? 0 : A.dragging ? 1 : A.rdrag ? 2 : 0, pointerId: 77, pointerType: "mouse", isPrimary: true, view: window, ...extra };
    const E = type === "wheel" ? WheelEvent : type.startsWith("pointer") ? PointerEvent : MouseEvent;
    t.dispatchEvent(new E(type, o));
    return t;
  }
  const px = () => [sx * innerWidth, sy * innerHeight];
  function scrollable(el) {
    for (let e = el; e && e !== document.documentElement; e = e.parentElement) {
      const s = getComputedStyle(e);
      if (/(auto|scroll)/.test(s.overflowY) && e.scrollHeight > e.clientHeight + 2) return e;
    }
    return document.scrollingElement;
  }
  // ---- 桌面模式：一次呼叫同時帶位置和動作，避免順序亂掉 ----
  function desk(action, amount = 0) {
    const now = performance.now();
    if (!action && now - lastSent < 30) return;
    lastSent = now;
    try { window.pywebview.api.mouse(sx, sy, action || "", amount); } catch {}
  }

  function act(name, amount = 0) {
    lastAct = name;
    const D = G.mode === "desktop";
    const [x, y] = px();
    if (name === "click" || name === "rclick") {
      if (D) return desk(name);
      const t = document.elementFromPoint(x, y); if (!t) return;
      if (name === "rclick") { fire("pointerdown", x, y, t, { button: 2, buttons: 2 }); fire("pointerup", x, y, t, { button: 2 }); fire("contextmenu", x, y, t); return; }
      for (const ty of ["pointerdown", "mousedown", "pointerup", "mouseup"]) fire(ty, x, y, t);
      if (t.matches("input,textarea,select,[contenteditable]")) t.focus();
      t.click ? t.click() : fire("click", x, y, t);
    } else if (name === "rdown") {   // 右鍵按住（捏中指）：放開時沒移動 = 右鍵選單，有移動 = 右鍵拖曳
      A.rdrag = true;
      if (D) return desk("rdown");
      const t = fire("pointerdown", x, y, null, { button: 2, buttons: 2 }); fire("mousedown", x, y, t, { button: 2, buttons: 2 });
    } else if (name === "rup") {
      if (!A.rdrag) return;
      A.rdrag = false;
      if (D) return desk("rup");
      const t = fire("pointerup", x, y, null, { button: 2 }); fire("mouseup", x, y, t, { button: 2 });
      if (!amount) fire("contextmenu", x, y, t);
    } else if (name === "down") {
      A.dragging = true;
      if (D) return desk("down");
      const t = fire("pointerdown", x, y); fire("mousedown", x, y, t);
    } else if (name === "up") {
      if (!A.dragging) return;
      A.dragging = false;
      if (D) return desk("up");
      fire("pointerup", x, y); fire("mouseup", x, y);
    } else if (name === "scroll") {   // amount：像素（正 = 往下）
      if (D) {   // Windows 滾輪：120 = 一格，往上為正；送小量才平滑
        A.deskAcc = (A.deskAcc || 0) - amount * 3;
        if (Math.abs(A.deskAcc) >= 10) { const n = Math.round(A.deskAcc); A.deskAcc -= n; desk("scroll", n); }
        return;
      }
      const t = document.elementFromPoint(x, y);
      fire("wheel", x, y, t, { deltaY: amount, deltaMode: 0 });
      const s = scrollable(t); if (s) s.scrollBy({ top: amount });
    } else if (name === "zoom") {     // amount：log 距離的變化（正 = 放大）
      if (D) {   // Windows：Ctrl 在縮放期間一直按著，滾輪送小量（瀏覽器、Office 會平滑縮放）
        zoomDesk += amount * 600 * sens;
        if (Math.abs(zoomDesk) >= 10) { const n = Math.round(zoomDesk); zoomDesk -= n; desk("zoom", n); }
        return;
      }
      fire("wheel", x, y, null, { deltaY: -amount * 150 * sens, ctrlKey: true, deltaMode: 0 });   // 記憶圖之類的畫布會接 Ctrl+滾輪
    } else if (name === "zoomend") {
      zoomDesk = 0;
      if (D) desk("zoomend");
    }
  }
  function moved() {
    if (G.mode === "desktop") return desk("");
    const [x, y] = px();
    cur.style.transform = `translate(${x}px,${y}px)`;
    const now = performance.now();
    if (A.dragging || A.rdrag || now - lastHover > 60) { lastHover = now; fire("pointermove", x, y); fire("mousemove", x, y); }
  }

  // ---- 手的形狀 ----
  function shape(h, w, hh) {
    const d = (a, b) => Math.hypot((h[a].x - h[b].x) * w, (h[a].y - h[b].y) * hh);
    const size = d(0, 9) || 1, r = (i) => d(i, 0) / size;
    const tips = [8, 12, 16, 20].map(r);
    const ext = tips.map((t) => t > 1.45), curl = tips.map((t) => t < 1.2);
    const ids = [0, 5, 9, 13, 17];
    return {
      cx: ids.reduce((s, i) => s + h[i].x, 0) / 5, cy: ids.reduce((s, i) => s + h[i].y, 0) / 5,
      pi: d(4, 8) / size, pm: d(4, 12) / size,
      fist: curl.every(Boolean), open: ext.filter(Boolean).length >= 3,
      two: ext[0] && ext[1] && curl[2] && curl[3],
      tipX: (h[8].x + h[12].x) / 2, tipY: (h[8].y + h[12].y) / 2, thumb: h[4], size,
    };
  }
  // 誰是左手：兩隻手都在 → 看位置（原始畫面沒鏡像：使用者的左手在右邊，x 比較大）；只有一隻 → 看模型的左右判斷（它假設畫面有鏡像，所以要反過來）
  function roles(r) {
    const hs = (r.landmarks || []).map((lmk, i) => ({ lmk, label: r.handedness?.[i]?.[0]?.categoryName || "" }));
    if (hs.length >= 2) { hs.sort((a, b) => b.lmk[0].x - a.lmk[0].x); return { left: hs[0], right: hs[1], n: 2 }; }
    if (hs.length === 1) return hs[0].label === "Left" ? { right: hs[0], n: 1 } : { left: hs[0], n: 1 };
    return { n: 0 };
  }

  // ---- 兩指左右揮 = 換頁 ----
  function swipeReset() { SW.h = []; SW.cand = 0; }
  // 回傳 true = 正在橫向揮（這時不要捲動）。揮過去之後手要停在畫面裡才算：手直接離開鏡頭不會誤觸
  function swipe(S, n, w, hh) {
    const now = performance.now();
    if (n !== SW.n) { SW.n = n; swipeReset(); }   // 多一隻手或少一隻手：不是同一隻手的位置
    if (!S.two || A.dragging) { if (++SW.miss > 3) swipeReset(); return SW.h.length > 0 && SW.cand !== 0; }   // 揮很快時會糊掉一兩格
    SW.miss = 0;
    if (A.twoN < 4 && !SW.h.length) return false;   // 兩指比穩了才開始看
    const c = { t: now, X: (1 - S.tipX) * w, Y: S.tipY * hh };
    const p = SW.h[SW.h.length - 1];
    SW.h.push(c); while (now - SW.h[0].t > 450) SW.h.shift();
    if (!p) return false;
    const o = SW.h[0], dx = (c.X - o.X) / S.size, dy = (c.Y - o.Y) / S.size, v = (c.X - p.X) / S.size / Math.max(1, now - p.t);
    const flat = Math.abs(dx) > 0.35 && Math.abs(dx) > 1.5 * Math.abs(dy);
    if (!SW.cand && Math.abs(dx) > Math.min(1.7, Math.max(0.9, 1.04 / sens)) && Math.abs(dx) > 2 * Math.abs(dy)) {
      const dir = Math.sign(dx);
      // 揮完手要收回來：2 秒內反方向不算（同方向可以連續揮）
      if (now - SW.at < 500 || (SW.dir && dir !== SW.dir && now - SW.at < 2000)) { SW.h = [c]; return true; }
      SW.cand = dir; SW.candAt = now; SW.peak = 0;
    }
    if (!SW.cand) return flat;
    SW.peak = Math.max(SW.peak, v * SW.cand);
    if (v * SW.cand < 0.35 * SW.peak) {   // 停下來了
      SW.dir = SW.cand; SW.at = now; swipeReset(); nav(SW.dir > 0 ? "back" : "forward");
    } else if (now - SW.candAt > 500) swipeReset();
    return true;
  }
  function note(t) { SW.show = t; SW.showAt = performance.now(); }
  function navUI(dir, x, y) { return !!(G.onnav && G.onnav(dir, document.elementFromPoint(x, y))); }
  async function nav(dir) {
    const zh = dir === "back" ? "← 上一頁" : "→ 下一頁", none = dir === "back" ? "這裡沒有上一頁" : "這裡沒有下一頁";
    lastAct = zh; note(zh);
    if (G.mode !== "desktop") { if (!navUI(dir, ...px())) note(none); return; }
    const api = window.pywebview.api;
    if (!api.nav) { note("桌面版 App 要更新"); return; }   // 舊版桌面 App 沒有這個動作
    try {   // "self" = 游標在 JARVIS 自己的視窗上：不能按瀏覽器的上一頁（會離開介面）
      if (await api.nav(sx, sy, dir) === "self" && !navUI(dir, sx * screen.width - screenX, sy * screen.height - screenY - (outerHeight - innerHeight))) note(none);
    } catch {}
  }

  // ---- 每一格畫面 ----
  function frame() {
    if (G.mode === "off") return;
    timer = setTimeout(frame, 33);
    if (busy || !video || video.readyState < 2) return;
    busy = true;
    let r;
    try { r = lm.detectForVideo(video, performance.now()); } catch (e) { busy = false; stat.textContent = "error: " + (e.message || e); return; }
    busy = false;
    const w = video.videoWidth || 640, hh = video.videoHeight || 480, R = roles(r);
    draw(R);
    if (zoomCoast) {   // 縮放慣性
      act("zoom", zoomCoast); zoomCoast *= 0.9;
      if (Math.abs(zoomCoast) < 0.0015) { zoomCoast = 0; act("zoomend"); }
    }
    if (!R.n) {
      if (++SW.miss > 3) { swipeReset(); A.twoN = 0; A.scrollY = null; }   // 手回來時不要從舊位置接著捲
      zoomStop(true);
      if (Math.abs(A.scrollAcc) >= 0.5) { A.scrollAcc *= 0.93; act("scroll", A.scrollAcc); } else A.scrollAcc = 0;   // 捲動慣性
      const gone = performance.now() - lastSeen;
      if (gone > 600) { act("up"); act("rup", 1); A.pin = null; A.pdrag = false; endZoom(); }
      // 看不到手：游標慢慢回到螢幕中心（桌面模式等 1.5 秒，免得剛放下手去拿滑鼠就被拉走）
      if (gone > (G.mode === "desktop" ? 1500 : 600) && !centered && !zoomCoast && !A.scrollAcc) {   // 慣性還在跑就先不動游標
        const dx = 0.5 - sx, dy = 0.5 - sy;
        if (Math.hypot(dx, dy) < 0.003) { sx = sy = 0.5; centered = true; } else { sx += dx * 0.15; sy += dy * 0.15; }
        moved();
        if (moverKey) moverKey = "lost";   // 手回來時從中心接著動（不跳到手的位置），偏移再慢慢歸零
      }
      cur.style.opacity = "0.4"; status(R); return;
    }
    lastSeen = performance.now(); cur.style.opacity = "1"; centered = false;
    const mover = R.left || R.right, actor = R.right || R.left;
    const M = shape(mover.lmk, w, hh), S = actor === mover ? M : shape(actor.lmk, w, hh);

    // 兩手縮放：兩隻手都捏食指
    if (R.n === 2 && M.pi < 0.28 && S.pi < 0.28) {
      if (zoomCoast) { zoomCoast = 0; zoomOn = true; }   // 慣性中又捏住：接手繼續縮放
      const dz = Math.hypot((M.thumb.x - S.thumb.x) * w, (M.thumb.y - S.thumb.y) * hh);
      const L = Math.log(dz || 1);
      if (++zoomN < 4 || zoomRef === null) { zoomRef = zoomS = L; }   // 兩手捏穩了才開始算
      else {
        zoomS += (L - zoomS) * 0.3;   // 平滑：壓掉手抖
        const diff = zoomS - zoomRef;
        const sent = Math.abs(diff) > 0.006 ? diff : 0;
        if (sent) { zoomOn = true; act("zoom", diff); zoomRef = zoomS; }
        zoomVel = zoomVel * 0.6 + sent * 0.4;
      }
      swipeReset();
      A.used = true; A.pin = A.pin || "i"; cur.className = "pinch"; status(R, "ZOOM"); return;
    }
    zoomStop(R.n < 2);   // 少了一隻手 = 手離開鏡頭（不是自己放開捏）→ 慣性

    // 游標：換了一隻手時不跳（從目前位置接著動，像把滑鼠拿起來放下）
    const span = Math.min(0.9, 0.55 / sens + 0.1);   // 靈敏度低 → 手要移動比較多的範圍才走完整個螢幕
    const cx0 = R.n === 2 ? 0.38 : 0.5;   // 兩手時左手自然放在畫面左邊：對應區域跟著往左移
    const nx = Math.min(1, Math.max(0, ((1 - M.cx) - (cx0 - span / 2)) / span)), ny = Math.min(1, Math.max(0, (M.cy - (0.45 - span * 0.45)) / (span * 0.9)));
    // 換手時先從目前位置接著動（不跳），偏移再慢慢歸零（約 0.6 秒），回到手在哪游標就在哪；剛開啟時直接用手的位置
    const key = (R.left ? "L" : "R") + R.n;
    if (key !== moverKey) { if (moverKey) { ox = sx - nx; oy = sy - ny; fx.reset(sx); fy.reset(sy); } else { ox = oy = 0; sx = nx; sy = ny; fx.reset(nx); fy.reset(ny); } moverKey = key; }
    ox *= 0.96; oy *= 0.96;
    const tx = Math.min(1, Math.max(0, nx + ox)), ty = Math.min(1, Math.max(0, ny + oy));
    const single = actor === mover;
    // 一隻手做動作時游標定住，點下去才不會偏；捏中指超過 0.3 秒 = 要右鍵拖曳，游標放開
    A.fistN = S.fist ? A.fistN + 1 : 0; A.openN = S.open ? A.openN + 1 : 0;
    A.twoN = S.two && !A.dragging ? A.twoN + 1 : 0;
    const flat = swipe(S, R.n, w, hh);
    const freeze = single && (A.pin && performance.now() - A.pinAt < 300 || A.twoN >= 3 || SW.h.length > 0);
    const now = performance.now(), fxv = fx.step(tx, now), fyv = fy.step(ty, now);   // 定住時濾波照樣跑，放開時才不會跳
    if (!freeze) {
      const dist = Math.hypot(fxv - sx, fyv - sy);
      if (dist > 0.0008 || A.dragging || A.rdrag) { sx = fxv; sy = fyv; moved(); }
    }

    // 動作手
    if (A.dragging) {
      if (A.pdrag) { if (S.pi > 0.42) { act("up"); A.pdrag = false; A.pin = null; } }   // 捏住拖曳：放開捏 = 放開
      else if (A.openN >= 2) act("up");   // 握拳拖曳：張開手 = 放開
    }
    else if (flat) { A.scrollY = null; A.scrollAcc = 0; }   // 橫向揮：不捲動
    else if (A.twoN >= 4) {   // 捲動：手往上 = 頁面往上
      if (A.scrollY === null) A.scrollY = S.tipY;
      const dy = S.tipY - A.scrollY; A.scrollY = S.tipY;
      // 平滑捲動：速度取平均，每格都送一點點
      A.scrollAcc = A.scrollAcc * 0.6 + dy * innerHeight * 1.5 * sens * 0.4;
      if (Math.abs(A.scrollAcc) >= 0.5) act("scroll", A.scrollAcc);
    } else {
      A.scrollY = null;
      if (Math.abs(A.scrollAcc) >= 0.5) { A.scrollAcc *= 0.85; act("scroll", A.scrollAcc); } else A.scrollAcc = 0;   // 收手後慢慢停（慣性）
      if (A.fistN >= 5 && !A.pin) act("down");
      else {
        const pin = A.pin === "i" ? (S.pi < 0.42 ? "i" : null) : A.pin === "m" ? (S.pm < 0.42 ? "m" : null)
          : S.fist ? null : S.pi < 0.22 ? "i" : S.pm < 0.22 && S.pi > 0.5 ? "m" : null;
        if (pin && !A.pin) {
          A.pinAt = performance.now(); A.used = false;
          A.rx = sx; A.ry = sy;
          if (pin === "m") act("rdown");   // 右鍵：像真的滑鼠一樣，捏住 = 按下
        }
        if (!pin && A.pin) {
          if (A.pin === "m") act("rup", Math.hypot(sx - A.rx, sy - A.ry) > 0.01 ? 1 : 0);
          else if (!A.used && Math.hypot(sx - A.rx, sy - A.ry) <= 0.012) act("click");   // 左鍵放開時才點：兩手縮放用過的捏不算
          A.used = false;
        }
        // 左鍵捏住超過 0.25 秒又移動了 → 左鍵拖曳：在捏下去的位置按下，再移到現在的位置
        if (pin === "i" && A.pin === "i" && !A.used && performance.now() - A.pinAt > 250 && Math.hypot(sx - A.rx, sy - A.ry) > 0.012) {
          const cx = sx, cy = sy; sx = A.rx; sy = A.ry; act("down"); sx = cx; sy = cy; moved(); A.pdrag = true;
        }
        A.pin = pin;
      }
    }
    cur.className = A.dragging || A.rdrag && performance.now() - A.pinAt >= 300 ? "grab" : A.twoN >= 3 ? "scroll" : A.pin ? "pinch" : "";
    const show = SW.show && performance.now() - SW.showAt < 900 ? SW.show : "";
    look(show && /^[←→]/.test(show) ? show[0] : A.dragging ? "fist" : A.twoN >= 3 ? "↕" : A.pin === "m" ? "R" : A.pin ? "pinch" : "open");
    status(R, show);
  }
  function endZoom() { if (zoomOn) act("zoomend"); zoomOn = false; zoomRef = null; zoomN = 0; zoomVel = 0; }
  function zoomStop(lost) {
    if (zoomOn && lost && Math.abs(zoomVel) > 0.006) { zoomCoast = zoomVel; zoomOn = false; zoomRef = null; zoomN = 0; zoomVel = 0; return; }
    endZoom();
  }
  let lastStat = "";
  function status(R, override) {
    const s = !R.n ? "看不到手" : (R.n === 2 ? "左手移動・右手動作" : R.left ? "左手（單手全包）" : "右手（單手全包）")
      + " · " + (override || (A.dragging ? (A.pdrag ? "左鍵拖曳" : "拖曳") : A.twoN >= 3 ? "捲動" : A.pin === "i" ? "左鍵" : A.pin === "m" ? (A.rdrag && Math.hypot(sx - A.rx, sy - A.ry) > 0.01 ? "右鍵拖曳" : "右鍵") : lastAct ? "上次：" + lastAct : "移動"));
    if (s !== lastStat) { lastStat = s; stat.textContent = s; }
  }
  function draw(R) {
    if (!ctx) return;
    ctx.save(); ctx.scale(-1, 1); ctx.drawImage(video, -PW, 0, PW, PH); ctx.restore();
    for (const [hand, col] of [[R.left, "#4fd8ff"], [R.right, "#ffb43c"]]) {
      if (!hand) continue;
      ctx.fillStyle = col;
      for (const p of hand.lmk) ctx.fillRect((1 - p.x) * PW - 1.5, p.y * PH - 1.5, 3, 3);
    }
  }

  // ---- 開關 ----
  G.set = async (mode) => {
    if (mode === "desktop" && !hasDesk()) mode = "ui";
    if (mode === G.mode) return G.mode;
    act("up"); act("rup", 1); A.pin = null; A.pdrag = false; endZoom();
    if (zoomCoast) { zoomCoast = 0; act("zoomend"); }
    A.scrollAcc = 0; swipeReset(); SW.dir = 0; SW.show = "";
    if (mode === "off") {
      G.mode = "off"; clearTimeout(timer);
      if (stream) stream.getTracks().forEach((t) => t.stop());
      stream = null; if (cur) cur.style.display = box.style.display = "none";
      G.onchange && G.onchange(G.mode); return G.mode;
    }
    ui();
    try {
      await init();
      if (!stream) {
        if (!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia))   // 沒有這個物件時，原本只丟一句看不懂的英文（2026-12-26 Mac 桌面程式）
          throw new Error(window.isSecureContext ? "這個視窗還不能用相機（Mac 的 .app 要先加上相機和麥克風的說明）" : "這一頁是用 http 開的，瀏覽器不給相機，請改用 https 的網址開");
        stream = await navigator.mediaDevices.getUserMedia({ video: { width: 640, height: 480, facingMode: "user" }, audio: false });
        video = video || Object.assign(document.createElement("video"), { muted: true, playsInline: true });
        video.srcObject = stream; await video.play();
      }
    } catch (e) {
      G.mode = "off"; G.onchange && G.onchange("off", "手勢控制開不起來：" + (e.message || e)); return "off";
    }
    G.mode = mode; sx = sy = 0.5; ox = oy = 0; moverKey = "";
    cur.style.display = mode === "ui" ? "block" : "none"; box.style.display = "block";
    cur.style.transform = `translate(${innerWidth / 2}px,${innerHeight / 2}px)`;   // 一開始在正中間，馬上看得到
    box.querySelector("span").textContent = mode === "ui" ? "GESTURE · UI" : "GESTURE · DESKTOP";
    clearTimeout(timer); frame();
    G.onchange && G.onchange(G.mode); return G.mode;
  };
  G.cycle = () => G.set(G.mode === "off" ? "ui" : G.mode === "ui" && hasDesk() ? "desktop" : "off");
  G.hasDesk = hasDesk;
  // 語音指令：「gesture on／desktop gesture／gesture off」「開手勢／桌面手勢／關手勢」。只看短句，免得一般對話被誤判
  G.voice = (text) => {
    const t = (text || "").trim();
    if (t.length > 40) return null;
    if (/(gestures?|hand)\s*(mode|control)?\s*(off|stop|disable)|(關|關掉|關閉|停止)手勢|手勢(模式|控制)?(關|關掉|關閉|停)/i.test(t)) return "off";
    if (/desktop\s*gestures?|gestures?\s*(mode\s*)?(on\s*)?(the\s*)?desktop|桌面手勢|手勢.{0,4}桌面/i.test(t)) return "desktop";
    if (/(gestures?|hand)\s*(mode|control)?\s*(on|start|enable)|(開|打開|開啟)手勢|手勢(模式|控制)?(開|打開|開啟)/i.test(t)) return "ui";
    return null;
  };
})();
