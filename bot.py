"""Voice-to-Action Laptop Focus Agent (Telegram bot, single allowed user)."""

import asyncio
import json
import os
import re
import tempfile

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from sarvamai import SarvamAI

import actions
import sarvam_suite as suite

load_dotenv()

SARVAM_API_KEY = os.getenv("SARVAM_API_KEY")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
ALLOWED_USER_ID = int(os.getenv("ALLOWED_USER_ID", "0"))

# Sarvam-M (24B) is the model the project was built for.
# Sarvam has deprecated it; change this to "sarvam-105b" if calls fail.
CHAT_MODEL = "sarvam-105b"
STT_MODEL = "saaras:v4"
CHECKIN_LANG = "te-IN"
TRANSLATE_TARGET = "te-IN"

_client = None


def get_client() -> SarvamAI:
    """Create the Sarvam client on first use, so imports work without a key."""
    global _client
    if _client is None:
        _client = SarvamAI(api_subscription_key=SARVAM_API_KEY)
    return _client


SYSTEM_PROMPT = """You are the brain of a Voice-to-Action Laptop Focus Agent.
The user speaks or types a short command in English, Hindi, Telugu, or a code-mix.

You MUST answer with one JSON object only. No markdown, no code fences, no extra text.
The JSON object has exactly these keys:
- "action": one of "start_focus", "close_tab", "open_folder", "chat"
- "task_name": string, the study or work task. Use "" if not needed.
- "minutes": integer, focus duration in minutes. Default 25 if not given.
- "reply": a short, motivating reply in the same language or code-mix as the user.

Triage hint (from a fast classifier) may be one of:
URGENT_TASK, DISTRACTION_EXCUSE, STUDY_QUERY, or UNKNOWN.
Use it to pick the action:
- URGENT_TASK -> usually "start_focus".
- DISTRACTION_EXCUSE -> "chat", and gently push the user back to work.
- STUDY_QUERY -> "chat", and answer or offer a focus block.

Other rules:
- "start focus on <task> for <n> minutes" -> action "start_focus".
- "close this tab" or "band karo tab" -> action "close_tab".
- "open my study folder" -> action "open_folder".
- Anything else -> action "chat" with "task_name" "" and "minutes" 25.

Example:
{"action": "start_focus", "task_name": "Maths revision", "minutes": 30, "reply": "Chalo, 30 minutes deep focus. Phone door."}
"""


def is_allowed(update: Update) -> bool:
    """Return True only for the one allowed Telegram user."""
    user = update.effective_user
    return user is not None and user.id == ALLOWED_USER_ID


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_allowed(update):
        return
    await update.message.reply_text(
        "Namaste! I am your Voice-to-Action Laptop Focus Agent.\n\n"
        "Text or voice commands:\n"
        "- \"Focus on physics for 30 minutes\" - VS Code opens, Discord and Steam close, "
        "and I send a voice check-in.\n"
        "- \"Close this tab\" - the active browser tab closes.\n"
        "- \"Open my study folder\" - Documents opens in Explorer.\n\n"
        "Extra tools:\n"
        "/translate <text> - translate to Telugu\n"
        "/autotranslate - toggle automatic translation of replies\n"
        "/dictate - toggle dictate mode: voice notes become Markdown notes\n"
        "/podcast <topic> - get a short audio study briefing\n"
        "Send a PDF or photo of an assignment - I read it and offer a focus session.\n\n"
        "Caption a voice note with #dictate to save it as a note once."
    )


def extract_json(text: str) -> dict:
    """Parse a JSON object from model output. Raise ValueError if impossible."""
    cleaned = text.strip()
    # Remove markdown code fences if the model adds them.
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)

    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        start_idx = cleaned.find("{")
        end_idx = cleaned.rfind("}")
        if start_idx == -1 or end_idx == -1 or end_idx <= start_idx:
            raise ValueError("No JSON object in model output")
        data = json.loads(cleaned[start_idx : end_idx + 1])

    if not isinstance(data, dict):
        raise ValueError("Model output is not a JSON object")
    return data


