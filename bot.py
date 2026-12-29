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
import study
import dashboard
import tutor
import db
import sarvam_suite as suite

load_dotenv()

SARVAM_API_KEY = os.getenv("SARVAM_API_KEY")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
ALLOWED_USER_ID = int(os.getenv("ALLOWED_USER_ID", "0"))

CHAT_MODEL = "sarvam-105b"
STT_MODEL = "saaras:v4"
CHECKIN_LANG = "te-IN"
TRANSLATE_TARGET = "te-IN"

# Distraction watcher settings.
NUDGE_AFTER_SECONDS = max(5, int(os.getenv("NUDGE_AFTER_SECONDS", "30") or 30))
NUDGE_COOLDOWN_SECONDS = 120
WATCH_INTERVAL_SECONDS = 5
CHECKS = {}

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
    return (
        user is not None
        and user.id == ALLOWED_USER_ID
        and update.effective_chat is not None
        and update.effective_chat.id == user.id
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_allowed(update):
        return
    await update.message.reply_text(
        "SankalpFocus · From intention to completion\n\n"
        "Send an assignment PDF or photo, paste questions using /new or try /sample. "
        "Tap Answer, speak or type, review, then save.\n"
        "/resume · continue your current question\n"
        "/library · choose an assignment\n"
        "/notes · download your answers\n"
        "/coach · Anna, Strict or Calm\n"
        "/stuck · help taking the next step\n"
        "/dashboard · open the laptop dashboard\n"
        "/cancel · cancel a draft\n\n"
        "You can also say “Focus on physics for 25 minutes”.\n"
        "Extra tools:\n"
        "/help - quick action menu with buttons\n"
        "/translate <text> - translate to Telugu\n"
        "/autotranslate - toggle automatic translation of replies\n"
        "/dictate - toggle dictate mode: voice notes become Markdown notes\n"
        "/podcast <topic> - get a short audio study briefing\n"
        "/stats - today's planned minutes, completed sessions, and deadlines\n"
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
            [tutor.button("Continue worksheet", "resume"), tutor.button("Try sample", "sample")],
            [tutor.button("Library", "library"), tutor.button("Coach", "coach")],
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
    "🚀 25m Focus Sprint - open your workspace and start the timer\n"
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
    if not isinstance(action, str) or action not in {
        "start_focus",
        "close_tab",
        "open_folder",
        "chat",
    }:
        action = "chat"

    task_name = data.get("task_name", "")
    if not isinstance(task_name, str):
        task_name = str(task_name)

    minutes = data.get("minutes", 25)
    try:
        minutes = int(minutes)
    except (TypeError, ValueError, OverflowError):
        minutes = 25

    reply = data.get("reply", "Chalo, focus time!")
    if not isinstance(reply, str) or not reply.strip():
        reply = "Chalo, focus time!"

    workspace_type = str(data.get("workspace_type", "auto")).strip().lower()
    if workspace_type not in {"coding", "study"}:
        workspace_type = "auto"

    return {
        "action": action,
        "task_name": task_name.strip()[:100],
        "minutes": max(1, min(180, minutes)),
        "workspace_type": workspace_type,
        "reply": reply.strip()[:1800],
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


def command_words(text: str) -> str:
    normalized = " ".join(text.casefold().split()).strip(" .!,?")
    return re.sub(r"^(?:(?:can|could|would) you )?(?:please[, ]+)?", "", normalized)


def explicit_tab_close(text: str) -> bool:
    # Ctrl+W may discard work. A model label alone is insufficient.
    return bool(
        re.fullmatch(
            r"(?:close (?:(?:this|the|my) )?(?:(?:active|current|browser) )?tab|"
            r"band karo tab|(?:ye |is |ee )?tab(?: ni)? (?:band karo|close (?:chey|cheyyi|cheyandi))|"
            r"(?:ఈ )?ట్యాబ్(?:ను)? (?:మూసేయి|మూసివేయి|మూసేయండి)|(?:यह )?टैब बंद करो)(?: please)?",
            command_words(text),
        )
    )


def no_action() -> dict:
    return {"action": "chat", "reply": "I left your workspace unchanged. Try /help or /resume."}


def fallback_plan(user_text: str) -> dict:
    """Build a safe plan without the model, so a voice command still works."""
    text = " ".join((user_text or "").split())
    lower = command_words(text)

    if explicit_tab_close(text):
        return {
            "action": "close_tab",
            "task_name": "",
            "minutes": 25,
            "reply": "Closing the active tab.",
        }
    if re.fullmatch(r"open (?:(?:my|the) )?(?:study |documents )?folder", lower):
        return {
            "action": "open_folder",
            "task_name": "",
            "minutes": 25,
            "reply": "Opening your study folder.",
        }

    duration = r"\b(\d+)\s*-?\s*min(?:ute)?s?\b"
    match = re.search(duration, lower)
    minutes = min(180, max(1, int(match[1][:4]))) if match else 25
    # Remove time before parsing the topic, including "Study X for 20 minutes"
    # and "Start a 10-minute timer for X".
    command = re.sub(r"(?:\bfor\s+)?" + duration, " ", lower)
    command = " ".join(command.split())
    prefix = re.match(
        r"^(?:(?:start|set) (?:a |my )?)?(?:focus|sprint|timer|study)\b"
        r"(?: mode\b)?(?: (?:on|for|about)\b)?",
        command,
    )
    if not prefix or re.search(r"\b(?:not|never|don['’]?t|cancel|stop)\b", lower):
        return no_action()
    task = command[prefix.end() :].strip(" .,!-:")[:60] or "study"

    return {
        "action": "start_focus",
        "task_name": task,
        "minutes": minutes,
        "reply": f"Chalo, {minutes} minutes deep focus on {task}.",
    }


async def plan_for_text(user_text: str) -> dict:
    """Ask Sarvam for a plan. Use a local rule if the model fails."""
    label = await triage_text(user_text)
    try:
        plan = await ask_sarvam(user_text, label)
        if plan["action"] == "close_tab" and not explicit_tab_close(user_text):
            return no_action()
        if plan["action"] != "chat" and re.match(
            r"^(?:i )?(?:do not|don['’]?t|never)\b", command_words(user_text)
        ):
            return no_action()
        return plan
    except Exception:
        logger.exception("Sarvam plan failed, using the local plan")
        return fallback_plan(user_text)


def run_action(plan: dict) -> str:
    """Call the matching allowlisted function in actions.py."""
    action = plan["action"]
    if action == "start_focus":
        task = plan["task_name"] or "study"
        return actions.start_focus_mode(task, plan["minutes"], plan.get("workspace_type", "auto"))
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
    return f"{task} · {minutes} minutes. " + study.COACHES[study.coach(ALLOWED_USER_ID)]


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

    lines = [f'5-minute starters for "{task}":']
    lines += [f"{index}. {step}" for index, step in enumerate(steps, 1)]
    try:
        await context.bot.send_message(chat_id=chat_id, text="\n".join(lines))
    except Exception:
        logger.exception("Micro starter message failed")

    spoken = suite.starter_tip_text(task, steps[0])
    try:
        audio_path = await asyncio.to_thread(suite.speak_checkin_bulbul, spoken, CHECKIN_LANG)
        await send_voice_note(context.bot, chat_id, audio_path, f"Starter tip: {task[:60]}")
    except Exception:
        # The written steps already went out.
        pass


def report_text(report: dict) -> str:
    """Short session report: planned minutes, distracted minutes, nudges."""
    planned = report["planned_minutes"]
    distracted = report["distracted_seconds"] / 60
    return (
        f'Session report: "{report["task_name"]}"\n'
        f"- Planned: {planned} minutes\n"
        f"- Time flagged before a return request: {distracted:.1f} min\n"
        f"- Return requests: {report.get('returns', 0)}\n"
        f"- Nudges: {report['nudges']}" + sheet_report(report)
    )


def sheet_report(report):
    recovery = report.get("recovery_seconds")
    outcome = f"\nReturn request → next saved answer in {recovery}s" if recovery is not None else ""
    if report.get("sheet_id"):
        outcome = f"\nReturns followed by a save: {report.get('recoveries', 0)}" + outcome
        data = study.current(ALLOWED_USER_ID)
        if data and data["id"] == report["sheet_id"]:
            return (
                outcome + "\n" + study.summary(data) + "\n/notes to download · /resume to continue"
            )
    return ""


def report_spoken(report: dict) -> str:
    """Telugu-English voice line for the session report."""
    planned = report["planned_minutes"]
    distracted = report["distracted_seconds"] / 60
    return (
        f"Session aipoindi! Planned {planned} minutes. "
        f"Flagged {distracted:.1f} minutes. {report['nudges']} nudges vachayi. "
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
        await context.bot.send_message(chat_id=chat_id, text=f"{opening}\n\n{report_text(report)}")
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


def cancel_watcher(session_id) -> None:
    """Stop the watcher of one session, if it is running."""
    if session_id is None:
        return
    CHECKS.pop(session_id, None)
    task = WATCHERS.pop(session_id, None)
    if task is not None and not task.done():
        task.cancel()


async def respond_check(update, context):
    query = update.callback_query
    if not is_allowed(update):
        return
    await query.answer()
    _, sid, nonce, choice = query.data.split(":")
    sid = int(sid)
    check = CHECKS.get(sid)
    if not check or check.get("nonce") != nonce or context.user_data.get("last_session_id") != sid:
        await query.edit_message_text("This check expired. Use /resume for your worksheet.")
        return
    check.pop("nonce")
    if choice == "study":
        check["allowed"].add(check["title"])
        await query.edit_message_text("I’ll allow this title for the rest of the session.")
    elif choice == "ignore":
        await query.edit_message_text("Check dismissed. Timer continues.")
    elif choice == "return":
        check["seconds"] += check["elapsed"]
        await asyncio.to_thread(db.record_return, sid)
        await asyncio.to_thread(db.set_session_stats, sid, check["seconds"], check["nudges"])
        uid = query.message.chat_id
        data = study.current(uid)
        task = context.user_data["last_task"]
        await query.edit_message_text(f"Back to {task}.")
        if data and data["id"] == check["sheet"]:
            if not await tutor.open_dashboard(context):
                await asyncio.to_thread(actions.reopen_workspace, task, "study")
            await tutor.show(query.message, uid)
        else:
            await asyncio.to_thread(
                actions.reopen_workspace, task, context.user_data["last_workspace"]
            )


async def distraction_watch(context, chat_id, task_name, session_id, sheet_id):
    """Prompt for ambiguous activity. Count only intervals users choose to leave."""
    loop = asyncio.get_running_loop()
    check = CHECKS[session_id] = dict(allowed=set(), seconds=0, nudges=0, sheet=sheet_id)
    previous = None
    started = loop.time()
    last_prompt = {}
    while True:
        await asyncio.sleep(WATCH_INTERVAL_SECONDS)
        try:
            title = await asyncio.to_thread(actions.active_window_title)
            now = loop.time()
            if title != previous:
                previous, started = title, now
                continue
            if not title or title in check["allowed"] or now - started < NUDGE_AFTER_SECONDS:
                continue
            if now - last_prompt.get(title, -NUDGE_COOLDOWN_SECONDS) < NUDGE_COOLDOWN_SECONDS:
                continue
            data = study.current(chat_id) if sheet_id else None
            topic = task_name
            if data and data["id"] == sheet_id:
                topic += " " + data["next"]
            site = study.activity(title, topic)
            if not site:
                continue
            last_prompt[title] = now
            nonce = str(check["nudges"] + 1)
            check.update(title=title, elapsed=now - started, nonce=nonce)
            started = now
            buttons = [
                InlineKeyboardButton(label, callback_data=f"check:{session_id}:{nonce}:{choice}")
                for label, choice in (
                    ("Studying", "study"),
                    ("Take me back", "return"),
                    ("Ignore", "ignore"),
                )
            ]
            line = f"Is {site} helping with {task_name}? " + study.COACHES[study.coach(chat_id)]
            await context.bot.send_message(
                chat_id=chat_id, text=line, reply_markup=InlineKeyboardMarkup([buttons])
            )
            check["nudges"] += 1
            await asyncio.to_thread(db.log_distraction, session_id, site)
            await asyncio.to_thread(
                db.set_session_stats, session_id, check["seconds"], check["nudges"]
            )
            await tutor.speak(context, chat_id, line)
        except Exception:
            logger.warning("Activity check unavailable. Retrying.")


def start_watcher(context, chat_id: int, task_name: str, session_id: int, sheet_id=None) -> None:
    """Start the distraction watcher for one session."""
    cancel_watcher(session_id)
    try:
        WATCHERS[session_id] = asyncio.create_task(
            distraction_watch(context, chat_id, task_name, session_id, sheet_id)
        )
    except Exception:
        logger.exception("Distraction watcher could not start")


def stats_text(stats: dict) -> str:
    """One short text block for the stats command and the menu button."""
    return (
        "Today so far:\n"
        f"- Planned minutes: {stats['focus_minutes']}\n"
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
        user_id=chat_id,
        name=f"focus-{session_id}",
        data={
            "task": task,
            "minutes": minutes,
            "session_id": session_id,
            "workspace_type": workspace_type,
        },
    )


async def begin_focus(
    context, chat_id: int, task: str, minutes: int, workspace_type: str = "auto", sheet=None
) -> dict:
    """Start focus mode, save the session, and schedule the timer.

    The starter steps are made first, so the study scratchpad can hold them.
    """
    kind = (workspace_type or "auto").strip().lower()
    if kind not in ("coding", "study"):
        kind = actions.detect_workspace_type(task)

    try:
        steps = (
            [sheet["next"]]
            if sheet
            else await asyncio.to_thread(suite.generate_micro_starters, task)
        )
    except Exception:
        logger.exception("Micro starter steps failed")
        steps = []
    starter_content = "\n".join(f"{index}. {step}" for index, step in enumerate(steps or [], 1))

    result = await asyncio.to_thread(actions.start_focus_mode, task, minutes, kind, starter_content)
    old_id = context.user_data.pop("last_session_id", None)
    if old_id:
        cancel_watcher(old_id)
        if context.job_queue:
            for job in context.job_queue.get_jobs_by_name(f"focus-{old_id}"):
                job.schedule_removal()
        await asyncio.to_thread(db.complete_session, old_id)
    sheet_id = sheet["id"] if sheet else None
    session_id = await asyncio.to_thread(db.log_focus_session, task, minutes, sheet_id)
    job = schedule_checkin(context, chat_id, task, minutes, session_id, kind)
    if os.name == "nt":
        start_watcher(context, chat_id, task, session_id, sheet_id)
    context.user_data["last_sheet_id"] = sheet_id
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
    sid = data["session_id"]
    if context.user_data.get("last_session_id") != sid:
        return
    chat_id = job.chat_id if job else None
    cancel_watcher(data.get("session_id"))

    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Done", callback_data=f"timer:done:{sid}"),
                InlineKeyboardButton("10 more min", callback_data=f"timer:10:{sid}"),
            ]
        ]
    )
    report = await asyncio.to_thread(db.get_session_report, data.get("session_id"))
    report_line = report_text(report) if report["planned_minutes"] else ""
    text = (
        f'Time up! {minutes} minutes on "{task}" are done.\n\n'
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
        audio_path = await asyncio.to_thread(suite.speak_checkin_bulbul, spoken, CHECKIN_LANG)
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

    if "draft" in context.user_data:
        await tutor.receive(update.message, context, user_text)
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

        if "draft" in context.user_data:
            transcript = await asyncio.to_thread(suite.transcribe_audio, tmp_path)
            await tutor.receive(update.message, context, transcript)
            return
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
            note_path = await asyncio.to_thread(suite.dictate_study_note, tmp_path, title)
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
            await update.message.reply_text("I could not hear any words. Please send it again.")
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


async def autotranslate_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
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
    if "draft" in context.user_data:
        await update.message.reply_text("Save your answer or send /cancel first.")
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
        await update.message.reply_text("Use it like this: /podcast Photosynthesis for class 10")
        return

    await update.message.reply_text("Making your audio briefing. This takes a moment...")
    try:
        audio_path = await asyncio.to_thread(suite.generate_study_podcast_script, topic)
    except Exception:
        await update.message.reply_text("The podcast could not be made. Please try again.")
        return

    try:
        with open(audio_path, "rb") as audio:
            await update.message.reply_audio(audio=audio, caption=f"Study briefing: {topic[:200]}")
    except Exception:
        await update.message.reply_text(f"Audio is ready here:\n{audio_path}")


async def handle_document(update, context):
    if is_allowed(update):
        await tutor.document(update, context)


async def worksheet_controls(update, context):
    if is_allowed(update):
        await tutor.controls(update, context)


async def timer_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle the Done and 10-more-minutes buttons from the timer check-in."""
    query = update.callback_query
    if not is_allowed(update):
        if query:
            await query.answer()
        return

    await query.answer()
    data = query.data or ""

    sid = context.user_data.get("last_session_id")
    if not sid or data not in (f"timer:done:{sid}", f"timer:10:{sid}"):
        await query.edit_message_text("That timer has expired.")
        return
    if data == f"timer:done:{sid}":
        context.user_data.pop("last_session_id", None)
        done = await asyncio.to_thread(db.complete_session, sid)
        if done:
            await query.edit_message_text("Session marked done. Great work!")
        else:
            await query.edit_message_text("There is no active session to close.")
        return

    task = context.user_data.get("last_task", "study")
    workspace_type = context.user_data.get("last_workspace", "auto")
    sheet = study.current(query.message.chat_id)
    if sheet and sheet["id"] != context.user_data.get("last_sheet_id"):
        sheet = None
    info = await begin_focus(context, query.message.chat_id, task, 10, workspace_type, sheet)
    await query.edit_message_text(f'10 more minutes on "{task}".\n\n{info["result"]}')
    await send_micro_starters(context, query.message.chat_id, task, steps=info["steps"])


async def stop_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """End the running session, stop its timer and watcher, and send the report."""
    if not is_allowed(update):
        return

    session_id = context.user_data.get("last_session_id")
    if not session_id:
        await update.message.reply_text(
            'No focus session is running. Send a command like "focus on physics for 25 minutes".'
        )
        return

    context.user_data.pop("last_session_id", None)
    await end_session(context, update.message.chat_id, session_id, "Session stopped.")


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show today's planned minutes, completed sessions, and saved deadlines."""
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
    if "draft" in context.user_data and data in ("menu:call", "menu:dictate"):
        await query.message.reply_text("Save your answer or send /cancel first.")
        return
    chat_id = query.message.chat_id

    if data == "menu:focus":
        task = context.user_data.get("last_task", "study")
        await query.edit_message_text(f'Starting a 25 minute focus sprint on "{task}"...')
        info = await begin_focus(context, chat_id, task, 25)
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"{info['result']}\n\nI will check in after 25 minutes.",
        )
        await send_micro_starters(context, chat_id, task, steps=info["steps"])
        await send_checkin_voice(context.bot, chat_id, task, 25, f"Focus sprint: {task}")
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
    "Hello! Focus coach ikkada. Ee roju enti pani cheyali? Cheppu, manam kalisi start cheddam."
)


