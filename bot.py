"""Voice-to-Action Laptop Focus Agent (Telegram bot, single allowed user)."""

import asyncio
import json
import logging
import os
import re
import tempfile
import wave
from datetime import datetime, time, timedelta

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    TypeHandler,
    filters,
)

from sarvamai import SarvamAI

import actions
import db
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

# Distraction watcher settings.
NUDGE_AFTER_SECONDS = max(5, int(os.getenv("NUDGE_AFTER_SECONDS", "30") or 30))
NUDGE_COOLDOWN_SECONDS = 120
WATCH_INTERVAL_SECONDS = 5
DISTRACTION_SITES = ("YouTube", "Instagram", "Netflix")

# session_id -> asyncio.Task of the running watcher
WATCHERS = {}

_client = None

logger = logging.getLogger("sankalp")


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
- "workspace_type": "coding" or "study". Use "coding" for code work
  (Python, C, Java, DSA, git, a project). Use "study" for Physics, Math,
  Chemistry, theory, exams, notes, or any other subject.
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

Example (study subject):
{"action": "start_focus", "task_name": "Physics chapter 5 revision", "minutes": 30, "workspace_type": "study", "reply": "Chalo, 30 minutes deep focus. Phone door."}
Example (coding task):
{"action": "start_focus", "task_name": "Python DSA practice", "minutes": 45, "workspace_type": "coding", "reply": "Chalo, VS Code ready. Let us code."}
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
        "/help - quick action menu with buttons\n"
        "/translate <text> - translate to Telugu\n"
        "/autotranslate - toggle automatic translation of replies\n"
        "/dictate - toggle dictate mode: voice notes become Markdown notes\n"
        "/podcast <topic> - get a short audio study briefing\n"
        "/stats - today's focus minutes, completed sessions, and deadlines\n"
        "/stop - end the running session and get its report\n"
        "/call - start a voice call with the focus coach\n"
        "/endcall - stop the voice call\n"
        "Send a PDF or photo of an assignment - I read it, save the deadlines, "
        "and offer a focus session.\n\n"
        "Tap /help for a quick menu of buttons.\n"
        "Caption a voice note with #dictate to save it as a note once.",
        reply_markup=main_menu_keyboard(),
    )


def main_menu_keyboard() -> InlineKeyboardMarkup:
    """One-tap menu so anyone testing the bot can try each feature."""
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🚀 25m Focus Sprint", callback_data="menu:focus")],
            [
                InlineKeyboardButton("📞 Voice Call", callback_data="menu:call"),
                InlineKeyboardButton("📊 Today's Stats", callback_data="menu:stats"),
            ],
            [InlineKeyboardButton("🎙️ Dictate Note", callback_data="menu:dictate")],
            [InlineKeyboardButton("⏹ Stop Session", callback_data="menu:stop")],
        ]
    )


