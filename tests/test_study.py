import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import actions
import bot
import dashboard
import db
import sarvam_suite as suite
import study
import tutor


class Store(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        config = patch.object(db, "DB_PATH", str(Path(tmp.name) / "test.db"))
        config.start()
        self.addCleanup(config.stop)

    def test_upgrade(self):
        con = sqlite3.connect(db.DB_PATH)
        con.executescript("""CREATE TABLE focus_sessions(id INTEGER PRIMARY KEY, task_name TEXT, duration_minutes INTEGER, status TEXT, created_at TEXT);
                          INSERT INTO focus_sessions VALUES(1,'Chemistry',45,'active','2026-01-01T12:00:00');""")
        con.close()
        db.init_db()
        self.assertEqual(db.get_session_report(1)["task_name"], "Chemistry")
        self.assertEqual(db.get_session_report(1)["returns"], 0)

    def test_race(self):
        study.create(1, "test", ["first", "second"])
        key = study.current(1)["key"]

        def write(answer):
            try:
                study.change(1, key, answer)
                return True
            except study.Stale:
                return False

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(write, ["a", "b"])), 1)
        self.assertEqual(study.current(1)["next"], "second")

    def test_restart_and_owner(self):
        first = study.create(1, "Physics", study.SAMPLE)
        study.coach(1, "Calm")
        q = study.current(1)
        study.change(1, q["key"], "వేగం · velocity")
        study.create(1, "Chemistry", ["Atoms?"])
        db.retire_timers()
        with self.assertRaises(study.Stale):
            study.choose(2, first)
        with self.assertRaises(study.Stale):
            study.change(1, q["key"], "wrong")
        study.choose(1, first)
        sheet = study.current(1)
        self.assertEqual(sheet["next"], study.SAMPLE[1])
        self.assertEqual(sheet["coach"], "Calm")
        self.assertIn("వేగం · velocity", study.export(sheet))
        self.assertIn("Next to answer", study.export(sheet))
        self.assertIsNone(study.current(2))

    def test_edit_and_validation(self):
        study.create(1, "test", ["Wrong"])
        q = study.current(1)
        new = study.change(1, q["key"], "Correct?", edit=True)
        self.assertEqual(new["done"], 0)
        self.assertEqual(new["next"], "Correct?")
        for value in [" ", None, "x" * 3001]:
            with self.assertRaises(ValueError):
                study.change(1, new["key"], value)
        self.assertEqual(study.change(1, new["key"], "Yes")["next"], "")

    def test_grounding(self):
        text = "[Page 1]\nIntro\n[Page 2]\n1. Define force.\nDue Friday"
        title, due, _, items = suite.validate_sheet(
            text, dict(title="Physics", due="Sunday", questions=["Invented", "Define force.", None])
        )
        self.assertEqual((title, due, items), ("Physics", "", ["Define force.  [p. 2]"]))
        self.assertEqual(suite.validate_sheet(text, None)[3], ["1. Define force.  [p. 2]"])
        self.assertFalse(suite.validate_sheet("No questions", {})[3])

    def test_rejected_document_does_not_poll_until_timeout(self):
        client = Mock()
        client.doc_ai.parse.return_value.job_id = "test"
        client.doc_ai.get_status.return_value.status = "rejected"
        with (
            patch.object(suite, "get_client", return_value=client),
            patch.object(suite.time, "sleep", side_effect=AssertionError),
        ):
            with self.assertRaisesRegex(suite.SarvamSuiteError, "rejected"):
                suite.worksheet(str(Path(__file__).resolve().parents[1] / "demo" / "Physics.pdf"))
        client.doc_ai.get_results.assert_not_called()

    def test_activity(self):
        self.assertIsNone(study.activity("Newton's second law - YouTube", "Newton’s laws"))
        self.assertEqual(study.activity("Cricket highlights - YouTube", "Physics"), "YouTube")
        self.assertIsNone(study.activity("notes", "Physics"))
        self.assertEqual(study.activity("Netflix", "Art"), "Netflix")

    def test_two_notes_in_one_clock_tick(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(actions.os.path, "expanduser", return_value=folder),
            patch.object(actions, "datetime") as clock,
        ):
            clock.now.return_value.strftime.return_value = "same_time"
            first = actions.write_session_note("Motion", 25, "original")
            second = actions.write_session_note("Motion", 25, "second")
            self.assertIn("original", Path(first).read_text(encoding="utf-8"))
            self.assertIn("second", Path(second).read_text(encoding="utf-8"))

    def test_safe_windows_defaults(self):
        with (
            patch.dict(actions.os.environ, {"ALLOW_FORCE_CLOSE": "0", "ALLOW_CLOSE_TAB": "0"}),
            patch.object(actions.os, "name", "nt"),
            patch.object(actions, "_pause_media", return_value="idle"),
            patch.object(actions, "_minimize_windows", return_value=True),
            patch.object(actions, "_open_study_workspace", return_value="ok"),
            patch.object(actions, "_close_processes") as close,
        ):
            actions.start_focus_mode("Study", 25)
            close.assert_not_called()
            self.assertIn("disabled", actions.close_distraction_tab())

    def test_recovery_requires_a_save(self):
        sid = study.create(1, "test", ["First", "Second"])
        timer = db.log_focus_session("test", 25, sid)
        db.record_return(timer)
        self.assertIsNone(db.active_timer(sid)["recovery"])
        study.change(1, study.current(1)["key"], "first answer")
        self.assertGreaterEqual(db.get_session_report(timer)["recovery_seconds"], 0)
        db.retire_timers()
        self.assertIsNone(db.active_timer(sid))

    def test_preference_is_explicit_private_and_optional(self):
        study.create(7, "Physics", ["A", "B"])
        key = study.current(7)["key"]
        self.assertEqual(study.current(7)["preferred"], "")
        study.prefer(7, key, "afraid")
        study.create(8, "Other", ["Test"])
        self.assertEqual(study.current(8)["preferred"], "")
        with self.assertRaises(ValueError):
            study.prefer(7, key, "unrecognised")
        data = study.change(7, key, "My words")
        with self.assertRaises(study.Stale):
            study.prefer(7, key, "challenge")
        self.assertEqual(data["preferred"], "afraid")
        self.assertNotIn("afraid", study.export(data))
        study.create(7, "New", ["Question"])
        self.assertEqual(study.current(7)["preferred"], "afraid")
        study.prefer(7, study.current(7)["key"], "")
        self.assertEqual(study.current(7)["preferred"], "")

    def test_returns_count_distinct_confirmed_saves(self):
        sid = study.create(1, "Reading", ["A", "B", "C"])
        timer = db.log_focus_session("Reading", 25, sid)
        db.record_return(timer)
        db.record_return(timer)
        data = study.change(1, study.current(1)["key"], "Corrected prompt", edit=True)
        self.assertEqual(db.active_timer(sid)["recoveries"], 0)
        data = study.change(1, data["key"], "First")
        data = study.change(1, data["key"], "Second")
        self.assertEqual(db.active_timer(sid)["recoveries"], 1)
        db.record_return(timer)
        study.change(1, data["key"], "Third")
        self.assertEqual(db.get_session_report(timer)["recoveries"], 2)
        self.assertEqual(db.get_session_report(timer)["returns"], 3)

    def test_late_save_does_not_count_as_recovery(self):
        sid = study.create(1, "Math", ["A"])
        timer = db.log_focus_session("Math", 1, sid)
        db.record_return(timer)
        with db._db() as conn:
            conn.execute("UPDATE focus_sessions SET created_at='2010-01-01T00:00:00'")
        study.change(1, study.current(1)["key"], "First")
        self.assertEqual(db.get_session_report(timer)["recoveries"], 0)

    def test_dashboard(self):
        dashboard.sample(1)
        server = dashboard.serve(1)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = server.url
        origin = "http://" + server.host

        def post(path, payload, site=origin):
            req = Request(
                url + path,
                json.dumps(payload).encode(),
                headers={"Content-Type": "application/json", "Origin": site},
            )
            with urlopen(req, timeout=3) as resp:
                return json.load(resp)

        with urlopen(url + "state", timeout=3) as resp:
            body = dict(key=json.load(resp)["sheet"]["key"], answer="Inertia")
        for site in ["null", "https://example.org"]:
            with self.assertRaises(HTTPError) as exc:
                post("save", body, site)
            self.assertEqual(exc.exception.code, 403)
        with self.assertRaises(HTTPError):
            urlopen(origin + "/state", timeout=3)
        with self.assertRaises(HTTPError):
            post("sample", {})
        choice = dict(key=body["key"], tip="translate")
        with patch.object(suite, "translate_task_mayura", return_value="అర్థం") as translate:
            self.assertEqual(post("tip", choice)["tip"], "అర్థం")
            translate.assert_called_once_with(study.SAMPLE[0], "auto", "te-IN")
        self.assertEqual(post("prefer", choice)["sheet"]["preferred"], "translate")
        self.assertEqual(post("save", body)["sheet"]["done"], 1)
        with self.assertRaises(HTTPError) as error:
            post("prefer", choice)
        self.assertEqual(error.exception.code, 409)
        with self.assertRaises(HTTPError) as exc:
            post("save", body)
        self.assertEqual(exc.exception.code, 409)
        with urlopen(url + "notes", timeout=3) as resp:
            self.assertIn(b"Inertia", resp.read())


