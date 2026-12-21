// 認歌：server 要求時用這台的麥克風錄幾秒（關掉降噪和回音消除，不然音樂會被當雜音濾掉），送回去比對。
window.songOn = false;
window.songListen = async function (ev, base, say) {
  const q = (x) => `${base}api/voice/song?id=${encodeURIComponent(ev.id)}${x}`;
  const fail = (m) => { say("認歌：" + m); return fetch(q("&err=" + encodeURIComponent(m)), { method: "POST" }).catch(() => {}); };
  if (window.songOn) return;
  if (!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia)) return fail("這個瀏覽器不能錄音");
  window.songOn = true;
  let stream = null;
  try {
    if (!window.MediaRecorder) throw new Error("這個瀏覽器不能錄音");
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false } });
    say(`正在聽歌，${ev.sec} 秒…`);
    // 用 MediaRecorder：在背景錄，畫面忙著畫粒子時也不會掉格（ScriptProcessor 會，錄出來就認不出來）
    const rec = new MediaRecorder(stream, { audioBitsPerSecond: 128000 }), parts = [];
    await new Promise((res, rej) => {
      rec.ondataavailable = (e) => { if (e.data.size) parts.push(e.data); };
      rec.onstop = res; rec.onerror = () => rej(new Error("錄音中斷"));
      rec.start(); setTimeout(() => { if (rec.state !== "inactive") rec.stop(); }, ev.sec * 1000);
    });
    await fetch(q(""), { method: "POST", body: new Blob(parts) });
  } catch (e) { await fail(e && e.name === "NotAllowedError" ? "沒有麥克風權限" : e && e.name === "NotFoundError" ? "找不到麥克風" : String((e && e.message) || e).slice(0, 100)); }
  finally { if (stream) stream.getTracks().forEach((t) => t.stop()); window.songOn = false; }
};