def normalize_plan(data: dict) -> dict:
    """Force the plan into the allowlisted shape."""
    action = data.get("action", "chat")
    if action not in {"start_focus", "close_tab", "open_folder", "chat"}:
        action = "chat"

    task_name = data.get("task_name", "")
    if not isinstance(task_name, str):
        task_name = str(task_name)

    minutes = data.get("minutes", 25)
    try:
        minutes = int(minutes)
    except (TypeError, ValueError):
        minutes = 25

    reply = data.get("reply", "Chalo, focus time!")
    if not isinstance(reply, str) or not reply.strip():
        reply = "Chalo, focus time!"

    return {
        "action": action,
        "task_name": task_name.strip(),
        "minutes": minutes,
        "reply": reply.strip(),
    }


async def triage_text(user_text: str) -> str:
    """Run the fast Prism triage first. Return UNKNOWN if it fails."""
    try:
        return await asyncio.to_thread(suite.fast_triage_prism, user_text)
    except Exception:
        return "UNKNOWN"


async def ask_sarvam(user_text: str, triage_label: str = "UNKNOWN") -> dict:
    """Send the text and the triage hint to Sarvam chat and return the plan."""
    payload = f"Triage hint: {triage_label}\nUser message: {user_text}"
    response = await asyncio.to_thread(
        get_client().chat.completions,
        model=CHAT_MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": payload},
        ],
        temperature=0.2,
    )
    content = response.choices[0].message.content
    return normalize_plan(extract_json(content))


def run_action(plan: dict) -> str:
    """Call the matching allowlisted function in actions.py."""
    action = plan["action"]
    if action == "start_focus":
        task = plan["task_name"] or "study"
        return actions.start_focus_mode(task, plan["minutes"])
    if action == "close_tab":
        return actions.close_distraction_tab()
    if action == "open_folder":
        return actions.open_study_folder()
    return ""


async def send_voice_note(message, wav_path: str, caption: str) -> None:
    """Send a .wav as a voice note. Fall back to audio if Telegram refuses it."""
    try:
        with open(wav_path, "rb") as audio:
            await message.reply_voice(voice=audio, caption=caption[:950])
        return
    except Exception:
        pass

    try:
        with open(wav_path, "rb") as audio:
            await message.reply_audio(audio=audio, caption=caption[:950])
    except Exception:
        await message.reply_text(caption[:950])


async def run_focus(update: Update, task: str, minutes: int, plan_reply: str) -> None:
    """Start focus mode, then send a text and a voice check-in."""
    result = await asyncio.to_thread(actions.start_focus_mode, task, minutes)
    lines = [plan_reply, result]
    await update.effective_message.reply_text("\n\n".join(lines))

    checkin = (
        f"Chalo {task}! {minutes} minutes focus. Phone pakkana pettu, "
        f"notifications off. Nuvvu cheyagalavu!"
    )
    try:
        audio_path = await asyncio.to_thread(
            suite.speak_checkin_bulbul, checkin, CHECKIN_LANG
        )
        await send_voice_note(
            update.effective_message,
            audio_path,
            f"Voice check-in: {task}, {minutes} min",
        )
    except Exception:
        # The text message already went out, so a failed check-in is not fatal.
        pass