MENU_TEXT = (
    "Quick actions - tap one:\n"
    "🚀 25m Focus Sprint - pause media, clear the desktop, open VS Code\n"
    "📞 Voice Call - talk to the focus coach\n"
    "📊 Today's Stats - focus minutes and saved deadlines\n"
    "🎙️ Dictate Note - turn your next voice note into a note\n"
    "⏹ Stop Session - end the session and see the report"
)


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show the inline button menu."""
    if not is_allowed(update):
        return
    await update.message.reply_text(MENU_TEXT, reply_markup=main_menu_keyboard())


def extract_json(text) -> dict:
    """Parse a JSON object from model output. Raise ValueError if impossible."""
    # Sarvam-105B sometimes returns no text at all.
    cleaned = text.strip() if isinstance(text, str) else ""
    if not cleaned:
        raise ValueError("Model returned no text")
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

    workspace_type = str(data.get("workspace_type", "auto")).strip().lower()
    if workspace_type not in {"coding", "study"}:
        workspace_type = "auto"

    return {
        "action": action,
        "task_name": task_name.strip(),
        "minutes": minutes,
        "workspace_type": workspace_type,
        "reply": reply.strip(),
    }


async def triage_text(user_text: str) -> str:
    """Run the fast Prism triage first. Return UNKNOWN if it fails."""
    try:
        return await asyncio.to_thread(suite.fast_triage_prism, user_text)
    except Exception:
        return "UNKNOWN"


async def ask_sarvam(user_text: str, triage_label: str = "UNKNOWN") -> dict:
    """Send the text and the triage hint to Sarvam chat and return the plan.

    The call is tried twice, because Sarvam-105B sometimes sends back an empty
    answer or a network error. A clear error is raised if both tries fail.
    """
    payload = f"Triage hint: {triage_label}\nUser message: {user_text}"
    last_error = None
    for attempt in range(2):
        try:
            response = await asyncio.to_thread(
                get_client().chat.completions,
                model=CHAT_MODEL,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": payload},
                ],
                temperature=0.2,
                max_tokens=600,
                # Thinking mode fills max_tokens and leaves the JSON empty.
                reasoning_effort=None,
            )
            choices = getattr(response, "choices", None) or []
            if not choices:
                raise ValueError("Sarvam chat returned no choices")
            content = getattr(choices[0].message, "content", None)
            return normalize_plan(extract_json(content))
        except Exception as exc:
            last_error = exc
            if attempt == 0:
                await asyncio.sleep(1)
    raise RuntimeError(f"Sarvam chat failed: {last_error}") from last_error


def fallback_plan(user_text: str) -> dict:
    """Build a safe plan without the model, so a voice command still works."""
    text = " ".join((user_text or "").split())
    lower = text.lower()

    if "tab" in lower and ("close" in lower or "band" in lower):
        return {
            "action": "close_tab",
            "task_name": "",
            "minutes": 25,
            "reply": "Closing the active tab.",
        }
    if "folder" in lower and "open" in lower:
        return {
            "action": "open_folder",
            "task_name": "",
            "minutes": 25,
            "reply": "Opening your study folder.",
        }

    minutes = 25
    match = re.search(r"(\d{1,3})\s*(?:min\b|mins\b|minute)", lower)
    if match:
        minutes = max(1, min(180, int(match.group(1))))

    # Take the task after "on" first, then after "for" or "about".
    match = re.search(r"\bon\s+(.+)$", text, re.IGNORECASE)
    if match is None:
        match = re.search(r"\b(?:for|about)\s+(.+)$", text, re.IGNORECASE)
    task = match.group(1) if match else text
    task = re.sub(r"\b\d{1,3}\s*(?:min|mins|minute|minutes)\b", " ", task, flags=re.IGNORECASE)
    task = re.sub(
        r"\b(?:please|lock me|lock|start|focus|on|for|me|my)\b", " ", task, flags=re.IGNORECASE
    )
    task = " ".join(task.split()).strip(" .,!-:")
    if not task:
        task = "study"

    return {
        "action": "start_focus",
        "task_name": task[:60],
        "minutes": minutes,
        "reply": f"Chalo, {minutes} minutes deep focus on {task}.",
    }


async def plan_for_text(user_text: str) -> dict:
    """Ask Sarvam for a plan. Use a local rule if the model fails."""
    label = await triage_text(user_text)
    try:
        return await ask_sarvam(user_text, label)
    except Exception:
        logger.exception("Sarvam plan failed, using the local plan")
        return fallback_plan(user_text)


def run_action(plan: dict) -> str:
    """Call the matching allowlisted function in actions.py."""
    action = plan["action"]
    if action == "start_focus":
        task = plan["task_name"] or "study"
        return actions.start_focus_mode(
            task, plan["minutes"], plan.get("workspace_type", "auto")
        )
    if action == "close_tab":
        return actions.close_distraction_tab()
    if action == "open_folder":
        return actions.open_study_folder()
    return ""


def voice_seconds(wav_path: str):
    """Return the length of a .wav file in seconds, or None.

    Telegram shows 0:00 for a .wav voice note without a length, so the length
    is sent with the file.
    """
    try:
        with wave.open(wav_path, "rb") as wav_file:
            rate = wav_file.getframerate() or 1
            return max(1, round(wav_file.getnframes() / rate))
    except Exception:
        return None


async def send_voice_note(bot, chat_id: int, wav_path: str, caption: str) -> None:
    """Send a .wav as a voice note. Fall back to audio, then to text."""
    duration = voice_seconds(wav_path)
    try:
        with open(wav_path, "rb") as audio:
            await bot.send_voice(
                chat_id=chat_id, voice=audio, caption=caption[:950], duration=duration
            )
        return
    except Exception:
        pass

    try:
        with open(wav_path, "rb") as audio:
            await bot.send_audio(chat_id=chat_id, audio=audio, caption=caption[:950])
    except Exception:
        await bot.send_message(chat_id=chat_id, text=caption[:950])


def checkin_text(task: str, minutes: int) -> str:
    """Short Telugu and English check-in line for a starting session."""
    return (
        f"Chalo {task}! {minutes} minutes focus. Phone pakkana pettu, "
        f"notifications off. Nuvvu cheyagalavu!"
    )


async def send_checkin_voice(bot, chat_id: int, task: str, minutes: int, caption: str) -> None:
    """Speak a short check-in and send it as a voice note."""
    try:
        audio_path = await asyncio.to_thread(
            suite.speak_checkin_bulbul, checkin_text(task, minutes), CHECKIN_LANG
        )
    except Exception:
        return
    await send_voice_note(bot, chat_id, audio_path, caption)


async def send_coach_greeting(bot, chat_id: int) -> None:
    """Speak the call greeting, or send it as text when Bulbul fails."""
    try:
        audio_path = await asyncio.to_thread(
            suite.speak_checkin_bulbul, CALL_GREETING, CHECKIN_LANG
        )
    except Exception:
        await bot.send_message(chat_id=chat_id, text=CALL_GREETING)
        return
    await send_voice_note(bot, chat_id, audio_path, "Focus coach")


async def send_micro_starters(
    context, chat_id: int, task: str, detail: str = "", steps: list = None
) -> None:
    """Send three 5-minute starter steps, then a Bulbul voice tip."""
    if steps is None:
        try:
            steps = await asyncio.to_thread(suite.generate_micro_starters, task, detail)
        except Exception:
            logger.exception("Micro starter steps failed")
            return

    if not steps:
        return

    lines = [f"5-minute starters for \"{task}\":"]
    lines += [f"{index}. {step}" for index, step in enumerate(steps, 1)]
    try:
        await context.bot.send_message(chat_id=chat_id, text="\n".join(lines))
    except Exception:
        logger.exception("Micro starter message failed")

    spoken = suite.starter_tip_text(task, steps[0])
    try:
        audio_path = await asyncio.to_thread(
            suite.speak_checkin_bulbul, spoken, CHECKIN_LANG
        )
        await send_voice_note(
            context.bot, chat_id, audio_path, f"Starter tip: {task[:60]}"
        )
    except Exception:
        # The written steps already went out.
        pass


def report_text(report: dict) -> str:
    """Short session report: planned minutes, distracted minutes, nudges."""
    planned = report["planned_minutes"]
    distracted = report["distracted_seconds"] / 60
    return (
        f"Session report: \"{report['task_name']}\"\n"
        f"- Planned: {planned} minutes\n"
        f"- Distracted: {distracted:.1f} minutes\n"
        f"- Nudges: {report['nudges']}"
    )


def report_spoken(report: dict) -> str:
    """Telugu-English voice line for the session report."""
    planned = report["planned_minutes"]
    distracted = report["distracted_seconds"] / 60
    return (
        f"Session aipoindi! Planned {planned} minutes. "
        f"Distracted {distracted:.1f} minutes. {report['nudges']} nudges vachayi. "
        f"Nuvvu cheyagalavu!"
    )


async def end_session(context, chat_id: int, session_id: int, opening: str) -> dict:
    """Stop the watcher and the timer, mark the session done, send the report."""
    cancel_watcher(session_id)
    if context.job_queue is not None:
        for job in context.job_queue.get_jobs_by_name(f"focus-{session_id}"):
            job.schedule_removal()
    await asyncio.to_thread(db.complete_session, session_id)
    report = await asyncio.to_thread(db.get_session_report, session_id)

    try:
        await context.bot.send_message(
            chat_id=chat_id, text=f"{opening}\n\n{report_text(report)}"
        )
    except Exception:
        logger.exception("Session report text failed")

    try:
        audio_path = await asyncio.to_thread(
            suite.speak_checkin_bulbul, report_spoken(report), CHECKIN_LANG
        )
        await send_voice_note(context.bot, chat_id, audio_path, "Session report")
    except Exception:
        # The written report already went out.
        pass

    return report


def distraction_site(window_title: str) -> str:
    """Return the site name in a window title, or "" when it is clean."""
    lower = (window_title or "").lower()
    for site in DISTRACTION_SITES:
        if site.lower() in lower:
            return site
    return ""


def cancel_watcher(session_id) -> None:
    """Stop the watcher of one session, if it is running."""
    if session_id is None:
        return
    task = WATCHERS.pop(session_id, None)
    if task is not None and not task.done():
        task.cancel()


async def send_distraction_nudge(bot, chat_id: int, site: str, task_name: str) -> None:
    """Send a short text and a Telugu-English Bulbul voice nudge."""
    text = (
        f"{site} open undi. Ippude close chey.\n"
        f"{task_name} meeda focus chey. Nuvvu cheyagalavu!"
    )
    try:
        await bot.send_message(chat_id=chat_id, text=text)
    except Exception:
        logger.exception("Distraction text nudge failed")

    spoken = (
        f"Ey! {site} open undi. Ippude close chey. "
        f"{task_name} meeda focus chey. Nuvvu cheyagalavu!"
    )
    try:
        audio_path = await asyncio.to_thread(
            suite.speak_checkin_bulbul, spoken, CHECKIN_LANG
        )
        await send_voice_note(bot, chat_id, audio_path, f"Focus nudge: {site}")
    except Exception:
        # The text nudge already went out.
        pass


async def distraction_watch(context, chat_id: int, task_name: str, session_id: int) -> None:
    """Check the window in front every 5 seconds during one session.

    Only the site name and the time are saved. The window title stays local.
    """
    loop = asyncio.get_running_loop()
    last_check = loop.time()
    continuous = 0.0
    distracted = 0.0
    nudges = 0
    last_nudge = None
    try:
        while True:
            await asyncio.sleep(WATCH_INTERVAL_SECONDS)
            now = loop.time()
            elapsed = max(0.0, now - last_check)
            last_check = now

            title = await asyncio.to_thread(actions.active_window_title)
            site = distraction_site(title)
            if site:
                distracted += elapsed
                continuous += elapsed
                can_nudge = continuous >= NUDGE_AFTER_SECONDS
                ready = last_nudge is None or (now - last_nudge) >= NUDGE_COOLDOWN_SECONDS
                if can_nudge and ready:
                    last_nudge = now
                    nudges += 1
                    await asyncio.to_thread(db.log_distraction, session_id, site)
                    await send_distraction_nudge(context.bot, chat_id, site, task_name)
            else:
                continuous = 0.0

            await asyncio.to_thread(
                db.set_session_stats, session_id, int(distracted), nudges
            )
    except asyncio.CancelledError:
        await asyncio.to_thread(
            db.set_session_stats, session_id, int(distracted), nudges
        )
        raise
    except Exception:
        logger.exception("Distraction watcher stopped")


def start_watcher(context, chat_id: int, task_name: str, session_id: int) -> None:
    """Start the distraction watcher for one session."""
    cancel_watcher(session_id)
    try:
        WATCHERS[session_id] = context.application.create_task(
            distraction_watch(context, chat_id, task_name, session_id)
        )
    except Exception:
        logger.exception("Distraction watcher could not start")


def stats_text(stats: dict) -> str:
    """One short text block for the stats command and the menu button."""
    return (
        "Today so far:\n"
        f"- Focus minutes: {stats['focus_minutes']}\n"
        f"- Completed sessions: {stats['sessions_completed']}\n"
        f"- Saved deadlines: {stats['active_deadlines']}"
    )


def schedule_checkin(
    context,
    chat_id: int,
    task: str,
    minutes: int,
    session_id: int,
    workspace_type: str = "auto",
):
    """Schedule the end-of-session timer. Return the job, or None."""
    if context.job_queue is None:
        return None
    return context.job_queue.run_once(
        focus_timer_job,
        when=timedelta(minutes=minutes),
        chat_id=chat_id,
        name=f"focus-{session_id}",
        data={
            "task": task,
            "minutes": minutes,
            "session_id": session_id,
            "workspace_type": workspace_type,
        },
    )


async def begin_focus(
    context, chat_id: int, task: str, minutes: int, workspace_type: str = "auto"
) -> dict:
    """Start focus mode, save the session, and schedule the timer.

    The starter steps are made first, so the study scratchpad can hold them.
    """
    kind = (workspace_type or "auto").strip().lower()
    if kind not in ("coding", "study"):
        kind = actions.detect_workspace_type(task)

    try:
        steps = await asyncio.to_thread(suite.generate_micro_starters, task)
    except Exception:
        logger.exception("Micro starter steps failed")
        steps = []
    starter_content = "\n".join(
        f"{index}. {step}" for index, step in enumerate(steps or [], 1)
    )

    result = await asyncio.to_thread(
        actions.start_focus_mode, task, minutes, kind, starter_content
    )
    session_id = await asyncio.to_thread(db.log_focus_session, task, minutes)
    cancel_watcher(context.user_data.get("last_session_id"))
    job = schedule_checkin(context, chat_id, task, minutes, session_id, kind)
    start_watcher(context, chat_id, task, session_id)

    context.user_data["last_task"] = task
    context.user_data["last_minutes"] = minutes
    context.user_data["last_workspace"] = kind
    context.user_data["last_session_id"] = session_id

    return {
        "result": result,
        "session_id": session_id,
        "timer_set": job is not None,
        "steps": steps,
        "workspace_type": kind,
    }


async def focus_timer_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Timer callback: ask if the task is done, by text and by voice."""
    job = context.job
    data = (job.data if job else None) or {}
    task = data.get("task", "study")
    minutes = data.get("minutes", 25)
    workspace_type = data.get("workspace_type", "auto")
    chat_id = job.chat_id if job else None
    cancel_watcher(data.get("session_id"))

    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Done", callback_data="timer:done"),
                InlineKeyboardButton("10 more min", callback_data="timer:10"),
            ]
        ]
    )
    report = await asyncio.to_thread(db.get_session_report, data.get("session_id"))
    report_line = report_text(report) if report["planned_minutes"] else ""
    text = (
        f"Time up! {minutes} minutes on \"{task}\" are done.\n\n"
        f"{report_line}\n\n"
        "Did you finish it? Nuvvu task finish chesava?\n"
        "Press Done when it is finished."
    ).strip()
    try:
        await context.bot.send_message(chat_id=chat_id, text=text, reply_markup=keyboard)
    except Exception:
        pass

    spoken = (
        f"Time up! {minutes} minutes ayipoyayi. Did you finish {task}? "
        f"Finished aithe Done nokkandi. Nuvvu cheyagalavu!"
    )
    try:
        audio_path = await asyncio.to_thread(
            suite.speak_checkin_bulbul, spoken, CHECKIN_LANG
        )
        await send_voice_note(context.bot, chat_id, audio_path, f"Time up: {task}")
    except Exception:
        # The text reminder already went out.
        pass


