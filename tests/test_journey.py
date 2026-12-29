"""Exercise real Telegram dispatch and Sarvam serialization without live credentials."""

import asyncio
import base64
from contextlib import ExitStack
from email.parser import BytesParser
from email.policy import default
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qsl
import wave

import httpx
from sarvamai import SarvamAI
from telegram import Update
from telegram.ext import Application
from telegram.request import HTTPXRequest

import actions
import bot
import dashboard
import db
import sarvam_suite as suite
import study

USER = {"id": 71, "is_bot": False, "first_name": "Student"}
BOT = {"id": 72, "is_bot": True, "first_name": "Tutor", "username": "study_test_bot"}
CHAT = {"id": USER["id"], "type": "private"}
QUESTIONS = ["What is inertia?", "What is momentum?"]


def telegram_form(request):
    kind = request.headers.get("content-type", "")
    if not kind.startswith("multipart"):
        return dict(parse_qsl(request.content.decode()))
    parts = BytesParser(policy=default).parsebytes(
        b"Content-Type: " + kind.encode() + b"\r\n\r\n" + request.content
    )
    return {
        part.get_param("name", header="content-disposition"): part.get_payload(decode=True)
        for part in parts.iter_parts()
    }


def audio_fixture():
    data = io.BytesIO()
    with wave.open(data, "wb") as clip:
        clip.setparams((1, 2, 16000, 0, "NONE", "NONE"))
        clip.writeframes(bytes(32000))
    return base64.b64encode(data.getvalue()).decode()


class Services:
    """Only external HTTP requests are intercepted. Local dashboard HTTP is real."""

    def __init__(self):
        self.sent = []
        self.calls = []
        self.errors = []
        self.fail_voice = False
        self.listener = asyncio.Event()

    def telegram(self, request):
        method = request.url.path.split("/")[-1]
        params = telegram_form(request) if request.method == "POST" else {}
        if method == "getMe":
            data = BOT
        elif method == "getFile":
            data = dict(
                file_id=params["file_id"],
                file_unique_id="abc",
                file_path="test/" + params["file_id"],
            )
        elif method in ("sheet.pdf", "voice.ogg"):
            return httpx.Response(
                200, content=b"%PDF-sample" if method == "sheet.pdf" else b"OggS-sample"
            )
        elif method == "answerCallbackQuery":
            data = True
        elif method in ("sendMessage", "sendDocument", "sendVoice", "editMessageText", "sendAudio"):
            self.sent.append((method, params))
            data = dict(message_id=100 + len(self.sent), date=1700000000, chat=CHAT)
            if "Is YouTube helping" in str(params.get("text", "")):
                self.listener.set()
        else:
            raise AssertionError(method)
        return httpx.Response(200, json={"ok": True, "result": data})

    def sarvam(self, request):
        path = request.url.path
        self.calls.append(path)
        if path.endswith("/parse"):
            assert b"%PDF-sample" in request.content
            data = dict(job_id="test", status="queued", run_id="r1")
        elif path.endswith("/status"):
            data = dict(
                job_id="test",
                status="completed",
                usage={},
                created_at="2026-01-01",
                updated_at="2026-01-01",
            )
        elif path.endswith("/results"):
            data = dict(
                type="digitise",
                job_id="test",
                status="completed",
                usage={},
                documents=[
                    dict(pages=[dict(page_num=1, blocks=[dict(text=q) for q in QUESTIONS])])
                ],
            )
        elif path.endswith("/completions"):
            assert QUESTIONS[0] in request.content.decode()
            content = json.dumps(dict(title="Physics", topics="Motion", questions=QUESTIONS))
            data = dict(
                id="1",
                created=1,
                model="sarvam-105b",
                choices=[
                    dict(
                        index=0,
                        finish_reason="stop",
                        message=dict(role="assistant", content=content),
                    )
                ],
            )
        elif path.endswith("/speech-to-text"):
            if self.fail_voice:
                return httpx.Response(400, json={"message": "no audio"})
            data = {"transcript": "జడత్వం · inertia"}
        elif path.endswith("/text-to-speech"):
            data = dict(audios=[audio_fixture()])
        else:
            raise AssertionError(path)
        return httpx.Response(200, json=data)

    def keyboard(self, prefix):
        for _, payload in reversed(self.sent):
            markup = json.loads(payload.get("reply_markup", "{}"))
            for row in markup.get("inline_keyboard", []):
                for button in row:
                    if button["callback_data"].startswith(prefix):
                        return button["callback_data"]
        raise AssertionError(f"Missing {prefix} button. Replies: {self.sent!r}")


