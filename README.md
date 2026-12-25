# Voice-to-Action Laptop Focus Agent

A Telegram bot that turns your voice into action on your Windows laptop.
You say "Focus on physics for 30 minutes" or "Close this tab".
The bot opens VS Code, closes Discord and Steam, and gives you a short push back.

Built for the **Sarvam Year-End Hackathon**.
Track: **Resolution 05 - Stop Procrastinating**.

---

## The problem

You sit down to study. Then Discord opens. Then a browser tab opens.
Thirty minutes are gone. The friction is small, but it is enough.

This agent removes the friction. It takes one short voice note and does the boring part:
it starts the work and stops the distraction.

---

## What it does

| You say (text or voice) | What happens |
| --- | --- |
| "Focus on maths for 30 minutes" | VS Code opens. Discord and Steam close. |
| "Close this tab" | The active browser tab closes. |
| "Open my study folder" | Your Documents folder opens in Explorer. |
| Anything else | A short motivating reply in your language or code-mix. |

You can speak in English, Hindi, or a mix of both.

---

## How it uses Sarvam AI

The project uses two Sarvam models, one after the other.

**1. Saaras Speech-to-Text (`saaras:v4`)**

You send a Telegram voice note. The bot downloads the `.ogg` file to a temp file.
It sends the audio to `client.speech_to_text.transcribe` and gets the transcript back.
The temp file is deleted in a `finally` block, so no audio stays on disk.

**2. Sarvam-105B Chat Completions**

The bot sends the transcript, or your text, to `client.chat.completions`.
A system prompt makes the model answer with one JSON object only:

```json
{
  "action": "start_focus",
  "task_name": "Maths revision",
  "minutes": 30,
  "reply": "Chalo, 30 minutes deep focus. Phone door."
}
```

The model picks one action from a fixed list: `start_focus`, `close_tab`, `open_folder`, or `chat`.
It also writes the `reply` in the same language you used.

**Fallback:** Sarvam has deprecated the old `sarvam-m` model.
`bot.py` has one constant, `CHAT_MODEL`, set to `sarvam-m`.
If a chat call fails, change that line to `sarvam-105b`.

---

## Safety guardrails

The agent can control your laptop, so it has two hard limits.

**1. Telegram User ID lock**

`ALLOWED_USER_ID` is the only Telegram account the bot answers.
Every handler checks `update.effective_user.id == int(ALLOWED_USER_ID)` before it does anything.
Other users get no reply at all. There is no admin panel, no sign-up, and no open door.

**2. Allowlisted local actions**

The model cannot run shell commands. It can only name one action from the list in `actions.py`:

- `start_focus_mode(task_name, minutes)` calls `subprocess.Popen(["code"])` and `taskkill /F /IM Discord.exe` and `taskkill /F /IM Steam.exe`. If a program is not running, the error is ignored.
- `close_distraction_tab()` calls `pyautogui.hotkey("ctrl", "w")` one time.
- `open_study_folder(folder_path=None)` calls `subprocess.Popen(["explorer", ...])`.

The bot parses the JSON safely, then forces the action back into this list.
If the model sends anything else, the action becomes `chat`, which only replies.

---

## Project files

```
.
├── bot.py              # Telegram bot, Sarvam STT and chat, action dispatch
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

### 2. Install the packages

```bash
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

### 3. Add your settings

Copy the example file and fill in your values:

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
Saaras speech-to-text for voice notes. Sarvam-105B chat completions with a strict JSON plan.
Allowlisted actions: start focus, close tab, open folder.

**Day 2 - Bulbul TTS voice check-ins**
Use Sarvam Bulbul text-to-speech to send a short voice message when a focus block starts and when it ends.
The bot asks "How is it going?" in your language. You answer with a voice note, and it updates the plan.

**Day 3 - Sarvam Vision assignment PDF parsing**
Use Sarvam Vision to read an assignment PDF you send to the bot.
The bot pulls out deadlines and topics, then suggests a focus schedule for the week.

**Day 4 - Focus timer and progress log**
Real timers, not just a message. The bot checks in during the block and logs focus minutes to a local file.
A simple `/week` command shows your total.

**Day 5 - Polish and demo**
Better prompts for Indian language code-mix. Error handling and rate limits.
Record the demo video and finish the submission.

---

## Limits today

- The `minutes` value is in the reply only. There is no real timer yet. That is Day 4.
- `taskkill` closes Discord and Steam fully. Unsaved work in those apps will be lost.
- `close_distraction_tab` sends one Ctrl+W to the active window. Make the browser the active window first.
- Speech-to-text works best on clips under 30 seconds. Send shorter voice notes.
