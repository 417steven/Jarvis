/* 點 SESSIONS 的一列：跳出那個 session 的對話視窗，直接跟它講話（打字，或按住光球說話）。桌面版、手機版共用。後端：sesschat.py
   可以同時開好幾個（主人 2026-12-23）：一個 session 一個視窗；點已經開著的 session 是把它的視窗叫到最上面。手機一次一個。
   CHAT.open(id)；CHAT.states = 狀態表；CHAT.rec(on) = 開始／結束錄音時通知主頁（不要把這段話當成在叫 Jarvis）；CHAT.orb(按鈕, {…}) = 按住說話的光球，主畫面的輸入列也用它 */
(function () {
  const esc = (t) => String(t ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const PLANE = '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14.536 21.686a.5.5 0 0 0 .937-.024l6.5-19a.496.496 0 0 0-.635-.635l-19 6.5a.5.5 0 0 0-.024.937l7.93 3.18a2 2 0 0 1 1.112 1.11z"/><path d="m21.854 2.147-10.94 10.939"/></svg>';   // 送出鈕：紙飛機
  const API = "api/sessions/chat", AUTO = 2000;   // 說完的話先放在輸入框，2 秒後自動送出
  // 每個帳號一個顏色（伺服器照第一次看到的順序給 hue，之後不變）：避開琥珀（Jarvis）、紫（Rebekah）和綠黃橘紅（狀態）
  const ACC = ["#5fd0f0", "#f08ac0", "#8aa8ff", "#5fe0c0", "#c8d0d8"], accC = (a) => a && a.in && a.hue != null ? ACC[a.hue % ACC.length] : "";
  const accDot = (a) => accC(a) ? `<i class="acd" style="background:${accC(a)}"></i>` : "";
  const draft = new Map(), files = new Map(), skCache = new Map(), wins = [];   // 每個 session 打到一半的字、那台裝了哪些 skill（所有視窗共用）；wins：開過的視窗
  document.head.insertAdjacentHTML("beforeend", `<style>
  #scp { position: fixed; inset: 0; margin: auto; width: min(820px, 95vw); height: min(760px, 88vh); z-index: 1000; display: flex; flex-direction: column; color: var(--text); pointer-events: auto; box-sizing: border-box;
    background: rgba(6, 14, 22, .98); border: 1px solid rgba(var(--ac), .45); border-radius: 12px; box-shadow: 0 0 40px rgba(var(--ac), .22); font: 14px/1.6 var(--sans, sans-serif); }
  #scp[hidden], #scp [hidden] { display: none !important; } #scp * { box-sizing: border-box; }
  #scp button { cursor: pointer; background: #0a1621; border: 1px solid rgba(var(--ac), .35); color: var(--cyan, var(--ac2)); border-radius: 8px; padding: 4px 12px; font: 12px var(--sans, sans-serif); white-space: nowrap; } #scp button:hover { background: rgba(var(--ac), .14); } #scp button:disabled { opacity: .45; cursor: default; }
  #scp .whd { flex: none; display: flex; align-items: center; gap: 10px; padding: 10px 16px; border-bottom: 1px solid rgba(var(--ac), .2); }
  #scp .st { font: 600 11px var(--mono, monospace); border: 1px solid; border-radius: 4px; padding: 1px 4px; white-space: nowrap; } #scp .nm { font-weight: 600; font-size: 14px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; } #scp .sp { flex: 1; }
  #scp .mt { flex: none; display: flex; flex-wrap: wrap; gap: 2px 16px; padding: 8px 16px; border-bottom: 1px solid rgba(255,255,255,.06); color: var(--muted, #8a97a5); font: 11px/1.5 var(--mono, monospace); overflow-wrap: anywhere; }
  #scp .ls { flex: 1; min-height: 0; overflow: auto; padding: 16px 20px 8px; display: flex; flex-direction: column; gap: 10px; overscroll-behavior: contain; }
  #scp .m { max-width: 100%; overflow-wrap: anywhere; white-space: pre-wrap; user-select: text; } #scp .m.you, #scp .m.jarvis, #scp .m.peer { align-self: flex-end; max-width: 84%; padding: 8px 12px; border-radius: 12px 12px 4px 12px; background: rgba(var(--ac), .17); }
  #scp .m.jarvis, #scp .m.peer { background: rgba(255,255,255,.07); } #scp .m small { display: block; color: var(--muted, #8a97a5); font-size: 11px; } #scp .m.sys { color: var(--muted, #8a97a5); font-size: 12px; align-self: center; text-align: left; } #scp .m.err { color: #ff9a9a; } #scp .m.wait { opacity: .7; }
  #scp .m b { font-weight: 600; } #scp .m code { font: 12px var(--mono, monospace); background: rgba(255,255,255,.08); border-radius: 4px; padding: 1px 4px; } #scp .m pre { margin: 6px 0; padding: 8px 12px; background: #08121b; border: 1px solid rgba(255,255,255,.09); border-radius: 8px; overflow: auto; font: 12px/1.5 var(--mono, monospace); white-space: pre; } #scp .m h4 { margin: 8px 0 2px; font-size: 14px; }
  #scp details { color: var(--muted, #8a97a5); font-size: 12px; } #scp summary { cursor: pointer; } #scp .tl { padding: 4px 0 4px 12px; margin-left: 4px; border-left: 1px solid rgba(var(--ac), .25); overflow-wrap: anywhere; } #scp .tl i { font: 600 11px var(--mono, monospace); color: var(--text); margin-right: 6px; } #scp .tl.bad i { color: #ff9a9a; }
  #scp .tl pre { margin: 2px 0 4px; max-height: 130px; overflow: auto; white-space: pre-wrap; font: 11px/1.45 var(--mono, monospace); color: #7f95a3; }
  #scp .old { align-self: center; } #scp .now { color: #4fd8ff; font-size: 12px; display: flex; gap: 8px; align-items: baseline; } #scp .now::before { content: ""; flex: none; width: 7px; height: 7px; border-radius: 50%; background: #4fd8ff; animation: scpb 1.3s ease-in-out infinite; } @keyframes scpb { 50% { opacity: .25; } }
  #scp .ak { flex: none; margin: 0 16px; padding: 10px 12px; border: 1px solid rgba(255, 223, 77, .45); border-radius: 12px; background: rgba(255, 223, 77, .06); max-height: 40%; overflow: auto; } #scp .ak .tx { white-space: pre-wrap; overflow-wrap: anywhere; font-size: 13px; margin-bottom: 8px; } #scp .op { display: flex; flex-wrap: wrap; gap: 8px; } #scp .op button { white-space: normal; text-align: left; } #scp .op small { display: block; color: var(--muted, #8a97a5); }
  #scp .ren { flex: none; display: inline-flex; padding: 4px; margin-left: -4px; border: 0; background: none; border-radius: 4px; color: rgb(var(--ac, 255, 155, 66)); cursor: pointer; opacity: .8; } #scp .ren:hover, #scp .ren:focus-visible { opacity: 1; background: rgba(var(--ac, 255, 155, 66), .14); } #scp .ren[hidden] { display: none; } #scp .ren svg { width: 14px; height: 14px; fill: none; stroke: currentColor; stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; display: block; }
  #scp .nmi { flex: 0 1 240px; min-width: 80px; font: 600 14px var(--sans, sans-serif); color: var(--text, #e8eef4); background: rgba(0, 0, 0, .35); border: 1px solid rgba(var(--ac, 255, 155, 66), .5); border-radius: 4px; padding: 2px 8px; outline: 0; }
  #scp .er { flex: none; padding: 6px 20px 0; color: #ff9a9a; font-size: 12px; overflow-wrap: anywhere; } #scp .hn { flex: none; min-height: 19px; padding: 2px 20px 8px; color: var(--muted, #8a97a5); font-size: 11px; }
  #scp .cb { flex: none; display: flex; align-items: flex-end; gap: 10px; padding: 10px 16px 2px; } #scp textarea { flex: 1; min-width: 0; min-height: 44px; max-height: 34vh; resize: none; background: #0a1621; border: 1px solid rgba(var(--ac), .35); color: var(--text); border-radius: 12px; padding: 10px 12px; font: 14px/1.5 var(--sans, sans-serif); } #scp textarea:focus { outline: 2px solid rgba(var(--ac), .65); outline-offset: 0; }
  #scp .cb .go { height: 44px; border-radius: 12px; padding: 0 16px; display: inline-flex; align-items: center; gap: 6px; background: rgba(var(--ac), .24); color: rgb(var(--ac)); font-weight: 600; } #scp .orb { width: 48px; height: 48px; margin: -2px 0; padding: 0; border: 0; border-radius: 50%; background: none !important; touch-action: none; user-select: none; -webkit-user-select: none; -webkit-touch-callout: none; flex: none; } #scp .orb canvas { width: 60px; height: 60px; margin: -6px; display: block; pointer-events: none; } #scp .orb:focus-visible { outline: 2px solid rgba(var(--ac), .8); }
  #scp .fl { flex: none; display: flex; flex-wrap: wrap; gap: 8px; padding: 8px 16px 0; } #scp .fl span { display: inline-flex; align-items: center; gap: 4px; max-width: 100%; padding: 2px 4px 2px 12px; border: 1px solid rgba(var(--ac), .35); border-radius: 12px; font-size: 12px; overflow-wrap: anywhere; } #scp .fl button { flex: none; display: grid; place-items: center; width: 24px; height: 24px; padding: 0; border: 0; background: none; }
  #scp .cb .at { flex: none; display: grid; place-items: center; width: 44px; height: 44px; padding: 0; border-radius: 12px; } #scp.fdrop { outline: 2px dashed rgba(var(--ac), .8); outline-offset: -6px; }
  #scp .sl { position: absolute; left: 14px; right: 14px; z-index: 7; max-height: 46%; overflow-y: auto; background: rgba(6, 12, 20, .98); border: 1px solid rgba(var(--ac), .45); border-radius: 12px; box-shadow: 0 0 30px rgba(var(--ac), .2); padding: 4px; }
  #scp .sl .it { display: flex; gap: 12px; align-items: baseline; padding: 6px 10px; border-radius: 8px; cursor: pointer; font: 13px/1.4 var(--sans, sans-serif); color: var(--muted, #8a97a5); } #scp .sl .it b { flex: none; min-width: 92px; color: var(--cyan, var(--ac2)); font: 600 13px var(--mono, monospace); } #scp .sl .it i { flex: none; font-style: normal; color: var(--text); }
  #scp .sl .it span { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; } #scp .sl .it em { flex: none; font: 11px var(--mono, monospace); font-style: normal; letter-spacing: .08em; color: rgba(var(--ac), .7); }
  #scp .sl .it.sys b { color: #6cc8ff; } #scp .sl .it.sys em { color: rgba(108, 200, 255, .75); } #scp .sl .it.on, #scp .sl .it:hover { background: rgba(var(--ac), .16); } #scp .sl .it.sys.on, #scp .sl .it.sys:hover { background: rgba(108, 200, 255, .14); }
  #scp .kc { position: absolute; inset: 0; z-index: 8; display: grid; place-items: center; background: rgba(0, 0, 0, .55); border-radius: inherit; }
  #scp .kb { width: min(440px, calc(100% - 32px)); padding: 16px 20px; background: #1c0608; border: 1px solid rgba(255, 90, 90, .6); border-radius: 12px; box-shadow: 0 0 40px rgba(255, 60, 60, .25); }
  #scp .kb b { font: 700 11px var(--scifi, var(--mono, monospace)); letter-spacing: .18em; color: #ff8a8a; } #scp .kt { margin: 10px 0 16px; white-space: pre-wrap; line-height: 1.6; color: #f3dada; font-size: 13px; } #scp .kt i { font-style: normal; color: #ffb35c; }
  #scp .ko { display: flex; justify-content: flex-end; gap: 8px; } #scp .ko .ky { background: rgba(255, 70, 70, .22); border-color: rgba(255, 90, 90, .7); color: #ffd0d0; font-weight: 600; }
  #scp .lg .kb { background: rgba(8, 16, 24, .98); border-color: rgba(var(--ac), .5); box-shadow: 0 0 40px rgba(var(--ac), .2); } #scp .lg .kb b { color: var(--cyan, var(--ac2)); } #scp .lg .kt { margin: 8px 0 12px; color: var(--text); }
  #scp .lgs, #scp .lgw { display: flex; flex-direction: column; gap: 8px; margin-bottom: 12px; } #scp .lgu { display: flex; flex-wrap: wrap; gap: 8px; }
  #scp .lgp { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 12px; } .acd { display: inline-block; width: 8px; height: 8px; margin-right: 4px; border-radius: 50%; }
#scp .lgk { height: 24px; padding: 0 8px; background: rgba(255, 255, 255, .04); border-color: rgba(var(--ac), .3); color: var(--text); }
  #scp .lgk[aria-pressed="true"] { background: rgba(var(--ac), .24); border-color: rgba(var(--ac), .6); color: #fff; }
  #scp .lgr { display: flex; align-items: center; gap: 8px; font-size: 12px; line-height: 1.6; color: var(--text); } #scp .lgr i { font-style: normal; color: var(--muted, #8a97a5); }
  #scp .lgsw, #scp .lgsw:hover { flex: none; width: 32px; height: 16px; padding: 0; border: 0; border-radius: 8px; background: rgba(255, 255, 255, .14); position: relative; }
  #scp .lgsw::after { content: ""; position: absolute; top: 2px; left: 2px; width: 12px; height: 12px; border-radius: 50%; background: #9aa7b1; transition: left .15s ease, background-color .15s ease; }
  #scp .lgsw[aria-checked="true"] { background: rgba(var(--ac), .45); } #scp .lgsw[aria-checked="true"]::after { left: 18px; background: rgb(var(--ac)); }
  #scp .lga { display: inline-flex; align-items: center; height: 28px; padding: 0 12px; border: 1px solid rgba(var(--ac), .6); border-radius: 8px; background: rgba(var(--ac), .24); color: #fff; font: 600 12px var(--sans, sans-serif); text-decoration: none; cursor: pointer; } #scp .lga:hover { background: rgba(var(--ac), .34); }
  #scp .lgc { width: 100%; height: 32px; padding: 0 12px; background: rgba(255, 255, 255, .04); border: 1px solid rgba(var(--ac), .35); border-radius: 8px; color: var(--text); font: 13px var(--mono, monospace); outline: none; } #scp .lgc:focus { border-color: rgba(var(--ac), .8); } #scp .lgc:disabled { opacity: .45; }
  #scp .lgm { min-height: 20px; margin-bottom: 12px; color: var(--muted, #8a97a5); font-size: 12px; line-height: 1.6; overflow-wrap: anywhere; } #scp .lgm.bad { color: #ff9a9a; } #scp .ko .lgo { background: rgba(var(--ac), .24); border-color: rgba(var(--ac), .6); color: #fff; font-weight: 600; }
  #scp .skp, #scp .mdp { position: absolute; z-index: 6; display: flex; flex-direction: column; background: linear-gradient(180deg, rgba(26, 34, 46, .9), rgba(11, 17, 25, .93)); -webkit-backdrop-filter: blur(22px) saturate(1.4); backdrop-filter: blur(22px) saturate(1.4);
    border: 1px solid rgba(255, 255, 255, .11); border-radius: 16px; corner-shape: squircle; box-shadow: 0 24px 60px rgba(0, 0, 0, .6), 0 0 0 .5px rgba(var(--ac), .4), inset 0 1px 0 rgba(255, 255, 255, .09); animation: scpp .16s cubic-bezier(.2, .9, .3, 1); transform-origin: top right; }
  @supports (corner-shape: squircle) { #scp .skp, #scp .mdp { border-radius: 24px; } }
  @keyframes scpp { from { opacity: 0; transform: translateY(-4px) scale(.97); } }
  #scp .skp { right: 12px; top: 54px; width: min(460px, calc(100% - 24px)); max-height: 62%; }
  #scp .mdp { z-index: 7; width: 252px; max-width: calc(100% - 16px); padding: 6px; gap: 2px; transform-origin: top left; }
  #scp .mdp .it { display: grid; grid-template-columns: 1fr 18px; align-items: center; gap: 1px 10px; width: 100%; text-align: left; padding: 8px 10px 8px 12px; border: 0; border-radius: 12px; background: none; color: var(--text); white-space: normal; }
  #scp .mdp .it:hover, #scp .mdp .it:focus-visible { background: rgba(255, 255, 255, .08); outline: none; } #scp .mdp .it.on { background: rgba(var(--ac), .16); }
  #scp .mdp .it b { font: 600 13px var(--sans, sans-serif); } #scp .mdp .it small { grid-column: 1; color: var(--muted, #8a97a5); font-size: 11px; line-height: 1.4; }
  #scp .mdp .it svg { grid-column: 2; grid-row: 1 / 3; width: 16px; height: 16px; fill: none; stroke: rgb(var(--ac)); stroke-width: 2.2; stroke-linecap: round; stroke-linejoin: round; opacity: 0; } #scp .mdp .it.on svg { opacity: 1; }
  #scp .mdp .ft { padding: 6px 12px 4px; color: var(--muted, #8a97a5); font-size: 11px; line-height: 1.45; border-top: 1px solid rgba(255, 255, 255, .07); margin-top: 4px; }
  #scp .ctl .mdb, #scp .ctl .sk, #scp .ctl .pr { height: 28px; padding: 0 12px; border-radius: 999px; border-color: rgba(255, 255, 255, .13); background: rgba(255, 255, 255, .055); color: var(--text); font-size: 12px; transition: background .15s, border-color .15s; }
  #scp .ctl .mdb:hover:not(:disabled), #scp .ctl .sk:hover, #scp .ctl .pr:hover:not(:disabled) { background: rgba(var(--ac), .16); border-color: rgba(var(--ac), .5); }
  #scp .ctl .mdb { display: inline-flex; align-items: center; gap: 6px; padding-right: 8px; font-weight: 600; } #scp .ctl .mdb[aria-expanded="true"] { background: rgba(var(--ac), .2); border-color: rgba(var(--ac), .6); }
  #scp .ctl .mdb svg { width: 10px; height: 10px; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; opacity: .65; transition: transform .15s; } #scp .ctl .mdb[aria-expanded="true"] svg { transform: rotate(180deg); }
  #scp .ef { display: inline-flex; align-items: center; gap: 8px; height: 28px; padding: 0 12px 0 10px; border: 1px solid rgba(255, 255, 255, .13); border-radius: 999px; background: rgba(255, 255, 255, .055); }
  #scp .ef.off { opacity: .45; } #scp .efv { min-width: 46px; font: 600 11px var(--mono, monospace); color: var(--text); } #scp .ef.un .efv { color: var(--muted, #8a97a5); }
  #scp .efr { -webkit-appearance: none; appearance: none; width: 86px; height: 18px; margin: 0; padding: 0; background: none; cursor: pointer; --p: .5; } #scp .efr:disabled { cursor: default; } #scp .efr:focus-visible { outline: 2px solid rgba(var(--ac), .7); outline-offset: 3px; border-radius: 8px; }
  #scp .efr::-webkit-slider-runnable-track { height: 6px; border-radius: 99px; background: linear-gradient(90deg, rgba(var(--ac), .92) calc(7px + var(--p) * (100% - 14px)), rgba(255, 255, 255, .1) 0); box-shadow: inset 0 1px 2px rgba(0, 0, 0, .55), inset 0 0 0 .5px rgba(255, 255, 255, .22), 0 .5px 0 rgba(255, 255, 255, .14); }
  #scp .efr::-moz-range-track { height: 6px; border-radius: 99px; background: linear-gradient(90deg, rgba(var(--ac), .92) calc(7px + var(--p) * (100% - 14px)), rgba(255, 255, 255, .1) 0); box-shadow: inset 0 1px 2px rgba(0, 0, 0, .55), inset 0 0 0 .5px rgba(255, 255, 255, .22), 0 .5px 0 rgba(255, 255, 255, .14); }
  #scp .efr::-webkit-slider-thumb { -webkit-appearance: none; width: 14px; height: 14px; margin-top: -4px; border: 0; border-radius: 50%; background: linear-gradient(180deg, rgba(255, 255, 255, .66), rgba(255, 255, 255, .2)); box-shadow: inset 0 1px 0 rgba(255, 255, 255, .95), inset 0 -1px 0 rgba(255, 255, 255, .3), inset 0 0 0 .5px rgba(255, 255, 255, .55), 0 2px 6px rgba(0, 0, 0, .5); transition: transform .12s; } #scp .efr:active::-webkit-slider-thumb { transform: scale(1.18); }
  #scp .efr::-moz-range-thumb { width: 14px; height: 14px; border: 0; border-radius: 50%; background: linear-gradient(180deg, rgba(255, 255, 255, .66), rgba(255, 255, 255, .2)); box-shadow: inset 0 1px 0 rgba(255, 255, 255, .95), inset 0 -1px 0 rgba(255, 255, 255, .3), inset 0 0 0 .5px rgba(255, 255, 255, .55), 0 2px 6px rgba(0, 0, 0, .5); }
  #scp .ef.un .efr::-webkit-slider-runnable-track { background: rgba(255, 255, 255, .16); } #scp .ef.un .efr::-moz-range-track { background: rgba(255, 255, 255, .16); } #scp .ef.un .efr::-webkit-slider-thumb { background: #9aa6b2; box-shadow: 0 1px 4px rgba(0, 0, 0, .55); } #scp .ef.un .efr::-moz-range-thumb { background: #9aa6b2; }
  #scp .skh { display: flex; align-items: center; gap: 8px; padding: 12px 12px 10px 16px; border-bottom: 1px solid rgba(255, 255, 255, .07); } #scp .skh button { border-radius: 999px; } #scp .ska { background: rgba(var(--ac), .24); border-color: rgba(var(--ac), .6); color: #fff; font-weight: 600; } #scp .skh b { font: 700 11px var(--scifi, var(--mono, monospace)); letter-spacing: .16em; color: var(--cyan, var(--ac2)); } #scp .sks { flex: 1; color: var(--muted, #8a97a5); font: 11px var(--mono, monospace); }
  #scp .skl { overflow: auto; padding: 6px; display: flex; flex-direction: column; gap: 2px; } #scp .skr { display: flex; gap: 12px; align-items: center; padding: 8px 10px 8px 12px; border-radius: 12px; cursor: pointer; } #scp .skr:hover { background: rgba(255, 255, 255, .07); } #scp .skr span { flex: 1; min-width: 0; order: -1; }
  #scp .skr input { -webkit-appearance: none; appearance: none; flex: none; position: relative; width: 36px; height: 21px; margin: 0; border-radius: 999px; background: rgba(255, 255, 255, .16); cursor: pointer; transition: background .18s; } #scp .skr input:checked { background: rgb(var(--ac)); } #scp .skr input:focus-visible { outline: 2px solid rgba(var(--ac), .7); outline-offset: 2px; }
  #scp .skr input::after { content: ""; position: absolute; left: 2px; top: 2px; width: 17px; height: 17px; border-radius: 50%; background: #fff; box-shadow: 0 1px 3px rgba(0, 0, 0, .45); transition: transform .18s cubic-bezier(.3, 1.3, .5, 1); } #scp .skr input:checked::after { transform: translateX(15px); }
  #scp .skr b { font-weight: 600; margin-right: 8px; } #scp .skr code { font: 11px var(--mono, monospace); color: var(--cyan, var(--ac2)); } #scp .skr small { display: block; color: var(--muted, #8a97a5); font-size: 11px; line-height: 1.45; } #scp .skn { padding: 8px 16px 12px; border-top: 1px solid rgba(255, 255, 255, .07); color: var(--muted, #8a97a5); font-size: 11px; line-height: 1.5; }
  :root #scp .cb button.stp { flex: none; display: grid; place-items: center; width: 44px; height: 44px; padding: 0; border-radius: 50%; corner-shape: round; border-color: rgba(255, 92, 92, .55); background-color: rgba(255, 80, 80, .1); color: #ff5c5c; } :root #scp .cb button.stp[hidden] { display: none; } #scp .stp:disabled { opacity: .45; } #scp .stp svg { width: 20px; height: 20px; fill: currentColor; }
  #scp .ctl { display: flex; gap: 6px; align-items: center; flex: none; } #scp .ctl select { display: none; } #scp .ctl button:disabled { opacity: .45; cursor: default; }
  [data-chat] { cursor: pointer; } #sessp .s[data-id]:hover, #msessL .s[data-id]:active { background: rgba(var(--ac), .08); } #sessp .s[data-id], #msessL .s[data-id] { cursor: pointer; }
  @media (max-width: 700px) { #scp .whd { flex-wrap: wrap; } #scp .ctl { order: 9; width: 100%; flex-wrap: wrap; } #scp .ctl .pr { margin-left: auto; } #scp .efr { width: 72px; } #scp { inset: 0; margin: 0; translate: none !important; width: 100vw; height: 100dvh; max-height: none; border: 0; border-radius: 0; padding-top: env(safe-area-inset-top); padding-bottom: env(safe-area-inset-bottom); } #scp textarea, #scp .lgc { font-size: 16px; } #scp button.x { min-height: 40px; } }
  </style>`.replace(/#scp(?![\w-])/g, ":is(#scp,.scp)"));   // 樣式寫的是 #scp：第一個視窗的 id；之後開的視窗用 class，套同一份
  // ---------- 按住說話的光球：session 視窗和主畫面的輸入列共用（輸入列那顆在 index.html 用 CHAT.orb 接） ----------
  // o.hint(字)＝現在的狀態（不給字＝收掉）、o.err(字)、o.text(字)＝辨識出來的字要放哪、o.listen＝正在聽的時候寫什麼。
  // 可以不給：o.start()＝按下去的時候、o.tok()＝辨識回來時值變了就丟掉（已經換去跟別的 session 講）、o.live()＝還要不要畫（不給＝一直畫）、o.busy()＝要不要散開流動
  function voiceOrb(ORB, o) {
  const hint = o.hint, err = o.err, rec = (on) => { if (window.CHAT.rec) window.CHAT.rec(on); };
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
    if (o.start) o.start(); err(""); R.want = true; R.t0 = performance.now(); clearTimeout(R.idle); rec(true); hint("開麥克風…");
    try { await mic(); } catch (e) { R.want = false; rec(false); hint(); err("拿不到麥克風：" + (e.message || e)); return; }
    if (!R.want) { hint(R.cancel ? "" : "麥克風剛開好，再按住說一次"); return; }
    R.chunks = []; R.on = true; R.t0 = performance.now(); hint(o.listen);
  }
  function up(cancel) {
    if (!R.want) return; R.want = false; R.cancel = cancel; const on = R.on, held = performance.now() - R.t0;
    setTimeout(async () => {   // 尾巴多收一點，最後一個字才不會被切掉
      R.on = false; R.lvl = 0; const ch = R.chunks; R.chunks = []; rec(false); R.idle = setTimeout(micOff, 45000);
      if (!on) return; if (cancel) { hint("取消了"); return; } if (held < 300) { hint("按住光球說話，說完再放開"); return; }
      const my = o.tok ? o.tok() : 0, n = ch.reduce((a, c) => a + c.length, 0), all = new Float32Array(n); let at = 0; for (const c of ch) { all.set(c, at); at += c.length; }
      const step = R.ctx.sampleRate / 16000, m = Math.floor(n / step), pcm = new Int16Array(m);
      for (let i = 0; i < m; i++) { const a = Math.floor(i * step), b = Math.max(a + 1, Math.floor((i + 1) * step)); let s = 0; for (let k = a; k < b; k++) s += all[k]; pcm[i] = Math.max(-1, Math.min(1, s / (b - a))) * 32767; }
      hint("辨識中…"); R.wait = true; let j = null;
      try { const r = await fetch("api/voice/stt?rate=16000", { method: "POST", body: pcm.buffer }); if (r.ok) j = await r.json(); } catch {}
      R.wait = false; if (o.tok && my !== o.tok()) return; const text = ((j && j.text) || "").trim(); hint();
      if (!j) { err("語音辨識沒有成功，再說一次"); return; }
      if (say(text).length < 1) { hint(j.in_call ? "你正在跟 Jarvis 通話，先掛斷再用這裡" : j.voiceprint === "rejected" ? "聽起來不像你的聲音，再說一次" : "沒聽清楚，再說一次"); return; }
      o.text(text);
    }, on ? 220 : 0);
  }
  ORB.addEventListener("pointerdown", (e) => { if (e.button) return; e.preventDefault(); ORB.setPointerCapture(e.pointerId); down(); });
  ORB.addEventListener("pointerup", () => up()); ORB.addEventListener("pointercancel", () => up(true)); ORB.addEventListener("contextmenu", (e) => e.preventDefault());
  ORB.addEventListener("keydown", (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); e.stopPropagation(); if (!e.repeat) down(); } }); ORB.addEventListener("keyup", (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); up(); } });
  addEventListener("blur", () => up(true));

  // ---------- 光球：主畫面那團粒子的縮小版（entity.js 的 E.mini），沒有網路 ----------
  const CV = ORB.querySelector("canvas"); let mini, en = .12, vo = 0, lastT = 0;
  function orb(t) {
    if (o.live && !o.live()) { lastT = 0; return; }
    requestAnimationFrame(orb); if (t - lastT < 30) return; const dt = Math.min(.05, (t - (lastT || t)) / 1000); lastT = t;
    if (mini === undefined) { mini = window.ENTITY && ENTITY.mini ? ENTITY.mini(CV, 4200) : null; if (!mini) CV.style.background = "radial-gradient(circle, rgba(var(--ac), .85), rgba(var(--ac), .25) 35%, transparent 60%)"; }
    ORB.style.outline = R.want ? "none" : ""; if (!mini) return;
    const e = R.on ? .3 : R.want || R.wait ? .5 : o.busy && o.busy() ? .4 : .14, v = R.on ? Math.min(1.6, .25 + R.lvl * 14) : 0;   // 按住：跟著你的音量脹縮起伏；它在做事：散開流動
    en += (e - en) * Math.min(1, dt * 3); vo += (v - vo) * Math.min(1, dt * (v > vo ? 14 : 5)); mini(dt, en, vo);
  }
  return { up, off: micOff, draw: () => requestAnimationFrame(orb), get held() { return R.want; }, get busy() { return R.want || R.wait; } };
  }

  // ---------- 一個視窗（裡面的東西每個視窗各有一份：在跟哪個 session 講、讀到哪、麥克風、光球） ----------
  function make(n) {
  const wid = n ? "scp" + (n + 1) : "scp";
  document.body.insertAdjacentHTML("beforeend", `<div id="${wid}" class="scp popw" role="dialog" aria-label="Session 對話" hidden><div class="whd"><span class="st"></span><span class="nm"></span><button type="button" class="ren" aria-label="改名稱"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4z"/></svg></button><span class="sp"></span><span class="ctl"><select class="mdl" aria-label="模型" title="換模型（只換這個 session，下一輪開始；也可以打 /model sonnet）"><option value="">模型</option><option value="opus">Opus</option><option value="sonnet">Sonnet</option><option value="haiku">Haiku</option><option value="fable">Fable</option></select><select class="eff" aria-label="effort" title="換 effort（只換這個 session，下一輪開始；也可以打 /effort high）"><option value="">effort</option><option>low</option><option>medium</option><option>high</option><option>xhigh</option><option>max</option></select><button type="button" class="mdb" aria-haspopup="listbox" aria-expanded="false"><span class="mdn">模型</span><svg viewBox="0 0 12 12"><path d="M2.5 4.5 6 8l3.5-3.5"/></svg></button><span class="ef" title="effort：想多久再回答。往右越仔細、越慢（只換這個 session，下一輪開始；也可以打 /effort high）"><input type="range" class="efr" min="0" max="4" step="1" value="2" aria-label="effort"><span class="efv">effort</span></span><button type="button" class="sk" title="選這個 session 要開哪些 skill（也可以打 /skill）">Skill</button><button type="button" class="pr" title="請它摘要目前進度，Jarvis 會記下來（也可以打 /progress）">進度報告</button></span><button type="button" class="wt" hidden>看改動</button><button type="button" class="x" data-a="close">close</button></div>
    <div class="mt"></div><div class="sl" hidden></div><div class="kc" role="alertdialog" aria-label="確認 kill" hidden><div class="kb"><b>KILL SESSION</b><div class="kt"></div><div class="ko"><button type="button" class="kn">取消</button><button type="button" class="ky">確定 kill</button></div></div></div><div class="kc lg" role="dialog" aria-label="登入 Claude 帳號" hidden><div class="kb"><b>CLAUDE LOGIN</b><div class="lgp" role="group" aria-label="要登入哪個帳號" hidden></div><div class="kt"></div><div class="lgs" hidden><div class="lgu"><a class="lga" target="_blank" rel="noopener noreferrer">打開登入頁</a><button type="button" class="lgy">複製連結</button><button type="button" class="lgt" hidden>沿用已信任的資料夾</button></div><input class="lgc" type="text" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false" aria-label="登入頁給的代碼" placeholder="把登入頁給的代碼貼在這裡"></div><div class="lgw" hidden><input class="lgc lgx" type="text" maxlength="24" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false" aria-label="新帳號的名稱" placeholder="取個名稱，例：work（小寫英文、數字、-）"><div class="lgr"><button type="button" class="lgsw" role="switch" aria-checked="false" aria-label="沿用已信任的資料夾"></button><span>沿用已信任的資料夾 <i>不開的話，每個資料夾第一次用都要先到那台同意一次</i></span></div></div><div class="lgm" role="status"></div><div class="ko"><button type="button" class="lgn">取消</button><button type="button" class="lgo">登入</button></div></div></div><div class="mdp" role="listbox" aria-label="模型" hidden></div><div class="skp" hidden><div class="skh"><b>SKILLS</b><span class="sks"></span><button type="button" class="ska">套用</button><button type="button" class="skx">close</button></div><div class="skl"></div><div class="skn">勾選後按「套用」：會在這個 session 執行一次那個 skill，規則會留在它的對話裡（對話被壓縮後要再開一次）。取消勾選＝請它不要再照著做。JARVIS 的 skill 要在 SKILLS 面板打開「Session 也用」才會出現在這裡。</div></div><div class="ls" tabindex="-1"></div><div class="ak" hidden></div><div class="er" role="alert" hidden></div>
    <div class="fl" hidden></div><div class="cb"><input type="file" class="fi" multiple hidden><button type="button" class="at" aria-label="附加檔案或照片" title="附加檔案或照片，什麼類型都可以，單檔 20 MB 以內（也可以拖進這個視窗或貼上）"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg></button><textarea rows="1" aria-label="跟這個 session 說"></textarea><button type="button" class="go" aria-label="送出">${PLANE}</button><button type="button" class="stp" hidden aria-label="停止" title="中斷它正在做的事，排隊的話也不跑（也可以打 /stop）"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="2"/></svg></button><button type="button" class="orb" aria-label="按住說話" title="按住說話"><canvas width="168" height="168"></canvas></button></div><div class="hn"></div></div>`);
  const D = document.getElementById(wid), $q = (s) => D.querySelector(s), L = $q(".ls"), T = $q("textarea"), GO = $q(".go"), HN = $q(".hn"), ORB = $q(".orb");
  const HINT = "Enter 送出，Esc 收回剛送出的，↑↓ 叫出之前的訊息，Shift+Enter 換行，按住光球說話";
  const CMD = /^[/／](model|effort|progress|stop|skill|kill|login)(?:\s+([\s\S]*))?$/i, SKP = $q(".skp"), SKL = $q(".skl"), MDL = $q(".mdl"), EFF = $q(".eff"), PR = $q(".pr"), STP = $q(".stp");
  const fam = (m) => (String(m || "").match(/opus|sonnet|haiku|fable/i) || [""])[0].toLowerCase();
  let ctlBusy = false, last = null, hpos = -1, hdraft = "", skRows = [];
  let id = "", off = -1, want = 60, items = [], pend = [], S = {}, run = 0, timer = 0, ask = null, sending = false, auto = 0, voiced = false, stpAt = 0;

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
  let picking = null;   // 剛選、伺服器還在換的那一個（先顯示新的值，不要跳回舊的）
  let later = {}, ctlAt = 0;   // later：正在換的時候主人又選的（model／effort 各留最後一次），換完接著做；ctlAt：上一次換完的時間
  function head() {
    const [lb, col, zh] = (window.CHAT.states || {})[S.state] || [String(S.state || "").toUpperCase(), "#8a97a5", ""], st = $q(".st");
    st.textContent = lb; st.style.color = st.style.borderColor = col; st.title = zh || "";
    $q(".nm").textContent = S.renaming || S.name || "";
    const w = window.WT && WT.of ? WT.of(S) : null; $q(".wt").hidden = !w; $q(".wt").dataset.p = w ? w.path : "";
    $q(".mt").innerHTML = [esc(S.host), S.acct ? `<span${accC(S.acct) ? ` style="color:${accC(S.acct)}"` : ""}>${accDot(S.acct)}帳號 ${esc((S.acct.name && !S.acct.other ? S.acct.name + " · " : "") + acctText(S.acct))}</span>` : "", S.model ? (window.modelChip ? modelChip(S.model) : esc(S.model)) : "", S.ctx ? `<span title="它現在的對話有多長">對話 ${Math.round(S.ctx / 1000)}K token</span>` : "", window.tokChip && S.tok ? tokChip(S.tok) : "", `<span>${esc(S.cwd)}</span>`].filter(Boolean).join("");
    T.placeholder = "跟 " + (S.name || "它") + " 說…" + (innerWidth > 700 ? "（/model、/effort、/progress）" : "");
    if (S.vers) window.modelVers = S.vers;
    const pk = S.picked || {}, wn = S.want || {}, pn = { ...(picking || {}), ...later }, f = fam(pn.model || wn.model || pk.model || S.model), other = !!S.model && !fam(S.model);
    MDL.value = f; EFF.value = (EFN.includes(pn.effort) && pn.effort) || wn.effort || pk.effort || "";
    MDL.disabled = EFF.disabled = ctlBusy || other; PR.disabled = ctlBusy; if (S.state === "working" && STP.hidden) stpAt = Date.now(); STP.hidden = S.state !== "working"; STP.disabled = ctlBusy;
    MDL.title = other ? `這個 session 用的是 ${S.model}，只有 Claude 的 session 能在這裡換` : "換模型（只換這個 session，下一輪開始；也可以打 /model sonnet）" + (pk.model ? `\n現在：${pk.model}` : "");
    const m = MDS.find((x) => x[0] === MDL.value), ei = EFN.indexOf(EFF.value);
    const now = pk.model || (fam(S.model) && window.modelName ? modelName(S.model) : "");  // 現在用的（帶版本）；排著要換的寫成「→ 要換的」（現在用的在下面那一行）
    $q(".mdn").textContent = fam(pn.model) ? mdName(fam(pn.model)) : wn.model ? "→ " + mdName(wn.model) : now || (m ? mdName(m[0]) : "模型"); MDB.disabled = MDL.disabled; MDB.title = MDL.title; if (MDL.disabled) mdOpen(false);
    EFR.disabled = EFF.disabled; EFW.classList.toggle("off", EFF.disabled); if (!efDrag) { efShow(ei); if (wn.effort && !pn.effort) EFV.textContent = "→ " + wn.effort; }
  }
  // 模型選單和 effort 滑桿（看得到的那一層；選好之後走原本的 /model、/effort）
  const MDB = $q(".mdb"), MDP = $q(".mdp"), EFR = $q(".efr"), EFW = $q(".ef"), EFV = $q(".efv"), EFN = ["low", "medium", "high", "xhigh", "max"];
  const MDS = [["opus", "Opus", "能力強，適合複雜的工作"], ["sonnet", "Sonnet", "速度和能力均衡，日常用"], ["haiku", "Haiku", "最快，最省額度"], ["fable", "Fable", "最仔細，最花額度"]];
  const mdName = (k) => { const m = MDS.find((x) => x[0] === k), v = (window.modelVers || {})[k]; return m ? m[1] + (v ? " " + v : "") : k; };
  let efDrag = false;
  function efShow(i) { const un = i < 0; EFW.classList.toggle("un", un); if (un) i = 2; EFR.value = i; EFR.style.setProperty("--p", i / 4); EFV.textContent = un ? "effort" : EFN[i]; }
  function mdOpen(on) {
    if (on === undefined) on = MDP.hidden; if (on && MDB.disabled) return;
    MDP.hidden = !on; MDB.setAttribute("aria-expanded", on ? "true" : "false"); if (!on) return;
    SKP.hidden = true;
    MDP.innerHTML = MDS.map(([v, n, d]) => `<button type="button" class="it${v === MDL.value ? " on" : ""}" role="option" aria-selected="${v === MDL.value}" data-m="${v}"><b>${mdName(v)}</b><svg viewBox="0 0 16 16"><path d="M3 8.5 6.5 12 13 4.5"/></svg><small>${d}</small></button>`).join("") + '<div class="ft">只換這個 session。它正在做事也能換；現在換不了的會先記著，能換的時候自動換</div>';
    const a = D.getBoundingClientRect(), b = MDB.getBoundingClientRect();
    MDP.style.left = Math.max(8, Math.min(b.left - a.left, a.width - MDP.offsetWidth - 8)) + "px"; MDP.style.top = b.bottom - a.top + 7 + "px";
    (MDP.querySelector(".on") || MDP.querySelector(".it")).focus();
  }
  MDB.addEventListener("click", () => mdOpen());
  MDP.addEventListener("click", (e) => { const b = e.target.closest("[data-m]"); if (!b) return; mdOpen(false); if (b.dataset.m !== MDL.value) { MDL.value = b.dataset.m; $q(".mdn").textContent = b.querySelector("b").textContent; command("/model " + MDL.value); } });
  MDP.addEventListener("keydown", (e) => { const its = [...MDP.querySelectorAll(".it")], i = its.indexOf(document.activeElement), mv = { ArrowDown: 1, ArrowUp: -1 }[e.key]; if (mv) { e.preventDefault(); e.stopPropagation(); its[(i + mv + its.length) % its.length].focus(); } });
  EFR.addEventListener("input", () => { efDrag = true; efShow(+EFR.value); });
  EFR.addEventListener("change", () => { efDrag = false; const v = EFN[+EFR.value]; if (v === EFF.value) return; EFF.value = v; command("/effort " + v); });
  EFR.addEventListener("blur", () => { efDrag = false; });
  // ---- 名稱旁的筆：改這個 session 的名稱（Enter 存、Esc 不改）----
  $q(".ren").addEventListener("click", () => {
    const NM = $q(".nm"), REN = $q(".ren"); if ($q(".nmi")) return;
    const i = document.createElement("input"); i.className = "nmi"; i.value = S.renaming || S.name || ""; i.maxLength = 60; i.spellcheck = false; i.setAttribute("aria-label", "新的名稱");
    NM.hidden = REN.hidden = true; NM.after(i); i.focus(); i.select();
    let over = false; const end = () => { if (over) return; over = true; i.remove(); NM.hidden = REN.hidden = false; };
    i.addEventListener("blur", end);
    i.addEventListener("keydown", async (e) => {
      e.stopPropagation();
      if (e.key === "Escape") { e.preventDefault(); end(); return; }
      if (e.key !== "Enter" || e.isComposing || e.keyCode === 229) return;
      e.preventDefault(); const v = i.value.trim(), to = id; if (!v || v === S.name) { end(); return; }
      i.disabled = true; err("");
      const r = await fetch("api/sessions/board", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ action: "rename", id: to, name: v }) }).catch(() => null), j = r ? await r.json().catch(() => ({})) : {};
      end(); if (to !== id) return;
      if (!r || !r.ok) { err(j.detail || "沒有改成，再試一次"); return; }
      if (j.result && j.result.status === "later") { S.renaming = v; hint("它正在忙，等它閒下來就會改成「" + v + "」"); } else { S.name = v; S.renaming = ""; }
      head();
    });
  });
  const err = (t) => { const e = $q(".er"); e.textContent = t || ""; e.hidden = !t; }, hint = (t) => { HN.textContent = t || HINT; };
  const grow = () => { T.style.height = "auto"; T.style.height = Math.max(44, T.scrollHeight + 2) + "px"; };

  // ---------- 讀 ----------
  const plain = (s) => s.replace(/\s+/g, "").slice(0, 60);
  async function load() {
    const my = run, was = S.state, dlg = () => S.dialog ?? S.state === "waiting", had = dlg(), set = () => JSON.stringify([S.want, S.picked, S.vers, S.acct]), wasSet = set(), t0 = performance.now(); clearTimeout(timer);
    try {
      const r = await fetch(`${API}?id=${encodeURIComponent(id)}&off=${off}&n=${want}`), j = await r.json().catch(() => ({}));
      if (my !== run) return;
      if (!r.ok) throw new Error(j.detail || "讀不到（" + r.status + "）");
      if (ctlBusy || t0 < ctlAt) { delete j.picked; delete j.want; }   // 這一筆是換之前（或換到一半）問的：裡面的 model／effort 是舊的，不要蓋掉剛換好的
      const fresh = off < 0; S = { ...S, ...j, model: j.model || S.model, ctx: j.ctx || S.ctx, more: j.first ? j.more : S.more, choices: j.items.length || j.first ? j.choices : S.choices };
      items = j.first ? j.items : items.concat(j.items); off = j.off;
      const got = j.items.filter((i) => i.k === "you").map((i) => plain(i.x)); pend = pend.filter((p) => !(p.ok && Date.now() - p.t > 90000) && !got.some((g) => g && (g.startsWith(plain(p.x)) || plain(p.x).startsWith(g))));
      if (S.err) { S.err = 0; err(""); }
      if (j.items.length || fresh || was !== S.state) { head(); draw(fresh && want === 60); }
      else if (wasSet !== set() && !ctlBusy) head();  // 排著要換的 model／effort 補做完了：按鈕跟著變
      if (dlg()) { if (!ask || !had) loadAsk(); } else { ask = null; drawAsk(); }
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
  function stopAuto() { if (auto) { clearInterval(auto); auto = 0; } GO.innerHTML = PLANE; }
  // 附檔：先存到這個 session 所在的主機（/api/sessions/files），再把路徑寫在話的後面，它自己打開看。縮圖和大小上限用主頁的（index.html、mobile.html 都有）
  const FL = $q(".fl"), FI = $q(".fi");
  function drawFiles() {
    const a = files.get(id) || []; FL.hidden = !a.length;
    FL.innerHTML = a.map((f, i) => `<span>${esc(f.name)}（${f.size > 1048576 ? (f.size / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(f.size / 1024)) + " KB"}）<button type="button" class="bare" data-fx="${i}" aria-label="拿掉 ${esc(f.name)}"><svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"/></svg></button></span>`).join("");
  }
  async function addF(list) {
    const to = id, bad = (m) => { if (to === id) err(m); }; if (!to) return; err("");
    for (const f of Array.from(list || [])) {
      let small, buf; try { small = await shrinkImage(f); buf = small ? small.buf : await f.arrayBuffer(); } catch { bad(`${f.name} 讀不到（資料夾不能傳，要先壓縮）`); continue; }
      const a = files.get(to) || [], name = small ? small.name : f.name || "pasted.png";
      if (a.length >= ATT_MAX) { bad(`一次最多 ${ATT_MAX} 個檔案`); break; }
      if (!buf.byteLength) { bad(`${name} 是空的`); continue; }
      if (buf.byteLength > ATT_FILE_MB * 1048576) { bad(`${name} 太大（上限 ${ATT_FILE_MB} MB）`); continue; }
      if (a.reduce((n, x) => n + x.size, 0) + buf.byteLength > ATT_TOTAL_MB * 1048576) { bad(`檔案加起來太大（上限 ${ATT_TOTAL_MB} MB）`); break; }
      files.set(to, [...a, { name, data: b64(buf), size: buf.byteLength }]);
    }
    drawFiles();
  }
  async function upload(to, text) {   // 回傳加上路徑的話；沒傳成功丟錯，檔案留著
    const r = await fetch("api/sessions/files", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ id: to, files: files.get(to).map(({ name, data }) => ({ name, data })) }) }).catch(() => null), j = r ? await r.json().catch(() => ({})) : {};
    if (!r || !r.ok) throw new Error("檔案沒有傳成功：" + (!r ? "連不到 JARVIS" : r.status === 404 ? "JARVIS 要重啟一次才有這個功能" : j.detail || r.status));
    files.delete(to); return (text || "請看這些檔案。") + "\n\n附的檔案（存在你這台，直接打開看）：\n" + j.paths.join("\n");
  }
  $q(".at").addEventListener("click", () => FI.click());
  FI.addEventListener("change", () => { const l = [...FI.files]; FI.value = ""; addF(l); T.focus({ preventScroll: true }); });
  FL.addEventListener("click", (e) => { const b = e.target.closest("[data-fx]"); if (!b || sending) return; files.set(id, files.get(id).filter((_, i) => i !== +b.dataset.fx)); drawFiles(); });
  T.addEventListener("paste", (e) => { const l = e.clipboardData && e.clipboardData.files; if (l && l.length) { e.preventDefault(); addF(l); } });
  D.addEventListener("dragover", (e) => { if (e.dataTransfer && [...e.dataTransfer.types].includes("Files")) { e.preventDefault(); D.classList.add("fdrop"); } });
  D.addEventListener("dragleave", (e) => { if (!D.contains(e.relatedTarget)) D.classList.remove("fdrop"); });
  D.addEventListener("drop", (e) => { D.classList.remove("fdrop"); if (e.dataTransfer && e.dataTransfer.files.length) { e.preventDefault(); addF(e.dataTransfer.files); } });   // preventDefault：主頁看到就不會再加到主輸入框
  async function send() {
    stopAuto(); const text = T.value.trim(); if ((!text && !(files.get(id) || []).length) || sending) return;
    const cm = !(ask && !ask.busy) && text.match(CMD);
    if (cm) {
      T.value = ""; draft.delete(id); grow(); const w = cm[1].toLowerCase();
      if (w === "skill" && !(cm[2] || "").trim()) { skOpen(true); return; }
      if (w === "kill") { killAsk(); return; }
      if (w === "login") { loginOpen(); return; }
      if ((w === "model" || w === "effort") && !(cm[2] || "").trim()) { hint(w === "model" ? "選一個模型：opus、sonnet、haiku、fable（例如 /model sonnet）" : "拉滑桿選 effort：low、medium、high、xhigh、max（例如 /effort high）"); if (w === "model") mdOpen(true); else EFR.focus(); return; }
      command("/" + w + (cm[2] && w !== "progress" && w !== "stop" ? " " + cm[2].trim() : "")); return;
    }
    const to = id, v = voiced; voiced = false; err(""); hint(); hpos = -1;
    T.value = ""; draft.delete(to); grow();
    if (ask && !ask.busy) return deliver({ x: text, t: Date.now() }, to, text, v, true);   // 回答它的選項
    const p = { x: text, note: "", t: Date.now() };
    pend.push(p); S.choices = []; drawAsk();
    last = { text, to, p, t: Date.now(), done: deliver(p, to, text, v) };
  }
  const canRecall = () => !!last && last.to === id && Date.now() - last.t < 60000 && (sending || S.state === "working" || Date.now() - last.t < 8000);   // 送出後一分鐘內、它還在做（或剛送）
  async function recall() {   // 收回剛送出的：叫它停下來，字放回輸入框
    const l = last; last = null; if (!l) return;
    hint("收回中：叫它停下來…");
    if (!(await l.done)) return;   // 本來就沒送成功：字已經放回輸入框了
    if (l.to !== id) return;
    if (!T.value.trim()) { T.value = l.p.x; grow(); }
    const j = await command("/stop");
    if (j && j.msg) { const done = /沒在做事/.test(j.msg); hint(done ? "它已經回完了，收不回來；字放回輸入框了" : "收回了：它停下來了，字放回輸入框（這則還留在它的對話紀錄裡）"); if (!done) { l.p.note = "收回了"; draw(); } }
  }
  async function deliver(p, to, text, v, viaAsk) {
    const my = run; sending = true; GO.disabled = true; p.note = "傳送中…";
    let ok, why = "";
    if ((files.get(to) || []).length && !(viaAsk && !ask.free)) {
      p.note = "傳檔案中…"; if (my === run) { hint("傳檔案中…"); draw(true); }
      try { p.x = text = await upload(to, text); } catch (e) { ok = false; why = e.message; }
      if (my === run) { hint(); drawFiles(); }
      if (viaAsk && my !== run) ok = false;   // 傳的時候換到別的 session 了：話留在原本那個的草稿
      p.note = "傳送中…";
    }
    if (ok === false) { /* 檔案沒傳成功：話不送，放回輸入框 */ } else if (viaAsk) {
      if (ask.free) ok = await answer({ action: "reply", text }); else { ok = false; why = "這個視窗只能選上面的選項，不能打字"; }
    } else {
      if (my === run) { draw(true); next(); }
      try { const r = await fetch(API, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ id: to, text, voice: v }) }), j = await r.json().catch(() => ({})); ok = r.ok; if (!ok) why = "沒有送成功：" + (j.detail || r.status); } catch { ok = false; why = "沒有送成功：連不到 JARVIS"; }
      p.ok = ok; p.note = (S.state === "working" ? "送到了，它忙完手上的就會看" : "送到了") + (viaAsk ? "" : "（Esc 收回）"); p.t = Date.now();
    }
    sending = false; GO.disabled = false;
    if (!ok) { pend = pend.filter((x) => x !== p); if (my === run) { T.value = T.value ? text + "\n" + T.value : text; grow(); if (why) err(why); } else draft.set(to, text); }
    if (my === run) { draw(ok); next(ok ? 500 : undefined); }
    return ok;
  }
  async function command(text) {   // /model、/effort、/progress（選單和按鈕也走這裡）：伺服器打開 Claude Code 的選單選好，只用在這個 session
    const pm = text.match(/^\/(model|effort) (\S+)/);
    if (ctlBusy) { if (pm) { later[pm[1]] = pm[2].toLowerCase(); head(); } return null; }   // 還在換上一個：記下來，換完接著做（以前直接丟掉，畫面會跳回去）
    const my = run, to = id; let out = null; ctlBusy = true; picking = pm ? { [pm[1]]: pm[2].toLowerCase() } : null; err(""); hint(/^\/progress/.test(text) ? "請它整理進度…" : /^\/stop/.test(text) ? "叫它停下來…" : /^\/skill/.test(text) ? "開 skill…" : "換的時候要開它的選單…"); head();
    try {
      const r = await fetch(API, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ id: to, text }) }), j = await r.json().catch(() => ({}));
      if (my !== run) return;
      if (!r.ok) throw new Error(j.detail || "沒有成功（" + r.status + "）");
      if (j.picked) S.picked = j.picked; if (j.want) S.want = j.want; hint(j.msg || "好了"); out = j;
    } catch (e) { if (my === run) { hint(); err(e.message === "Failed to fetch" ? "連不到 JARVIS" : e.message); } }
    finally {
      ctlBusy = false; picking = null; ctlAt = performance.now();
      if (my !== run) later = {};
      else { const k = Object.keys(later)[0]; if (k) { const v = later[k]; delete later[k]; command("/" + k + " " + v); } else { head(); next(500); } }
    }
    return out;
  }
  // ---------- /kill：先跳確認視窗，確定才關（跟 SESSIONS 面板的 ✕ 一樣，對話紀錄保留） ----------
  const KC = $q(".kc");
  function killAsk() {
    const what = S.kind === "interactive" ? "這是開著的視窗，會把裡面的 Claude 關掉。" : "背景 session 會停止並從清單移除。";
    $q(".kt").innerHTML = `確定要 kill「${esc(S.name || id.slice(0, 8))}」（${esc(S.host || "")}）？\n${what}\n對話紀錄會保留，之後可以用 claude --resume 接回。` + (S.state === "working" ? "\n<i>它正在工作，kill 會中斷它。</i>" : "");
    KC.hidden = false; $q(".kn").focus();
  }
  async function kill() {
    const my = run, to = id, y = $q(".ky"); y.disabled = true; y.textContent = "kill 中…";
    try {
      const r = await fetch("api/sessions/board", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ action: "remove", id: to }) }), j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.detail || "失敗（" + r.status + "）");
      if (my === run) { KC.hidden = true; close(); } if (typeof window.loadSess === "function") window.loadSess();
    } catch (e) { if (my === run) { KC.hidden = true; err("kill 失敗：" + (e.message === "Failed to fetch" ? "連不到 JARVIS" : e.message)); } }
    finally { y.disabled = false; y.textContent = "確定 kill"; }
  }

  // ---------- /login：換這台電腦登入的 Claude 帳號（登入是照電腦分的，那台上的 session 一起換） ----------
  // 伺服器在那台跑 claude auth login，給一個登入連結；主人在瀏覽器登入後把代碼貼回來。代碼只送到 api/sessions/login，不進對話、不留在輸入紀錄。
  const LG = $q(".lg"), LGT = LG.querySelector(".kt"), LGS = $q(".lgs"), LGA = $q(".lga"), LGC = $q(".lgc"), LGM = $q(".lgm"), LGO = $q(".lgo"), LGN = $q(".lgn"), LGP = $q(".lgp"), LGW = $q(".lgw"), LGX = $q(".lgx"), LGSW = $q(".lgsw"), LGTR = $q(".lgt");
  const lgDemo = /[?&]demo\b/.test(location.search), lgMail = (m) => lgDemo ? String(m).replace(/^(.)[^@]*/, "$1***") : m;   // 示範模式不露出完整信箱
  function acctText(a) { return !a ? "" : a.in == null ? "查不到" : !a.in ? "沒有登入" : (a.email ? lgMail(a.email) : a.method || "已登入") + (a.plan ? "（" + a.plan + "）" : ""); }
  // 一個帳號一個設定資料夾：lgAcct＝現在要登入哪一個（""＝預設），lgList＝這台有哪些
  let lgTo = "", lgBusy = false, lgAcct = "", lgList = null;
  const lgMine = () => (S.acct && S.acct.name) || "", lgHosts = () => ((lgList && lgList.hosts) || [S.host]).join("、");
  const lgSay = (t, bad) => { LGM.textContent = t; LGM.classList.toggle("bad", !!bad); }, lgWhy = (e) => e.message === "Failed to fetch" ? "連不到 JARVIS" : e.message;
  const lgEnd = (again) => { LGS.hidden = true; LGN.textContent = "關閉"; LGO.hidden = !again; LGO.disabled = false; LGO.textContent = "再試一次"; delete LGO.dataset.add; if (again) LGO.dataset.again = "1"; (again ? LGO : LGN).focus(); };
  const lgDrop = (to, a) => lgApi({ id: to, action: "cancel", acct: a }).catch(() => {});
  async function lgApi(body) {
    const r = await fetch("api/sessions/login", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) }), j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.detail || "失敗（" + r.status + "）"); return j;
  }
  function lgChips() {
    LGP.hidden = !lgList || !!lgList.windows || !Array.isArray(lgList.accounts); if (LGP.hidden) return;
    LGP.innerHTML = lgList.accounts.map((a) => `<button type="button" class="lgk" data-n="${esc(a.name)}" aria-pressed="${LGW.hidden && a.name === lgAcct}">${accDot(a)}${esc(a.name || "預設")}</button>`).join("")
      + `<button type="button" class="lgk" data-n="+" aria-pressed="${!LGW.hidden}">新增帳號</button>`;
  }
  async function loginOpen(acct) {   // acct 沒給＝這個 session 自己用的那個帳號
    if (lgBusy) return; const to = id, first = LG.hidden || lgTo !== to;
    if (!first && !LGS.hidden) lgDrop(lgTo, lgAcct);   // 換一個帳號登入：上一個流程不要了
    lgTo = to; lgAcct = typeof acct === "string" ? acct : lgMine(); SKP.hidden = true; mdOpen(false); SL.hidden = true;
    LG.hidden = false; LGS.hidden = true; LGW.hidden = true; LGTR.hidden = true; LGO.hidden = true; LGO.textContent = "登入"; delete LGO.dataset.again; delete LGO.dataset.add; LGC.value = ""; LGA.removeAttribute("href"); LGN.textContent = "取消";
    if (first) { lgList = null; lgApi({ id: to, action: "list" }).then((j) => { if (lgTo === to && !LG.hidden) { lgList = j; lgChips(); } }).catch(() => {}); }
    lgChips(); LGT.textContent = "正在向 " + (S.host || "那台電腦") + " 要登入連結…"; lgSay("");
    const a = lgAcct, stale = () => lgTo !== to || LG.hidden || lgAcct !== a || !LGW.hidden;
    try {
      const j = await lgApi({ id: to, action: "start", acct: a }); if (stale()) { lgDrop(to, a); return; }
      if (!/^https:\/\/(claude\.ai|claude\.com|platform\.claude\.com|console\.anthropic\.com)\//.test(j.url || "")) throw new Error("拿到的登入連結不對");
      LGT.innerHTML = (a ? `帳號「<i>${esc(a)}</i>」` : `<i>${esc((j.hosts || []).join("、") || S.host)}</i> 的預設帳號`) + "：重新登入之後，用它的 session 都改用新帳號。" + (j.now ? `\n現在：${esc(acctText(j.now))}` : "") + (S.acct && S.acct.other && lgMine() === a ? `\n這個 session 目前用的是 ${esc(acctText(S.acct))}，不是這裡登入的帳號。` : "");
      LGA.href = j.url; LGS.hidden = false; LGTR.hidden = !a; LGO.hidden = false; LGO.disabled = false; LGC.focus({ preventScroll: true });
      lgSay("打開登入頁，用要用的帳號登入，再把頁面給的代碼貼回來。連結 10 分鐘內有效。");
    } catch (e) { if (!stale()) { LGT.textContent = "拿不到登入連結"; lgSay(lgWhy(e), true); lgEnd(true); } }
  }
  function lgPick(n) {   // 按了帳號列的一顆
    if (lgBusy) return;
    if (n !== "+") { if (n !== lgAcct || !LGW.hidden || LGS.hidden) loginOpen(n); return; }
    if (!LGS.hidden) lgDrop(lgTo, lgAcct);
    LGS.hidden = true; LGTR.hidden = true; LGW.hidden = false; LGO.hidden = false; LGO.disabled = false; LGO.textContent = "建立並登入"; LGO.dataset.add = "1"; delete LGO.dataset.again; LGN.textContent = "取消";
    LGT.innerHTML = `在 <i>${esc(lgHosts())}</i> 加一個帳號。它有自己的登入；對話紀錄、skill、設定和規則跟原本的共用。`; lgSay(""); lgChips(); LGX.focus({ preventScroll: true });
  }
  async function lgAdd() {
    const to = lgTo, n = LGX.value.trim().toLowerCase(); if (lgBusy) return;
    if (!/^[a-z0-9][a-z0-9-]{0,23}$/.test(n) || n === "default") { lgSay("名稱只能用小寫英文、數字和 -，24 個字以內。", true); LGX.focus(); return; }
    lgBusy = true; LGO.disabled = true; lgSay("建立中…"); let ok = false;
    try { const j = await lgApi({ id: to, action: "add", name: n, trust: LGSW.getAttribute("aria-checked") === "true" }); if (lgList) lgList.accounts = j.accounts; ok = true; }
    catch (e) { if (lgTo === to) lgSay(lgWhy(e), true); }
    lgBusy = false; LGO.disabled = false;
    if (ok && lgTo === to && !LG.hidden) { LGX.value = ""; LGSW.setAttribute("aria-checked", "false"); loginOpen(n); }
  }
  async function lgTrust(b) {   // 主人按了才做：把預設帳號信任過的資料夾帶到這個帳號
    const to = lgTo, a = lgAcct; if (!a || b.disabled) return; b.disabled = true;
    try { const j = await lgApi({ id: to, action: "trust", acct: a }); if (lgTo === to && lgAcct === a) lgSay(j.n ? `「${a}」沿用了 ${j.n} 個你信任過的資料夾。` : "沒有新的資料夾可以沿用。"); }
    catch (e) { if (lgTo === to && lgAcct === a) lgSay(lgWhy(e), true); }
    b.disabled = false;
  }
  async function loginGo() {
    if (LGO.dataset.add) { lgAdd(); return; }
    const to = lgTo, a = lgAcct, c = LGC.value.trim(); if (!c || lgBusy || LGS.hidden) return;
    lgBusy = true; LGO.disabled = true; LGC.disabled = true; LGC.value = ""; lgSay("登入中…");
    try {
      const j = await lgApi({ id: to, action: "code", code: c, acct: a });
      if (id === to) next(0);  // 標籤看的是這個 session 實際用的帳號，由伺服器回答
      if (lgTo === to) {
        if (lgList && Array.isArray(lgList.accounts)) { lgList.accounts = lgList.accounts.map((x) => x.name === a ? { ...j.acct, name: a } : x); lgChips(); }
        LGT.textContent = "已登入：" + acctText(j.acct); lgSay(a ? `開新 session 時，「帳號」選「${a}」就會用它。` : (j.hosts || []).join("、") + " 上用預設帳號的 session 會改用這個帳號。"); lgEnd(false);
      }
    } catch (e) { if (lgTo === to) { LGT.textContent = "沒有登入成功"; lgSay(lgWhy(e), true); lgEnd(true); } }
    finally { lgBusy = false; LGC.disabled = false; }
  }
  function loginClose(force) {   // 代碼送出後、還沒有結果的時候不能按取消；換 session 或關視窗（force）只把卡片收起來
    if (LG.hidden || (lgBusy && !force)) return;
    if (lgTo && !LGS.hidden && !lgBusy) lgDrop(lgTo, lgAcct);
    LG.hidden = true; lgTo = ""; lgList = null; LGC.value = ""; LGX.value = ""; LGA.removeAttribute("href");
  }
  async function loginCopy(b) {
    const u = LGA.href; if (!u) return; let ok = false;
    try { await navigator.clipboard.writeText(u); ok = true; } catch { const i = document.createElement("input"); i.value = u; D.appendChild(i); i.select(); try { ok = document.execCommand("copy"); } catch {} i.remove(); }
    b.textContent = ok ? "已複製" : "複製不了"; setTimeout(() => { b.textContent = "複製連結"; }, 1500);
  }
  for (const x of [LGC, LGX]) x.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); loginGo(); } else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); loginClose(); T.focus(); } });

  // ---------- Skill 按鈕：這個 session 開哪些 skill ----------
  async function skOpen(force) {
    if (!SKP.hidden && !force) { SKP.hidden = true; return; }
    const my = run; SKP.hidden = false; $q(".sks").textContent = ""; SKL.innerHTML = '<div class="m sys">讀取中…</div>';
    try {
      const r = await fetch("api/sessions/skills?id=" + encodeURIComponent(id)), j = await r.json().catch(() => ({}));
      if (my !== run) return; if (!r.ok) throw new Error(j.detail || "讀不到（" + r.status + "）");
      skRows = j.skills || []; $q(".sks").textContent = j.host || "";
      SKL.innerHTML = skRows.length ? skRows.map((k, i) => `<label class="skr"><input type="checkbox" data-i="${i}"${k.on ? " checked" : ""}><span><b>${esc(k.label || k.name)}</b><code>/${esc(k.dir)}</code><small>${esc(k.desc)}</small></span></label>`).join("")
        : '<div class="m sys">這台還沒有裝任何 skill。到 SKILLS 面板把要用的打開「Session 也用」。</div>';
    } catch (e) { if (my === run) SKL.innerHTML = `<div class="m sys">${esc(e.message === "Failed to fetch" ? "連不到 JARVIS" : e.message)}</div>`; }
  }
  async function skApply() {
    const ch = [...SKL.querySelectorAll("input[data-i]")].map((c) => [skRows[+c.dataset.i], c.checked]).filter(([k, on]) => k && !!k.on !== on);
    SKP.hidden = true; if (!ch.length) return;
    for (const [k, on] of ch) if (!(await command(`/skill ${on ? "on" : "off"} ${k.dir}`))) break;
  }
  MDL.addEventListener("change", () => { if (MDL.value) command("/model " + MDL.value); });
  EFF.addEventListener("change", () => { if (EFF.value) command("/effort " + EFF.value); });
  PR.addEventListener("click", () => command("/progress"));
  STP.addEventListener("click", () => { if (Date.now() - stpAt > 700) command("/stop"); });   // 停止鈕一出現就在送出鈕剛才的位置：連點兩下送出，第二下不算
  T.addEventListener("input", () => { slMenu(); if (!SL.hidden) hint(SLH); else if (HN.textContent === SLH) hint(); });

  // ---------- 打「/」：跟主輸入框一樣跳選單（↑↓ 選、Tab 補完；只打一半按 Enter 也是補完） ----------
  const SL = $q(".sl"), SLH = "↑↓ 選，Tab 補完，Esc 收起";
  const BASE = [["/model", "換模型（只換這個 session）", "指令", " "], ["/effort", "換 effort（只換這個 session）", "指令", " "], ["/progress", "進度報告：請它摘要進度，Jarvis 會記下來", "指令", ""],
    ["/skill", "選這個 session 要開的 skill", "指令", ""], ["/stop", "叫它停下來", "指令", ""], ["/kill", "關掉這個 session（會先問）", "指令", ""], ["/login", "登入、換或加 Claude 帳號（開新 session 時可以選用哪個）", "指令", ""], ["/compact", "請它把對話整理成摘要，騰出空間", "Claude", ""]];
  const ARGS = { model: [["opus", "Opus（最新）"], ["sonnet", "Sonnet（最新）"], ["haiku", "Haiku（最新）"], ["fable", "Fable（最新）"]], effort: [["low", "最快"], ["medium", ""], ["high", ""], ["xhigh", ""], ["max", "最仔細"]] };
  let slHits = [], slSel = 0;
  async function slSkills(sid) {   // 那台裝的 skill：每個 session 讀一次，5 分鐘內不重讀
    const c = skCache.get(sid); if (c && Date.now() - c.t < 300000) return; skCache.set(sid, { t: Date.now(), rows: c ? c.rows : [] });
    try { const r = await fetch("api/sessions/skills?id=" + encodeURIComponent(sid)), j = await r.json(); if (r.ok) { skCache.set(sid, { t: Date.now(), rows: (j.skills || []).map((k) => ["/" + k.dir, k.desc, "SKILL", " ", k.label || k.name]) }); if (sid === id && !SL.hidden) slMenu(true); } } catch {}
  }
  function slMenu(keep) {
    const v = T.value, m = v.match(/^[/／](model|effort) (\S*)$/i); let hits = [];
    if (document.activeElement !== T) hits = [];
    else if (m) { const w = m[1].toLowerCase(), q = m[2].toLowerCase(); hits = ARGS[w].filter(([a]) => a.startsWith(q)).map(([a, d]) => [`/${w} ${a}`, w === "model" ? mdName(a) : d, "指令", ""]); }
    else if (/^[/／][^\s/]*$/.test(v)) { slSkills(id); const q = v.slice(1).toLowerCase(); hits = [...((skCache.get(id) || {}).rows || []), ...BASE].filter(([c, , , , n]) => c.slice(1).toLowerCase().startsWith(q) || (q && n && n.toLowerCase().includes(q))); }
    if (hits.length === 1 && hits[0][0].toLowerCase() === v.trim().toLowerCase()) hits = [];   // 已經打完整了：不用再列
    slHits = hits; if (!keep) slSel = 0; slSel = Math.min(slSel, Math.max(0, hits.length - 1));
    SL.hidden = !hits.length; if (SL.hidden) return;
    SL.innerHTML = hits.map(([c, d, tag, , n], i) => `<div class="it${tag === "SKILL" ? "" : " sys"}${i === slSel ? " on" : ""}" data-i="${i}"><b>${esc(c)}</b>${n ? `<i>${esc(n)}</i>` : ""}<span>${esc(d)}</span><em>${tag}</em></div>`).join("");
    SL.style.bottom = (D.getBoundingClientRect().bottom - $q(".cb").getBoundingClientRect().top + 4) + "px";
    SL.children[slSel].scrollIntoView({ block: "nearest" });
  }
  function slPick(i) {
    const h = slHits[i]; if (!h) return;
    T.value = h[0] + h[3]; T.focus(); T.selectionStart = T.selectionEnd = T.value.length; SL.hidden = true; slHits = []; grow();
    slMenu(); hint(SL.hidden ? "" : SLH);   // /model 、/effort ：接著列出可選的值
  }
  SL.addEventListener("pointerdown", (e) => { const it = e.target.closest(".it"); if (it) { e.preventDefault(); slPick(+it.dataset.i); } });
  T.addEventListener("blur", () => { SL.hidden = true; });

  // ---------- 按住光球說話（上面的 voiceOrb）：說的話先放進輸入框，2 秒後自動送出 ----------
  const VO = voiceOrb(ORB, { hint, err, listen: "正在聽，放開就送出", start: stopAuto, tok: () => run, live: () => !D.hidden, busy: () => S.state === "working",
    text(text) {
      T.value = (T.value.trim() ? T.value.trim() + " " : "") + text; voiced = true; grow();
      let left = AUTO / 1000; const tick = () => { GO.innerHTML = PLANE + `<span>${left}</span>`; hint("聽錯了就直接改，改了就不會自動送出"); }; tick();
      auto = setInterval(() => { left--; if (left <= 0) send(); else tick(); }, 1000);
    } });

  // ---------- 開關 ----------
  GO.addEventListener("click", send);
  T.addEventListener("input", () => { if (auto) { stopAuto(); hint(); } grow(); });
  T.addEventListener("keydown", (e) => {
    if (e.altKey) return; e.stopPropagation(); if (e.isComposing || e.keyCode === 229) return;
    if (!SL.hidden && slHits.length) {   // 「/」選單開著：上下鍵、Tab、Enter、Esc 給選單
      const mv = { ArrowDown: 1, ArrowUp: -1 }[e.key];
      if (mv) { e.preventDefault(); slSel = (slSel + mv + slHits.length) % slHits.length; slMenu(true); return; }
      if (e.key === "Escape") { e.preventDefault(); SL.hidden = true; hint(); return; }
      const whole = slHits.some(([c]) => c.toLowerCase() === T.value.trim().toLowerCase());
      if ((e.key === "Tab" && !e.shiftKey) || (e.key === "Enter" && !e.shiftKey && !e.ctrlKey && !e.metaKey && (!whole || slSel))) { e.preventDefault(); slPick(slSel); return; }
    }
    if (e.key === "Escape") { e.preventDefault(); if (!KC.hidden) KC.hidden = true; else if (!LG.hidden) loginClose(); else if (!MDP.hidden) mdOpen(false); else if (!SKP.hidden) SKP.hidden = true; else if (auto) { stopAuto(); hint(); } else if (canRecall()) recall(); else close(); }
    else if (e.key === "ArrowUp" || e.key === "ArrowDown") {   // 跟主輸入框一樣：上下鍵叫出之前跟它說過的話
      const h = items.filter((i) => i.k === "you").map((i) => i.x.trim()); for (const q of pend) if (!h.includes(q.x)) h.push(q.x);
      const H = h.filter((x, i) => x && x !== h[i - 1]); if (!H.length) return;
      // 框裡是自己打的好幾行字：游標還沒到第一行（最後一行）之前，上下鍵是移游標。框裡就是叫出來的那一則（沒改過）：直接換上一則、下一則
      if (!(hpos >= 0 && T.value === H[hpos]) && (e.key === "ArrowUp" ? T.value.slice(0, T.selectionStart) : T.value.slice(T.selectionEnd)).includes("\n")) return;
      if (hpos < 0) { if (e.key === "ArrowDown") return; hdraft = T.value; hpos = H.length; }
      const n = hpos + (e.key === "ArrowUp" ? -1 : 1); if (n < 0) return;
      e.preventDefault(); hpos = n;
      if (hpos >= H.length) { T.value = hdraft; hpos = -1; } else T.value = H[hpos];
      grow(); requestAnimationFrame(() => T.setSelectionRange(T.value.length, T.value.length));
    }
    else if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); T.setRangeText("\n", T.selectionStart, T.selectionEnd, "end"); grow(); }
    else if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
  });
  D.addEventListener("click", (e) => {
    if (!MDP.hidden && !e.target.closest(".mdp, .mdb")) mdOpen(false);
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.a === "close") close();
    else if (b.classList.contains("kn")) { KC.hidden = true; T.focus(); }
    else if (b.classList.contains("ky")) kill();
    else if (b.classList.contains("lgn")) { loginClose(); T.focus(); }
    else if (b.classList.contains("lgo")) { if (b.dataset.again) loginOpen(lgAcct); else loginGo(); }
    else if (b.classList.contains("lgy")) loginCopy(b);
    else if (b.classList.contains("lgk")) lgPick(b.dataset.n);
    else if (b.classList.contains("lgsw")) b.setAttribute("aria-checked", String(b.getAttribute("aria-checked") !== "true"));
    else if (b.classList.contains("lgt")) lgTrust(b);
    else if (b.classList.contains("sk")) { mdOpen(false); skOpen(); }
    else if (b.classList.contains("ska")) skApply();
    else if (b.classList.contains("skx")) SKP.hidden = true;
    else if (b.classList.contains("wt")) WT.open(b.dataset.p);
    else if (b.classList.contains("old")) { want = want < 400 ? 400 : 1500; off = -1; b.disabled = true; b.textContent = "讀取中…"; const h = L.scrollHeight, y = L.scrollTop; load().then(() => { L.scrollTop = L.scrollHeight - h + y; }); }
    else if (b.dataset.k !== undefined) { if (ask) answer({ action: "pick", index: +b.dataset.k }); else { T.value = (S.choices || [])[+b.dataset.k] || ""; grow(); T.focus(); } }
  });
  function leave() { SKP.hidden = true; mdOpen(false); KC.hidden = true; loginClose(true); SL.hidden = true; last = null; hpos = -1; if (id && T.value.trim()) draft.set(id, T.value); else draft.delete(id); stopAuto(); VO.up(true); run++; clearTimeout(timer); }
  function open(sid, row) {
    if (!sid) return; const was = !D.hidden; if (was && sid === id) { T.focus({ preventScroll: true }); return; }
    leave(); id = sid; off = -1; want = 60; items = []; pend = []; ask = null; voiced = false; S = { state: "", ...(row || {}), id: sid }; opened.clear();
    D.hidden = false; err(""); hint(); T.value = draft.get(sid) || ""; drawFiles(); head(); drawAsk(); draw(true); grow(); if (!was) VO.draw(); load();
    if (innerWidth > 700) T.focus({ preventScroll: true });
  }
  function close() { leave(); D.hidden = true; id = ""; VO.off(); }
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !D.hidden && !e.defaultPrevented) { e.preventDefault(); if (!KC.hidden) { KC.hidden = true; T.focus(); } else if (!LG.hidden) { loginClose(); if (LG.hidden) T.focus(); } else if (!MDP.hidden) { mdOpen(false); MDB.focus(); } else if (!SKP.hidden) SKP.hidden = true; else if (VO.held) VO.up(true); else if (canRecall()) recall(); else close(); } });
  document.addEventListener("visibilitychange", () => { if (!document.hidden && !D.hidden) load(); });
  return { D, open, close, get id() { return id; }, get on() { return !D.hidden; } };
  }
  // ---------- 好幾個視窗 ----------
  // 第一個視窗一開始就做好（主頁把它登記成可以拖曳、改大小的視窗）；之後的要用才做，自己登記，一個比一個往右下偏一點才不會完全疊在一起。
  // 關掉的視窗留著，下次開別的 session 拿來用（位置大小跟著視窗，不是跟著 session）。
  function create() {
    const n = wins.length, w = make(n); wins.push(w);
    if (n && window.WIN && WIN.add) { w.D.style.translate = `${(n % 6) * 30}px ${(n % 6) * 30}px`; WIN.add(w.D.id, w.D, { head: ".whd", minW: 380, minH: 320 }); }
    return w;
  }
  function open(sid, row) {
    if (!sid) return;
    const w = wins.find((x) => x.on && x.id === sid) || (innerWidth <= 700 && wins.find((x) => x.on)) || wins.find((x) => !x.on) || create();
    w.open(sid, row); if (window.WIN && WIN.raise) WIN.raise(w.D.id);
  }
  create();
  // 清單的一列、或任何有 data-chat 的東西：點了就打開（按鈕、連結照舊）
  document.addEventListener("click", (e) => {
    const r = e.target.closest("#sessp .s[data-id], #msessL .s[data-id], [data-chat]"); if (!r || e.target.closest("button, a, select, .sgrip")) return;
    open(r.dataset.chat || r.dataset.id, window.CHAT.row ? window.CHAT.row(r.dataset.chat || r.dataset.id) : null);
  });
  window.CHAT = { open, close() { for (const w of wins) if (w.on) w.close(); }, states: null, rec: null, row: null, orb: voiceOrb, acctDot: (hue) => accDot({ in: true, hue }), get wins() { return wins.filter((w) => w.on).map((w) => w.id); } };
})();
