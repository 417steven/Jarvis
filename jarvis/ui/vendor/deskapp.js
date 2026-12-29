/* 只有 Windows 桌面程式才有的：YouTube 視窗（首頁、搜尋、播放，影片能變成右邊那張 CD）、操控這台電腦。另一半在 desktop/jarvis_desktop.py */
(function () {
  if (!/Windows/.test(navigator.userAgent)) return;
  document.head.insertAdjacentHTML("beforeend", `<style>
  #ytp { position: fixed; inset: 0; margin: auto; width: min(960px, 92vw); height: min(600px, 84vh); container-type: inline-size; z-index: 1000; display: flex; flex-direction: column; overflow: hidden; color: var(--text); pointer-events: auto;
    background: var(--g-win); backdrop-filter: var(--g-blur); border: 1px solid rgba(var(--ac), .45); border-radius: var(--wrp); corner-shape: squircle; box-shadow: 0 0 44px rgba(var(--ac), .18), 0 30px 80px rgba(0, 0, 0, .55), inset 0 1px 0 rgba(255, 255, 255, .08); }
  #ytp[hidden] { display: none; }
  /* 影片載入後，收起來（CD、看首頁）只是看不見、點不到，大小不變。用 display: none 的話影片大小會變成 0，切回來要重新接上畫面，有時候會一直黑著 */
  #ytp[hidden].live { display: flex; opacity: 0; pointer-events: none; } #ytp[hidden].live .whd, #ytp[hidden].live .yls { visibility: hidden; }
  #ytp .whd { display: flex; align-items: center; gap: 8px; padding: 12px 20px; font: 700 11px/1.2 var(--scifi); letter-spacing: .18em; color: var(--cyan); }
  #ytp input { flex: 1; min-width: 0; padding: 6px 10px; border-radius: 8px; border: 1px solid rgba(var(--ac), .35); background: rgba(0, 0, 0, .35); color: var(--text); font: 13px var(--sans); letter-spacing: 0; }
  #ytp button { cursor: pointer; background: none; border: 1px solid rgba(var(--ac), .35); color: var(--cyan); border-radius: 8px; padding: 6px 12px; font: 12px var(--sans); white-space: nowrap; } #ytp button:hover { background: rgba(var(--ac), .14); }
  #ytp button.ic { padding: 6px; } #ytp button[hidden] { display: none; } #ytp button svg { display: block; width: 16px; height: 16px; fill: none; stroke: currentColor; stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; }
  #ytp .ybd { position: relative; flex: 1; min-height: 0; display: flex; gap: 8px; padding: 0 12px 16px; }
  #ytp iframe { flex: 1; min-width: 200px; min-height: 200px; border: 0; border-radius: 8px; background: #000; } #ytp:not(.play) iframe { position: absolute; left: 12px; top: 0; width: calc(100% - 268px); height: calc(100% - 16px); opacity: 0; pointer-events: none; }
  #ytp .yls { flex: 1; min-height: 0; overflow: auto; display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); align-content: start; gap: 8px; } #ytp.play .yls { flex: 0 0 236px; grid-template-columns: 1fr; } #ytp.play .yls:empty { display: none; }
  #ytp .yls p { margin: 0; padding: 24px 8px; grid-column: 1 / -1; font: 13px/1.7 var(--sans); color: var(--muted); }
  #ytp .yls button { display: block; align-self: start; min-width: 0; padding: 6px; text-align: left; white-space: normal; color: var(--text); border-color: transparent; } #ytp .yls button.on { border-color: rgba(var(--ac), .6); background: rgba(var(--ac), .14); }
  #ytp .yls .th { position: relative; display: block; aspect-ratio: 16 / 9; border-radius: 8px; overflow: hidden; background: #0a0f14; } #ytp .yls img { width: 100%; height: 100%; object-fit: cover; display: block; }
  #ytp .yls .th i { position: absolute; right: 4px; bottom: 4px; padding: 2px 4px; border-radius: 4px; background: rgba(0, 0, 0, .8); color: #fff; font: 11px/1.2 var(--sans); }
  #ytp .yls b { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; margin-top: 6px; font: 600 13px/1.4 var(--sans); } #ytp .yls small { display: block; margin-top: 2px; font: 11px/1.4 var(--sans); color: var(--muted); }
  @container (max-width: 620px) { #ytp.play .ybd { flex-direction: column; } #ytp.play .yls { flex: 0 0 34%; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); } }
  body.dragging #ytp iframe { pointer-events: none; }
  </style>`);
  document.body.insertAdjacentHTML("beforeend", `<div id="ytp" role="dialog" aria-label="YouTube" hidden><form class="whd"><span>YOUTUBE</span><button type="button" class="ic" data-a="home" aria-label="回到我的 YouTube 首頁"><svg viewBox="0 0 24 24"><path d="M4 11l8-7 8 7v8.5a1 1 0 0 1-1 1h-4.5V14h-5v6.5H5a1 1 0 0 1-1-1z"/></svg></button><input type="text" aria-label="搜尋 YouTube 或貼上連結" placeholder="搜尋，或貼上影片、播放清單的連結" autocomplete="off" spellcheck="false">
    <button type="submit">搜尋</button><button type="button" class="ic" data-a="cd" aria-label="變成 CD" hidden><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="2.5"/><path d="M12 6a6 6 0 0 1 6 6"/></svg></button><button type="button" data-a="login" title="用 Premium 帳號登入 Google。登入完關掉那個視窗，再點一次影片">登入</button><button type="button" data-a="close">關閉</button></form><div class="ybd"><iframe title="YouTube 播放器" allow="autoplay; encrypted-media; fullscreen; picture-in-picture" allowfullscreen></iframe><div class="yls" aria-live="polite"></div></div></div>`);
  const P = document.getElementById("ytp"), inp = P.querySelector("input"), fr = P.querySelector("iframe"), ls = P.querySelector(".yls");
  document.getElementById("fsBtn").insertAdjacentHTML("beforebegin", `<button type="button" id="ytBtn" hidden title="YouTube：在 JARVIS 裡看影片"><svg viewBox="0 0 24 24"><path d="M5 5.5h14a2.5 2.5 0 0 1 2.5 2.5v8a2.5 2.5 0 0 1-2.5 2.5H5A2.5 2.5 0 0 1 2.5 16V8A2.5 2.5 0 0 1 5 5.5zM10 9v6l5-3z"/></svg><span>YouTube</span></button>
    <button type="button" id="ctlBtn" hidden title="讓 JARVIS 操控這台電腦：按一下開始，再按一下停止"><svg viewBox="0 0 24 24"><path d="M3 4.5h18v12H3zM8.5 20.5h7M12 16.5v4M10 7.5l5 3.2-2.3.5-1 2.1z"/></svg><span>操控這台電腦</span></button>`);
  const btn = document.getElementById("ytBtn"), ctl = document.getElementById("ctlBtn"), show = () => { btn.hidden = ctl.hidden = !window.pywebview; };
  const old = () => feedNote("notice", "這台電腦的 JARVIS 桌面程式是舊版，還沒有這個功能。跟我說「給我檔案 ~/jarvis/data/JARVIS-desktop-update.zip」，在這台電腦解壓縮後點兩下「更新JARVIS.bat」，再重開 JARVIS。");
  window.ctlState = (on) => { window.ctlOn = on; ctl.classList.toggle("on", on); };   // 桌面程式開始／停止操控時也會呼叫（mcp.js 看 ctlOn 決定要不要送狀態給圓環）
  ctl.addEventListener("click", async () => {
    if (!window.pywebview?.api?.control) return old();
    const r = await window.pywebview.api.control(); if (!r) return;   // 12/29 凌晨那版：開小視窗，沒有回傳
    window.ctlState(r.on); if (r.msg) feedNote("notice", r.msg);
  });
  const ctlLoad = async () => { if (window.pywebview?.api?.control_on) window.ctlState(await window.pywebview.api.control_on()); };   // 重新整理之後按鈕要記得是開著的
  addEventListener("pywebviewready", ctlLoad); ctlLoad();
  addEventListener("pywebviewready", show); show();

  function parse(t) {   // 影片、短片、直播、播放清單的連結；不是連結就回空字串
    let u; try { u = new URL(/^https?:\/\//i.test(t) ? t : "https://" + t); } catch { return ""; }
    const h = u.hostname.replace(/^(www|m|music)\./, ""), list = u.searchParams.get("list") || "";
    if (h !== "youtube.com" && h !== "youtu.be") return "";
    const v = h === "youtu.be" ? u.pathname.slice(1) : u.searchParams.get("v") || (u.pathname.match(/^\/(?:shorts|live|embed)\/([^/]+)/) || [])[1] || "";
    return new URLSearchParams({ ...(/^[\w-]{11}$/.test(v) && { v }), ...(/^[\w-]{12,}$/.test(list) && { list }) }).toString();
  }
  const api = () => window.pywebview?.api, mix = (id) => `v=${id}&list=RD${id}`;   // RD…：YouTube 用這首排的合輯，播完自動接下一首
  const cdBtn = P.querySelector('[data-a="cd"]');
  // ---- 播放：跟 iframe 裡的 YouTube 用 postMessage 講話。影片藏起來（變成 CD、在看首頁）歌會繼續，因為 iframe 沒有動 ----
  let I = {}, port = 0, loaded = false, view = "home", rep = false, spare = "", was = 0, last = "", wasCd = false, takenAt = 0, volAt = 0;   // view：home（清單）、video、cd（視窗收起來）
  const say = (o) => { if (loaded) fr.contentWindow.postMessage(JSON.stringify(o), `http://localhost:${port}`); }, cmd = (func, ...args) => say({ event: "command", func, args });
  const Y = window.YTP = {
    on: false, playing: false,   // on：現在的音樂是 YouTube（Spotify 一開始播就還給它）
    get cd() { return Y.on && view !== "video"; },
    async setVolume(v) { volAt = Date.now(); cmd("setVolume", Math.round(v * 100)); },
    activateElement() {},
    async togglePlay() { cmd(I.playerState === 1 || I.playerState === 3 ? "pauseVideo" : "playVideo"); },
    async previousTrack() { if (I.playlistIndex > 0) cmd("previousVideo"); else cmd("seekTo", 0, true); },
    async nextTrack() { cmd("nextVideo"); },
    async getCurrentState() { return I.duration ? { position: I.currentTime * 1000, duration: I.duration * 1000 } : null; },
    async seek(ms) { cmd("seekTo", ms / 1000, true); },
    repeat(on) { rep = on; draw(); },
    yield() { if (!Y.on || Date.now() - takenAt < 3000) return; Y.on = false; cmd("pauseVideo"); draw(); },   // 3 秒內是我們剛請 Spotify 停、它還沒停好
    act(ev) {   // 用講的或打 /yt：server 請這台做（jarvis/youtube.py）
      if (!api()?.youtube) return;
      const f = { pause: () => cmd("pauseVideo"), resume: () => cmd("playVideo"), next: Y.nextTrack, previous: Y.previousTrack, volume: () => setVol((ev.value ?? 50) / 100),
        repeat_one: () => Y.repeat(true), repeat_off: () => Y.repeat(false), cd: toCd, video: toVideo, home, stop, play: () => { seq++; rows(ev.items); play(mix(ev.items[0].id), view === "cd" && Y.on); } }[ev.action];
      if (f) f();
    },
  };
  function take() {   // YouTube 開始播：Spotify 停下來
    Y.on = true; takenAt = Date.now();
    if (spLocal && spPlayer) spPlayer.pause().catch(() => {});
    else if (spNow?.playing) fetch("/api/spotify/toggle", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ pause: true }) }).catch(() => {});
    applyVol();
  }
  function draw() {   // YouTube 一秒回報好幾次，有變才動畫面
    const d = I.videoData || {}, st = I.playerState; fr.inert = view !== "video";   // 看不見時鍵盤也不要選到
    if (st === 1 && was !== 1 && !Y.on) take();
    if (st === 1) spare = "";
    was = st; if (Y.on && !d.video_id) return;   // 正在換影片
    const key = JSON.stringify([Y.on && d.video_id, d.title, d.author, st === 1, view, rep]); if (key === last) return;
    last = key; Y.playing = Y.on && st === 1; window.musicOn = Y.playing || !!(spLocal && spNow?.playing); cdBtn.hidden = !Y.on || view !== "video";
    for (const b of ls.querySelectorAll("button")) b.classList.toggle("on", Y.on && b.dataset.v === d.video_id);
    if (Y.cd) showNow({ yt: true, name: d.title || "YouTube", artists: (d.author || "").replace(/ - Topic$/, ""), album: "YouTube", image: `https://i.ytimg.com/vi/${d.video_id}/mqdefault.jpg`, playing: Y.playing, repeat: rep ? "track" : "off" });
    else if (wasCd) showNow(spNow);
    wasCd = Y.cd; report();
  }
  function report() {   // JARVIS 要知道哪一台能放、現在在播什麼，才能用講的控制
    if (DEMO || !api()?.youtube) return;
    const d = I.videoData || {};
    fetch("/api/yt/state", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ now: Y.on ? { id: d.video_id, title: d.title, by: d.author, playing: Y.playing, cd: Y.cd } : null }) })
      .then((r) => r.ok && r.json()).then((j) => { if (j && j.dev) myDev = j.dev; }).catch(() => {});
  }
  setInterval(report, 45000); addEventListener("pywebviewready", report); report();
  setInterval(() => { if (!I.videoData) say({ event: "listening", id: 1, channel: "widget" }); }, 700);   // 播放器載好之前叫它，它不會理，所以一直叫到有回應
  addEventListener("message", (e) => {
    if (e.source !== fr.contentWindow || !loaded) return;
    let m; try { m = JSON.parse(e.data); } catch { return; }
    if (m.event === "onError") {   // 有些影片沒有合輯，改播單支；合輯裡不能播的那首跳過
      if (spare) load(spare); else if (I.playlist?.length > I.playlistIndex + 1) cmd("nextVideo"); else feedNote("notice", "這支影片的主人不開放在別的地方播，換一支試試。");
      return;
    }
    if (!m.info || typeof m.info !== "object") return;
    Object.assign(I, m.info);
    if (rep && I.duration > 5 && I.currentTime > I.duration - 1.2) { I.currentTime = 0; cmd("seekTo", 0, true); }   // shortcut: 單曲循環少聽最後一秒，要一秒都不少就改成接到結束事件再重播
    if (view === "video" && Y.on && "volume" in m.info && !spDucked && Date.now() - volAt > 1500 && Math.abs(m.info.volume / 100 - spVol) > 0.01) setVol(m.info.volume / 100);   // 在影片上調的音量，CD 的拉桿跟著
    draw();
  });
  // ---- 影片、CD、首頁之間切換 ----
  const calm = matchMedia("(prefers-reduced-motion: reduce)");
  function fly(back, done) {   // 視窗縮進 CD、從 CD 長回來
    const a = P.getBoundingClientRect(), c = document.getElementById("nowpCd").getBoundingClientRect();
    if (calm.matches || !a.width || !c.width) return done && done();
    const cd = { transform: `translate(${c.x + c.width / 2 - a.x - a.width / 2}px, ${c.y + c.height / 2 - a.y - a.height / 2}px) scale(${c.width / a.width}, ${c.height / a.height})`, opacity: 0, borderRadius: "50%" };
    P.animate(back ? [cd, {}] : [{}, cd], { duration: 260, easing: "ease-in-out" }).onfinish = done || null;
  }
  function toCd() { if (!Y.on || view === "cd") return; cmd("unMute"); view = "cd"; draw(); fly(false, () => { if (view === "cd") P.hidden = true; }); }
  function toVideo() {
    if (!loaded || view === "video") return;
    const from = view === "cd"; P.hidden = false; P.classList.add("play"); if (from) fly(true);   // 先量 CD 在哪，再讓它消失
    view = "video"; draw();
  }
  function stop() { loaded = false; fr.src = "about:blank"; I = {}; Y.on = false; rep = false; view = "home"; P.hidden = true; P.classList.remove("play", "live"); draw(); }
  function close() { if (view !== "video" && Y.on) { view = "cd"; P.hidden = true; draw(); } else stop(); }   // 歌已經是 CD：只收視窗，歌不停
  document.getElementById("nowpVid").addEventListener("click", toVideo);
  cdBtn.addEventListener("click", toCd);
  // ---- 首頁：youtube.com 不准放進別的網頁，所以由桌面程式用登入好的帳號打開、把影片清單拿回來 ----
  let feed = null, feedAt = 0;
  function pick(d) {
    const out = [], deep = (o, k) => { if (!o || typeof o !== "object") return null; if (o[k]) return o[k]; for (const x in o) { const r = deep(o[x], k); if (r) return r; } return null; };
    (function walk(o) {
      if (!o || typeof o !== "object") return;
      const l = o.lockupViewModel, v = o.videoRenderer;
      if (l) {
        const w = deep(l.rendererContext, "watchEndpoint"), m = l.metadata?.lockupMetadataViewModel, id = /^[\w-]{11}$/.test(l.contentId) ? l.contentId : w?.videoId; if (!id || !m) return;
        const parts = (deep(m, "metadataRows") || []).flatMap((r) => r.metadataParts || []).map((p) => (p.leadingIcon && p.accessibilityLabel) || p.text?.content);
        out.push({ id, list: id === l.contentId ? "" : w.playlistId || "", title: m.title?.content || "", by: parts.filter(Boolean).join(" · "), len: deep(l.contentImage, "thumbnailBadgeViewModel")?.text || "" });
      } else if (v) out.push({ id: v.videoId, title: v.title?.runs?.[0]?.text || "", by: v.ownerText?.runs?.[0]?.text, len: v.lengthText?.simpleText || "", views: v.shortViewCountText?.simpleText, age: v.publishedTimeText?.simpleText });
      else for (const k in o) if (k !== "adSlotRenderer") walk(o[k]);
    })(d.contents);
    return out;
  }
  async function home() {   // 正在播的會變成 CD 繼續；已經在首頁時再按一次＝重新整理
    const again = view === "home" && !P.hidden && ls.dataset.home; P.hidden = false; P.classList.remove("play"); view = "home"; draw();
    if (!api().youtube_home) return old();
    const n = ++seq; if (feed && !again && Date.now() - feedAt < 600000) return rows(feed, true);
    msg("讀取你的首頁…");
    let d = null; try { d = JSON.parse(await api().youtube_home()); } catch {}
    if (n !== seq) return;   // 等的時候又搜了別的
    const got = d ? pick(d) : [];
    if (got.length) { feed = got; feedAt = Date.now(); rows(feed, true); } else msg(d ? "登入 YouTube 之後，這裡會是你的首頁。" : "沒有讀到首頁，再按一次試試。");
  }
  P.querySelector('[data-a="home"]').addEventListener("click", home);
  btn.addEventListener("click", () => {
    if (!api()?.youtube) return old();
    if (view === "cd") return toVideo();
    P.hidden = false; if (!ls.childElementCount && view === "home" && api().youtube_home) home(); else inp.focus();
  });
  const msg = (t) => { const m = document.createElement("p"); m.textContent = t; ls.replaceChildren(m); delete ls.dataset.home; };
  function rows(items, isHome) { ls.replaceChildren(...items.map(row)); ls.scrollTop = 0; if (isHome) ls.dataset.home = 1; else delete ls.dataset.home; last = ""; draw(); }
  async function load(q) { spare = ""; port = await api().youtube(); loaded = false; I = {}; P.classList.add("live"); fr.src = `http://localhost:${port}/?${q}`; }
  fr.addEventListener("load", () => { loaded = fr.src.startsWith("http://localhost"); });   // 新的一頁載好才聽，不然會收到上一支影片最後幾則回報
  async function play(q, stay) {   // stay：現在是 CD，換歌後還是 CD
    if (!stay) { P.hidden = false; P.classList.add("play"); view = "video"; draw(); }
    await load(q); const id = new URLSearchParams(q).get("v"); if (id && /list=RD/.test(q)) spare = "v=" + id;
  }
  function row(v) {
    const b = document.createElement("button"), th = document.createElement("span"), im = new Image(), n = document.createElement("i"), t = document.createElement("b"), s = document.createElement("small");
    b.type = "button"; b.dataset.v = v.id; th.className = "th"; im.loading = "lazy"; im.alt = ""; im.src = `https://i.ytimg.com/vi/${v.id}/mqdefault.jpg`;
    n.textContent = v.len; t.textContent = v.title; s.textContent = [v.by, v.views, v.age].filter(Boolean).join(" · ");
    th.append(im, n); b.append(th, t, s); b.addEventListener("click", () => play(v.list ? `v=${v.id}&list=${v.list}` : mix(v.id))); return b;
  }
  let seq = 0;
  P.querySelector("form").addEventListener("submit", async (e) => {
    e.preventDefault(); const t = inp.value.trim(), link = parse(t); if (!t) return;
    if (link) { seq++; ls.replaceChildren(); play(/^v=[\w-]{11}$/.test(link) ? mix(link.slice(2)) : link); return; }
    if (/^https?:\/\//i.test(t)) { feedNote("notice", "這不是 YouTube 的影片或播放清單連結。"); return; }
    const n = ++seq; msg("搜尋中…");
    try {
      const r = await fetch("/api/yt/search?q=" + encodeURIComponent(t)), d = await r.json().catch(() => ({}));
      if (n !== seq) return;   // 又搜了別的
      if (!r.ok) msg(r.status === 404 ? "JARVIS 要重啟一次才有搜尋。" : "沒有搜尋成功：" + (d.detail || r.status));
      else if (d.items.length) rows(d.items); else msg("找不到影片，換個字試試。");
    } catch { if (n === seq) msg("連不到 JARVIS，再試一次。"); }
  });
  P.querySelector('[data-a="login"]').addEventListener("click", () => api().youtube_login());
  P.querySelector('[data-a="close"]').addEventListener("click", close);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !P.hidden && !e.isComposing && !e.defaultPrevented && !e.target.closest?.("textarea, #cmd")) close(); });   // 在指令列按 Esc 不關影片
  window.WIN.add("ytp", P, { head: ".whd", minW: 360, minH: 300 });
})();
