"""Telegram worksheet controls. Drafts are never passed to the command router."""

import asyncio
import os
import secrets
import tempfile
import webbrowser
from pathlib import Path

from telegram import InlineKeyboardButton as Button, InlineKeyboardMarkup as Keyboard

import db
import sarvam_suite as suite
import study


def button(label, action, key=""):
    return Button(label, callback_data=f"work:{action}:{key}")


async def show(message, uid, intro="", strategy=""):
    data = study.current(uid)
    if not data:
        await message.reply_text(
            "Send an assignment, try /sample or use /new followed by one question per line."
        )
        return
    key = data["key"]
    text = f"{data['title']}\n{study.summary(data)}"
    if intro:
        text = intro + "\n\n" + text
    rows = []
    if data["next"]:
        text += f"\n\nQ{data['done'] + 1} · {data['next']}"
        rows = [
            [button("🎙 Answer", "answer", key), button("I’m stuck", "rescue", key)],
            [button("Focus 25 min", "25", key), button("45 min", "45", key)],
            [button("Correct question", "edit", key), button("Coach", "coach")],
        ]
    else:
        text += "\n\nEvery answer is saved. Review your work before submitting."
    if strategy and data["next"] and strategy != data["preferred"]:
        rows.append([button("This helped · remember it", "remember-" + strategy, key)])
    rows.append([button("Download sheet", "export", key), button("Library", "list", "0")])
    await message.reply_text(text, reply_markup=Keyboard(rows))


async def send_sheet(message, data):
    await message.reply_document(
        document=study.export(data).encode(),
        filename=f"sankalp-{data['id']}.md",
        caption=study.summary(data),
    )


async def document(update, context):
    message = update.message
    attachment = message.document or message.photo[-1]
    ext = (
        Path(message.document.file_name or "file.pdf").suffix.lower()
        if message.document
        else ".jpg"
    )
    if (
        ext not in (".pdf", ".jpg", ".jpeg", ".webp", ".png", ".docx", ".txt", ".md")
        or (attachment.file_size or 0) > 15_000_000
    ):
        await message.reply_text("Use a PDF, photo, Word or text document up to 15 MB.")
        return
    await message.reply_text("Reading your assignment and checking questions against the source…")
    try:
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "upload" + ext)
            remote = await attachment.get_file()
            await remote.download_to_drive(path)
            title, due, topics, questions = await asyncio.to_thread(suite.worksheet, path)
    except Exception:
        await message.reply_text(
            "I couldn’t read that file. Try a clearer photo or paste questions after /new."
        )
        return
    if due:
        db.save_deadline(title, due)
    if not questions:
        await message.reply_text(
            f"{title}\n{topics}\n{due}\nNo matching questions found. Use /new followed by one task per line."
        )
        return
    uid = update.effective_user.id
    study.create(uid, title, questions, due)
    context.user_data.pop("draft", None)
    await show(
        message,
        uid,
        f"{topics}\nCheck the extracted text before answering. Up to 20 questions per import.".strip(),
    )


async def receive(message, context, text):
    draft = context.user_data["draft"]
    data = study.current(message.chat_id)
    if not data or draft["key"] != data["key"]:
        context.user_data.pop("draft", None)
        await message.reply_text("The question changed. Your message wasn’t used. Send /resume.")
        return
    try:
        if draft["edit"]:
            study.change(message.chat_id, draft["key"], text, edit=True)
            context.user_data.pop("draft")
            await show(message, message.chat_id, "Question corrected.")
            return
        value = study.clean(text, 3000)
    except ValueError as exc:
        await message.reply_text(str(exc) + " Try again or send /cancel.")
        return
    token = secrets.token_hex(6)
    draft.update(text=value, token=token)
    await message.reply_text(
        f"Review your answer\n\n{value}\n\nSend a replacement or confirm below.",
        reply_markup=Keyboard(
            [
                [
                    button("Save", "save", token),
                    button("Retry", "retry", token),
                    button("Cancel", "cancel", token),
                ]
            ]
        ),
    )


async def rescue(message, context, data, action):
    uid = message.chat_id
    if action == "rescue":
        preferred = data["preferred"]
        rows = []
        if preferred:
            rows.append(
                [button("Helped last time · " + study.RESCUE[preferred], preferred, data["key"])]
            )
        rows.extend(
            [button(label, name, data["key"])]
            for name, label in study.RESCUE.items()
            if name != preferred
        )
        if preferred:
            rows.append([button("Forget my choice", "forget", data["key"])])
        await message.reply_text("What’s getting in the way?", reply_markup=Keyboard(rows))
        return
    tip = study.TIPS.get(action, "")
    strategy = action
    try:
        if action == "translate":
            tip = await asyncio.to_thread(
                suite.translate_task_mayura, data["next"], "auto", "te-IN"
            )
        if action == "split":
            steps = await asyncio.to_thread(suite.generate_micro_starters, data["next"])
            if steps:
                tip = "\n".join(f"{i}. {step}" for i, step in enumerate(steps, 1))
    except Exception:
        if not tip:
            strategy = ""
        tip = tip or "Translation unavailable. Try /translate again later."
    if action == "return":
        await open_dashboard(context)
    if action in ("start", "rest") and context.job_queue:
        context.job_queue.run_once(
            reminder, 120 if action == "start" else 60, chat_id=uid, data=data["key"]
        )
        tip += (
            " I’ll check back in two minutes."
            if action == "start"
            else " I’ll check back in one minute."
        )
    current = study.current(uid)
    if not current or current["key"] != data["key"]:
        await show(message, uid, "Your question changed. Try the hint again.")
        return
    await show(message, uid, tip[:1200], strategy)
    await speak(context, uid, data["greeting"] + " " + tip[:350])