class Journey(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.services = Services()
        http = stack.enter_context(
            httpx.Client(transport=httpx.MockTransport(self.services.sarvam))
        )
        client = SarvamAI(api_subscription_key="offline", httpx_client=http)
        for target, key, value in [
            (bot, "ALLOWED_USER_ID", 71),
            (db, "DB_PATH", str(tmp / "test.db")),
            (suite, "NOTES_DIR", str(tmp)),
            (suite, "client", client),
            (bot, "_client", client),
            (actions, "start_focus_mode", lambda *args: "Simulated Windows workspace"),
            (actions, "active_window_title", lambda: "Cricket highlights - YouTube"),
            (bot, "WATCH_INTERVAL_SECONDS", 0.05),
            (bot, "NUDGE_AFTER_SECONDS", 0),
        ]:
            stack.enter_context(patch.object(target, key, value))
        stack.enter_context(patch.dict(os.environ, {"OPEN_DASHBOARD": "0"}))
        stack.enter_context(patch.object(actions, "reopen_workspace", return_value=True))
        self.srv = dashboard.serve(71)
        stack.callback(self.srv.server_close)
        stack.callback(self.srv.shutdown)
        self.http = httpx.AsyncClient(base_url=self.srv.url, trust_env=False)
        self.addAsyncCleanup(self.http.aclose)
        self.counter = 0
        await self.boot()

    async def boot(self):
        transport = httpx.MockTransport(self.services.telegram)
        request = HTTPXRequest(httpx_kwargs={"transport": transport})
        app = Application.builder().token("72:offline").request(request).updater(None).build()
        bot.configure(app)
        app.bot_data["dashboard"] = self.srv.url

        async def errors(update, context):
            self.services.errors.append(context.error)

        app.add_error_handler(errors)
        await app.initialize()
        await app.start()
        self.app = app

    async def close_app(self):
        for sid in list(bot.WATCHERS):
            bot.cancel_watcher(sid)
        await self.app.stop()
        await self.app.shutdown()
        db.retire_timers()

    async def asyncTearDown(self):
        await self.close_app()
        self.assertEqual(self.services.errors, [])

    async def feed(self, text=None, button=None, file=None):
        self.counter += 1
        msg = dict(message_id=self.counter, date=1700000000, chat=CHAT)
        msg["from"] = USER
        if button:
            msg["from"] = BOT
            msg["text"] = "controls"
            query = dict(id=str(self.counter), message=msg, chat_instance="session", data=button)
            query["from"] = USER
            payload = {"callback_query": query}
        else:
            if file:
                item = dict(file_id=file, file_unique_id="uid", file_size=15)
                if file.endswith("pdf"):
                    msg["document"] = dict(item, file_name=file, mime_type="application/pdf")
                else:
                    msg["voice"] = dict(item, duration=3, mime_type="audio/ogg")
            else:
                msg["text"] = text
                if text.startswith("/"):
                    msg["entities"] = [
                        dict(type="bot_command", offset=0, length=len(text.split()[0]))
                    ]
            payload = {"message": msg}
        update = Update.de_json(dict(update_id=self.counter, **payload), self.app.bot)
        await self.app.process_update(update)
        if self.services.errors:
            raise self.services.errors[0]

    async def test_telegram_remember_and_forget_reach_the_dashboard(self):
        await self.feed("/sample")
        await self.feed("/stuck")
        await self.feed(button=self.services.keyboard("work:challenge:"))
        remember = self.services.keyboard("work:remember-challenge:")
        self.assertFalse(study.current(71)["preferred"])
        await self.feed(button=remember)
        self.assertEqual((await self.http.get("state")).json()["sheet"]["preferred"], "challenge")
        await self.feed("/stuck")
        await self.feed(button=self.services.keyboard("work:forget:"))
        self.assertFalse(study.current(71)["preferred"])
        data = study.current(71)
        study.change(71, data["key"], "First answer")
        await self.feed(button=remember)
        self.assertFalse(study.current(71)["preferred"])

    async def test_delivery_log_omits_student_content_and_ids(self):
        with self.assertLogs(bot.logger, level="INFO") as capture:
            await self.feed("/sample")
            await self.feed(button=self.services.keyboard("work:answer:"))
            await self.feed("PRIVATE-ANSWER-XYZ")
        log = "\n".join(capture.output)
        self.assertIn("received (button)", log)
        self.assertIn("received (text)", log)
        self.assertNotIn("PRIVATE-ANSWER-XYZ", log)
        self.assertNotIn("work:answer", log)
        self.assertNotIn("71", log)

    async def test_double_sprint_tap_does_not_reset_timer(self):
        await self.feed("/sample")
        start = self.services.keyboard("work:25:")
        with patch.object(
            actions, "start_focus_mode", return_value="Simulated workspace"
        ) as launch:
            await self.feed(button=start)
            sid = self.app.user_data[71]["last_session_id"]
            await self.feed(button=start)
            self.assertEqual(self.app.user_data[71]["last_session_id"], sid)
            launch.assert_called_once()
            await self.feed("/stop")
            await self.feed(button=start)
            self.assertNotEqual(self.app.user_data[71]["last_session_id"], sid)

    async def test_resume_preserves_unconfirmed_answer(self):
        await self.feed("/sample")
        await self.feed("/answer")
        await self.feed("draft in progress")
        save = self.services.keyboard("work:save:")
        await self.feed("/resume")
        await self.feed(button=save)
        self.assertEqual(study.current(71)["questions"][0]["answer"], "draft in progress")

    async def test_old_preview_after_restart_cannot_save(self):
        await self.feed("/sample")
        await self.feed("/answer")
        await self.feed("unconfirmed")
        save = self.services.keyboard("work:save:")
        await self.close_app()
        await self.boot()
        await self.feed(button=save)
        self.assertEqual(study.current(71)["done"], 0)
        self.assertIn("expired", self.services.sent[-1][1]["text"])

    async def test_worksheet_switch_cancels_draft(self):
        await self.feed("/sample")
        await self.feed("/answer")
        await self.feed("old worksheet")
        save = self.services.keyboard("work:save:")
        await self.feed("/new Define momentum.")
        await self.feed(button=save)
        self.assertEqual(study.current(71)["done"], 0)
        self.assertEqual(study.current(71)["next"], "Define momentum.")

    async def test_retry_invalidates_first_save_button(self):
        await self.feed("/sample")
        await self.feed("/answer")
        await self.feed("discard me")
        save = self.services.keyboard("work:save:")
        await self.feed(button=self.services.keyboard("work:retry:"))
        await self.feed(button=save)
        self.assertEqual(study.current(71)["done"], 0)
        await self.feed("keep me")
        await self.feed(button=self.services.keyboard("work:save:"))
        self.assertEqual(study.current(71)["questions"][0]["answer"], "keep me")

    async def test_simultaneous_dashboard_saves_commit_exactly_once(self):
        await self.feed("/sample")
        key = study.current(71)["key"]

        async def save(index):
            return await self.http.post(
                "save",
                json={"key": key, "answer": f"answer {index}"},
                headers={"Origin": "http://" + self.srv.host},
            )

        results = await asyncio.gather(*(save(i) for i in range(8)))
        self.assertEqual(sorted(r.status_code for r in results), [200] + [409] * 7)
        winner = next(i for i, r in enumerate(results) if r.status_code == 200)
        data = study.current(71)
        self.assertEqual(data["done"], 1)
        self.assertEqual(data["questions"][0]["answer"], f"answer {winner}")
        self.assertEqual(data["next"], study.SAMPLE[1])

    async def test_assignment_to_export(self):
        services = self.services
        await self.feed("/start")
        await self.feed(file="sheet.pdf")
        self.assertIn("What is inertia?", services.sent[-1][1]["text"])
        await self.feed(button=services.keyboard("work:25:"))
        sid = self.app.user_data[71]["last_session_id"]
        self.assertTrue(self.app.job_queue.get_jobs_by_name(f"focus-{sid}"))
        # Non-Windows runners still exercise the watcher using controlled window titles.
        if sid not in bot.WATCHERS:
            context = self.app.context_types.context(self.app, chat_id=71, user_id=71)
            bot.start_watcher(context, 71, "Physics", sid, study.current(71)["id"])
        await asyncio.wait_for(services.listener.wait(), timeout=4)
        await self.feed(button=services.keyboard(f"check:{sid}:1:return"))
        await self.feed(button=services.keyboard("work:answer:"))
        await self.feed(file="voice.ogg")
        self.assertIn("జడత్వం", services.sent[-1][1]["text"])
        old = services.keyboard("work:save:")
        await self.feed("జడత్వం · Resistance to a change in motion.")
        await self.feed(button=old)
        self.assertEqual(study.current(71)["done"], 0)
        await self.feed(button=services.keyboard("work:save:"))
        state = (await self.http.get("state")).json()
        self.assertEqual(state["sheet"]["done"], 1)
        self.assertIsNotNone(state["timer"]["recovery"])
        await self.feed("/stop")
        self.assertNotIn(sid, bot.WATCHERS)
        self.assertFalse(self.app.job_queue.get_jobs_by_name(f"focus-{sid}"))
        self.assertTrue(any(name == "sendVoice" for name, _ in services.sent))
        await self.close_app()
        await self.boot()
        await self.feed("/resume")
        self.assertIn(QUESTIONS[1], services.sent[-1][1]["text"])
        answer = {"key": state["sheet"]["key"], "answer": "Mass times velocity."}
        saved = await self.http.post(
            "save", json=answer, headers={"Origin": "http://" + self.srv.host}
        )
        self.assertEqual(saved.json()["sheet"]["done"], 2)
        await self.feed("/notes")
        method, form = services.sent[-1]
        self.assertEqual(method, "sendDocument")
        self.assertIn(b"Mass times velocity.", form["document"])
        self.assertEqual((await self.http.get("notes")).content, form["document"])
        self.assertIn("/speech-to-text", services.calls)

    async def test_failed_transcription_keeps_answer_mode(self):
        await self.feed("/sample")
        await self.feed("/answer")
        self.services.fail_voice = True
        with self.assertLogs("sankalp", level="ERROR"):
            await self.feed(file="voice.ogg")
        await self.feed("close this tab")
        await self.feed(button=self.services.keyboard("work:save:"))
        self.assertEqual(study.current(71)["questions"][0]["answer"], "close this tab")
        self.assertEqual(self.services.calls, ["/speech-to-text"])

    async def test_timer_expiry_and_extension(self):
        await self.feed("/sample")
        await self.feed(button=self.services.keyboard("work:25:"))
        sid = self.app.user_data[71]["last_session_id"]
        (job,) = self.app.job_queue.get_jobs_by_name(f"focus-{sid}")
        await job.run(self.app)
        more = self.services.keyboard(f"timer:10:{sid}")
        await self.feed(button=more)
        second = self.app.user_data[71]["last_session_id"]
        self.assertNotEqual(second, sid)
        self.assertEqual(db.get_session_report(second)["planned_minutes"], 10)
        await self.feed(button=more)
        self.assertEqual(self.app.user_data[71]["last_session_id"], second)
        await self.feed("/stop")

    async def test_private_recording_is_only_a_draft(self):
        await self.feed("/sample")
        sheet = study.current(71)
        headers = {
            "Origin": "http://" + self.srv.host,
            "X-Question": sheet["key"],
            "Content-Type": "application/octet-stream",
        }
        pcm = bytes(32000)
        wrong = dict(headers, Origin="https://example.org")
        self.assertEqual(
            (await self.http.post("transcribe", content=pcm, headers=wrong)).status_code, 403
        )
        for invalid in (b"", bytes(8201), bytes(960002)):
            response = await self.http.post("transcribe", content=invalid, headers=headers)
            self.assertEqual(response.status_code, 400)
        self.assertFalse(self.services.calls)
        self.services.fail_voice = True
        failed = await self.http.post("transcribe", content=pcm, headers=headers)
        self.assertEqual(failed.status_code, 502)
        self.services.fail_voice = False
        good = await self.http.post("transcribe", content=pcm, headers=headers)
        self.assertIn("జడత్వం", good.json()["text"])
        self.assertEqual(study.current(71)["done"], 0)
        study.change(71, sheet["key"], "Confirmed on phone")
        stale = await self.http.post("transcribe", content=pcm, headers=headers)
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(self.services.calls, ["/speech-to-text"] * 2)

    async def test_recording_disabled_for_sample_server(self):
        await self.feed("/sample")
        self.srv.demo = True
        headers = {
            "Origin": "http://" + self.srv.host,
            "X-Question": study.current(71)["key"],
            "Content-Type": "application/octet-stream",
        }
        response = await self.http.post("transcribe", content=bytes(32000), headers=headers)
        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.services.calls)

    async def test_telegram_ignores_foreign_users_and_groups(self):
        for uid, chat in [(91, 91), (71, -100)]:
            msg = {
                "message_id": 1,
                "date": 1700000000,
                "chat": {"type": "group" if chat < 0 else "private", "id": chat},
                "from": dict(USER, id=uid),
                "text": "/sample",
                "entities": [{"type": "bot_command", "offset": 0, "length": 7}],
            }
            await self.app.process_update(
                Update.de_json({"update_id": 1, "message": msg}, self.app.bot)
            )
        self.assertFalse(self.services.sent)
        self.assertIsNone(study.current(71))