async def run_focus(
    update: Update,
    context,
    task: str,
    minutes: int,
    plan_reply: str,
    workspace_type: str = "auto",
) -> None:
    """Start focus mode, save the session, and send text and voice check-ins."""
    message = update.effective_message
    info = await begin_focus(context, message.chat_id, task, minutes, workspace_type)

    timer_line = (
        f"I will check in after {minutes} minutes."
        if info["timer_set"]
        else "Timer is not available. Please watch the clock."
    )
    lines = [plan_reply, info["result"], timer_line]
    await message.reply_text("\n\n".join(lines))

    # Starter steps come after the plan, so the user reads the plan first.
    await send_micro_starters(context, message.chat_id, task, steps=info["steps"])

    try:
        audio_path = await asyncio.to_thread(
            suite.speak_checkin_bulbul, checkin_text(task, minutes), CHECKIN_LANG
        )
        await send_voice_note(
            context.bot,
            message.chat_id,
            audio_path,
            f"Voice check-in: {task}, {minutes} min",
        )
    except Exception:
        # The text message already went out, so a failed check-in is not fatal.
        pass


async def reply_with_plan(update: Update, context, plan: dict) -> None:
    """Run the plan and reply. Also send a voice check-in for focus."""
    if plan["action"] == "start_focus":
        await run_focus(
            update,
            context,
            plan["task_name"] or "study",
            plan["minutes"],
            plan["reply"],
            plan.get("workspace_type", "auto"),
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

    plan = await plan_for_text(user_text)

    if plan["action"] == "start_focus":
        await run_focus(
            update,
            context,
            plan["task_name"] or "study",
            plan["minutes"],
            plan["reply"],
            plan.get("workspace_type", "auto"),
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

        if context.user_data.get("call"):
            transcript = await asyncio.to_thread(suite.transcribe_audio, tmp_path)
            if not transcript:
                await update.message.reply_text(
                    "I did not hear words. Please send the voice note again."
                )
                return
            await handle_call_turn(update, context, transcript)
            return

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

        plan = await plan_for_text(transcript)
        await reply_with_plan(update, context, plan)
    except Exception:
        logger.exception("Voice note failed")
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

        # Three 5-minute starters from the deadline scan, with a voice tip.
        await send_micro_starters(context, message.chat_id, task, summary[:1200])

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


SUMMARY_LABELS = (
    "deadlines",
    "syllabus topics",
    "topics",
    "action items",
    "tasks",
    "assignments",
)


def _task_from_summary(summary: str) -> str:
    """Pick a short task name from the first useful line of the summary.

    Headings like "Deadlines:" and lines that say "None" are not a task.
    """
    for line in summary.splitlines():
        clean = line.strip().lstrip("#*-0123456789.) ").strip()
        clean = clean.replace("**", "").replace("__", "").strip()
        if not clean:
            continue
        lower = clean.lower().rstrip(":").strip()
        if any(lower == label or lower.startswith(label + ":") for label in SUMMARY_LABELS):
            continue
        if lower.startswith("none"):
            continue
        words = [word for word in clean.split() if any(c.isalpha() for c in word)]
        if len(words) >= 2:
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
    info = await begin_focus(context, query.message.chat_id, task, minutes)
    await query.edit_message_text(
        f"Focus mode: {task}, {minutes} min.\n\n{info['result']}\n\n"
        f"I will check in after {minutes} minutes."
    )

    await send_micro_starters(
        context, query.message.chat_id, task, steps=info["steps"]
    )

    try:
        audio_path = await asyncio.to_thread(
            suite.speak_checkin_bulbul, checkin_text(task, minutes), CHECKIN_LANG
        )
        await send_voice_note(
            context.bot, query.message.chat_id, audio_path, f"Check-in: {task}"
        )
    except Exception:
        pass


async def timer_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle the Done and 10-more-minutes buttons from the timer check-in."""
    query = update.callback_query
    if not is_allowed(update):
        if query:
            await query.answer()
        return

    await query.answer()
    data = query.data or ""

    if data == "timer:done":
        context.user_data.pop("last_session_id", None)
        done = await asyncio.to_thread(db.complete_latest_session)
        if done:
            await query.edit_message_text("Session marked done. Great work!")
        else:
            await query.edit_message_text("There is no active session to close.")
        return

    task = context.user_data.get("last_task", "study")
    workspace_type = context.user_data.get("last_workspace", "auto")
    info = await begin_focus(context, query.message.chat_id, task, 10, workspace_type)
    await query.edit_message_text(
        f"10 more minutes on \"{task}\".\n\n{info['result']}"
    )
    await send_micro_starters(
        context, query.message.chat_id, task, steps=info["steps"]
    )


async def stop_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """End the running session, stop its timer and watcher, and send the report."""
    if not is_allowed(update):
        return

    session_id = context.user_data.get("last_session_id")
    if not session_id:
        await update.message.reply_text(
            "No focus session is running. Send a command like "
            "\"focus on physics for 25 minutes\"."
        )
        return

    context.user_data.pop("last_session_id", None)
    await end_session(
        context, update.message.chat_id, session_id, "Session stopped."
    )


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show today's focus minutes, completed sessions, and saved deadlines."""
    if not is_allowed(update):
        return

    stats = await asyncio.to_thread(db.get_today_stats)
    await update.message.reply_text(stats_text(stats))


async def menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Run the action behind one inline menu button."""
    query = update.callback_query
    if not is_allowed(update):
        if query:
            await query.answer()
        return

    await query.answer()
    data = query.data or ""
    chat_id = query.message.chat_id

    if data == "menu:focus":
        task = context.user_data.get("last_task", "study")
        await query.edit_message_text(f"Starting a 25 minute focus sprint on \"{task}\"...")
        info = await begin_focus(context, chat_id, task, 25)
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"{info['result']}\n\nI will check in after 25 minutes.",
        )
        await send_micro_starters(context, chat_id, task, steps=info["steps"])
        await send_checkin_voice(
            context.bot, chat_id, task, 25, f"Focus sprint: {task}"
        )
        return

    if data == "menu:call":
        context.user_data["call"] = True
        context.user_data["call_history"] = []
        await query.edit_message_text(
            "Voice call mode is on. Send a voice note and I will talk back.\n"
            "We will pick one task, then your focus session starts.\n"
            "Send /endcall to stop."
        )
        await send_coach_greeting(context.bot, chat_id)
        return

    if data == "menu:stats":
        stats = await asyncio.to_thread(db.get_today_stats)
        await query.edit_message_text(stats_text(stats))
        return

    if data == "menu:stop":
        session_id = context.user_data.get("last_session_id")
        if not session_id:
            await query.edit_message_text("No focus session is running.")
            return
        context.user_data.pop("last_session_id", None)
        await query.edit_message_text("Session stopped.")
        await end_session(context, chat_id, session_id, "Session stopped.")
        return

    if data == "menu:dictate":
        context.user_data["dictate"] = not context.user_data.get("dictate")
        if context.user_data["dictate"]:
            await query.edit_message_text(
                "Dictate mode is on. Send a voice note. I will save it as a "
                "Markdown note in Documents\\SankalpNotes. Send /dictate or tap "
                "the button again to stop."
            )
        else:
            await query.edit_message_text("Dictate mode is off.")
        return

    await query.edit_message_text(MENU_TEXT, reply_markup=main_menu_keyboard())


CALL_GREETING = (
    "Hello! Focus coach ikkada. Ee roju enti pani cheyali? "
    "Cheppu, manam kalisi start cheddam."
)


async def call_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Start the voice call mode with the focus coach."""
    if not is_allowed(update):
        return

    context.user_data["call"] = True
    context.user_data["call_history"] = []
    await update.message.reply_text(
        "Voice call mode is on. Send voice notes and I will talk back.\n"
        "We will pick one task, then your focus session starts.\n"
        "Send /endcall to stop."
    )

    await send_coach_greeting(context.bot, update.message.chat_id)


async def endcall_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Stop the voice call mode."""
    if not is_allowed(update):
        return

    context.user_data["call"] = False
    context.user_data["call_history"] = []
    await update.message.reply_text("Call ended. Send /call to start again.")


async def handle_call_turn(update: Update, context, transcript: str) -> None:
    """One voice turn of the call mode."""
    history = context.user_data.get("call_history") or []

    try:
        plan = await asyncio.to_thread(suite.call_coach_reply, history, transcript)
    except Exception:
        await update.message.reply_text(
            "The coach could not answer just now. Please try again."
        )
        return

    context.user_data["call_history"] = (
        history
        + [
            {"role": "user", "content": transcript},
            {"role": "assistant", "content": plan["reply"]},
        ]
    )[-12:]

    await update.message.reply_text(f"Heard: {transcript}\n\nCoach: {plan['reply']}")
    try:
        audio_path = await asyncio.to_thread(
            suite.speak_checkin_bulbul, plan["reply"], CHECKIN_LANG
        )
        await send_voice_note(
            context.bot, update.message.chat_id, audio_path, "Focus coach"
        )
    except Exception:
        pass

    if plan["start_focus"]:
        context.user_data["call"] = False
        context.user_data["call_history"] = []
        await run_focus(
            update,
            context,
            plan["task_name"],
            plan["minutes"],
            "Call finished. Let's start your focus session.",
        )


BRIEFING_HOUR = 8


async def morning_briefing(context: ContextTypes.DEFAULT_TYPE) -> None:
    """The 8:00 AM briefing: saved deadlines, yesterday's focus, by voice."""
    chat_id = ALLOWED_USER_ID
    if not chat_id:
        return

    deadlines = []
    stats = {"focus_minutes": 0, "sessions_completed": 0}
    try:
        deadlines = await asyncio.to_thread(db.get_deadlines, 5)
        stats = await asyncio.to_thread(db.get_yesterday_stats)
    except Exception:
        logger.exception("Morning briefing could not read the database")

    lines = ["Good morning! Sankalp focus briefing."]
    if deadlines:
        lines.append("Saved deadlines:")
        for item in deadlines:
            due = f" ({item['due_info']})" if item["due_info"] else ""
            lines.append(f"- {item['title']}{due}")
    else:
        lines.append(
            "No deadlines are saved. Send an assignment PDF and I will save them."
        )
    lines.append(
        f"Yesterday: {stats['focus_minutes']} focus minutes, "
        f"{stats['sessions_completed']} sessions completed."
    )
    lines.append("Today, one voice note starts your focus block.")

    try:
        await context.bot.send_message(chat_id=chat_id, text="\n".join(lines))
    except Exception:
        logger.exception("Morning briefing text failed")
        return

    spoken = "Good morning! Ee roju briefing."
    if deadlines:
        names = ", ".join(item["title"] for item in deadlines[:3])
        spoken += f" Niku {len(deadlines)} deadlines unnayi: {names}."
    else:
        spoken += " Ippati varaku deadline ledu."
    spoken += (
        f" Ninna {stats['focus_minutes']} minutes focus chesav, "
        f"{stats['sessions_completed']} sessions complete ayyayi."
        " Ee roju okka voice note tho start cheddam. Nuvvu cheyagalavu!"
    )
    try:
        audio_path = await asyncio.to_thread(
            suite.speak_checkin_bulbul, spoken, CHECKIN_LANG
        )
        await send_voice_note(context.bot, chat_id, audio_path, "Morning briefing")
    except Exception:
        # The text briefing already went out.
        pass


async def log_update(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log one incoming update, so a live test can be checked in the log."""
    user = update.effective_user
    if update.callback_query is not None:
        detail = f"button {update.callback_query.data}"
    elif update.effective_message is not None:
        detail = (update.effective_message.text or "<no text>")[:60]
    else:
        detail = "other"
    logger.info("Update from %s: %s", getattr(user, "id", None), detail)


def main() -> None:
    if not SARVAM_API_KEY or not TELEGRAM_BOT_TOKEN or not ALLOWED_USER_ID:
        raise SystemExit(
            "Missing settings. Copy .env.example to .env and fill in the values."
        )

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()
    app.add_handler(TypeHandler(Update, log_update), group=-1)
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("translate", translate_command))
    app.add_handler(CommandHandler("autotranslate", autotranslate_command))
    app.add_handler(CommandHandler("dictate", dictate_command))
    app.add_handler(CommandHandler("podcast", podcast_command))
    app.add_handler(CommandHandler("stats", stats_command))
    app.add_handler(CommandHandler("stop", stop_command))
    app.add_handler(CommandHandler("call", call_command))
    app.add_handler(CommandHandler("endcall", endcall_command))
    app.add_handler(CallbackQueryHandler(focus_callback, pattern=r"^focus:"))
    app.add_handler(CallbackQueryHandler(timer_callback, pattern=r"^timer:"))
    app.add_handler(CallbackQueryHandler(menu_callback, pattern=r"^menu:"))
    app.add_handler(MessageHandler(filters.VOICE, handle_voice))
    app.add_handler(
        MessageHandler(filters.Document.ALL | filters.PHOTO, handle_document)
    )
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    if app.job_queue is not None:
        local_tz = datetime.now().astimezone().tzinfo
        app.job_queue.run_daily(
            morning_briefing,
            time=time(hour=BRIEFING_HOUR, minute=0, tzinfo=local_tz),
            chat_id=ALLOWED_USER_ID,
            name="morning-briefing",
        )
        logger.info("Daily briefing scheduled for %02d:00 local time", BRIEFING_HOUR)

    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
