"""入口：同一個 event loop 同時跑 Telegram bot（polling）和 FastAPI（uvicorn）。

    python -m jarvis.main

結束代碼 75 = 別台已經在跑（scripts/run_forever.sh 會把這台當成待命，定期再試）。
"""
from __future__ import annotations

import asyncio
import contextlib
import fcntl
import logging
import re
import signal
import socket
import struct
import sys
import time

import uvicorn

from . import diag, lifecycle, server, sessions
from .approvals import broker
from .config import settings
from .events import bus

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("claude_agent_sdk._internal.transport.subprocess_cli").setLevel(logging.WARNING)  # 每開一次小模型就一行「Using bundled Claude Code CLI」
log = logging.getLogger("jarvis")


class _Expected(logging.Filter):
    """關閉中，JARVIS 開的 claude 子程序跟著被關掉（exit 143 = 收到 SIGTERM）：預期中的事，記成 INFO，不要混在真的錯誤裡。
    不是關閉中的時候照樣是 ERROR。"""

    def filter(self, r: logging.LogRecord) -> bool:
        if r.levelno >= logging.ERROR and lifecycle.stopping and re.search(r"exit code:? (?:143|-15)\b", r.getMessage()):
            r.levelno, r.levelname = logging.INFO, "INFO"
        return True


logging.getLogger("claude_agent_sdk._internal.query").addFilter(_Expected())
STANDBY_NOTE_EVERY = 6 * 3600


def _standby_note(e: Exception) -> None:
    """已經有一個 JARVIS 在跑、這個待命。同一台上有兩個啟動器時，另一個每分鐘會來試一次（一天一千多行）：
    只有第一次、之後每 6 小時記一次警告，其餘降成 debug。"""
    mark = settings.data_dir / f".standby-{socket.gethostname()}"
    try:
        recent = time.time() - mark.stat().st_mtime < STANDBY_NOTE_EVERY
    except OSError:
        recent = False
    if recent:
        log.debug("%s；這台待命", e)
        return
    log.warning("%s；這台待命（之後每分鐘重試一次，6 小時內不再重複記這一行）", e)
    with contextlib.suppress(OSError):
        mark.touch()

EXIT_STANDBY = 75


def iface_ip(name: str) -> str:
    """讀網卡的 IPv4（Linux）。NetBird 的位址可能隨 pod 重建改變，所以每次啟動時重新讀。"""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        packed = fcntl.ioctl(s.fileno(), 0x8915, struct.pack("256s", name[:15].encode()))  # SIOCGIFADDR
    return socket.inet_ntoa(packed[20:24])


class _QuietServer(uvicorn.Server):
    """不讓 uvicorn 接管 Ctrl+C／SIGTERM：它會在結束時把訊號再丟一次，程式直接被砍，
    收尾（標記正常關閉、停 Telegram）就跑不到。訊號由 main() 自己處理。"""

    @contextlib.contextmanager
    def capture_signals(self):
        yield


def extra_server() -> uvicorn.Server | None:
    if not settings.ui_bind:
        return None
    try:
        host = iface_ip(settings.netbird_iface) if settings.ui_bind == "netbird" else settings.ui_bind
    except OSError as e:
        log.warning("找不到網卡 %s（NetBird 沒開？），介面只在 127.0.0.1：%s", settings.netbird_iface, e)
        return None
    log.info("介面也開在 http://%s:%s/ui（給 JARVIS Desktop 直接連）", host, settings.server_port)
    return _QuietServer(_config(host, "warning"))


def _config(host: str, level: str, app=None, port: int | None = None, **kw) -> uvicorn.Config:
    # 操作介面的即時推播（SSE）連線不會自己結束：關閉時最多等 3 秒
    return uvicorn.Config(app or server.app, host=host, port=port or settings.server_port, log_level=level,
                          timeout_graceful_shutdown=3, **kw)


async def _on_public_url(url: str) -> None:
    from . import retell_setup

    if settings.retell_api_key:
        await retell_setup.sync_public_url(url)
    else:
        log.warning("通道已開（%s），但沒有 RETELL_API_KEY，先不設定 Retell", url)


