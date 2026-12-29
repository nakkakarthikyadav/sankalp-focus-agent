"""Bundle the demo as one portable file, without reading the user's database."""

import base64
import json
from pathlib import Path
from urllib.parse import quote

import study

root = Path(__file__).resolve().parent
web = root / "web"


def read(name):
    return (web / name).read_text(encoding="utf-8")


def build():
    image = (
        "data:image/svg+xml;base64," + base64.b64encode((web / "hill.svg").read_bytes()).decode()
    )
    chevron = "data:image/svg+xml," + quote(read("chevron.svg").strip(), safe=" /:='")
    js = read("app.js")
    data = dict(
        questions=study.SAMPLE, coaches=study.COACHES, tips=study.TIPS, telugu=study.TELUGU_SAMPLE
    )
    js = "const sampleData = " + json.dumps(data) + ";\n" + read("offline.js") + "\n" + js
    js = js.replace(
        "The current sample will no longer be shown.",
        "This clears your current sample answers in this browser.",
    )
    js = js.replace("changed in Telegram", "changed in another tab")
    html = read("index.html").replace(
        '<link rel="stylesheet" href="style.css">', "<style>" + read("style.css") + "</style>"
    )
    html = html.replace('<script src="api.js" defer></script>', "")
    html = html.replace("chevron.svg", chevron)
    html = html.replace("hill.svg", image).replace('<script src="app.js" defer></script>', "")
    html = html.replace("</body>", "<script>\n" + js + "\n</script>\n</body>")
    (root / "demo" / "SankalpFocus.html").write_text(html, encoding="utf-8")


if __name__ == "__main__":
    build()