async def call_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Start the voice call mode with the focus coach."""
    if not is_allowed(update):
        return
    if "draft" in context.user_data:
        await update.message.reply_text("Save your answer or send /cancel first.")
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
        plan = await asyncio.to_thread(
            suite.call_coach_reply, history, transcript, study.coach(ALLOWED_USER_ID)
        )
    except Exception:
        await update.message.reply_text("The coach could not answer just now. Please try again.")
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
        await send_voice_note(context.bot, update.message.chat_id, audio_path, "Focus coach")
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
    sheet = study.current(chat_id)
    if sheet and sheet["next"]:
        lines.append(f"{sheet['title']} · {study.summary(sheet)}\n/resume · {sheet['next']}")
    if deadlines:
        lines.append("Saved deadlines:")
        for item in deadlines:
            due = f" ({item['due_info']})" if item["due_info"] else ""
            lines.append(f"- {item['title']}{due}")
    else:
        lines.append("No deadlines are saved. Send an assignment PDF and I will save them.")
    lines.append(
        f"Yesterday: {stats['focus_minutes']} planned minutes, "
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
        f" Ninna {stats['focus_minutes']} minutes plan chesav, "
        f"{stats['sessions_completed']} sessions complete ayyayi."
        " Ee roju okka voice note tho start cheddam. Nuvvu cheyagalavu!"
    )
    try:
        audio_path = await asyncio.to_thread(suite.speak_checkin_bulbul, spoken, CHECKIN_LANG)
        await send_voice_note(context.bot, chat_id, audio_path, "Morning briefing")
    except Exception:
        # The text briefing already went out.
        pass


async def log_update(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Confirm delivery in the console without recording any student content."""
    if not is_allowed(update):
        return
    message = update.effective_message
    if update.callback_query:
        kind = "button"
    elif message and message.voice:
        kind = "voice"
    elif message and (message.document or message.photo):
        kind = "attachment"
    elif message and message.text:
        kind = "command" if message.text.startswith("/") else "text"
    else:
        kind = "other"
    logger.info("Private Telegram update received (%s)", kind)


