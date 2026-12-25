"""Voice-to-Action Laptop Focus Agent (Telegram bot, single allowed user)."""

import asyncio
import json
import os
import re
import tempfile

from dotenv import load_dotenv
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from sarvamai import SarvamAI

import actions

load_dotenv()

SARVAM_API_KEY = os.getenv("SARVAM_API_KEY")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
ALLOWED_USER_ID = int(os.getenv("ALLOWED_USER_ID", "0"))

# Sarvam-M (24B) is the model the project was built for.
# Sarvam has deprecated it; change this to "sarvam-105b" if calls fail.
CHAT_MODEL = "sarvam-105b"
STT_MODEL = "saaras:v4"

_client = None


def get_client() -> SarvamAI:
    """Create the Sarvam client on first use, so imports work without a key."""
    global _client
    if _client is None:
        _client = SarvamAI(api_subscription_key=SARVAM_API_KEY)
    return _client

SYSTEM_PROMPT = """You are the brain of a Voice-to-Action Laptop Focus Agent.
The user speaks or types a short command in English, Hindi, or a code-mix of both.

You MUST answer with one JSON object only. No markdown, no code fences, no extra text.
The JSON object has exactly these keys:
- "action": one of "start_focus", "close_tab", "open_folder", "chat"
- "task_name": string, the study or work task. Use "" if not needed.
- "minutes": integer, focus duration in minutes. Default 25 if not given.
- "reply": a short, motivating reply in the same language or code-mix as the user.

Rules:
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
        "I can:\n"
        "- Start focus mode: open VS Code, close Discord and Steam, and set a timer.\n"
        "- Close the active browser tab when it distracts you.\n"
        "- Open your study folder in Explorer.\n\n"
        "Send a text message or a voice note, like:\n"
        "\"Focus on physics for 30 minutes\"\n"
        "\"Close this tab\"\n"
        "\"Open my study folder\"\n\n"
        "I will plan the action and give you a short push."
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


async def ask_sarvam(user_text: str) -> dict:
    """Send the text to Sarvam chat completions and return the parsed plan."""
    response = await asyncio.to_thread(
        get_client().chat.completions,
        model=CHAT_MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_text},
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


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_allowed(update):
        return

    user_text = (update.message.text or "").strip()
    if not user_text:
        return

    try:
        plan = await ask_sarvam(user_text)
    except Exception:
        await update.message.reply_text(
            "Sorry, I could not read that. Please try again."
        )
        return

    result = await asyncio.to_thread(run_action, plan)

    lines = [plan["reply"]]
    if result:
        lines.append(result)
    await update.message.reply_text("\n\n".join(lines))


async def handle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_allowed(update):
        return

    voice = update.message.voice
    if voice is None:
        return

    tmp_path = None
    try:
        telegram_file = await voice.get_file()
        with tempfile.NamedTemporaryFile(suffix=".ogg", delete=False) as tmp:
            tmp_path = tmp.name

        await telegram_file.download_to_drive(tmp_path)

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

        plan = await ask_sarvam(transcript)
        result = await asyncio.to_thread(run_action, plan)

        lines = [plan["reply"]]
        if result:
            lines.append(result)
        await update.message.reply_text("\n\n".join(lines))
    except Exception:
        await update.message.reply_text(
            "Sorry, I could not process that voice note. Please try again."
        )
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)


def main() -> None:
    if not SARVAM_API_KEY or not TELEGRAM_BOT_TOKEN or not ALLOWED_USER_ID:
        raise SystemExit(
            "Missing settings. Copy .env.example to .env and fill in the values."
        )

    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.VOICE, handle_voice))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
