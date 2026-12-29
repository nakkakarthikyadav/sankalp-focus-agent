"""Capture the offline sample locally in a fresh Chromium profile for the demo film."""

from pathlib import Path
import time

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "capture"
SAMPLE = ROOT / "demo" / "SankalpFocus.html"

# This presentation frame surrounds the real file. It never injects sample progress.
FRAME = """<!doctype html><meta charset=utf-8><style>
body{font-family:"Segoe UI",Arial,sans-serif;background:#103e38;margin:0;color:white;display:grid;grid-template-columns:510px 1fr;align-items:center;height:1080px}
iframe,pre{width:1380px;height:1026px;border:0;border-radius:23px;background:white;margin:0}
main{height:930px;padding:0 52px;display:flex;flex-direction:column;justify-content:space-between}
b{font-size:36px;letter-spacing:-1px}b span,small{color:#ffb881}
h1{font-size:58px;line-height:1.08;letter-spacing:-1.8px;margin:26px 0}
p{font-size:28px;line-height:1.42;color:#d5eae3}
small,footer{font-size:18px;font-weight:bold;letter-spacing:1.6px}
footer{color:#b6d9cb}#pointer{border-radius:50%;height:34px;width:34px;border:3px solid #ff985e;background:#ffae6b66;position:absolute;pointer-events:none}
pre{box-sizing:border-box;color:#103e38;white-space:pre-wrap;padding:65px;font:25px/1.55 Consolas,monospace;overflow:hidden}
</style><body><main><b>Sankalp<span>Focus</span></b><section><small>INTERACTIVE SAMPLE</small>
<h1>One video.<br>Five unfinished questions.</h1><p>How do you get back to the question you left behind?</p></section>
<footer>RESOLUTION 05 &nbsp; / &nbsp; SARVAM</footer></main><iframe src="SAMPLE_URL"></iframe><div hidden id="pointer"></div></body>"""


def record():
    OUT.mkdir(exist_ok=True)
    wrapper = OUT / "presentation.html"
    wrapper.write_text(FRAME.replace("SAMPLE_URL", SAMPLE.as_uri()), encoding="utf-8")
    viewport = dict(width=1920, height=1080)
    with sync_playwright() as engine:
        browser = engine.chromium.launch()
        context = browser.new_context(offline=True, viewport=viewport)
        page = context.new_page()
        page.set_default_timeout(7000)
        page.goto(wrapper.as_uri())
        frame = page.frames[1]
        expect(frame.locator("#count")).to_have_text("0 / 5 saved")
        frame.locator("body").screenshot(path=OUT / "study-room.png")
        start = time.monotonic()
        frames = 0

        def hold(until):
            nonlocal frames
            while time.monotonic() - start < until:
                stamp = round((time.monotonic() - start) * 1000)
                page.screenshot(path=OUT / f"{stamp:06}.jpg", type="jpeg", quality=94)
                frames += 1
                page.wait_for_timeout(155)

        def chapter(at, title, caption):
            hold(at)
            page.evaluate(
                """([title,caption])=>{
                document.querySelector('h1').textContent=title;
                document.querySelector('p').textContent=caption
            }""",
                [title, caption],
            )

        def click(at, selector):
            hold(at - 0.5)
            target = frame.locator(selector)
            target.scroll_into_view_if_needed()
            rect = target.bounding_box()
            page.evaluate(
                """([x,y])=>{
               const cursor=document.querySelector('#pointer');
               cursor.style.left=x+'px';cursor.style.top=y+'px';cursor.hidden=false;
            }""",
                [rect["x"] + rect["width"] / 2 - 20, rect["y"] + rect["height"] / 2 - 20],
            )
            hold(at)
            target.click()
            page.evaluate("document.querySelector('#pointer').hidden=true")

        chapter(
            6.9,
            "Start with one question.",
            "Open the browser sample and try a worksheet. No account needed.",
        )
        chapter(
            14,
            "From PDF to study plan.",
            "The Windows bot uses Sarvam Document AI on Telegram uploads. Here we use a sample plan.",
        )
        chapter(
            21.7,
            "Learn in two languages.",
            "Try a Telugu prompt. Choose which hint your coach should remember.",
        )
        click(22.8, "#rescue")
        click(24.2, '[data-tip="translate"]')
        click(27, "#remember")
        click(28.5, "#rescue")
        chapter(
            29.5,
            "A gentle way back.",
            "The sample simulates a YouTube distraction. Your tabs stay private.",
        )
        click(31.7, "#nudge")
        click(36.1, '[value="return"]')
        expect(frame.locator("#metrics")).to_contain_text("Back on task")
        chapter(
            38.1,
            "Use your own words.",
            "The live bot uses Saaras. This sample transcript is ready for you to edit.",
        )
        click(40.2, "#voice")
        click(43, "#save")
        click(44.4, "#voice")
        frame.locator("#answer").fill(
            "Net force zero ayithe, an object at rest stays at rest. A moving object keeps the same speed and direction."
        )
        click(46.6, "#save")
        chapter(
            47,
            "Count saved answers.",
            "Recovery time runs from the return request to the next confirmed save.",
        )
        click(48.8, "#save")
        expect(frame.locator("#metrics")).to_contain_text("1 completed")
        click(51.8, "summary")
        chapter(54.7, "Keep your work.", "The downloaded sheet has the exact answer you confirmed.")
        with page.expect_download() as dl:
            click(55.6, "#export")
        sheet = dl.value.path().read_text(encoding="utf-8")
        assert "1/5 saved" in sheet and "same speed" in sheet
        page.evaluate(
            """text => {
          const pre = document.createElement('pre'); pre.textContent=text;
          document.querySelector('iframe').hidden=true;document.body.append(pre);
        }""",
            sheet,
        )
        hold(59.1)
        page.evaluate(
            "document.querySelector('pre').remove();document.querySelector('iframe').hidden=false"
        )
        frame.evaluate("location.reload()")
        expect(frame.locator("#count")).to_have_text("1 / 5 saved")
        chapter(
            59.6,
            "Next up, question two.",
            "Your answers are here when you come back. Try a question yourself.",
        )
        hold(63.5)
        print(f"Captured {frames} frames with real browser timestamps.")
        wrapper.unlink()
        browser.close()


if __name__ == "__main__":
    record()
