/* 點 SESSIONS 的一列：跳出那個 session 的對話視窗，直接跟它講話（打字，或按住光球說話）。桌面版、手機版共用。後端：sesschat.py
   CHAT.open(id)；CHAT.states = 狀態表；CHAT.rec(on) = 開始／結束錄音時通知主頁（不要把這段話當成在叫 Jarvis） */
(function () {
  const esc = (t) => String(t ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const API = "api/sessions/chat", AUTO = 2000;   // 說完的話先放在輸入框，2 秒後自動送出
  document.head.insertAdjacentHTML("beforeend", `<style>
  #scp { position: fixed; inset: 0; margin: auto; width: min(820px, 95vw); height: min(760px, 88vh); z-index: 1000; display: flex; flex-direction: column; color: var(--text); pointer-events: auto; box-sizing: border-box;
    background: rgba(6, 14, 22, .98); border: 1px solid rgba(var(--ac), .45); border-radius: 12px; box-shadow: 0 0 40px rgba(var(--ac), .22); font: 14px/1.6 var(--sans, sans-serif); }
  #scp[hidden], #scp [hidden] { display: none !important; } #scp * { box-sizing: border-box; }
  #scp button { cursor: pointer; background: #0a1621; border: 1px solid rgba(var(--ac), .35); color: var(--cyan, var(--ac2)); border-radius: 6px; padding: 5px 11px; font: 12.5px var(--sans, sans-serif); white-space: nowrap; } #scp button:hover { background: rgba(var(--ac), .14); } #scp button:disabled { opacity: .45; cursor: default; }
  #scp .whd { flex: none; display: flex; align-items: center; gap: 10px; padding: 10px 14px; border-bottom: 1px solid rgba(var(--ac), .2); }
  #scp .st { font: 600 9.5px var(--mono, monospace); border: 1px solid; border-radius: 3px; padding: 1px 5px; white-space: nowrap; } #scp .nm { font-weight: 600; font-size: 15px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; } #scp .sp { flex: 1; }
  #scp .mt { flex: none; display: flex; flex-wrap: wrap; gap: 2px 14px; padding: 7px 16px; border-bottom: 1px solid rgba(255,255,255,.06); color: var(--muted, #8a97a5); font: 11.5px/1.5 var(--mono, monospace); overflow-wrap: anywhere; }
  #scp .ls { flex: 1; min-height: 0; overflow: auto; padding: 14px 18px 8px; display: flex; flex-direction: column; gap: 10px; overscroll-behavior: contain; }
  #scp .m { max-width: 100%; overflow-wrap: anywhere; white-space: pre-wrap; user-select: text; } #scp .m.you, #scp .m.jarvis, #scp .m.peer { align-self: flex-end; max-width: 84%; padding: 8px 13px; border-radius: 12px 12px 3px 12px; background: rgba(var(--ac), .17); }
  #scp .m.jarvis, #scp .m.peer { background: rgba(255,255,255,.07); } #scp .m small { display: block; color: var(--muted, #8a97a5); font-size: 11px; } #scp .m.sys { color: var(--muted, #8a97a5); font-size: 12px; align-self: center; text-align: left; } #scp .m.err { color: #ff9a9a; } #scp .m.wait { opacity: .7; }
  #scp .m b { font-weight: 600; } #scp .m code { font: 12.5px var(--mono, monospace); background: rgba(255,255,255,.08); border-radius: 4px; padding: 1px 4px; } #scp .m pre { margin: 6px 0; padding: 9px 11px; background: #08121b; border: 1px solid rgba(255,255,255,.09); border-radius: 8px; overflow: auto; font: 12.5px/1.5 var(--mono, monospace); white-space: pre; } #scp .m h4 { margin: 8px 0 2px; font-size: 14.5px; }
  #scp details { color: var(--muted, #8a97a5); font-size: 12.5px; } #scp summary { cursor: pointer; } #scp .tl { padding: 3px 0 3px 12px; margin-left: 4px; border-left: 1px solid rgba(var(--ac), .25); overflow-wrap: anywhere; } #scp .tl i { font: 600 11.5px var(--mono, monospace); color: var(--text); margin-right: 6px; } #scp .tl.bad i { color: #ff9a9a; }
  #scp .tl pre { margin: 2px 0 4px; max-height: 130px; overflow: auto; white-space: pre-wrap; font: 11.5px/1.45 var(--mono, monospace); color: #7f95a3; }
  #scp .old { align-self: center; } #scp .now { color: #4fd8ff; font-size: 12.5px; display: flex; gap: 8px; align-items: baseline; } #scp .now::before { content: ""; flex: none; width: 7px; height: 7px; border-radius: 50%; background: #4fd8ff; animation: scpb 1.3s ease-in-out infinite; } @keyframes scpb { 50% { opacity: .25; } }
  #scp .ak { flex: none; margin: 0 14px; padding: 10px 12px; border: 1px solid rgba(255, 223, 77, .45); border-radius: 10px; background: rgba(255, 223, 77, .06); max-height: 40%; overflow: auto; } #scp .ak .tx { white-space: pre-wrap; overflow-wrap: anywhere; font-size: 13px; margin-bottom: 8px; } #scp .op { display: flex; flex-wrap: wrap; gap: 7px; } #scp .op button { white-space: normal; text-align: left; } #scp .op small { display: block; color: var(--muted, #8a97a5); }
  #scp .er { flex: none; padding: 6px 18px 0; color: #ff9a9a; font-size: 12.5px; overflow-wrap: anywhere; } #scp .hn { flex: none; min-height: 19px; padding: 2px 18px 8px; color: var(--muted, #8a97a5); font-size: 11.5px; }
  #scp .cb { flex: none; display: flex; align-items: flex-end; gap: 10px; padding: 10px 14px 2px; } #scp textarea { flex: 1; min-width: 0; min-height: 44px; max-height: 34vh; resize: none; background: #0a1621; border: 1px solid rgba(var(--ac), .35); color: var(--text); border-radius: 10px; padding: 10px 13px; font: 14.5px/1.5 var(--sans, sans-serif); } #scp textarea:focus { outline: 2px solid rgba(var(--ac), .65); outline-offset: 0; }
  #scp .cb .go { height: 44px; border-radius: 10px; padding: 0 15px; background: rgba(var(--ac), .24); color: #ffe2b8; font-weight: 600; } #scp .orb { width: 48px; height: 48px; margin: -2px 0; padding: 0; border: 0; border-radius: 50%; background: none !important; touch-action: none; user-select: none; -webkit-user-select: none; -webkit-touch-callout: none; flex: none; } #scp .orb canvas { width: 60px; height: 60px; margin: -6px; display: block; pointer-events: none; } #scp .orb:focus-visible { outline: 2px solid rgba(var(--ac), .8); }
  [data-chat] { cursor: pointer; } #sessp .s[data-id]:hover, #msessL .s[data-id]:active { background: rgba(var(--ac), .08); } #sessp .s[data-id], #msessL .s[data-id] { cursor: pointer; }
  @media (max-width: 700px) { #scp { inset: 0; margin: 0; width: 100vw; height: 100dvh; max-height: none; border: 0; border-radius: 0; padding-top: env(safe-area-inset-top); padding-bottom: env(safe-area-inset-bottom); } #scp textarea { font-size: 16px; } #scp button.x { min-height: 40px; } }
  </style>`);
  document.body.insertAdjacentHTML("beforeend", `<div id="scp" role="dialog" aria-label="Session 對話" hidden><div class="whd"><span class="st"></span><span class="nm"></span><span class="sp"></span><button type="button" class="wt" hidden>看改動</button><button type="button" class="x" data-a="close">關閉</button></div>
    <div class="mt"></div><div class="ls" tabindex="-1"></div><div class="ak" hidden></div><div class="er" role="alert" hidden></div>
    <div class="cb"><textarea rows="1" aria-label="跟這個 session 說"></textarea><button type="button" class="go">送出</button><button type="button" class="orb" aria-label="按住說話" title="按住說話"><canvas width="168" height="168"></canvas></button></div><div class="hn"></div></div>`);
  const D = document.getElementById("scp"), $q = (s) => D.querySelector(s), L = $q(".ls"), T = $q("textarea"), GO = $q(".go"), HN = $q(".hn"), ORB = $q(".orb");
  const draft = new Map(), HINT = "Enter 送出，Shift+Enter 換行，按住右邊的光球說話";
  let id = "", off = -1, want = 60, items = [], pend = [], S = {}, run = 0, timer = 0, ask = null, sending = false, auto = 0, voiced = false;

  // ---------- 畫面 ----------
  function md(t) {   // 夠用的 markdown：程式碼區塊、行內程式碼、粗體、標題
    return t.split(/```[^\n]*\n([\s\S]*?)(?:```|$)/).map((x, i) => i % 2 ? `<pre>${esc(x.replace(/\n$/, ""))}</pre>`
      : esc(x).replace(/`([^`\n]+)`/g, "<code>$1</code>").replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>").replace(/^#{1,4} +(.+)\n?/gm, "<h4>$1</h4>").replace(/^\n+|\n+$/g, "")).join("");
  }
  const WHO = { jarvis: "Jarvis 轉達", peer: "別的 session 傳來" };
  function group(ts, last) {
    const n = {}; ts.forEach((t) => { n[t.n] = (n[t.n] || 0) + 1; });
    const bad = ts.filter((t) => t.res && t.res.bad).length, key = ts[0].id;
    return `<details data-g="${esc(key)}"${opened.has(key) ? " open" : ""}><summary>${ts.length} 個動作：${esc(Object.entries(n).map(([k, v]) => k + (v > 1 ? " ×" + v : "")).join("、"))}${bad ? `，${bad} 個失敗` : ""}</summary>`
      + ts.map((t) => `<div class="tl${t.res && t.res.bad ? " bad" : ""}"><i>${esc(t.n)}</i>${esc(t.x)}${t.res && t.res.x ? `<pre>${esc(t.res.x)}</pre>` : ""}</div>`).join("") + "</details>";
  }
  const opened = new Set();
  function draw(stick) {
    const near = stick || L.scrollHeight - L.scrollTop - L.clientHeight < 80, by = {}, out = []; let ts = [];
    items.forEach((i) => { if (i.k === "res") by[i.id] = i; });
    const flush = () => { if (ts.length) out.push(group(ts)); ts = []; };
    for (const i of items) {
      if (i.k === "res") continue;
      if (i.k === "t") { ts.push({ ...i, res: by[i.id] }); continue; }
      flush();
      out.push(`<div class="m ${i.k}" title="${esc(i.t ? new Date(i.t).toLocaleString() : "")}">${WHO[i.k] ? `<small>${WHO[i.k]}</small>` : ""}${i.k === "a" ? md(i.x) : esc(i.x)}</div>`);
    }
    flush();
    for (const p of pend) out.push(`<div class="m you wait">${esc(p.x)}<small>${esc(p.note)}</small></div>`);
    const lt = [...items].reverse().find((i) => i.k === "t"), doing = S.state === "working" ? `<div class="now">${lt && !by[lt.id] ? esc(lt.n + " " + lt.x) : "想下一步…"}</div>` : "";
    L.innerHTML = (S.more ? '<button type="button" class="old">看更早的</button>' : "") + (out.join("") || (off < 0 ? '<div class="m sys">讀取對話…</div>' : '<div class="m sys">還沒有對話，直接跟它說要做什麼</div>')) + doing;
    if (near) L.scrollTop = L.scrollHeight;
  }
  L.addEventListener("toggle", (e) => { const g = e.target.dataset && e.target.dataset.g; if (g) opened[e.target.open ? "add" : "delete"](g); }, true);
  function head() {
    const [lb, col, zh] = (window.CHAT.states || {})[S.state] || [String(S.state || "").toUpperCase(), "#8a97a5", ""], st = $q(".st");
    st.textContent = lb; st.style.color = st.style.borderColor = col; st.title = zh || "";
    $q(".nm").textContent = S.name || "";
    const w = window.WT && WT.of ? WT.of(S) : null; $q(".wt").hidden = !w; $q(".wt").dataset.p = w ? w.path : "";
    $q(".mt").innerHTML = [esc(S.host), S.model ? (window.modelChip ? modelChip(S.model) : esc(S.model)) : "", S.ctx ? `<span title="它現在的對話有多長">對話 ${Math.round(S.ctx / 1000)}K token</span>` : "", window.tokChip && S.tok ? tokChip(S.tok) : "", `<span>${esc(S.cwd)}</span>`].filter(Boolean).join("");
    T.placeholder = "跟 " + (S.name || "它") + " 說…";
  }
  const err = (t) => { const e = $q(".er"); e.textContent = t || ""; e.hidden = !t; }, hint = (t) => { HN.textContent = t || HINT; };
  const grow = () => { T.style.height = "auto"; T.style.height = Math.max(44, T.scrollHeight + 2) + "px"; };

  // ---------- 讀 ----------
  const plain = (s) => s.replace(/\s+/g, "").slice(0, 60);
  async function load() {
    const my = run, was = S.state; clearTimeout(timer);
    try {
      const r = await fetch(`${API}?id=${encodeURIComponent(id)}&off=${off}&n=${want}`), j = await r.json().catch(() => ({}));
      if (my !== run) return;
      if (!r.ok) throw new Error(j.detail || "讀不到（" + r.status + "）");
      const fresh = off < 0; S = { ...S, ...j, model: j.model || S.model, ctx: j.ctx || S.ctx, more: j.first ? j.more : S.more, choices: j.items.length || j.first ? j.choices : S.choices };
      items = j.first ? j.items : items.concat(j.items); off = j.off;
      const got = j.items.filter((i) => i.k === "you").map((i) => plain(i.x)); pend = pend.filter((p) => !(p.ok && Date.now() - p.t > 90000) && !got.some((g) => g && (g.startsWith(plain(p.x)) || plain(p.x).startsWith(g))));
      if (S.err) { S.err = 0; err(""); }
      if (j.items.length || fresh || was !== S.state) { head(); draw(fresh && want === 60); }
      if (S.state === "waiting") { if (!ask || was !== "waiting") loadAsk(); } else { ask = null; drawAsk(); }
    } catch (e) { if (my !== run) return; S.err = 1; err(e.message === "Failed to fetch" ? "連不到 JARVIS，等一下會再試" : e.message); if (off < 0) L.innerHTML = ""; }
    next();
  }
  function next(ms) { clearTimeout(timer); if (!D.hidden) timer = setTimeout(() => document.hidden ? next() : load(), ms ?? (S.err ? 6000 : S.state === "working" || pend.length ? 1500 : 4000)); }
  async function loadAsk() {
    const my = run; ask = { busy: true };
    try { const r = await fetch("api/sessions/ask?id=" + encodeURIComponent(id)), j = await r.json(); if (my !== run) return; if (!r.ok) throw new Error(j.detail); ask = j.kind === "dialog" || j.kind === "none" ? j : null; } catch (e) { if (my === run) ask = { text: e.message || "讀不到選項", options: [] }; }
    drawAsk();
  }
  function drawAsk() {   // 停在要選的視窗：按了直接送；只是在文字裡列選項：按了填到輸入框
    const A = $q(".ak"), c = !ask && S.state !== "working" && !pend.length ? S.choices || [] : [];
    A.hidden = !(ask && !ask.busy) && !c.length; if (A.hidden) return;
    const btn = (o) => `<button type="button" data-k="${o.i}">${esc(o.label)}${o.desc ? `<small>${esc(o.desc)}</small>` : ""}</button>`;
    A.innerHTML = ask ? `<div class="tx">${esc(ask.text)}${ask.note ? "\n" + esc(ask.note) : ""}</div><div class="op">${(ask.options || []).map(btn).join("")}</div>` : `<div class="op">${c.map((x, i) => btn({ i, label: x })).join("")}</div>`;
  }
  async function answer(body) {
    const my = run; [...D.querySelectorAll(".ak button")].forEach((b) => { b.disabled = true; }); err("");
    const r = await fetch("api/sessions/answer", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ id, stamp: ask && ask.stamp, ...body }) }).catch(() => null), j = r ? await r.json().catch(() => ({})) : {};
    if (my !== run) return !!(r && r.ok);
    if (!r || !r.ok) { err("沒有送成功：" + (j.detail || "連不到 JARVIS")); loadAsk(); return false; }
    ask = null; S.state = "working"; drawAsk(); next(600); return true;
  }

  // ---------- 說 ----------
  function stopAuto() { if (auto) { clearInterval(auto); auto = 0; } GO.textContent = "送出"; }
  async function send() {
    stopAuto(); const text = T.value.trim(); if (!text || sending) return;
    const my = run, to = id, v = voiced; voiced = false; sending = true; GO.disabled = true; err(""); hint();
    const p = { x: text, note: "傳送中…", t: Date.now() }; T.value = ""; draft.delete(to); grow();
    let ok, why = "";
    if (ask && !ask.busy) {
      if (ask.free) ok = await answer({ action: "reply", text }); else { ok = false; why = "這個視窗只能選上面的選項，不能打字"; }
    } else {
      pend.push(p); S.choices = []; drawAsk(); draw(true); next();
      try { const r = await fetch(API, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ id: to, text, voice: v }) }), j = await r.json().catch(() => ({})); ok = r.ok; if (!ok) why = "沒有送成功：" + (j.detail || r.status); } catch { ok = false; why = "沒有送成功：連不到 JARVIS"; }
      p.ok = ok; p.note = S.state === "working" ? "送到了，它忙完手上的就會看" : "送到了"; p.t = Date.now();
    }
    sending = false; GO.disabled = false;
    if (!ok) { pend = pend.filter((x) => x !== p); if (my === run) { T.value = T.value ? text + "\n" + T.value : text; grow(); if (why) err(why); } else draft.set(to, text); }
    if (my === run) { draw(ok); next(ok ? 500 : undefined); }
  }

  // ---------- 按住光球說話 ----------
  const R = { on: false, want: false, stream: null, ctx: null, node: null, chunks: [], lvl: 0, t0: 0, idle: 0 };
  const say = (t) => t.replace(/[。，、！？.!?\s]/g, "");
  async function mic() {
    if (R.stream && R.stream.active) return;
    R.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    R.ctx = R.ctx || new (window.AudioContext || window.webkitAudioContext)(); if (R.ctx.state !== "running") await R.ctx.resume();
    const src = R.ctx.createMediaStreamSource(R.stream), mute = R.ctx.createGain(); mute.gain.value = 0;
    R.node = R.ctx.createScriptProcessor(2048, 1, 1); src.connect(R.node); R.node.connect(mute); mute.connect(R.ctx.destination);
    R.node.onaudioprocess = (e) => { if (!R.on) return; const x = new Float32Array(e.inputBuffer.getChannelData(0)); let q = 0; for (const v of x) q += v * v; R.lvl = R.lvl * 0.5 + Math.sqrt(q / x.length) * 0.5; R.chunks.push(x); if (R.chunks.length * 2048 / R.ctx.sampleRate > 120) up(); };
  }
  function micOff() { clearTimeout(R.idle); if (R.node) { R.node.onaudioprocess = null; try { R.node.disconnect(); } catch {} R.node = null; } if (R.stream) R.stream.getTracks().forEach((t) => t.stop()); R.stream = null; }
  async function down() {
    if (R.want || R.wait) return; if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) { err("這個瀏覽器不能錄音"); return; }
    stopAuto(); err(""); R.want = true; R.t0 = performance.now(); clearTimeout(R.idle); if (window.CHAT.rec) window.CHAT.rec(true); hint("開麥克風…");
    try { await mic(); } catch (e) { R.want = false; if (window.CHAT.rec) window.CHAT.rec(false); hint(); err("拿不到麥克風：" + (e.message || e)); return; }
    if (!R.want) { hint(R.cancel ? "" : "麥克風剛開好，再按住說一次"); return; }
    R.chunks = []; R.on = true; R.t0 = performance.now(); hint("正在聽，放開就送出");
  }
  function up(cancel) {
    if (!R.want) return; R.want = false; R.cancel = cancel; const on = R.on, held = performance.now() - R.t0;
    setTimeout(async () => {   // 尾巴多收一點，最後一個字才不會被切掉
      R.on = false; R.lvl = 0; const ch = R.chunks; R.chunks = []; if (window.CHAT.rec) window.CHAT.rec(false); R.idle = setTimeout(micOff, 45000);
      if (!on) return; if (cancel) { hint("取消了"); return; } if (held < 300) { hint("按住光球說話，說完再放開"); return; }
      const my = run, n = ch.reduce((a, c) => a + c.length, 0), all = new Float32Array(n); let o = 0; for (const c of ch) { all.set(c, o); o += c.length; }
      const step = R.ctx.sampleRate / 16000, m = Math.floor(n / step), pcm = new Int16Array(m);
      for (let i = 0; i < m; i++) { const a = Math.floor(i * step), b = Math.max(a + 1, Math.floor((i + 1) * step)); let s = 0; for (let k = a; k < b; k++) s += all[k]; pcm[i] = Math.max(-1, Math.min(1, s / (b - a))) * 32767; }
      hint("辨識中…"); R.wait = true; let j = null;
      try { const r = await fetch("api/voice/stt?rate=16000", { method: "POST", body: pcm.buffer }); if (r.ok) j = await r.json(); } catch {}
      R.wait = false; if (my !== run) return; const text = ((j && j.text) || "").trim(); hint();
      if (!j) { err("語音辨識沒有成功，再說一次"); return; }
      if (say(text).length < 1) { hint(j.in_call ? "你正在跟 Jarvis 通話，先掛斷再用這裡" : j.voiceprint === "rejected" ? "聽起來不像你的聲音，再說一次" : "沒聽清楚，再說一次"); return; }
      T.value = (T.value.trim() ? T.value.trim() + " " : "") + text; voiced = true; grow();
      let left = AUTO / 1000; const tick = () => { GO.textContent = `送出（${left}）`; hint("聽錯了就直接改，改了就不會自動送出"); }; tick();
      auto = setInterval(() => { left--; if (left <= 0) send(); else tick(); }, 1000);
    }, on ? 220 : 0);
  }
  ORB.addEventListener("pointerdown", (e) => { if (e.button) return; e.preventDefault(); ORB.setPointerCapture(e.pointerId); down(); });
  ORB.addEventListener("pointerup", () => up()); ORB.addEventListener("pointercancel", () => up(true)); ORB.addEventListener("contextmenu", (e) => e.preventDefault());
  ORB.addEventListener("keydown", (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); e.stopPropagation(); if (!e.repeat) down(); } }); ORB.addEventListener("keyup", (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); up(); } });
  addEventListener("blur", () => up(true));

  // ---------- 光球：主畫面那團粒子的縮小版（entity.js 的 E.mini），沒有網路 ----------
  const CV = $q("canvas"); let mini, en = .12, vo = 0, lastT = 0;
  function orb(t) {
    if (D.hidden) { lastT = 0; return; }
    requestAnimationFrame(orb); if (t - lastT < 30) return; const dt = Math.min(.05, (t - (lastT || t)) / 1000); lastT = t;
    if (mini === undefined) { mini = window.ENTITY && ENTITY.mini ? ENTITY.mini(CV, 4200) : null; if (!mini) CV.style.background = "radial-gradient(circle, rgba(var(--ac), .85), rgba(var(--ac), .25) 35%, transparent 60%)"; }
    ORB.style.outline = R.want ? "none" : ""; if (!mini) return;
    const e = R.on ? .3 : R.want || R.wait ? .5 : S.state === "working" ? .4 : .14, v = R.on ? Math.min(1.6, .25 + R.lvl * 14) : 0;   // 按住：跟著你的音量脹縮起伏；它在做事：散開流動
    en += (e - en) * Math.min(1, dt * 3); vo += (v - vo) * Math.min(1, dt * (v > vo ? 14 : 5)); mini(dt, en, vo);
  }

  // ---------- 開關 ----------
  GO.addEventListener("click", send);
  T.addEventListener("input", () => { if (auto) { stopAuto(); hint(); } grow(); });
  T.addEventListener("keydown", (e) => {
    if (e.altKey) return; e.stopPropagation(); if (e.isComposing || e.keyCode === 229) return;
    if (e.key === "Escape") { e.preventDefault(); if (auto) { stopAuto(); hint(); } else close(); }
    else if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); T.setRangeText("\n", T.selectionStart, T.selectionEnd, "end"); grow(); }
    else if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
  });
  D.addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.a === "close") close();
    else if (b.classList.contains("wt")) WT.open(b.dataset.p);
    else if (b.classList.contains("old")) { want = want < 400 ? 400 : 1500; off = -1; b.disabled = true; b.textContent = "讀取中…"; const h = L.scrollHeight, y = L.scrollTop; load().then(() => { L.scrollTop = L.scrollHeight - h + y; }); }
    else if (b.dataset.k !== undefined) { if (ask) answer({ action: "pick", index: +b.dataset.k }); else { T.value = (S.choices || [])[+b.dataset.k] || ""; grow(); T.focus(); } }
  });
  function leave() { if (id && T.value.trim()) draft.set(id, T.value); else draft.delete(id); stopAuto(); up(true); run++; clearTimeout(timer); }
  function open(sid, row) {
    if (!sid) return; const was = !D.hidden; if (was && sid === id) { T.focus({ preventScroll: true }); return; }
    leave(); id = sid; off = -1; want = 60; items = []; pend = []; ask = null; voiced = false; S = { state: "", ...(row || {}), id: sid }; opened.clear();
    D.hidden = false; err(""); hint(); T.value = draft.get(sid) || ""; head(); drawAsk(); draw(true); grow(); if (!was) requestAnimationFrame(orb); load();
    if (innerWidth > 700) T.focus({ preventScroll: true });
  }
  function close() { leave(); D.hidden = true; id = ""; micOff(); }
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !D.hidden && !e.defaultPrevented) { e.preventDefault(); if (R.want) up(true); else close(); } });
  document.addEventListener("visibilitychange", () => { if (!document.hidden && !D.hidden) load(); });
  // 清單的一列、或任何有 data-chat 的東西：點了就打開（按鈕、拖曳把手、連結照舊）
  document.addEventListener("click", (e) => {
    const r = e.target.closest("#sessp .s[data-id], #msessL .s[data-id], [data-chat]"); if (!r || e.target.closest("button, a, select, .sgrip")) return;
    open(r.dataset.chat || r.dataset.id, window.CHAT.row ? window.CHAT.row(r.dataset.chat || r.dataset.id) : null);
  });
  window.CHAT = { open, close, states: null, rec: null, row: null };
})();
