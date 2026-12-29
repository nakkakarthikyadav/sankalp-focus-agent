"""One local study library per Telegram user. No dependencies outside Python."""

import json
import re
import time
from datetime import datetime

import db

COACHES = {
    "Anna": "రా, కలిసి చేద్దాం. ఒక్క ప్రశ్నతో మొదలు పెడదాం!",
    "Strict": "ఇప్పుడు ఒక్క ప్రశ్న. రెండు నిమిషాల్లో మొదటి వాక్యం రాయి.",
    "Calm": "నెమ్మదిగా ఊపిరి తీసుకో. ఒక్క చిన్న అడుగు చాలు.",
}
RESCUE = {
    "translate": "Explain in Telugu",
    "split": "Break it down",
    "overwhelmed": "Too much to do",
    "afraid": "Afraid to be wrong",
    "challenge": "I’m bored",
    "rest": "I’m tired",
    "start": "Help me start",
    "return": "I got distracted",
}
TIPS = {
    "split": "1. List what you know.\n2. Underline what is being asked.\n3. Connect the two with one rule or example.",
    "overwhelmed": "Cover the other questions. Pick one word in this question you recognise and explain it in one sentence.",
    "afraid": "Try a rough answer starting with “My guess is …”. You can edit it before saving. This sheet is ungraded.",
    "challenge": "Make it a challenge. Explain this idea to a younger friend in twelve words or fewer. Then add one example.",
    "rest": "Look away from the screen and relax your shoulders. Take three slow breaths, then read just the first line.",
    "start": "Try a two-minute first draft. Finish the sentence “What I know so far is …”",
    "return": "Put the other tab aside. Read the question aloud once, then describe the first thing that comes to mind.",
}
TELUGU_SAMPLE = [
    "న్యూటన్ మొదటి గమన నియమాన్ని మీ సొంత మాటల్లో చెప్పండి.",
    "బస్సు అకస్మాత్తుగా ఆగినప్పుడు ప్రయాణికులు ఎందుకు ముందుకు వాలుతారు?",
    "2 కిలోల ద్రవ్యరాశి ఉన్న వస్తువుపై 10 న్యూటన్ల నికర బలం పనిచేస్తే దాని త్వరణం ఎంత?",
    "న్యూటన్ మూడవ గమన నియమానికి రోజువారీ జీవితంలో ఒక ఉదాహరణ చెప్పండి.",
    "బలం మారకుండా ద్రవ్యరాశి రెట్టింపైతే త్వరణం ఎలా మారుతుంది?",
]
SAMPLE = [
    "State Newton’s first law of motion in your own words.",
    "Why do passengers lean forward when a moving bus stops suddenly?",
    "What is the acceleration of a 2 kg object when a net force of 10 N acts on it?",
    "Give an everyday example of Newton’s third law.",
    "How does doubling the mass change acceleration if the force stays the same?",
]


class Stale(ValueError):
    """Another client changed the current question."""


def clean(value, limit):
    if not isinstance(value, str) or not 0 < len(value.strip()) <= limit:
        raise ValueError(f"Enter between 1 and {limit} characters.")
    return value.strip()


def create(uid, title, prompts, due=""):
    if not 1 <= len(prompts) <= 20:
        raise ValueError("Send 1 to 20 questions, one per line.")
    questions = [{"prompt": clean(p, 800), "answer": "", "saved": None} for p in prompts]
    title = clean(title, 90)
    with db._db() as con:
        key = con.execute(
            "INSERT INTO sheets(owner,title,questions,created,due) VALUES (?,?,?,?,?)",
            (uid, title, json.dumps(questions), int(time.time()), due[:100]),
        ).lastrowid
        con.execute(
            "INSERT INTO learners(owner,current) VALUES (?,?) ON CONFLICT(owner) DO UPDATE SET current=excluded.current",
            (uid, key),
        )
    return key


def choose(uid, key):
    with db._db() as con:
        if not con.execute(
            "UPDATE learners SET current=? WHERE owner=? AND EXISTS(SELECT 1 FROM sheets WHERE owner=? AND id=?)",
            (key, uid, uid, key),
        ).rowcount:
            raise Stale("Sheet unavailable. Try /library.")


def library(uid):
    with db._db() as con:
        return [
            dict(r)
            for r in con.execute(
                "SELECT id,title FROM sheets WHERE owner=? ORDER BY id DESC", (uid,)
            )
        ]


def coach(uid, name=None):
    with db._db() as con:
        if name is not None:
            if name not in COACHES:
                raise ValueError("Choose Anna, Strict or Calm.")
            con.execute(
                "INSERT INTO learners(owner,coach) VALUES (?,?) ON CONFLICT(owner) DO UPDATE SET coach=excluded.coach",
                (uid, name),
            )
        row = con.execute("SELECT coach FROM learners WHERE owner=?", (uid,)).fetchone()
        return row[0] if row else "Anna"