class Telegram(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        Store.setUp(self)
        config = patch.object(bot, "ALLOWED_USER_ID", 7)
        config.start()
        self.addCleanup(config.stop)
        self.msg = SimpleNamespace(
            chat_id=7,
            text="/sample",
            reply_text=AsyncMock(),
            reply_document=AsyncMock(),
            caption="",
        )
        self.update = SimpleNamespace(
            message=self.msg,
            effective_message=self.msg,
            effective_chat=SimpleNamespace(id=7),
            effective_user=SimpleNamespace(id=7),
            callback_query=None,
        )
        self.ctx = SimpleNamespace(user_data={}, bot_data={}, job_queue=None, bot=AsyncMock())

    async def run_command(self, text):
        self.msg.text = text
        self.update.callback_query = None
        await bot.worksheet_controls(self.update, self.ctx)

    async def click(self, payload):
        self.update.callback_query = SimpleNamespace(
            data=payload, answer=AsyncMock(), message=self.msg, edit_message_text=AsyncMock()
        )
        await bot.worksheet_controls(self.update, self.ctx)

    async def test_privacy(self):
        self.update.effective_chat.id = -1
        await self.run_command("/sample")
        self.assertIsNone(study.current(7))
        self.update.effective_user.id = 8
        await self.run_command("/sample")
        self.msg.reply_text.assert_not_awaited()

    async def test_save_and_stale_preview(self):
        await self.run_command("/new\nWhat is inertia?\nDefine mass.")
        await self.run_command("/answer")
        with patch.object(bot, "plan_for_text") as planner:
            self.msg.text = "close this tab"
            await bot.handle_text(self.update, self.ctx)
            old = self.ctx.user_data["draft"]["token"]
            self.msg.text = "Resistance to changes in motion"
            await bot.handle_text(self.update, self.ctx)
            token = self.ctx.user_data["draft"]["token"]
            planner.assert_not_called()
        await self.click("work:save:" + old)
        self.assertEqual(study.current(7)["done"], 0)
        await self.click("work:save:" + token)
        await self.click("work:save:" + token)
        self.assertEqual(study.current(7)["next"], "Define mass.")
        await self.run_command("/notes")
        self.assertIn(b"Resistance", self.msg.reply_document.call_args.kwargs["document"])

    async def test_voice_retry(self):
        await self.run_command("/sample")
        await self.run_command("/answer")
        self.msg.voice = SimpleNamespace(get_file=AsyncMock(return_value=AsyncMock()))
        with (
            patch.object(suite, "transcribe_audio", side_effect=["", "ఒక answer"]),
            patch.object(bot, "plan_for_text") as route,
        ):
            await bot.handle_voice(self.update, self.ctx)
            self.assertNotIn("text", self.ctx.user_data["draft"])
            await bot.handle_voice(self.update, self.ctx)
            self.assertEqual(self.ctx.user_data["draft"]["text"], "ఒక answer")
            route.assert_not_called()
        await self.run_command("/cancel")
        self.assertEqual(study.current(7)["done"], 0)

    async def test_doc_import(self):
        file = AsyncMock()
        self.msg.document = SimpleNamespace(
            file_name="x.pdf", file_size=100, get_file=AsyncMock(return_value=file)
        )
        with patch.object(
            suite, "worksheet", return_value=("Physics", "Tomorrow", "Mechanics", ["Define speed."])
        ):
            await bot.handle_document(self.update, self.ctx)
        self.assertFalse(Path(file.download_to_drive.call_args.args[0]).exists())
        self.assertEqual(study.current(7)["next"], "Define speed.")
        self.assertEqual(db.get_deadlines()[0]["due_info"], "Tomorrow")

    async def test_switch_sprint(self):
        await self.run_command("/sample")
        q = study.current(7)
        self.ctx.job_queue = Mock()
        self.ctx.job_queue.get_jobs_by_name.return_value = []
        with (
            patch.object(actions, "start_focus_mode", return_value="OK"),
            patch.object(bot, "start_watcher"),
        ):
            a = await bot.begin_focus(self.ctx, 7, "Test", 25, sheet=q)
            b = await bot.begin_focus(self.ctx, 7, "Test", 45, sheet=q)
        self.ctx.job_queue.get_jobs_by_name.assert_called_once_with("focus-" + str(a["session_id"]))
        self.update.callback_query = SimpleNamespace(
            answer=AsyncMock(), edit_message_text=AsyncMock(), data=f"timer:done:{a['session_id']}"
        )
        await bot.timer_callback(self.update, self.ctx)
        self.assertEqual(self.ctx.user_data["last_session_id"], b["session_id"])

    async def test_nudge(self):
        await self.run_command("/sample")
        q = study.current(7)
        sid = db.log_focus_session("Physics", 25, q["id"])
        self.ctx.user_data.update(last_session_id=sid, last_task="Physics")
        bot.CHECKS[sid] = dict(allowed=set(), title="Lecture", nonce="1", sheet=q["id"])
        self.addCleanup(bot.CHECKS.pop, sid, None)
        self.update.callback_query = SimpleNamespace(
            data=f"check:{sid}:1:study",
            answer=AsyncMock(),
            edit_message_text=AsyncMock(),
            message=self.msg,
        )
        await bot.respond_check(self.update, self.ctx)
        self.assertIn("Lecture", bot.CHECKS[sid]["allowed"])
        self.assertEqual(db.get_session_report(sid)["returns"], 0)
        bot.CHECKS[sid].update(nonce="2", seconds=0, nudges=2, elapsed=35)
        self.update.callback_query.data = f"check:{sid}:2:return"
        with patch.object(tutor, "open_dashboard", return_value=True):
            await bot.respond_check(self.update, self.ctx)
            await bot.respond_check(self.update, self.ctx)
        self.assertEqual(db.get_session_report(sid)["returns"], 1)

    async def test_handoff_between_dashboard_and_chat(self):
        await self.run_command("/sample")
        await self.run_command("/answer")
        self.msg.text = "telegram draft"
        await bot.handle_text(self.update, self.ctx)
        token = self.ctx.user_data["draft"]["token"]
        current = study.current(7)
        # The browser saves Q1 while a Telegram preview is waiting for approval.
        study.change(7, current["key"], "laptop answer")
        await self.click("work:save:" + token)
        data = study.current(7)
        self.assertEqual(data["done"], 1)
        self.assertEqual(data["questions"][0]["answer"], "laptop answer")
        self.assertEqual(data["questions"][1]["answer"], "")

    async def test_coach_and_rescue(self):
        await self.run_command("/sample")
        with patch.object(tutor, "speak", new_callable=AsyncMock):
            await self.click("work:coach:Strict")
            self.assertEqual(study.current(7)["coach"], "Strict")
            self.ctx.job_queue = Mock()
            key = study.current(7)["key"]
            await self.click("work:start:" + key)
            self.ctx.job_queue.run_once.assert_called_once_with(
                tutor.reminder, 120, chat_id=7, data=key
            )
            with patch.object(suite, "translate_task_mayura", return_value="తెలుగు") as translate:
                await self.click("work:translate:" + key)
                translate.assert_called_once_with(study.SAMPLE[0], "auto", "te-IN")

    async def test_coaching_remembers_only_on_request(self):
        await self.run_command("/sample")
        key = study.current(7)["key"]
        with patch.object(tutor, "speak", new_callable=AsyncMock):
            await self.click("work:overwhelmed:" + key)
        self.assertIn("one word", self.msg.reply_text.call_args.args[0])
        self.assertEqual(study.current(7)["preferred"], "")
        await self.click("work:remember-overwhelmed:" + key)
        await self.run_command("/stuck")
        buttons = self.msg.reply_text.call_args.kwargs["reply_markup"].inline_keyboard
        self.assertEqual(buttons[0][0].callback_data, "work:overwhelmed:" + key)
        await self.click("work:forget:" + key)
        self.assertEqual(study.current(7)["preferred"], "")

    async def test_document_ai_pipeline(self):
        client = Mock()
        client.doc_ai.parse.return_value.job_id = "fake"
        client.doc_ai.get_status.return_value.status = "completed"
        page = Mock(page_num=2)
        page.model_dump.return_value = {
            "blocks": [{"text": "What is gravity?"}, {"text": "Due tomorrow"}]
        }
        client.doc_ai.get_results.return_value.documents = [SimpleNamespace(pages=[page])]
        client.chat.completions.return_value.choices = [
            SimpleNamespace(
                message=SimpleNamespace(
                    content=json.dumps(
                        {
                            "title": "Gravity",
                            "due": "tomorrow",
                            "questions": ["What is gravity?", "Invented text"],
                        }
                    )
                )
            )
        ]
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(suite, "get_client", return_value=client),
        ):
            path = Path(tmp) / "test.pdf"
            path.write_bytes(b"placeholder")
            self.assertEqual(
                suite.worksheet(str(path)),
                ("Gravity", "tomorrow", "", ["What is gravity?  [p. 2]"]),
            )
