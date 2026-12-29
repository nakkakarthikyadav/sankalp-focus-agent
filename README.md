# SankalpFocus - Voice-to-Action Laptop Focus Agent

A Telegram bot that turns a voice note or a text message into real action on your
Windows laptop. You say "Focus on physics for 30 minutes". The bot opens the right
workspace, closes Discord and Steam, and starts a timer.

During the session it watches the window in front. If YouTube, Instagram or Netflix
stays open too long, it sends a short Telugu-English voice nudge. At the end you get
a report: planned minutes, distracted minutes and the number of nudges.

Built for the **Sarvam Year-End Hackathon**.
Track: **Resolution 05 - Stop Procrastinating**.

---

## Problem and solution

### The problem

You sit down to study. Then Discord opens. Then a browser tab opens.
Thirty minutes are gone. The friction is small, but it is enough.
A planner app does not help here. The student needs the work to start, and the
distractions to stop, in the same minute.

### The solution

SankalpFocus is a Telegram-to-laptop agent. You talk to it in Telugu or English.
One message starts the work and stops the
distraction. It also shuts the door on the next distraction with a voice nudge that
is hard to ignore. At the end it shows the honest number of distracted minutes.
It also reads your assignment PDFs, translates them, and makes short audio notes.

---

## How a message is handled

```
Telegram message (text, voice, PDF or photo)
        |
        v
User ID lock  ->  other users get no reply
        |
        v
Sarvam Prism triage  (URGENT_TASK / DISTRACTION_EXCUSE / STUDY_QUERY)
        |
        v
Saaras v4 speech-to-text  (voice notes only)
        |
        v
Sarvam 105B action router  ->  strict JSON plan
        |
        v
Allowlisted local action  ->  VS Code, study PDF/scratchpad, taskkill, Ctrl+W, Explorer
        |
        v
Telegram reply  +  optional Bulbul voice check-in
```

The model never runs a command. It picks one action from a fixed list in `actions.py`,
and the bot forces the answer back into that list.

---

## Telegram commands

| Command or input | What happens |
| --- | --- |
| `/start` | Welcome text and the button menu |
| `/help` | The button menu |
| Text: "Focus on maths for 30 minutes" | Triage, plan, study workspace, media pause, voice check-in |
| Text: "Focus on Python for 30 minutes" | Same path, but VS Code opens in your coding folder |
| Text: "Close this tab" | One Ctrl+W to the active window |
| Text: "Open my study folder" | Documents opens in Explorer |
| Voice note | Saaras v4 transcribes, then the same action path runs |
| `/stop` | Ends the running session, stops its timer and watcher, sends the report |
| `/translate <text>` | Mayura translates the text to Telugu |
| `/autotranslate` | Turns automatic translation of your text on or off |
| `/dictate` | Turns dictate mode on or off: each voice note becomes a Markdown note |
| Voice note with caption `#dictate` | Saves that one voice note as a note |
| `/podcast <topic>` | Makes a two-speaker audio briefing and sends the audio |
| `/stats` | Today's focus minutes, completed sessions and saved deadlines |
| `/call` | Starts the voice call mode with the focus coach |
| `/endcall` | Stops the voice call mode |
| PDF or photo upload | Document AI reads it, the bot lists deadlines and topics, buttons offer a focus session |

The button menu has five buttons: 25m focus sprint, voice call, today's stats,
dictate note, and stop session.

### End report

When the timer ends, or when you send `/stop`, the bot sends:

```
Session report: "Physics chapter 5"
- Planned: 25 minutes
- Distracted: 1.6 minutes
- Nudges: 2
```

The same lines are spoken as a Bulbul voice note. "Distracted" minutes are the time
when YouTube, Instagram or Netflix was the window in front.

---

## The distraction watcher

During a focus session the bot reads the title of the window in front every 5 seconds.

- If the title contains YouTube, Instagram or Netflix for longer than
  `NUDGE_AFTER_SECONDS` (default 30 seconds), it sends one short Telugu-English
  text and a Bulbul voice nudge.
