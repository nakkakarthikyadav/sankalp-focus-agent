# SankalpFocus - Voice-to-Action Laptop Focus Agent

A Telegram bot that turns your voice into action on your Windows laptop.
You say "Focus on physics for 30 minutes" or "Close this tab".
The bot opens the right workspace for the subject, closes Discord and Steam,
and sends a Telugu voice check-in.

Built for the **Sarvam Year-End Hackathon**.
Track: **Resolution 05 - Stop Procrastinating**.

---

## The problem

You sit down to study. Then Discord opens. Then a browser tab opens.
Thirty minutes are gone. The friction is small, but it is enough.

SankalpFocus removes the friction. One voice note starts the work and stops the distraction.
It also reads your assignment PDFs, translates them, and makes short audio notes you can listen to.

---

## Architecture

Every message follows the same path:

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

### The 8 Sarvam AI products in SankalpFocus

| # | Product | Model or API | What it does in SankalpFocus | Code |
| --- | --- | --- | --- | --- |
| 1 | Saaras v4 | `speech_to_text.transcribe` | Turns your Telegram voice note into text | `bot.py`, `sarvam_suite.py` |
| 2 | Sarvam 105B | `chat.completions` | Reads the message and returns the JSON action plan | `bot.py` |
| 3 | Sarvam Prism | `decisions.create` | Fast 3-way triage before the router: urgent task, excuse, or study query | `sarvam_suite.py` |
| 4 | Bulbul v4 Flash | `text_to_speech.convert` | Speaks the check-in when a focus block starts | `sarvam_suite.py` |
| 5 | Document AI | `doc_ai.parse` | Reads uploaded assignment PDFs and photos, then finds deadlines and topics | `sarvam_suite.py` |
| 6 | Mayura Translate | `text.translate` | Translates task text and replies into Telugu or another Indian language | `sarvam_suite.py` |
| 7 | Dictate Mode | Saaras v4 + local Markdown writer | Saves long study dictation as a dated `.md` note in `Documents\SankalpNotes` | `sarvam_suite.py` |
| 8 | Content Studio audio briefs | Sarvam 105B + Bulbul v4 Flash | Writes a two-speaker podcast script and speaks it as an audio briefing | `sarvam_suite.py` |

Prism is a decision model, not a chat model. It returns a label with a confidence score, so there is no text to parse.
If Prism is not available on your plan, the code falls back to a Sarvam 105B chat call with the same three labels.

Bulbul and the podcast use `.wav` output. Telegram voice notes prefer OGG/Opus, so the bot tries `reply_voice` first and falls back to `reply_audio`.

---

## Telegram commands

| Command or input | What happens |
| --- | --- |
| `/start` | Welcome message with the command list and the button menu |
| `/help` | Button menu: 25m focus sprint, voice call, today's stats, dictate note |
| Text: "Focus on maths for 30 minutes" | Prism triage, 105B router, the study workspace opens, Discord and Steam close, voice check-in |
| Text: "Focus on Python for 30 minutes" | Same path, but VS Code opens in your coding folder |
| Text: "Close this tab" | The active browser tab closes |
| Text: "Open my study folder" | Documents opens in Explorer |
| Voice note | Saaras v4 transcribes, then the same action path runs |
| `/translate <text>` | Mayura translates the text to Telugu |
| `/autotranslate` | Toggles automatic translation of incoming text |
| `/dictate` | Toggles dictate mode: each voice note becomes a Markdown note |
| Voice note with caption `#dictate` | Saves that one voice note as a note, without changing the mode |
| `/podcast <topic>` | Makes a two-speaker audio briefing and sends the audio |
| PDF or photo upload | Document AI reads it, 105B lists deadlines, buttons offer a focus session |

After a document summary, the bot shows three buttons: **Focus 25 min**, **Focus 45 min**, and **Not now**.
A button starts focus mode and sends a voice check-in.

### One-tap menu for testers

`/help` sends four buttons, so a judge can try every feature without typing:

| Button | Callback data | What it does |
| --- | --- | --- |
| 🚀 25m Focus Sprint | `menu:focus` | Runs focus mode for 25 minutes on your last task, then sends the voice check-in |
| 📞 Voice Call | `menu:call` | Turns on call mode and speaks the coach greeting |
| 📊 Today's Stats | `menu:stats` | Shows today's focus minutes, completed sessions and saved deadlines |
| 🎙️ Dictate Note | `menu:dictate` | Turns dictate mode on or off |

Every button goes through the same user ID lock as the commands.

### Subject-aware workspace routing (Coding vs. STEM/Theory)

The 105B router now also returns `"workspace_type": "coding"` or `"study"`, so focus mode
opens the workspace that fits the subject instead of VS Code every time.

| Task words | Workspace type | What opens |
| --- | --- | --- |
| Python, C, Java, DSA, git, code, project | `coding` | VS Code, in `Documents\Code` when that folder exists |
| Physics, Math, Chemistry, theory, exam, notes | `study` | The newest matching `.pdf` or `.docx` from Documents or Downloads, then a session scratchpad |

When the model sends no type, `actions.detect_workspace_type()` picks one from the task words.
Any task without a coding word becomes a study task.

For a study task, focus mode makes `Documents\SankalpNotes\<task>_session.md`.
The file holds the date, the task, the minutes and the three starter steps, so the screen
shows real problems at once. It opens with the default Windows program, like Notepad or Word.

### Starter steps that match the subject

`generate_micro_starters()` asks Sarvam 105B for three 5-minute steps that fit the topic:
a named formula or numerical for Physics or Chemistry, a sum for Math, a function or loop
for coding, and real questions for theory. The answer is capped at 600 tokens, because a
cut answer can come back empty. An empty answer is logged with the full response, and the
three local steps fill the gap, so the user always gets three steps.

