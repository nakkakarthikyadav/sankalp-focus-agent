"""Keep laptop diagnostics private even when a service returns sensitive details."""

from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import verify_laptop as verify


class VerificationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.report = Path(directory.name) / "check.txt"
        self.output = io.StringIO()
        self.enterContext(redirect_stdout(self.output))
        self.enterContext(patch.object(verify, "REPORT", self.report))
        self.enterContext(patch.object(verify, "RESULTS", []))

    async def test_service_error_omits_chat_id_key_and_url(self):
        token = "test-secret-marker"
        with patch.object(verify, "Bot", side_effect=ValueError("https://example.org/" + token)):
            self.assertFalse(await verify.telegram_check(token, 123456789))
        verify.save_report(True)
        result = self.report.read_text(encoding="utf-8")
        self.assertIn("[CHECK] Telegram connection", result)
        for secret in [token, "123456789", "example.org"]:
            self.assertNotIn(secret, result + self.output.getvalue())

    async def test_webhook_is_left_alone(self):
        live = AsyncMock()
        live.__aenter__.return_value = live
        live.get_webhook_info.return_value = SimpleNamespace(url="https://device.example/")
        with patch.object(verify, "Bot", return_value=live):
            self.assertFalse(await verify.telegram_check("test", 123))
        live.delete_webhook.assert_not_called()
        live.send_message.assert_not_called()
        live.get_chat.assert_not_called()

    async def test_private_chat_is_read_only(self):
        live = AsyncMock()
        live.__aenter__.return_value = live
        live.get_webhook_info.return_value = SimpleNamespace(url="")
        live.get_chat.return_value = SimpleNamespace(id=123, type="private")
        with patch.object(verify, "Bot", return_value=live):
            self.assertTrue(await verify.telegram_check("test", 123))
            self.assertFalse(await verify.telegram_check("test", 456))
        live.send_message.assert_not_called()
        live.get_updates.assert_not_called()

    def test_offline_report_is_not_a_live_pass(self):
        verify.report("Offline bot and dashboard suite", True)
        verify.save_report(False)
        text = self.report.read_text(encoding="utf-8")
        self.assertIn("[NOT RUN] Telegram and Sarvam live services", text)
        self.assertIn("[MANUAL] Physical microphone", text)
