/* WORKTREES 面板：看每個 session 在自己的 git worktree 裡改了什麼、點行寫意見一次傳回去、合併、刪除。後端：worktrees.py */
(function () {
  const esc = (t) => String(t ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const ICON = '<svg viewBox="0 0 16 16" width="11" height="11" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><circle cx="4" cy="3.5" r="1.8"/><circle cx="4" cy="12.5" r="1.8"/><circle cx="12" cy="5" r="1.8"/><path d="M4 5.3v5.4M12 6.8c0 3-4.5 2.2-7.6 4.2"/></svg>';
  const BIG = 1200;  // 一個檔案超過這麼多行，先收起來
  document.head.insertAdjacentHTML("beforeend", `<style>
  #wtp { position: fixed; inset: 0; margin: auto; width: min(1180px, 95vw); height: min(800px, 86vh); z-index: 1000; display: flex; flex-direction: column; color: var(--text);
    background: rgba(6, 14, 22, .97); border: 1px solid rgba(var(--ac), .45); border-radius: 12px; box-shadow: 0 0 40px rgba(var(--ac), .22); pointer-events: auto; }
  #wtp[hidden] { display: none; }
  #wtp button, .swt, #spWt { cursor: pointer; background: none; border: 1px solid rgba(var(--ac), .35); color: var(--cyan); border-radius: 6px; padding: 4px 10px; font: 12px var(--sans); white-space: nowrap; }
  #wtp button:hover, .swt:hover, #spWt:hover { background: rgba(var(--ac), .14); } #wtp button:disabled { opacity: .35; cursor: default; }
  #wtp button.go { background: var(--cyan); color: #05080d; font-weight: 700; } #wtp button.bad { color: #ff7a7a; border-color: rgba(255, 92, 92, .5); }
  #wtp .whd { display: flex; align-items: center; gap: 10px; padding: 10px 14px; border-bottom: 1px solid rgba(var(--ac), .2); font: 700 11px/1.2 var(--scifi); letter-spacing: .18em; color: var(--cyan); }
  #wtp .whd .msg { flex: 1; font: 12.5px/1.4 var(--sans); letter-spacing: 0; color: #cfe0ea; white-space: pre-wrap; max-height: 60px; overflow: auto; } #wtp .whd .msg.err { color: #ff9a9a; }
  #wtp .wbd { flex: 1; min-height: 0; display: flex; }
  #wtp .wls { width: 270px; flex: none; overflow: auto; border-right: 1px solid rgba(var(--ac), .18); padding: 8px; }
  #wtp .wrp { font: 10.5px var(--mono); color: var(--muted); padding: 8px 6px 4px; overflow-wrap: anywhere; }
  #wtp .wit { padding: 7px 8px; border-radius: 8px; border: 1px solid transparent; cursor: pointer; font-size: 12.5px; }
  #wtp .wit:hover { background: rgba(var(--ac), .08); } #wtp .wit.on { background: rgba(var(--ac), .13); border-color: rgba(var(--ac), .4); }
  #wtp .wit b { font-weight: 600; overflow-wrap: anywhere; } #wtp .wit div { color: var(--muted); font-size: 11px; margin-top: 2px; }
  .wadd { color: #6fe08a; } .wdel { color: #ff8585; }
  #wtp .wmn { flex: 1; min-width: 0; display: flex; flex-direction: column; }
  #wtp .wac { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 8px 12px; border-bottom: 1px solid rgba(var(--ac), .15); font-size: 12.5px; } #wtp .wac .t { flex: 1; min-width: 160px; color: #cfe0ea; }
  #wtp .wdf { flex: 1; min-height: 0; overflow: auto; padding: 0 0 20px; } #wtp .wna { padding: 24px; color: var(--muted); font-size: 13px; line-height: 1.7; }
  #wtp .wf > .fn { position: sticky; top: 0; z-index: 1; display: flex; gap: 10px; padding: 7px 12px; background: #0d1a26; border-bottom: 1px solid rgba(var(--ac), .2); font: 600 12px var(--mono); overflow-wrap: anywhere; cursor: pointer; }
  #wtp .wr { display: grid; grid-template-columns: 44px 44px 1fr; font: 12px/1.55 var(--mono); cursor: pointer; } #wtp .wr:hover { filter: brightness(1.35); background-color: rgba(255,255,255,.04); }
  #wtp .wr i { font-style: normal; color: #5d7282; text-align: right; padding-right: 8px; user-select: none; } #wtp .wr span { white-space: pre-wrap; overflow-wrap: anywhere; padding-right: 10px; }
  #wtp .wr.a { background: rgba(60, 200, 110, .13); } #wtp .wr.d { background: rgba(255, 80, 80, .13); } #wtp .wr.h { color: #7fa6bd; background: rgba(var(--ac), .06); cursor: default; } #wtp .wr.sel { box-shadow: inset 3px 0 0 var(--cyan); background-color: rgba(var(--ac), .2); }
  #wtp .wn { margin: 4px 12px 6px 88px; padding: 7px 10px; border-left: 3px solid var(--cyan); background: rgba(var(--ac), .1); border-radius: 0 8px 8px 0; font-size: 13px; display: flex; gap: 8px; white-space: pre-wrap; } #wtp .wn span { flex: 1; overflow-wrap: anywhere; }
  #wtp .wn button { padding: 0 7px; align-self: flex-start; }
  #wtp .wc { margin: 4px 12px 8px 88px; display: flex; gap: 6px; align-items: flex-end; } #wtp .wc textarea { flex: 1; min-height: 54px; resize: vertical; background: #08121b; color: var(--text); border: 1px solid rgba(var(--ac), .45); border-radius: 8px; padding: 7px 9px; font: 13px/1.45 var(--sans); }
  .swt { padding: 0 5px; font: 10px var(--mono); border-radius: 4px; margin-left: 6px; display: inline-flex; gap: 4px; align-items: center; vertical-align: middle; }
  #spWt { padding: 1px 6px; font-size: 10px; border-radius: 4px; margin-left: 6px; display: inline-flex; gap: 4px; align-items: center; } #spWt[hidden] { display: none; }
  @media (max-width: 760px) { #wtp .wbd { flex-direction: column; } #wtp .wls { width: auto; max-height: 30%; border-right: 0; border-bottom: 1px solid rgba(var(--ac), .18); } #wtp .wn, #wtp .wc { margin-left: 12px; } }
  </style>`);
  document.body.insertAdjacentHTML("beforeend", `<div id="wtp" role="dialog" aria-label="Worktrees" hidden><div class="whd"><span>WORKTREES</span><span class="msg" role="status"></span><button type="button" data-a="reload">重新整理</button><button type="button" data-a="close" aria-label="關閉">close</button></div>
    <div class="wbd"><div class="wls"></div><div class="wmn"><div class="wac"></div><div class="wdf"></div></div></div></div>`);
  const P = document.getElementById("wtp"), $q = (s) => P.querySelector(s);
  let items = [], cur = null, files = [], sel = null, busy = false, seq = 0, onChange = () => {};
  const base = (p) => p.replace(/\/+$/, "").split("/").pop();
  const say = (t, err) => { const m = $q(".msg"); m.textContent = t || ""; m.classList.toggle("err", !!err); };
  const nkey = (w) => "jarvis_wtnotes:" + w.path;
  const notes = (w) => { try { return JSON.parse(localStorage.getItem(nkey(w)) || "[]"); } catch { return []; } };
  const saveNotes = (w, n) => { if (n.length) localStorage.setItem(nkey(w), JSON.stringify(n)); else localStorage.removeItem(nkey(w)); };
  const plus = (w) => `<span class="wadd">+${w.add}</span> <span class="wdel">−${w.del}</span>`;

  async function call(url, body) {
    const r = await fetch(url, body ? { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) } : undefined);
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.detail || "沒有成功（" + r.status + "）");
    return j;
  }
  function parse(text) {
    const out = []; let f = null, o = 0, n = 0, lo = 0, ln = 0;
    for (const l of text.split("\n")) {
      if (f && (lo > 0 || ln > 0)) {  // 在一段改動裡面：照行數算，內容像檔頭也不會看錯
        const c = l[0];
        if (c === "+") { f.rows.push(["a", "", n++, l.slice(1)]); ln--; f.add++; continue; }
        if (c === "-") { f.rows.push(["d", o++, "", l.slice(1)]); lo--; f.del++; continue; }
        if (c === " " || l === "") { f.rows.push(["", o++, n++, l.slice(1)]); lo--; ln--; continue; }
        if (c === "\\") continue;
        lo = ln = 0;
      }
      if (l.startsWith("diff --git ")) { f = { name: (l.match(/ b\/(.*)$/) || [, l.slice(11)])[1], rows: [], add: 0, del: 0, tag: "" }; out.push(f); continue; }
      if (!f) continue;
      const h = l.match(/^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)/);
      if (h) { o = +h[1]; n = +h[3]; lo = h[2] === undefined ? 1 : +h[2]; ln = h[4] === undefined ? 1 : +h[4]; f.rows.push(["h", "", "", h[5].trim() || "…"]); continue; }
      if (l.startsWith("+++ b/")) f.name = l.slice(6).replace(/\t$/, "");
      else if (l.startsWith("new file")) f.tag = "新檔案"; else if (l.startsWith("deleted file")) f.tag = "刪除"; else if (l.startsWith("rename from ")) f.tag = "改名，原本是 " + l.slice(12);
      else if (l.startsWith("Binary files")) f.rows.push(["h", "", "", "二進位檔或檔案太大，不顯示內容"]);
    }
    return out;
  }
  function drawList() {
    let repo = "";
    $q(".wls").innerHTML = items.map((w) => {
      const hd = w.repo !== repo ? `<div class="wrp" title="${esc(w.host)}">${esc(repo = w.repo)}</div>` : "", s = w.session, k = notes(w).length;
      return hd + `<div class="wit${cur && cur.path === w.path ? " on" : ""}" tabindex="0" data-p="${esc(w.path)}"><b>${esc(w.name)}</b><div>${w.files} 個檔案 ${plus(w)}${k ? " · " + k + " 條意見" : ""}</div><div>${s ? esc(s.name) + " · " + esc(s.state) : "沒有開著的 session"}</div></div>`;
    }).join("");
  }
  function drawBar() {
    const w = cur; if (!w) { $q(".wac").innerHTML = ""; return; }
    const k = notes(w).length, todo = w.ahead || w.dirty;
    $q(".wac").innerHTML = `<span class="t">${esc(w.branch || "（不在分支上）")} → ${esc(w.base || "？")}　${w.ahead} 個 commit${w.dirty ? `、${w.dirty} 個檔案還沒 commit` : ""}${w.behind ? `、落後 ${w.behind}` : ""}</span>`
      + `<button type="button" data-a="send" class="${k ? "go" : ""}" ${k && !busy ? "" : "disabled"}>傳意見給 session${k ? "（" + k + "）" : ""}</button><button type="button" data-a="merge" ${todo && !busy ? "" : "disabled"}>合併到 ${esc(w.base || "？")}</button><button type="button" class="bad" data-a="remove" ${busy ? "disabled" : ""}>刪除</button>`;
  }
  function rowsHtml(f, i) {
    const ns = notes(cur).map((n, k) => ({ ...n, k })).filter((n) => n.file === f.name);
    return f.rows.map((r, j) => {
      const on = sel && sel.i === i && j >= Math.min(sel.a, sel.b) && j <= Math.max(sel.a, sel.b);
      let h = `<div class="wr ${r[0]}${on ? " sel" : ""}" data-j="${j}"><i>${r[1]}</i><i>${r[2]}</i><span>${r[0] === "a" ? "+" : r[0] === "d" ? "−" : " "}${esc(r[3])}</span></div>`;
      for (const n of ns) if (n.row === j) h += `<div class="wn"><span>${esc(n.text)}</span><button type="button" data-a="unnote" data-k="${n.k}" aria-label="刪掉這條意見">×</button></div>`;
      if (sel && sel.i === i && Math.max(sel.a, sel.b) === j) h += '<div class="wc"><textarea maxlength="1000" placeholder="要怎麼改？Enter 加入，Shift+Enter 換行，按住 Shift 點另一行可以選一段"></textarea><button type="button" class="go" data-a="note">加入</button><button type="button" data-a="nonote">取消</button></div>';
      return h;
    }).join("");
  }
  const fileHtml = (f, i) => `<div class="fn" data-a="fold"><span style="flex:1">${esc(f.name)}${f.tag ? "　" + esc(f.tag) : ""}</span><span>${plus(f)}</span></div>` + (f.shut ? "" : rowsHtml(f, i));
  function drawFile(i) { const e = $q(`.wf[data-i="${i}"]`); if (e) e.innerHTML = fileHtml(files[i], i); }
  function drawDiff() { $q(".wdf").innerHTML = files.map((f, i) => `<div class="wf" data-i="${i}">${fileHtml(f, i)}</div>`).join("") || '<div class="wna">跟主要分支一樣，沒有改動。</div>'; }
  async function pick(path) {
    cur = items.find((w) => w.path === path) || null; sel = null; files = []; drawList(); drawBar();
    if (!cur) { $q(".wdf").innerHTML = ""; return; }
    const my = ++seq; $q(".wdf").innerHTML = '<div class="wna">讀取改動中…</div>';
    try {
      const j = await call(`/api/worktrees/diff?host=${encodeURIComponent(cur.host)}&path=${encodeURIComponent(path)}`);
      if (my !== seq) return;
      files = parse(j.text); for (const f of files) f.shut = f.rows.length > BIG;
      const w = cur, ns = notes(w), keep = ns.filter((n) => { const f = files.find((x) => x.name === n.file), at = f ? f.rows.findIndex((r) => r[0] !== "h" && r[3].trim() === n.last) : -1; if (f && !(f.rows[n.row] && f.rows[n.row][3].trim() === n.last) && at >= 0) n.row = at; return f && f.rows[n.row]; });
      if (keep.length !== ns.length) say(`有 ${ns.length - keep.length} 條意見的位置已經不在了，先拿掉`); saveNotes(w, keep);
      drawDiff(); drawBar(); if (j.truncated) say("改動太多，只顯示前面一部分");
    } catch (e) { if (my === seq) { $q(".wdf").innerHTML = ""; say(e.message, true); } }
  }
  async function load(fresh) {
    const j = await call("/api/worktrees" + (fresh ? "?fresh=1" : "")); items = j.items || [];
    onChange(items); return items;
  }
  async function reload(path) {
    say("讀取中…"); try { await load(true); say(""); } catch (e) { say(e.message, true); }
    const w = items.find((x) => x.path === path) || items[0];
    if (w) return pick(w.path);
    cur = null; drawList(); drawBar();
    $q(".wdf").innerHTML = '<div class="wna">現在沒有 worktree。<br>跟 Jarvis 說「開一個獨立分支的 session 去做…」，或「同一個任務開三個版本來比較」，就會出現在這裡。<br>只有 git 專案可以用。</div>';
  }
  function open(path) { P.hidden = false; say(""); drawList(); return reload(path || (cur && cur.path)); }
  function close() { P.hidden = true; sel = null; }
  async function act(body, wait) {
    if (busy) return null; busy = true; drawBar(); say(wait);
    try { return await call("/api/worktrees", { host: cur.host, path: cur.path, ...body }); }
    catch (e) { say(e.message, true); return null; }
    finally { busy = false; drawBar(); }
  }
  function addNote() {
    const f = files[sel.i], t = $q(".wc textarea").value.trim(); if (!t) return;
    const a = Math.min(sel.a, sel.b), b = Math.max(sel.a, sel.b), rs = f.rows.slice(a, b + 1).filter((r) => r[0] !== "h"), num = (r) => +(r[2] || r[1]);
    const code = (rs[0][0] === "a" ? "+" : rs[0][0] === "d" ? "-" : " ") + rs[0][3];
    saveNotes(cur, [...notes(cur), { file: f.name, line: num(rs[0]), end: num(rs[rs.length - 1]), code: code.slice(0, 200), text: t, row: b, last: f.rows[b][3].trim() }]);
    const i = sel.i; sel = null; drawFile(i); drawBar(); drawList();
  }
  P.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-a]"), it = e.target.closest(".wit"), row = e.target.closest(".wr"), wf = e.target.closest(".wf"), i = wf ? +wf.dataset.i : -1;
    if (it) return pick(it.dataset.p);
    if (!b) {
      if (!row || row.classList.contains("h") || String(getSelection())) return;
      const j = +row.dataset.j, old = sel, txt = $q(".wc textarea") ? $q(".wc textarea").value : "";
      if (e.shiftKey && old && old.i === i && !files[i].rows.slice(Math.min(old.a, j), Math.max(old.a, j) + 1).some((r) => r[0] === "h")) sel = { i, a: old.a, b: j };
      else sel = { i, a: j, b: j };
      if (old && old.i !== i) drawFile(old.i);
      drawFile(i); const t = $q(".wc textarea"); t.value = txt; t.focus({ preventScroll: true }); return;
    }
    const a = b.dataset.a;
    if (a === "close") close();
    else if (a === "reload") reload(cur && cur.path);
    else if (a === "fold") { files[i].shut = !files[i].shut; drawFile(i); }
    else if (a === "note") addNote();
    else if (a === "nonote") { sel = null; drawFile(i); }
    else if (a === "unnote") { const n = notes(cur); n.splice(+b.dataset.k, 1); saveNotes(cur, n); drawFile(i); drawBar(); drawList(); }
    else if (a === "send") {
      const w = cur, n = notes(w), r = await act({ action: "notes", notes: n }, "傳送中…");
      if (r) { saveNotes(w, []); say(r.result); drawDiff(); drawBar(); drawList(); }
    } else if (a === "merge") {
      const w = cur;
      if (!confirm(`把「${w.name}」合併到 ${w.base}？\n\n會改到主要資料夾裡的檔案：\n${w.repo}${w.dirty ? `\n\n有 ${w.dirty} 個檔案還沒 commit，會先幫它 commit。` : ""}`)) return;
      const r = await act({ action: "merge" }, "合併中…");
      if (r) { await reload(w.path); say(`已合併到 ${r.into}（${r.stat || "沒有檔案變動"}）。合併前是 ${r.before}`); }
    } else if (a === "remove") {
      const w = cur;
      if (!confirm(`刪掉 worktree「${w.name}」和它的分支？`)) return;
      let r = await act({ action: "remove" }, "檢查中…");
      if (r && r.needs_confirm) {
        if (!confirm(`刪掉「${w.name}」會失去這些東西，而且救不回來：\n\n${r.lost.map((x) => "・" + x).join("\n")}\n\n確定要刪嗎？`)) return say("沒有刪");
        r = await act({ action: "remove", force: true }, "刪除中…");
      }
      if (r) { saveNotes(w, []); cur = null; await reload(); say(`已刪除「${w.name}」`); }
    }
  });
  P.addEventListener("keydown", (e) => {
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    e.stopPropagation();
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === "Escape") { if (sel) { const i = sel.i; sel = null; drawFile(i); } else close(); }
    else if (e.key === "Enter" && e.target.tagName === "TEXTAREA" && !e.shiftKey) { e.preventDefault(); addNote(); }
    else if (e.key === "Enter" && e.target.classList.contains("wit")) pick(e.target.dataset.p);
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !P.hidden && !e.defaultPrevented) { e.preventDefault(); close(); } });
  window.WT = {
    open, close, load, parse,
    set onChange(f) { onChange = f; },
    of: (x) => items.find((w) => w.session && w.session.id === x.id),
    badge: (w) => `<button type="button" class="swt" data-p="${esc(w.path)}" title="看它改了什麼（${esc(w.branch)}）">${ICON}${plus(w)}</button>`,
    get count() { return items.length; }, icon: ICON,
  };
})();
