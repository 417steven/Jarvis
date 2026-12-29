"""Telegram 介面：文字、語音、核准按鈕。只回應 TELEGRAM_OWNER_ID。"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import tempfile
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from . import attachments
from .agent import OWNER_KEY, TurnCancelled, brain
from .approvals import broker
from .config import settings
from .memory import memory

log = logging.getLogger(__name__)
OWNER = filters.User(user_id=settings.telegram_owner_id)
MAX_LEN = 4000  # Telegram 單則上限 4096


def owner_key() -> str:
    return OWNER_KEY


VOICE_TIMEOUT = 300  # 一段語音（翻譯 + 合成 + 上傳）最多等幾秒，卡住就放棄，不擋後面的
_voice_lock = asyncio.Lock()  # 語音照訊息順序一則一則送（asyncio.Lock 先到先拿）
_voice_tasks: set[asyncio.Task] = set()


async def _voice_job(app: Application, text: str) -> None:
    """念出 text 並送成語音訊息。所有錯誤都吞掉只記 log：文字早已送出，語音失敗不影響它。"""
    try:
        from . import localvoice
        from .speech import to_spoken, voice_text

        spoken = voice_text(text)  # 程式碼、指令、網址、路徑、markdown、emoji 不念
        if not spoken or not (localvoice.TTS_EN_DIR / "model.onnx").exists():
            return
        async with _voice_lock:
            async def run() -> None:
                with contextlib.suppress(Exception):
                    await app.bot.send_chat_action(settings.telegram_owner_id, ChatAction.RECORD_VOICE)
                # 跟 🚨 提醒同一套：英文模式（預設）含中文先翻成口語英文給 Lewis 念；中文模式照念
                ogg = await localvoice.speech_ogg(await to_spoken(spoken))
                if ogg:
                    await app.bot.send_voice(settings.telegram_owner_id, ogg)

            await asyncio.wait_for(run(), VOICE_TIMEOUT)
    except Exception:  # noqa: BLE001
        log.exception("語音訊息送出失敗（文字已送出）")


def send_voice(app: Application, text: str, force: bool = False) -> None:
    """在背景補一段語音，不等它、不擋呼叫的人。force=True 時即使 TELEGRAM_VOICE_ALL=false 也送。"""
    if not (force or settings.telegram_voice_all) or not (text or "").strip():
        return
    t = asyncio.create_task(_voice_job(app, text))
    _voice_tasks.add(t)  # 留住參考，避免還沒跑完就被回收
    t.add_done_callback(_voice_tasks.discard)


async def send_text(app: Application, text: str, voice: bool | None = None) -> None:
    """送文字給主人，送完再在背景附一段語音。voice：None = 看 TELEGRAM_VOICE_ALL，True = 一定附，False = 不附。"""
    for i in range(0, len(text), MAX_LEN):
        await app.bot.send_message(settings.telegram_owner_id, text[i : i + MAX_LEN])
    if voice is not False:
        send_voice(app, text, force=bool(voice))


async def _run_brain(update: Update, ctx: ContextTypes.DEFAULT_TYPE, prompt: str, voice: bool = False,
                     files: list[attachments.Attachment] | None = None) -> None:
    await ctx.bot.send_chat_action(update.effective_chat.id, ChatAction.TYPING)
    try:
        if files:
            reply = await brain.ask(owner_key(), prompt, files=files)
        elif voice:
            from .speech import voice_hint

            reply = await brain.ask(owner_key(), prompt + voice_hint(), role="voice")
        else:
            reply = await brain.ask(owner_key(), prompt)
    except TurnCancelled:  # 主人取消了這則：不用回覆
        return
    except attachments.AttachmentError as e:  # 檔案不能收（太大、格式不支援）：講原因就好
        reply = f"📎 {e}"
    except Exception as e:  # noqa: BLE001
        log.exception("brain error")
        reply = f"⚠️ 出錯了：{e}"
    # 文字 + 語音（本地合成，不花錢）。用語音問的一定回語音；語言已由 voice_hint 決定，英文回覆不會再翻譯
    await send_text(ctx.application, reply, voice=True if voice else None)


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    from . import restart

    if (when := restart.command(update.message.text)) is not None:  # 「現在重啟」「10 分鐘後重啟」
        await restart.request(when, update.message.reply_text, f"Telegram 說了 {update.message.text[:80]!r}")
        return
    if ans := await broker.reply_heard(update.message.text):  # 沒按按鈕，直接打字回答
        await update.message.reply_text(f"已回答：{ans}")
        return
    await _run_brain(update, ctx, update.message.text)


TG_MAX_DOWNLOAD = 20 * 1024 * 1024  # Telegram bot 能下載的檔案上限
ALBUM_WAIT = 1.2  # 一次傳好幾個檔案時，Telegram 是一則一則送來的：等這麼久把同一批收齊再交給大腦
_albums: dict[str, dict] = {}


async def on_file(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """主人傳來的照片或檔案；說明文字（caption）就是這次要問的話。"""
    msg = update.message
    if msg.photo:
        src, name = msg.photo[-1], f"photo-{msg.message_id}.jpg"  # 最後一個是最大的尺寸
    else:
        src, name = msg.document, msg.document.file_name or f"file-{msg.message_id}"
    if (src.file_size or 0) > TG_MAX_DOWNLOAD:
        await msg.reply_text(f"📎 {name} 太大，Telegram 這邊最多只能收 20 MB。")
        return
    try:
        data = bytes(await (await src.get_file()).download_as_bytearray())
    except Exception:  # noqa: BLE001
        log.exception("下載 Telegram 檔案失敗")
        await msg.reply_text(f"📎 {name} 下載失敗，請再傳一次。")
        return
    item = attachments.Attachment(attachments._clean_name(name), data)
    gid = msg.media_group_id
    if not gid:
        await _run_files(update, ctx, msg.caption or "", [item])
        return
    album = _albums.setdefault(gid, {"files": [], "caption": "", "n": 0})
    album["files"].append((msg.message_id, item))
    album["caption"] = album["caption"] or (msg.caption or "")
    album["n"] += 1
    mine = album["n"]
    await asyncio.sleep(ALBUM_WAIT)
    if album["n"] != mine:  # 後面還有同一批的檔案進來：交給最後那一則處理
        return
    _albums.pop(gid, None)
    await _run_files(update, ctx, album["caption"], [f for _, f in sorted(album["files"], key=lambda x: x[0])])


async def _run_files(update: Update, ctx: ContextTypes.DEFAULT_TYPE, caption: str, files: list[attachments.Attachment]) -> None:
    from .speech import speech_lang

    prompt = caption.strip() or ("Please take a look at this." if speech_lang() == "en" else "請看這個檔案。")
    await _run_brain(update, ctx, prompt, files=files)


async def on_voice(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    from . import localvoice  # server 上的 SenseVoice，跟操作介面共用

    if not localvoice.available():
        await update.message.reply_text("本地語音模型還沒準備好，先用打字吧。")
        return
    f = await (update.message.voice or update.message.audio).get_file()
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "voice.oga"
        await f.download_to_drive(path)
        text = await localvoice.transcribe_file(str(path))
    if not text.strip():
        await update.message.reply_text("🎙️ 沒有聽清楚，可以再說一次嗎？")
        send_voice(ctx.application, "沒有聽清楚，可以再說一次嗎？", force=True)
        return
    await update.message.reply_text(f"🎙️ {text}")  # 主人自己說的話（辨識結果），不另外念回去
    if ans := await broker.reply_heard(text):
        await update.message.reply_text(f"已回答：{ans}")
        return
    await _run_brain(update, ctx, text, voice=True)


async def on_reset(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    brain.reset(owner_key())
    msg = "已清除這段對話的上下文（長期記憶還在，/memory 可以看）。"
    await update.message.reply_text(msg)
    send_voice(ctx.application, msg)


async def on_compact(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """/compact：把對話整理成摘要，換新 session。"""
    await update.message.reply_text("🗜 整理對話中…")
    try:
        r = await brain.compact(owner_key())
    except Exception as e:  # noqa: BLE001
        await update.message.reply_text(f"整理失敗：{e}")
        return
    if not r["folded"]:
        await update.message.reply_text("沒有需要整理的新對話。")
        return
    extra = ("\n\n新記住：\n" + "\n".join(r["remembered"])) if r["remembered"] else ""
    await update.message.reply_text(f"已整理 {r['folded']} 則對話成摘要：\n\n{r['summary']}{extra}"[:4000])


async def on_cancel(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """/cancel：停下還沒處理完的訊息。"""
    n = brain.cancel(owner_key())
    await update.message.reply_text("已取消。已經做完的動作（寄出的信、撥出的電話）收不回來。" if n else "現在沒有正在處理的訊息。")


async def on_slash(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """/report、/path、/update 直接處理；/skills 列出全部；/<skill 指令> 內容＝手動啟用那個 skill。"""
    from . import skills

    text = (update.message.text or "").strip()
    from . import devreport, filepaths, updater

    if (issue := devreport.parse(text)) is not None:
        if not issue:
            await update.message.reply_text(devreport.USAGE)
            return
        try:
            await update.message.reply_text(f"已經把問題傳給「{await devreport.send(issue, where=' Telegram ')}」。")
        except Exception as e:  # noqa: BLE001
            await update.message.reply_text(f"問題回報沒送成功：{str(e)[:300]}")
        return
    if (q := filepaths.parse(text)) is not None:
        await send_text(ctx.application, filepaths.text(q), voice=False)
        return
    if (go := updater.parse(text)) is not None:
        await updater.run(go, update.message.reply_text)
        return
    from .ui_routes import DESKTOP_CMDS, DESKTOP_HINT

    if text.split()[0].split("@")[0].lower() in DESKTOP_CMDS:
        await update.message.reply_text(DESKTOP_HINT)
        return
    if skills.slash(text)[0]:
        await _run_brain(update, ctx, text)
    else:
        await update.message.reply_text(skills.menu())


async def on_model(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """/model 看目前設定；/model auto|haiku|sonnet|opus|qwen|mistral 切換。"""
    from . import router

    arg = " ".join(ctx.args or []).strip()
    if arg:
        try:
            router.set_mode(arg)
        except ValueError as e:
            await update.message.reply_text(str(e))
            return
    m = router.mode()
    now = "自動分流（簡短問答用 Haiku，其餘用 " + router.label(router.default_model()) + "）" if m == "auto" else router.label(router.MODELS[m])
    await update.message.reply_text(f"🧠 大腦模型：{now}\n切換：/model {'｜'.join(router.MODES)}")


async def on_app(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """/app：手機版的網址和一次性登入碼。"""
    from . import ui_routes

    await update.message.reply_text(await ui_routes.app_message())


async def on_memory(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await send_text(ctx.application, "🧠 長期記憶\n" + memory.render())


async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if q.from_user is None or q.from_user.id != settings.telegram_owner_id:
        await q.answer()
        return
    await q.answer()
    req_id, _, index = (q.data or "").partition("|")
    answer = broker.resolve(req_id, index)
    await q.edit_message_text(f"{q.message.text}\n\n→ {answer}" if answer else f"{q.message.text}\n\n（已逾時）")


def build_app() -> Application:
    app = Application.builder().token(settings.telegram_token).build()
    app.add_handler(CommandHandler("reset", on_reset, filters=OWNER))
    app.add_handler(CommandHandler("compact", on_compact, filters=OWNER))
    app.add_handler(CommandHandler("memory", on_memory, filters=OWNER))
    app.add_handler(CommandHandler("cancel", on_cancel, filters=OWNER, block=False))
    app.add_handler(CommandHandler("model", on_model, filters=OWNER))
    app.add_handler(CommandHandler("app", on_app, filters=OWNER))
    app.add_handler(MessageHandler(OWNER & filters.TEXT & ~filters.COMMAND, on_text, block=False))
    app.add_handler(MessageHandler(OWNER & filters.COMMAND, on_slash, block=False))  # 上面沒接走的：/skills、/music 這種手動叫 skill
    app.add_handler(MessageHandler(OWNER & (filters.VOICE | filters.AUDIO), on_voice, block=False))
    app.add_handler(MessageHandler(OWNER & (filters.PHOTO | filters.Document.ALL), on_file, block=False))
    app.add_handler(CallbackQueryHandler(on_button, block=False))

    async def send_prompt(req_id: str, question: str, options: list[str]) -> None:
        # callback_data 上限 64 bytes，所以只放編號
        kb = [[InlineKeyboardButton(o[:60], callback_data=f"{req_id}|{i}")] for i, o in enumerate(options)]
        await app.bot.send_message(settings.telegram_owner_id, question, reply_markup=InlineKeyboardMarkup(kb))
        # 語音是另外一則訊息、在背景送：卡片和按鈕（callback_data、on_button 編輯）完全不變
        send_voice(app, broker.spoken.get(req_id) or question)

    broker.register_sender(send_prompt)
    return app
