"""Local preflight. No real API calls without the --live flag."""

import argparse
import asyncio
import logging
from datetime import datetime, timezone
import os
from pathlib import Path
import sys
import subprocess
import tempfile
from unittest.mock import patch

from dotenv import load_dotenv
from telegram import Bot

ROOT = Path(__file__).resolve().parent
REPORT = ROOT / "SankalpFocus-check.txt"
RESULTS = []


def report(name, ok, help_text=""):
    # Save only fixed check names and outcomes, never console output or exception text.
    line = f"[{'PASS' if ok else 'CHECK'}] {name}"
    RESULTS.append(line)
    print(line, flush=True)
    if not ok and help_text:
        print("        " + help_text)
    return ok


def save_report(live):
    lines = [
        "SankalpFocus verification",
        datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "System: " + sys.platform + " / Python " + ".".join(map(str, sys.version_info[:3])),
        *RESULTS,
    ]
    if not live:
        lines.append("[NOT RUN] Telegram and Sarvam live services")
    lines.append("[MANUAL] Physical microphone, Telegram message delivery and app switching")
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("Report saved next to the launcher in " + REPORT.name)


def windows_checks():
    """Check capabilities without recording audio or operating applications."""
    import ctypes
    import actions

    has_input = ctypes.windll.winmm.waveInGetNumDevs() > 0
    microphone = report(
        "Windows lists an audio input device",
        has_input,
        "Connect a microphone and check Windows sound settings.",
    )
    foreground = report(
        "Windows can read the active window",
        bool(actions.active_window_title()),
        "Focus a window with a title and run the check again.",
    )
    return microphone and foreground


async def telegram_check(token, user):
    """Read bot and private chat metadata only. Never change polling or webhooks."""
    try:
        async with Bot(token) as live:
            info = await live.get_webhook_info()
            if info.url:
                return report(
                    "Telegram polling", False, "This bot uses a webhook. Use a separate test bot."
                )
            report("Telegram bot identity and polling configuration", True)
            chat = await live.get_chat(user)
            return report(
                "Telegram private chat",
                chat.id == user and chat.type == "private",
                "Check ALLOWED_USER_ID, then press Start in your private bot chat.",
            )
    except Exception as exc:
        return report(
            "Telegram connection",
            False,
            f"{type(exc).__name__}. Verify the token, press Start in Telegram and check ALLOWED_USER_ID.",
        )


def speech_check():
    import sarvam_suite as suite

    with tempfile.TemporaryDirectory() as folder, patch.object(suite, "NOTES_DIR", folder):
        path = suite.speak_checkin_bulbul("ఒక్క ప్రశ్నతో మొదలు పెడదాం. బస్సు ఎందుకు ఆగింది?", "te-IN")
        return bool(suite.transcribe_audio(path))


def document_check():
    import sarvam_suite as suite

    _, _, _, questions = suite.worksheet(str(ROOT / "demo" / "Physics.pdf"))
    joined = " ".join(questions).lower()
    return len(questions) == 3 and all(term in joined for term in ["passengers", "bag", "doubles"])


def chat_check():
    import sarvam_suite as suite

    reply = suite.call_coach_reply([], "I want to revise physics for ten minutes.")
    return bool(reply["reply"]) and not reply["start_focus"]


def translation_check():
    import sarvam_suite as suite

    output = suite.translate_task_mayura("What is inertia?", "en-IN", "te-IN")
    return any("\u0c00" <= c <= "\u0c7f" for c in output)


def live_checks():
    # Service exceptions can contain URLs or headers. Never log their text.
    logging.disable(logging.CRITICAL)
    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    account = os.getenv("ALLOWED_USER_ID", "")
    key = os.getenv("SARVAM_API_KEY", "")
    valid = bool(
        token and not token.startswith("your_") and account.isdecimal() and int(account) > 0
    )
    telegram_ok = (
        asyncio.run(telegram_check(token, int(account)))
        if valid
        else report(
            "Telegram settings",
            False,
            "Set TELEGRAM_BOT_TOKEN and numeric ALLOWED_USER_ID in .env.",
        )
    )
    if not key or key.startswith("your_"):
        return report("Sarvam settings", False, "Set SARVAM_API_KEY in .env.")
    results = [telegram_ok]
    for name, check in [
        ("Sarvam chat coach", chat_check),
        ("Mayura Telugu translation", translation_check),
        ("Bulbul speech to Saaras transcript", speech_check),
        ("Document AI and three physics questions", document_check),
    ]:
        print("Testing " + name + "...", flush=True)
        try:
            results.append(
                report(name, check(), "Unexpected output. Check model access and try again.")
            )
        except Exception as exc:
            results.append(
                report(
                    name,
                    False,
                    f"{type(exc).__name__}. Check service access, credits and connectivity.",
                )
            )
    return all(results)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--live",
        action="store_true",
        help="Check Telegram and send sample inputs to Sarvam. Uses API credits.",
    )
    args = parser.parse_args()
    # Prevent real credentials and desktop preferences from influencing the offline suite.
    env = {
        **os.environ,
        "ALLOWED_USER_ID": "0",
        "TELEGRAM_BOT_TOKEN": "",
        "SARVAM_API_KEY": "",
        "OPEN_DASHBOARD": "0",
        "ALLOW_FORCE_CLOSE": "0",
        "ALLOW_CLOSE_TAB": "0",
        "NUDGE_AFTER_SECONDS": "30",
    }
    result = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
        cwd=ROOT,
        env=env,
        check=False,
    )
    RESULTS.clear()
    passed = report("Offline bot and dashboard suite", result.returncode == 0)
    run_live = args.live and passed
    if run_live:
        load_dotenv(ROOT / ".env")
        if os.name == "nt":
            try:
                passed = windows_checks()
            except Exception:
                passed = report("Windows device checks", False, "Check your desktop session.")
        passed = live_checks() and passed
    else:
        print("Live connections were not tested.")
    save_report(run_live)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