### 8:00 AM voice briefing

`job_queue.run_daily` sends one morning briefing at 08:00 local time, every day.
The bot reads `deadlines` and yesterday's rows in `focus_sessions` from `db.py`, then sends:

- A short text list of the saved deadlines.
- Yesterday's focus minutes and completed sessions.
- The same message as a Bulbul voice note in Telugu and English code-mix.

If a step fails, the text still goes out. If the database is empty, the briefing says so and asks for an assignment PDF.

---

## Safety guardrails (local Windows execution)

This bot can control your laptop. It has these hard limits.

**1. Telegram User ID lock**

`ALLOWED_USER_ID` is the only Telegram account the bot answers.
Every handler checks `update.effective_user.id == int(ALLOWED_USER_ID)` before it does anything.
This includes the button callback. Other users get no reply, no error, and no hint that the bot exists.

**2. Allowlisted local actions**

The model cannot run shell commands. It can only name one action from the list in `actions.py`:

| Function | What it runs |
| --- | --- |
| `start_focus_mode(task, minutes, workspace_type, starter_content)` | Pauses media, minimizes windows, runs `taskkill /F /IM Discord.exe` and `taskkill /F /IM Steam.exe`, then opens the coding or study workspace |
| `close_distraction_tab()` | `pyautogui.hotkey("ctrl", "w")`, one time |
| `open_study_folder(path=None)` | `subprocess.Popen(["explorer", ...])`, default is `Documents` |

The bot parses the model JSON safely, then forces the action back into this list.
If the model sends anything else, the action becomes `chat`, which only replies with text.

**3. Missing programs do not stop the run**

`taskkill` errors are read, not raised. If Discord is not running, focus mode still starts.
If VS Code is not on the PATH, the status message says so and the rest continues.

**4. Audio files are temporary**

Telegram voice notes are downloaded to a temp file, transcribed, then deleted in a `finally` block.
`.gitignore` also blocks `.env`, `*.ogg`, and `*.wav` from git.

**5. No silent data changes**

The bot writes only two kinds of files: note and podcast files in `Documents\SankalpNotes`.
It does not change your documents, settings, or accounts.

---

## Project files

```
.
├── bot.py              # Telegram bot, triage, router, commands, handlers
├── sarvam_suite.py     # The six Sarvam AI features
├── actions.py          # Allowlisted Windows automation functions
├── requirements.txt    # Python packages
├── .env.example        # Required settings, as placeholders
├── .gitignore          # Keeps secrets and audio files out of git
└── README.md
```

---

## Setup

### 1. Check the requirements

- Windows 10 or 11
- Python 3.10 or newer
- VS Code on your PATH, so the `code` command works
- A Telegram account
- A Sarvam API key with access to the models above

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

`.env.example` has three placeholders:

| Name | What it is |
| --- | --- |
| `SARVAM_API_KEY` | Your key from the Sarvam dashboard |
| `TELEGRAM_BOT_TOKEN` | The token from @BotFather |
| `ALLOWED_USER_ID` | Your own Telegram numeric user ID |

To find your user ID, talk to a bot like @userinfobot. Use the number, not your username.

**Do not commit `.env`.** `.gitignore` already lists it.

### 4. Run the bot

```bash
python bot.py
```

Open your bot in Telegram, press **Start**, then send a text message or a voice note.

---

## 5-day roadmap

**Day 1 - Core voice and text laptop control**
Telegram bot with an async Application builder. User ID lock on every handler.
Saaras speech-to-text for voice notes. Sarvam 105B plan with a strict JSON format.
Allowlisted actions: start focus, close tab, open folder.

**Day 2 - Bulbul TTS voice check-ins**
Bulbul v4 Flash sends a short voice message when a focus block starts.
It asks "How is it going?" in your language, and you answer with a voice note.

**Day 3 - Assignment parsing, one-tap menu, morning briefing**
Document AI reads an assignment PDF or photo you send to the bot.
The bot pulls out deadlines and topics, then offers a focus session.
`/help` adds an inline button menu, and an 8:00 AM job sends a voice briefing
with the saved deadlines and yesterday's focus streak.

**Day 4 - Prism triage, Mayura translate, dictate and podcast**
SankalpFocus adds fast triage, translation to Indian languages, hands-free Markdown notes, and audio briefings.

**Day 4b - Subject-aware workspace routing**
Focus mode picks a coding or a study workspace from the task. Study tasks get the matching
PDF, a fresh `SankalpNotes` scratchpad with the three starter steps, and a proof-of-work
check that accepts equations and notes instead of asking for VS Code.

**Day 5 - Polish and demo**
Better prompts for Indian language code-mix. Error handling and rate limits.
Record the demo video and finish the submission.

---

## Proof of work at the end of a sprint

When the timer ends, the bot takes one screenshot, reads the screen text with Document AI,
and asks Sarvam 105B if the screen shows work on this task. The screenshot is deleted at once.

- A coding task passes with an editor, code, or a terminal.
- A study task passes with equations, notes, a textbook PDF, or the `SankalpNotes` scratchpad.
  VS Code is not needed.
- Games, YouTube, Instagram, WhatsApp and an empty desktop do not pass.

## Limits today

- The timer needs the job queue. Without it, the bot still starts focus mode and says the timer is not available.
- `taskkill` closes Discord and Steam fully. Unsaved work in those apps will be lost.
- `close_distraction_tab` sends one Ctrl+W to the active window. Make the browser the active window first.
- Saaras v4 works best on clips under 30 seconds. Send shorter voice notes.
- Document AI runs as a job. A long PDF can take up to about a minute.
- Prism needs a plan that includes it. The chat fallback keeps triage working without it.