def prefer(uid, key, action):
    """Remember one explicitly selected strategy. Empty string forgets it."""
    if action != "" and action not in RESCUE:
        raise ValueError("Unknown strategy.")
    with db._db() as con:
        con.execute("BEGIN IMMEDIATE")
        data = _read(con, uid)
        if not data or data["key"] != key or (action and not data["next"]):
            raise Stale("Your worksheet changed. Open the latest question.")
        if action:
            con.execute(
                "INSERT INTO coaching_preferences(owner,strategy) VALUES (?,?) "
                "ON CONFLICT(owner) DO UPDATE SET strategy=excluded.strategy",
                (uid, action),
            )
        else:
            con.execute("DELETE FROM coaching_preferences WHERE owner=?", (uid,))


def _read(con, uid):
    row = con.execute(
        "SELECT s.*,l.coach FROM sheets s JOIN learners l ON l.current=s.id AND l.owner=s.owner WHERE l.owner=?",
        (uid,),
    ).fetchone()
    if not row:
        return None
    data = dict(row)
    del data["owner"]
    preference = con.execute(
        "SELECT strategy FROM coaching_preferences WHERE owner=?", (uid,)
    ).fetchone()
    data["preferred"] = preference[0] if preference and preference[0] in RESCUE else ""
    questions = data["questions"] = json.loads(data["questions"])
    data["done"] = sum(bool(q["answer"]) for q in questions)
    data["total"] = len(questions)
    data["next"] = next((q["prompt"] for q in questions if not q["answer"]), "")
    data["key"] = f"{data['id']}.{data['version']}"
    data["first"] = questions[0]["saved"] - data["created"] if data["done"] else None
    data["greeting"] = COACHES[data["coach"]]
    return data


def current(uid):
    with db._db() as con:
        return _read(con, uid)


def change(uid, key, value, edit=False):
    """Serialize browser and Telegram writes. Old Save buttons cannot advance twice."""
    with db._db() as con:
        con.execute("BEGIN IMMEDIATE")
        data = _read(con, uid)
        if not data or data["key"] != key or not data["next"]:
            raise Stale("This question changed. Use /resume to see your latest progress.")
        item = data["questions"][data["done"]]
        if edit:
            item["prompt"] = clean(value, 800)
        else:
            item.update(answer=clean(value, 3000), saved=int(time.time()))
            con.execute(
                """UPDATE focus_sessions SET recovery_seconds=max(0, ?-requested_at), requested_at=NULL,
                   recoveries=recoveries+1
                   WHERE sheet_id=? AND requested_at IS NOT NULL AND status='active'
                   AND datetime(created_at, '+'||duration_minutes||' minutes') >= datetime('now','localtime')""",
                (item["saved"], data["id"]),
            )
        con.execute(
            "UPDATE sheets SET questions=?, version=version+1 WHERE id=?",
            (json.dumps(data["questions"]), data["id"]),
        )
        return _read(con, uid)


def summary(data):
    first = data["first"]
    text = f"{data['done']}/{data['total']} answers saved"
    if first is not None:
        text += f" · First answer in {first // 60}m {first % 60}s from import"
    if data["due"]:
        text += f"\nDue · {data['due']}"
    return text


def export(data):
    """Render user content as literal Markdown blocks, including HTML or links."""

    def literal(value):
        return "\n".join("    " + line for line in value.splitlines())

    lines = [
        "# SankalpFocus · Study sheet",
        literal(data["title"]),
        summary(data).split("\n")[0],
        "Student answers · ungraded · times shown in laptop local time",
    ]
    if data["due"]:
        lines.append(literal("Due: " + data["due"]))
    for i, q in enumerate(data["questions"], 1):
        lines.extend([f"## Question {i}", literal(q["prompt"])])
        if q["answer"]:
            lines.extend(
                [
                    datetime.fromtimestamp(q["saved"]).strftime("Saved %Y-%m-%d at %H:%M"),
                    literal(q["answer"]),
                ]
            )
        else:
            lines.append("Next to answer" if i == data["done"] + 1 else "Open")
    return "\n\n".join(lines) + "\n"


def activity(title, topic):
    """A local hint only. Never send the title to an API or write it to disk."""
    lower = title.casefold()
    site = next(
        (
            s
            for s in ("YouTube", "Instagram", "Netflix")
            if re.search(r"\b" + s.lower() + r"\b", lower)
        ),
        None,
    )
    if site == "YouTube":
        stop = set(
            "the with that this focus video youtube assignment what solve explain question notes from minutes your study worksheet".split()
        )
        words = set(re.findall(r"\w{4,}", topic.casefold())) - stop
        if words.intersection(re.findall(r"\w+", lower)):
            return None
    return site
