/* 視窗面板：選這台裝置的主畫面要顯示哪些框。右下工具列的「視窗」或打 /windows 開。
   存在 localStorage 的 jarvis_hidden（跟版面一樣，每台裝置各自一份，也存一份在 server）。
   隱藏用 visibility，不用 display：框的位置照舊，別的框不會跑掉；空出來的地方粒子球會自己長過去。 */
(function () {
  const KEY = "jarvis_hidden";
  // [id, 畫面上的標題, 說明, 要一起藏的其他元素]
  const LIST = [
    ["left", "JARVIS OPS", "搜尋節點、節點內容"],
    ["clock", "時間", "時鐘和日期"],
    ["wx", "天氣", "時鐘下面的天氣"],
    ["nowp", "正在播放", "Spotify 的歌和控制鈕"],
    ["projs", "PROJECTS", "專案"],
    ["lastp", "LAST TASK", "上一個任務每一步花的時間（mercury 模式）"],
    ["news", "NEWS", "新聞"],
    ["sessp", "SESSIONS", "Claude Code session"],
    ["graph", "粒子球", "中間的節點和粒子", "#entity"],
    ["fact", "小知識", "粒子球下面的一句話"],
    ["netact", "延遲", "畫面上方的毫秒數"],
    ["cal", "TODAY", "今天行程"],
    ["todo", "TO-DO", "待辦清單"],
    ["feed", "ACTIVITY", "對話和做過的事"],
    ["stocks", "MARKETS", "股市"],
    ["gpu", "DEVICES", "各台主機和顯示卡"],
  ];
  const esc = (t) => String(t ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  let hid = new Set();
  try { hid = new Set((JSON.parse(localStorage.getItem(KEY) || "[]") || []).filter((id) => LIST.some((x) => x[0] === id))); } catch {}
  const css = document.createElement("style"); css.id = "wpkCss"; document.head.append(css);
  function apply() {
    const sel = LIST.filter((x) => hid.has(x[0])).flatMap((x) => ["#" + x[0], ...(x[3] ? [x[3]] : [])]);
    css.textContent = sel.length ? sel.join(", ") + " { visibility: hidden !important; pointer-events: none !important; }" : "";
    dispatchEvent(new Event("resize"));   // 粒子球重新找空白的地方
    if (window.gripSync) window.gripSync();   // 藏起來的框，右下角的拖曳角也跟著藏
  }
  apply();

  document.head.insertAdjacentHTML("beforeend", `<style>
  #wpk { position: fixed; inset: 0; margin: auto; width: min(440px, 94vw); height: min(640px, 84vh); z-index: 999; display: flex; flex-direction: column; color: var(--text);
    background: rgba(6, 14, 22, .97); border: 1px solid rgba(var(--ac), .45); border-radius: 12px; box-shadow: 0 0 40px rgba(var(--ac), .22); pointer-events: auto; }
  #wpk[hidden] { display: none; }
  #wpk button { cursor: pointer; background: #0a1621; border: 1px solid rgba(var(--ac), .35); color: var(--cyan); border-radius: 8px; padding: 4px 10px; font: 12px var(--sans); }
  #wpk button:hover { background: rgba(var(--ac), .14); }
  #wpk .whd { display: flex; align-items: center; gap: 8px; padding: 10px 16px; border-bottom: 1px solid rgba(var(--ac), .2); font: 700 11px/1.2 var(--scifi); letter-spacing: .18em; color: var(--cyan); }
  #wpk .whd span { flex: 1; }
  #wpk .sum { padding: 8px 16px; color: var(--muted); font-size: 12px; line-height: 1.55; border-bottom: 1px solid rgba(255,255,255,.06); }
  #wpk .ls { flex: 1; min-height: 0; overflow: auto; padding: 4px 10px 12px; }
  #wpk label { display: flex; align-items: center; gap: 12px; padding: 8px 6px; border-bottom: 1px solid rgba(255,255,255,.06); cursor: pointer; border-radius: 8px; }
  #wpk label:hover { background: rgba(var(--ac), .07); }
  #wpk input { appearance: none; flex: none; width: 34px; height: 18px; border-radius: 8px; background: rgba(255,255,255,.12); position: relative; cursor: pointer; transition: background .15s; }
  #wpk input::after { content: ""; position: absolute; top: 2px; left: 2px; width: 14px; height: 14px; border-radius: 50%; background: #9aa7b1; transition: left .15s, background .15s; }
  #wpk input:checked { background: rgba(var(--ac), .45); } #wpk input:checked::after { left: 18px; background: rgb(var(--ac)); }
  #wpk b { font: 600 13px var(--sans); min-width: 92px; } #wpk small { color: var(--muted); font-size: 12px; }
  </style>`);
  document.body.insertAdjacentHTML("beforeend", '<div id="wpk" role="dialog" aria-label="視窗" hidden><div class="whd"><span>WINDOWS</span><button type="button" data-a="all">全部顯示</button><button type="button" data-a="close">close</button></div>'
    + '<div class="sum"></div><div class="ls"></div></div>');
  const D = document.getElementById("wpk"), $q = (s) => D.querySelector(s);
  function draw() {
    const n = LIST.length - hid.size;
    $q(".sum").textContent = `顯示 ${n} 個、隱藏 ${hid.size} 個，只影響這台裝置。空出來的位置可以直接把別的框拖過去。`;
    $q(".ls").innerHTML = LIST.map(([id, t, d]) => `<label><input type="checkbox" data-id="${id}"${hid.has(id) ? "" : " checked"}><b>${esc(t)}</b><small>${esc(d)}</small></label>`).join("");
  }
  function save() { try { localStorage.setItem(KEY, JSON.stringify([...hid])); } catch {} apply(); draw(); }
  D.addEventListener("change", (e) => { const id = e.target.dataset && e.target.dataset.id; if (!id) return; e.target.checked ? hid.delete(id) : hid.add(id); save(); });
  D.addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.a === "close") close();
    else if (b.dataset.a === "all") { hid.clear(); save(); }
  });
  function open() { D.hidden = false; draw(); }
  function close() { D.hidden = true; }
  function toggle() { D.hidden ? open() : close(); }
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !D.hidden && !e.defaultPrevented) { e.preventDefault(); close(); } });
  window.WPK = { open, close, toggle, hidden: (id) => hid.has(id) };
})();
