"""Local preflight. No real API calls without the --live flag."""

import argparse
import asyncio
import logging
import os
from pathlib import Path
import sys
import subprocess
import tempfile
from unittest.mock import patch

from dotenv import load_dotenv
from telegram import Bot

ROOT = Path(__file__).resolve().parent


def report(name, ok, help_text=""):
    print(f"[{'PASS' if ok else 'CHECK'}] {name}", flush=True)
    if not ok and help_text:
        print("        " + help_text)
    return ok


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
    if result.returncode:
        return 1
    if not args.live:
        print("Offline suite complete. Live connections were not tested.")
        return 0
    load_dotenv(ROOT / ".env")
    return 0 if live_checks() else 1


if __name__ == "__main__":
    raise SystemExit(main())