async def reply_with_plan(update: Update, plan: dict) -> None:
    """Run the plan and reply. Also send a voice check-in for focus."""
    if plan["action"] == "start_focus":
        await run_focus(
            update,
            plan["task_name"] or "study",
            plan["minutes"],
            plan["reply"],
        )
        return

    result = await asyncio.to_thread(run_action, plan)
    lines = [plan["reply"]]
    if result:
        lines.append(result)

    if update.effective_message:
        await update.effective_message.reply_text("\n\n".join(lines))


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_allowed(update):
        return

    user_text = (update.message.text or "").strip()
    if not user_text:
        return

    label = await triage_text(user_text)

    try:
        plan = await ask_sarvam(user_text, label)
    except Exception:
        await update.message.reply_text(
            "Sorry, I could not read that. Please try again."
        )
        return

    if plan["action"] == "start_focus":
        await run_focus(
            update, plan["task_name"] or "study", plan["minutes"], plan["reply"]
        )
    else:
        result = await asyncio.to_thread(run_action, plan)
        lines = [plan["reply"]]
        if result:
            lines.append(result)
        await update.message.reply_text("\n\n".join(lines))

    if context.user_data.get("autotranslate"):
        try:
            translated = await asyncio.to_thread(
                suite.translate_task_mayura,
                user_text,
                "en-IN",
                TRANSLATE_TARGET,
            )
            await update.message.reply_text(f"Translation: {translated}")
        except Exception:
            await update.message.reply_text("Translation failed just now.")


def _voice_caption(update: Update) -> str:
    return (update.message.caption or "").strip()


async def handle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_allowed(update):
        return

    voice = update.message.voice
    if voice is None:
        return

    caption = _voice_caption(update)
    dictate_once = "#dictate" in caption.lower()
    dictate_mode = bool(context.user_data.get("dictate"))

    tmp_path = None
    try:
        telegram_file = await voice.get_file()
        with tempfile.NamedTemporaryFile(suffix=".ogg", delete=False) as tmp:
            tmp_path = tmp.name
        await telegram_file.download_to_drive(tmp_path)

        if dictate_mode or dictate_once:
            title = caption.replace("#dictate", "").strip() or "StudyNote"
            note_path = await asyncio.to_thread(
                suite.dictate_study_note, tmp_path, title
            )
            await update.message.reply_text(f"Note saved:\n{note_path}")
            return

        with open(tmp_path, "rb") as audio_file:
            transcript_response = await asyncio.to_thread(
                get_client().speech_to_text.transcribe,
                file=audio_file,
                model=STT_MODEL,
                mode="transcribe",
            )

        transcript = (transcript_response.transcript or "").strip()
        if not transcript:
            await update.message.reply_text(
                "I could not hear any words. Please send it again."
            )
            return

        await update.message.reply_text(f"Heard: {transcript}")

        label = await triage_text(transcript)
        plan = await ask_sarvam(transcript, label)
        await reply_with_plan(update, plan)
    except Exception:
        await update.message.reply_text(
            "Sorry, I could not process that voice note. Please try again."
        )
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)


async def translate_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_allowed(update):
        return

    text = " ".join(context.args or []).strip()
    if not text and update.message.reply_to_message:
        text = (update.message.reply_to_message.text or "").strip()

    if not text:
        await update.message.reply_text("Use it like this: /translate Your text here")
        return

    await update.message.reply_text("Translating...")
    try:
        translated = await asyncio.to_thread(
            suite.translate_task_mayura, text, "en-IN", TRANSLATE_TARGET
        )
    except Exception:
        await update.message.reply_text("Translation failed. Please try again.")
        return

    await update.message.reply_text(f"Translation ({TRANSLATE_TARGET}):\n{translated}")


async def autotranslate_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    if not is_allowed(update):
        return

    context.user_data["autotranslate"] = not context.user_data.get("autotranslate")
    state = "on" if context.user_data["autotranslate"] else "off"
    await update.message.reply_text(
        f"Automatic translation is {state}. Target language: {TRANSLATE_TARGET}."
    )


async def dictate_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_allowed(update):
        return

    context.user_data["dictate"] = not context.user_data.get("dictate")
    if context.user_data["dictate"]:
        await update.message.reply_text(
            "Dictate mode is on. Send a voice note. I will save it as a "
            "Markdown note in Documents\\SankalpNotes. Send /dictate again to stop."
        )
    else:
        await update.message.reply_text("Dictate mode is off.")