def configure(app):
    """Register the same handlers and timers in production and integration tests."""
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
    app.bot_data.update(begin=begin_focus, send_voice=send_voice_note)
    app.add_handler(
        CommandHandler(
            [
                "sample",
                "new",
                "resume",
                "library",
                "coach",
                "notes",
                "cancel",
                "stuck",
                "dashboard",
                "answer",
            ],
            worksheet_controls,
        )
    )
    app.add_handler(
        CallbackQueryHandler(worksheet_controls, pattern=r"^work:(?:remember-)?[a-z0-9]+:[a-zA-Z0-9.]*$")
    )
    app.add_handler(
        CallbackQueryHandler(respond_check, pattern=r"^check:\d+:\d+:(?:study|ignore|return)$")
    )
    app.add_handler(CallbackQueryHandler(timer_callback, pattern=r"^timer:"))
    app.add_handler(CallbackQueryHandler(menu_callback, pattern=r"^menu:"))
    app.add_handler(MessageHandler(filters.VOICE, handle_voice))
    app.add_handler(MessageHandler(filters.Document.ALL | filters.PHOTO, handle_document))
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


def main() -> None:
    if (
        not SARVAM_API_KEY
        or not TELEGRAM_BOT_TOKEN
        or ALLOWED_USER_ID <= 0
        or SARVAM_API_KEY.startswith("your_")
        or TELEGRAM_BOT_TOKEN.startswith("your_")
    ):
        raise SystemExit("Missing settings. Copy .env.example to .env and fill in the values.")

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()
    configure(app)
    db.retire_timers()
    logging.getLogger("httpx").setLevel(logging.WARNING)
    server = dashboard.serve(ALLOWED_USER_ID)
    app.bot_data["dashboard"] = server.url
    print("Private dashboard (keep this URL private):", server.url)
    try:
        app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=True)
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