- At most one nudge every 2 minutes.
- If you leave the site, the timer for the nudge starts again.
- The watcher stops when the session ends, when you send `/stop`, or when a new
  session starts.

Only the site name and the time go to the database, in the `distractions` table.
The window title never leaves the laptop.

The watcher needs a Windows desktop, because it uses the Windows `GetForegroundWindow`
call. It does nothing on a computer without a screen.

---

## Key features

1. **Subject-aware workspace routing.** The bot reads the task name and picks the
   workspace. A coding task opens VS Code in your coding folder. A STEM task
   (physics, maths, chemistry) opens the matching study PDF or Word note, or a new
   scratchpad. No PDF is opened if no file name matches the task words.
2. **5-minute micro-starter problems.** Before the timer starts, Sarvam 105B writes
   3 small first steps for the task. A Bulbul voice tip follows them. This beats
   the "where do I start" pause.
3. **`/call` live voice negotiation.** The bot speaks with you and answers in text
   and voice. You can ask for a shorter session, or a different task, and the bot
   adjusts the plan.
4. **Assignment PDF deadline extraction.** Send a PDF or a photo. Document AI reads
   it. The bot lists the task, the topics and the deadlines, and offers focus
   buttons.
5. **Distraction watcher and honest end report.** The bot sees when YouTube,
   Instagram or Netflix stays in front, sends a voice nudge, and counts the
   distracted minutes for the end report.

The bot cannot check your screen content. There is no screenshot check and no
streak score. The end report shows planned minutes, distracted minutes and nudges.

## Sarvam AI products used

These are the Sarvam calls in the code.

| Sarvam product | Call in the code | Where it is used |
| --- | --- | --- |
| Saaras v4 | `speech_to_text.transcribe` | Turns a voice note into text; also makes the dictation note |
| Sarvam 105B | `chat.completions` | Reads your message and returns the JSON plan; writes the starter steps, the document summary, the podcast script and the deadline list; answers in the voice call mode |
| Sarvam Prism | `decisions.create` | Fast 3-way triage before the plan: urgent task, excuse, or study query |
| Bulbul v4 Flash | `text_to_speech.convert` | Speaks the check-in, the distraction nudge, the end report, the morning briefing and the podcast |
| Document AI | `doc_ai.parse` | Reads an assignment PDF or photo, so the bot can list deadlines and topics |
| Mayura Translate | `text.translate` | Translates task text and replies into Telugu |

Features built on these models:

| Feature | Models it uses |
| --- | --- |
| `/dictate` study notes | Saaras v4 transcribes, then the bot writes a Markdown note |
| `/call` voice coach | Saaras v4, Sarvam 105B and Bulbul v4 Flash in one loop |
| `/podcast` audio briefing | Sarvam 105B writes a two-speaker script, Bulbul v4 Flash speaks it |
| Morning briefing | Sarvam 105B picks the plan, Bulbul v4 Flash speaks it |

These features use the same six calls above. They are not separate services.

Notes on the calls:

- Thinking is turned off (`reasoning_effort=None`) on every Sarvam 105B call. With
  thinking on, the model spends its token budget on the hidden trace and returns
  empty text.
- Prism is a decision model, not a chat model. It returns a label. If your plan does
  not include Prism, the code falls back to a Sarvam 105B chat call with the same
  three labels.
- Bulbul and the podcast produce `.wav`. Telegram voice notes prefer OGG/Opus, so the
  bot tries `send_voice` first, then `send_audio`, then plain text.
- A long reply is split into short pieces before Bulbul, and the pieces are joined
  into one `.wav` file.

---

## Setup

### 1. Check the requirements

- Windows 10 or 11
- Python 3.10 or newer
- A Telegram account
- A Sarvam API key with access to the models above
- VS Code, if you want the coding workspace (the bot falls back with a message)

### 2. Install the packages