async def podcast_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_allowed(update):
        return

    topic = " ".join(context.args or []).strip()
    if not topic and update.message.reply_to_message:
        topic = (update.message.reply_to_message.text or "").strip()

    if not topic:
        await update.message.reply_text(
            "Use it like this: /podcast Photosynthesis for class 10"
        )
        return

    await update.message.reply_text("Making your audio briefing. This takes a moment...")
    try:
        audio_path = await asyncio.to_thread(
            suite.generate_study_podcast_script, topic
        )
    except Exception:
        await update.message.reply_text("The podcast could not be made. Please try again.")
        return

    try:
        with open(audio_path, "rb") as audio:
            await update.message.reply_audio(
                audio=audio, caption=f"Study briefing: {topic[:200]}"
            )
    except Exception:
        await update.message.reply_text(f"Audio is ready here:\n{audio_path}")


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Read an assignment PDF or photo, then offer a focus session."""
    if not is_allowed(update):
        return

    message = update.message
    tmp_path = None
    try:
        if message.document:
            doc = message.document
            ext = os.path.splitext(doc.file_name or "")[1].lower() or ".pdf"
            telegram_file = await doc.get_file()
        elif message.photo:
            ext = ".jpg"
            telegram_file = await message.photo[-1].get_file()
        else:
            return

        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
            tmp_path = tmp.name
        await telegram_file.download_to_drive(tmp_path)

        await message.reply_text("Reading the document...")
        summary = await asyncio.to_thread(suite.parse_assignment_doc, tmp_path)

        task = _task_from_summary(summary)
        context.user_data["pending_task"] = task

        await message.reply_text(summary[:3900])
        keyboard = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("Focus 25 min", callback_data="focus:25"),
                    InlineKeyboardButton("Focus 45 min", callback_data="focus:45"),
                ],
                [InlineKeyboardButton("Not now", callback_data="focus:no")],
            ]
        )
        await message.reply_text(
            f"Start a focus session for \"{task}\"?",
            reply_markup=keyboard,
        )
    except Exception:
        await message.reply_text(
            "Sorry, I could not read that document. Please send a clear PDF or photo."
        )
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)


def _task_from_summary(summary: str) -> str:
    """Pick a short task name from the first useful line of the summary."""
    for line in summary.splitlines():
        clean = line.strip(" #*-0123456789.").strip()
        if len(clean) >= 3:
            return clean[:60]
    return "assignment"


async def focus_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle the focus buttons that follow a document summary."""
    query = update.callback_query
    if not is_allowed(update):
        if query:
            await query.answer()
        return

    await query.answer()
    data = query.data or ""

    if data == "focus:no":
        await query.edit_message_text("Ok. No focus session now.")
        return

    try:
        minutes = int(data.split(":", 1)[1])
    except (IndexError, ValueError):
        minutes = 25

    task = context.user_data.get("pending_task", "assignment")
    result = actions.start_focus_mode(task, minutes)
    await query.edit_message_text(f"Focus mode: {task}, {minutes} min.\n\n{result}")

    checkin = (
        f"Chalo {task}! {minutes} minutes focus. Phone pakkana pettu, "
        f"notifications off. Nuvvu cheyagalavu!"
    )
    try:
        audio_path = await asyncio.to_thread(
            suite.speak_checkin_bulbul, checkin, CHECKIN_LANG
        )
        await send_voice_note(query.message, audio_path, f"Check-in: {task}")
    except Exception:
        pass


def main() -> None:
    if not SARVAM_API_KEY or not TELEGRAM_BOT_TOKEN or not ALLOWED_USER_ID:
        raise SystemExit(
            "Missing settings. Copy .env.example to .env and fill in the values."
        )

    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("translate", translate_command))
    app.add_handler(CommandHandler("autotranslate", autotranslate_command))
    app.add_handler(CommandHandler("dictate", dictate_command))
    app.add_handler(CommandHandler("podcast", podcast_command))
    app.add_handler(CallbackQueryHandler(focus_callback, pattern=r"^focus:"))
    app.add_handler(MessageHandler(filters.VOICE, handle_voice))
    app.add_handler(
        MessageHandler(filters.Document.ALL | filters.PHOTO, handle_document)
    )
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