async def reminder(context):
    data = study.current(context.job.chat_id)
    if data and data["key"] == context.job.data:
        await context.bot.send_message(
            chat_id=context.job.chat_id,
            text="Ready for one sentence?\n" + data["next"],
            reply_markup=Keyboard([[button("Answer", "answer", data["key"])]]),
        )


async def speak(context, uid, line):
    try:
        path = await asyncio.to_thread(suite.speak_checkin_bulbul, line, "te-IN")
        await context.bot_data["send_voice"](context.bot, uid, path, "Focus coach")
    except Exception:
        # The same advice has already been sent as text.
        pass


async def open_dashboard(context):
    url = context.bot_data.get("dashboard")
    if url and os.getenv("OPEN_DASHBOARD", "1") == "1":
        try:
            return await asyncio.to_thread(webbrowser.open, url)
        except Exception:
            pass
    return False


async def controls(update, context):
    uid = update.effective_user.id
    msg = update.effective_message
    query = update.callback_query
    if query:
        await query.answer()
        _, action, key = query.data.split(":", 2)
    else:
        action = msg.text.split()[0].split("@")[0][1:].lower()
        key = ""
    try:
        await dispatch(context, msg, uid, action, key)
    except ValueError as exc:
        await msg.reply_text(str(exc))


async def dispatch(context, msg, uid, action, key):
    state = context.user_data
    data = study.current(uid)
    draft = state.get("draft", {})
    if action == "new":
        content = msg.text.split(maxsplit=1)
        lines = (
            [s.strip() for s in content[1].splitlines() if s.strip()] if len(content) == 2 else []
        )
        if not lines:
            await msg.reply_text("Send /new followed by one question per line, up to 20.")
            return
        study.create(uid, lines[0][:65], lines)
    elif action == "sample":
        study.create(uid, "Newton’s laws of motion", study.SAMPLE)
    elif action in ("library", "list"):
        items = study.library(uid)
        start = int(key or 0)
        rows = [
            [button(f"#{item['id']} · {item['title'][:42]}", "choose", item["id"])]
            for item in items[start : start + 8]
        ]
        if start + 8 < len(items):
            rows.append([button("Older sheets", "list", start + 8)])
        await msg.reply_text(
            "Choose a worksheet." if rows else "No sheets yet. Try /sample.",
            reply_markup=Keyboard(rows) if rows else None,
        )
        return
    elif action == "choose":
        study.choose(uid, int(key))
    elif action == "coach":
        if key:
            study.coach(uid, key)
            await msg.reply_text(f"{key} · {study.COACHES[key]}")
            await speak(context, uid, study.COACHES[key])
        else:
            await msg.reply_text(
                f"Your coach · {study.coach(uid)}",
                reply_markup=Keyboard([[button(n, "coach", n) for n in study.COACHES]]),
            )
        return
    elif action == "dashboard":
        opened = await open_dashboard(context)
        await msg.reply_text(
            "Dashboard opened on your laptop."
            if opened
            else "Use the private URL in your laptop terminal."
        )
        return
    elif action in ("save", "retry", "cancel"):
        if (key or action != "cancel") and key != draft.get("token"):
            raise study.Stale("That preview expired. Use the newest preview or /resume.")
        if action == "save":
            study.change(uid, draft["key"], draft["text"])
            state.pop("draft")
            await show(msg, uid, "✓ Answer saved")
            return
        if action == "retry":
            state["draft"] = dict(key=draft["key"], edit=False)
            await msg.reply_text("Send a new voice note or text answer. /cancel exits.")
            return
        state.pop("draft", None)
        await msg.reply_text("Draft cancelled.")
        return
    elif action == "resume" or not data:
        if data and draft.get("key") == data["key"]:
            kind = "correction" if draft["edit"] else "answer"
            await show(
                msg, uid, f"Your {kind} is still open. Send a replacement or /cancel to exit."
            )
            return
    elif key and key != data["key"]:
        raise study.Stale("This question changed. Send /resume.")
    elif action in ("export", "notes"):
        await send_sheet(msg, data)
        return
    elif action == "forget" or action.startswith("remember-"):
        strategy = "" if action == "forget" else action.removeprefix("remember-")
        study.prefer(uid, key, strategy)
        await msg.reply_text(
            "I’ll suggest that first next time." if strategy else "Preference cleared."
        )
        return
    elif data["next"]:
        if action in ("answer", "edit"):
            state["draft"] = dict(key=data["key"], edit=action == "edit")
            kind = "corrected question" if action == "edit" else "answer"
            await msg.reply_text(
                f"{data['next']}\n\nSend the {kind} by voice or text. /cancel exits."
            )
            return
        if action in ("25", "45"):
            sid = state.get("last_session_id")
            if (
                sid
                and state.get("last_sheet_id") == data["id"]
                and state.get("last_minutes") == int(action)
                and context.job_queue
                and context.job_queue.get_jobs_by_name(f"focus-{sid}")
            ):
                await show(msg, uid, "Your sprint is already running. Use /stop to end it.")
                return
            info = await context.bot_data["begin"](
                context, uid, data["title"], int(action), "study", sheet=data
            )
            await open_dashboard(context)
            await show(msg, uid, info["result"] + "\n" + data["greeting"])
            await speak(context, uid, data["greeting"])
            return
        if action in ("stuck", "rescue", *study.RESCUE):
            await rescue(msg, context, data, "rescue" if action == "stuck" else action)
            return
    state.pop("draft", None)
    await show(msg, uid)
