"""Open the unzipped HTML directly, without a server, network or API keys."""

from pathlib import Path

from playwright.sync_api import expect, sync_playwright

DEMO = Path(__file__).resolve().parents[1] / "demo" / "SankalpFocus.html"


def exercise():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(offline=True)
        page = context.new_page()
        page.set_default_timeout(8000)
        errors, external = [], []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("dialog", lambda dialog: dialog.accept())

        def check_request(request):
            if request.url.startswith(("http:", "https:")):
                external.append(request.url)

        page.on("request", check_request)
        page.goto(DEMO.as_uri())
        count = page.locator("#count")
        expect(count).to_have_text("0 / 5 saved")
        page.select_option("#coach", "Calm")
        page.click("#rescue")
        page.click('[data-tip="split"]')
        expect(page.locator("#tip")).not_to_be_empty()
        page.click('[data-tip="translate"]')
        expect(page.locator("#tip")).to_contain_text("న్యూటన్")
        page.click("#remember")
        page.click("#rescue")
        page.click("#nudge")
        page.click('[value="study"]')
        expect(page.locator("#metrics")).to_contain_text("0 return requests")
        page.click("#nudge")
        page.click('[value="return"]')
        expect(page.locator("#metrics")).to_contain_text("Back on task")
        answer = "జడత్వం means inertia. <example>"
        for n in range(5):
            page.click("#voice")
            page.click("#save")
            expect(count).to_have_text(f"{n} / 5 saved")
            if n == 0:
                page.click("#voice")
                page.fill("#answer", answer)
                page.click("#save")
            page.click("#save")
            expect(count).to_have_text(f"{n + 1} / 5 saved")
            if n == 0:
                page.reload()
                expect(count).to_have_text("1 / 5 saved")
                expect(page.locator("#coach")).to_have_value("Calm")
                expect(page.locator("#metrics")).to_contain_text("1 completed")
                page.click("#rescue")
                expect(page.locator(".choices button").first).to_have_text("Explain in Telugu")
                page.click("#forget")
                expect(page.locator("#remembered")).to_be_hidden()
                page.click("#rescue")
                page.click("summary")
                expect(page.locator("details p")).to_have_text(answer)
                for width in (320, 390, 768, 1024, 1360):
                    page.set_viewport_size({"width": width, "height": 850})
                    assert page.evaluate("document.body.scrollWidth <= innerWidth"), width
        with page.expect_download() as download:
            page.click("#finish")
        sheet = download.value.path().read_text(encoding="utf-8")
        assert "5/5 saved" in sheet and answer in sheet
        assert "Returns followed by a save · 1" in sheet
        page.click("#reset")
        expect(count).to_have_text("0 / 5 saved")
        page.reload()
        expect(count).to_have_text("0 / 5 saved")
        assert not errors, errors
        assert not external, external
        browser.close()
        print("PASS: offline HTML, five widths, review, edit, reload, export and reset")


if __name__ == "__main__":
    exercise()