```bash
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

### 3. Add your settings

```bash
copy .env.example .env
```

`.env.example` has these placeholders:

| Name | What it is |
| --- | --- |
| `SARVAM_API_KEY` | Your key from the Sarvam dashboard |
| `TELEGRAM_BOT_TOKEN` | The token from @BotFather |
| `ALLOWED_USER_ID` | Your own Telegram numeric user ID |
| `NUDGE_AFTER_SECONDS` | Seconds on a distraction site before a nudge. Default 30 |

To find your user ID, talk to a bot like @userinfobot. Use the number, not your username.
Only this user gets a reply.

**Do not commit `.env`.** `.gitignore` already lists it, and it also lists `*.db`.

### 4. Run the bot

```bash
python bot.py
```

Keep this window open. The bot stops when the process stops. Press `Ctrl+C` to
stop it. Run one copy only: two copies with the same token give
`Conflict: terminated by other getUpdates request`.

Each incoming message adds one log line, `Update from <id>: <text>`. Use this line
to check that a message reached the bot.

Open your bot in Telegram, press **Start**, then send a text message or a voice note.
Start with a short session: `focus on physics chapter 5 for 5 minutes`.

---

## Privacy notes

- **User ID lock.** Every handler and every button checks `ALLOWED_USER_ID` first.
  Other users get no reply at all.
- **Window titles stay local.** The watcher reads the active window title in memory.
  It saves only the site name and the time to `sankalp.db`.
- **No screenshots.** The bot does not take or send screenshots.
- **No model output is run.** The model picks one action name. The bot checks that
  name against a fixed list. Anything else becomes a plain text reply.
- **Voice notes are deleted.** Telegram audio goes to a temp file, is transcribed,
  and is removed in a `finally` block. `.gitignore` also blocks audio files.
- **Local files only.** The bot writes notes, podcast scripts and audio to
  `Documents\SankalpNotes`, and rows to `sankalp.db` in the project folder.
- **Fixed local actions.** Focus mode runs `taskkill` only for `Discord.exe` and
  `Steam.exe`. Tab close is one Ctrl+W. Folder open is Explorer on `Documents`.
- **Your messages go to Sarvam.** Text, voice and documents you send are used for
  the Sarvam calls listed above. Nothing else is sent.

---

## Project files

```
.
├── bot.py              # Telegram bot, commands, timer, watcher, reports
├── sarvam_suite.py     # The Sarvam AI calls
├── actions.py          # Allowlisted Windows automation
├── db.py               # SQLite store: focus_sessions, deadlines, distractions
├── requirements.txt    # Python packages
├── .env.example        # Required settings, as placeholders
├── .gitignore          # Keeps secrets, audio and the database out of git
├── sankalp_focus_demo_20s.mp4   # Short demo video
├── sankalp_focus_demo_30s.mp4   # Short demo video
└── README.md
```

The database has three tables:

- `focus_sessions`: task, planned minutes, status, distracted seconds, nudges
- `deadlines`: title, due information
- `distractions`: session id, site name, time

---

## Limits today

- The watcher reads the window title every 5 seconds, so a very short visit can be
  missed. Distracted minutes are saved at each check.
- The watcher knows only YouTube, Instagram and Netflix. Add a site in
  `DISTRACTION_SITES` in `bot.py` to watch one more.
- The watcher needs the Windows desktop. It does not work on a headless machine.
- The timer needs the job queue. Without it, the bot starts focus mode and says the
  timer is not available.
- `taskkill` closes Discord and Steam fully. Unsaved work in those apps is lost.
- "Close this tab" sends one Ctrl+W to the active window. Make the browser the active
  window first.
- Focus mode minimizes all windows with Win+D. Save your work before you start.
- Saaras v4 works best on clips under 30 seconds.
- Document AI runs as a job. A long PDF can take up to about a minute.
- The end report counts nudges and distracted time. It cannot prove what you did on
  the screen.
- Prism needs a plan that includes it. The chat fallback keeps triage working without it.
- One bot process per token. Two running copies make Telegram answer with
  `Conflict: terminated by other getUpdates request`.