async def main() -> int:
    try:
        prev = lifecycle.acquire()
    except lifecycle.AlreadyRunning as e:
        _standby_note(e)
        return EXIT_STANDBY
    diag.install()  # 收自己的錯誤：要在任何 uvicorn server 之前

    tg = None
    if settings.telegram_enabled:
        from .telegram_bot import build_app, send_text

        tg = build_app()

    async def tg_text(text: str, **kw) -> None:
        """Telegram 送不出去只記一筆。通知是順便的：不能讓呼叫的人跟著中斷
        （2026-12-28：主人按了「現在重啟」，通知送不出去，重啟就沒做；12-27 session 的監看也被它中斷過）。"""
        try:
            await send_text(tg, text, **kw)
        except Exception as e:  # noqa: BLE001
            log.warning("Telegram 送不出去：%s", type(e).__name__)

    async def notify(text: str, speak: str = "", full: str = "") -> None:
        bus.publish("notice", text=text, **({"speak": speak} if speak else {}), **({"full": full[:20000]} if full else {}))
        if tg:
            await tg_text(text)

    server.notify = notify

    async def session_report(text: str, speak: str, files: list, full: str = "") -> None:
        """Claude session 的提問／檔案：介面顯示並念摘要，Telegram 送文字和檔案。"""
        bus.publish("notice", text=text, **({"speak": speak} if speak else {}), **({"full": full[:20000]} if full else {}))
        if files:  # 介面上跳預覽框（照片、影片直接看，可下載）
            from . import showfile

            try:
                showfile.push_bytes(files, "", text.splitlines()[0][:200])
            except Exception:  # noqa: BLE001
                log.exception("檔案預覽框推送失敗")
        from . import discord

        if discord.configured():
            try:
                await discord.send(text, files)
            except Exception:  # noqa: BLE001
                log.exception("Discord 送出失敗")
        if tg:
            import io

            await tg_text(text)
            for name, data in files:
                if len(data) > 49 * 1024 * 1024:  # Telegram bot 的上限是 50 MB：不用試
                    await tg_text(f"⚠️ 檔案 {name} 超過 Telegram 的 50 MB 上限，請在 JARVIS 介面下載", voice=False)
                    continue
                try:  # 預設 20 秒寫不完大檔（2026-12-28 一支 mp4 逾時）
                    await tg.bot.send_document(settings.telegram_owner_id, io.BytesIO(data), filename=name, read_timeout=120, write_timeout=120)
                except Exception:  # noqa: BLE001
                    log.exception("檔案 %s 傳給主人失敗", name)
                    await tg_text(f"⚠️ 檔案 {name} 傳不出去（可能太大）", voice=False)

    async def urgent(text: str) -> None:
        """🚨 提醒：介面 + Telegram 文字 + 語音訊息（語音讓手機多響一次、鎖屏也聽得到內容）。
        語音一定附（就算 TELEGRAM_VOICE_ALL=false）；合成失敗只記 log，不影響文字。"""
        bus.publish("notice", text=text)
        if tg:
            await tg_text(text, voice=True)

    from . import alerts

    alerts.sender = urgent

    api = _QuietServer(_config(settings.server_host, "info"))
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, lambda s=sig: (setattr(lifecycle, "stopping", True), log.info("收到 %s，關閉中", s.name), setattr(api, "should_exit", True)))

    async def on_lost() -> None:
        api.should_exit = True

    if tg:
        await tg.initialize()
        await tg.start()
        # 不丟掉關機期間傳來的訊息（Telegram 會保留 24 小時），重開後照順序處理
        await tg.updater.start_polling(drop_pending_updates=False)
        log.info("Telegram bot 已啟動")
    else:
        log.warning("TELEGRAM_* 未設定：只用操作介面（核准、通知都在介面上）")
    log.info("API 在 http://%s:%s", settings.server_host, settings.server_port)
    if not settings.retell_enabled:
        log.warning("RETELL_* 未設定，make_call 停用")

    notice = lifecycle.startup_message(prev)
    interrupted = broker.take_interrupted()
    if interrupted:
        notice += "\n\n重開機前還在等你確認、已中斷的事（需要的話請再跟我說一次）：\n" + "\n".join(
            f"• {q.splitlines()[0]}" for q in interrupted
        )
    await server.notify(notice)

    tasks = [asyncio.create_task(lifecycle.heartbeat(on_lost))]
    extra = extra_server()
    if extra:
        tasks.append(asyncio.create_task(extra.serve()))
    from . import mobile_relay

    await mobile_relay.start()  # 手機版 HTTPS（只在 127.0.0.1，經主人電腦中繼進來）
    public = None
    if settings.tunnel == "cloudflared" and settings.retell_api_key:  # 通道只給 Retell 用：沒設定就不對外開
        from . import tunnel

        # 只有 /retell/* 的公開入口，通道連到這裡；操作介面不會對外
        public = _QuietServer(_config("127.0.0.1", "warning", app=server.public_app, port=settings.public_port))
        tasks.append(asyncio.create_task(public.serve()))
        tasks.append(asyncio.create_task(tunnel.run(_on_public_url)))
    if settings.session_watch_interval > 0:
        tasks.append(asyncio.create_task(sessions.watch(server.notify, settings.session_watch_interval)))
        log.info("監看主機 %s，每 %ss 一次", ", ".join(settings.session_hosts), settings.session_watch_interval)
    from . import live

    live._deliver = session_report

    async def session_asks(host: str, name: str, question: str) -> None:
        """Claude session 在等主人回答：讓 Jarvis 念出來並跳卡片（背景跑，不擋住掃描）。"""
        from .agent import OWNER_KEY, brain

        n = live.say_name(name)
        prompt = (f"（系統事件）{host} 上的 Claude session「{name}」（口頭叫它「{n}」，不要念 ID）在等主人回答：\n{question[:1500]}\n\n"
                  "請用 ask_owner 跳卡片給主人選：問題一句話講清楚（會念出來：用它在做的專案稱呼它、講重點，不要念路徑或 ID），選項 2 到 4 個（從它的問題整理出來），"
                  "它編號列出來的如果只是報告的重點，那些不是選項：選項只放它真的要主人挑的答案，它問的是開放的問題就放兩三個最可能的回答。"
                  "最後一個選項是「我自己回」。主人選了具體答案，就用 send_to_claude_session 把答案傳回那個 session，"
                  "然後簡短跟主人說已經回了；選「我自己回」或沒回答就什麼都不用做。")

        async def run():
            try:
                await brain.ask(OWNER_KEY, prompt, role="event")
            except Exception:  # noqa: BLE001
                log.exception("session 提問交給大腦失敗")

        asyncio.get_running_loop().create_task(run())

    live.on_ask = session_asks
    tasks.append(asyncio.create_task(live.watch(session_report)))
    if settings.session_alert_interval > 0:
        from . import session_alerts

        tasks.append(asyncio.create_task(session_alerts.watch(
            session_report, settings.session_alert_interval, settings.session_alert_min_turn)))
        log.info("監看所有 Claude session 的狀態，每 %ss 一次", settings.session_alert_interval)
    from . import ntu_cool, own_mail

    tasks.append(asyncio.create_task(ntu_cool.keep()))
    if own_mail.configured() and settings.jarvis_email_watch_interval > 0:
        tasks.append(asyncio.create_task(own_mail.watch(server.notify, settings.jarvis_email_watch_interval)))
        log.info("檢查 JARVIS 信箱 %s 的新信，每 %ss 一次", settings.jarvis_email, settings.jarvis_email_watch_interval)
    from . import localvoice

    tasks.append(asyncio.create_task(localvoice.warmup()))
    from .agent import OWNER_KEY as _OK, brain as _brain
    asyncio.get_running_loop().call_later(8, _brain.warm, _OK)  # 大腦的常駐連線先開好：重啟後第一句不用等
    from . import tokenuse
    tasks.append(asyncio.create_task(tokenuse.watch()))  # 每個 session、專案燒多少 token
    from . import sipcall
    tasks.append(asyncio.create_task(sipcall.serve()))  # 網路電話常駐登入：主人可以從 Linphone 打來
    from . import autocompact
    tasks.append(asyncio.create_task(autocompact.watch()))  # 啟動時／閒置時／關掉介面後自動整理對話
    from . import callrules
    tasks.append(asyncio.create_task(callrules.run(session_report)))  # 主人自訂的電話規則
    from . import skillsync
    tasks.append(asyncio.create_task(skillsync.watch()))  # 勾了「Session 也用」的 skill 同步到各台的 Claude Code
    tasks.append(asyncio.create_task(diag.watch(server.notify)))  # 自己一直出錯：通知主人
    from . import restart
    tasks.append(asyncio.create_task(restart.watch(server.notify, lambda: api.started)))  # 程式改了：問主人什麼時候重啟
    from . import takeover
    tasks.append(asyncio.create_task(takeover.watch()))  # Jarvis 接管的專案：補送轉達、用量警告
    tasks.append(asyncio.create_task(alerts.run()))  # 定時提醒、行程前提醒  # 先把本地語音模型載入，第一次說話才不會等
    try:
        await api.serve()  # Ctrl+C / SIGTERM 會讓這行結束
    finally:
        lifecycle.stopping = True  # 不是收到訊號結束的（例如鎖被別台接手）也算關閉中
        for s in (extra, public):
            if s:
                s.should_exit = True
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if tg:
            await tg.updater.stop()
            await tg.stop()
            await tg.shutdown()
        diag.errors.save()
        lifecycle.release()
        log.info("JARVIS 已正常關閉")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
