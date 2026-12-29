"""Optional Chromium integration check. Uses a synthetic device and fake Sarvam HTTP."""

import io
import os
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch
import wave

import httpx
from playwright.sync_api import sync_playwright, expect
from sarvamai import SarvamAI

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dashboard
import db
import sarvam_suite as suite
import study


def exercise(server):
    uploads = []

    def sarvam(request):
        assert request.url.path.endswith("/speech-to-text")
        start = request.content.index(b"RIFF")
        with wave.open(io.BytesIO(request.content[start:])) as wav:
            assert wav.getframerate() == 16000 and wav.getnchannels() == 1
            assert 4000 <= wav.getnframes() <= 480000
            assert any(wav.readframes(wav.getnframes())), "Unexpected silence"
            uploads.append(wav.getnframes())
        return httpx.Response(200, json={"transcript": "జడత్వం means inertia."})

    with httpx.Client(transport=httpx.MockTransport(sarvam)) as http, sync_playwright() as p:
        suite.client = SarvamAI(api_subscription_key="test", httpx_client=http)
        browser = p.chromium.launch(
            executable_path=os.getenv("CHROME") or shutil.which("chromium"),
            args=["--use-fake-device-for-media-stream"],
        )
        context = browser.new_context(permissions=["microphone"])
        page = context.new_page()
        page.set_default_timeout(12000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        page.goto(server.url)
        page.fill("#answer", "My draft.")
        # Denial must leave the typed draft intact with no requests to Sarvam.
        page.evaluate("""() => {
          window.originalCapture = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
          navigator.mediaDevices.getUserMedia = async () => {
            throw new DOMException('Synthetic denial', 'NotAllowedError');
          };
        }""")
        page.click("#voice")
        page.click("#record")
        expect(page.locator("#mic-info")).to_contain_text("Microphone unavailable")
        page.click("#discard")
        assert not uploads and page.input_value("#answer") == "My draft."
        # CI machines may have no audio service. Supply only the MediaStream
        # here. The browser's MediaRecorder, audio decoder and network are real.
        page.evaluate(
            """useWebAudio => {
          const source = useWebAudio ? async () => {
            const context = new AudioContext({sampleRate: 48000});
            await context.resume();
            const dest = context.createMediaStreamDestination();
            const tone = context.createOscillator();
            tone.frequency.value = 400;
            tone.connect(dest);
            tone.start();
            window.testAudio = { context, dest, tone };
            return dest.stream;
          } : window.originalCapture;
          navigator.mediaDevices.getUserMedia = async options => {
            const stream = await source(options);
            window.lastTrack = stream.getAudioTracks()[0];
            return stream;
          };
        }""",
            os.name == "nt" or os.getenv("TEST_WEB_AUDIO") == "1",
        )
        page.click("#voice")
        page.click("#record")
        page.wait_for_selector("#record.active")
        page.wait_for_timeout(960)
        page.click("#record")
        page.wait_for_selector("#transcribe")
        assert page.evaluate("window.lastTrack.readyState") == "ended"
        assert not uploads
        page.click("#discard")
        assert page.input_value("#answer") == "My draft."
        assert not uploads
        page.click("#voice")
        page.click("#record")
        page.wait_for_selector("#record.active")
        page.wait_for_timeout(1100)
        page.click("#record")
        page.click("#transcribe")
        page.wait_for_selector("#mic", state="hidden")
        assert len(uploads) == 1
        assert page.input_value("#answer") == "My draft. జడత్వం means inertia."
        assert study.current(1)["done"] == 0
        page.click("#save")
        page.click("#save")
        expect(page.locator("#count")).to_have_text("1 / 5 saved")
        assert "జడత్వం" in study.current(1)["questions"][0]["answer"]
        page.click("#voice")
        page.click("#record")
        page.wait_for_selector("#record.active")
        data = study.current(1)
        study.change(1, data["key"], "Saved in chat")
        page.wait_for_selector("#mic", state="hidden")
        assert len(uploads) == 1
        page.wait_for_function("() => window.lastTrack.readyState === 'ended'")
        assert not errors, errors
        browser.close()
        print(
            "PASS: microphone denial, capture, cancel, preview, PCM conversion, SDK, review, save and cross-device cancellation"
        )


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as folder,
        patch.object(db, "DB_PATH", str(Path(folder) / "voice.db")),
    ):
        study.create(1, "Physics", study.SAMPLE)
        server = dashboard.serve(1)
        try:
            exercise(server)
        finally:
            server.shutdown()
            server.server_close()