@unittest.skipUnless(os.name == "nt", "Requires Windows")
class WindowsTests(unittest.TestCase):
    def test_native_window_access_and_scratchpad(self):
        import ctypes

        self.assertTrue(ctypes.windll.user32.GetDesktopWindow())
        self.assertIsInstance(actions.active_window_title(), str)
        with (
            tempfile.TemporaryDirectory() as root,
            patch.object(actions.os.path, "expanduser", return_value=root),
        ):
            note = actions.write_session_note("Physics", 25, "జడత్వం")
            self.assertIn("జడత్వం", Path(note).read_text(encoding="utf-8"))
            self.assertNotEqual(actions.write_session_note("Physics", 25, "next"), note)


class CommandRouting(unittest.IsolatedAsyncioTestCase):
    def test_offline_non_commands_do_not_move_the_desktop(self):
        for text in (
            "Don't close this tab",
            "Which database tables are closed?",
            "Can you explain a study?",
            "I don't want to start a timer",
            "never open my study folder",
            "Should I open a folder to study?",
            "How does a timer work?",
            "Do not start focus mode",
            "What is the focus of a lens?",
        ):
            with self.subTest(text=text):
                self.assertEqual(bot.fallback_plan(text)["action"], "chat")

    def test_offline_commands_still_work(self):
        for text, action in [
            ("Close this tab.", "close_tab"),
            ("Please close the current tab", "close_tab"),
            ("tab band karo", "close_tab"),
            ("open my study folder", "open_folder"),
            ("Focus on algebra for 15 minutes", "start_focus"),
            ("Start a 5 min timer", "start_focus"),
            ("Study physics for 20 minutes", "start_focus"),
        ]:
            with self.subTest(text=text):
                self.assertEqual(bot.fallback_plan(text)["action"], action)
        task = bot.fallback_plan("Focus on algebra for 15 minutes")
        self.assertEqual((task["minutes"], task["task_name"]), (15, "algebra"))

    async def test_misclassified_close_is_not_executed(self):
        with (
            patch.object(bot, "triage_text", return_value="UNKNOWN"),
            patch.object(
                bot, "ask_sarvam", return_value={"action": "close_tab", "reply": "Closing"}
            ),
        ):
            for text in ["Do not close this tab", "Describe a table", "Leave the tab open"]:
                self.assertEqual((await bot.plan_for_text(text))["action"], "chat")
            self.assertEqual((await bot.plan_for_text("Close this tab"))["action"], "close_tab")

    def test_invalid_model_fields(self):
        for action in [None, [], {}, ["close_tab"], "execute_code"]:
            with self.subTest(action=action):
                self.assertEqual(bot.normalize_plan({"action": action})["action"], "chat")
        for minutes, expected in [(-3, 1), (500, 180), (None, 25), (float("inf"), 25)]:
            with self.subTest(minutes=minutes):
                self.assertEqual(bot.normalize_plan({"minutes": minutes})["minutes"], expected)

    def test_fallback_subjects_and_durations(self):
        for command, subject, minutes in [
            ("Study physics for 20 minutes", "physics", 20),
            ("start a 10-minute timer for geometry", "geometry", 10),
            ("Focus for 25 minutes on Telugu", "telugu", 25),
            ("start a timer for 5 min", "study", 5),
            ("Focus on Python for 999 minutes", "python", 180),
            ("focus on calculus for 0 mins", "calculus", 1),
        ]:
            with self.subTest(command=command):
                plan = bot.fallback_plan(command)
                self.assertEqual((plan["task_name"], plan["minutes"]), (subject, minutes))

    async def test_negated_model_session_is_not_started(self):
        with (
            patch.object(bot, "triage_text", return_value="UNKNOWN"),
            patch.object(
                bot, "ask_sarvam", return_value={"action": "start_focus", "reply": "Starting"}
            ),
        ):
            plan = await bot.plan_for_text("I don’t want to start a timer")
            self.assertEqual(plan["action"], "chat")
