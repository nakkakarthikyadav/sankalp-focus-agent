# SankalpFocus

**Turn one unfinished assignment into a study sheet, one spoken answer at a time.**

[Sarvam Year-End Hackathon](https://www.sarvam.ai/year-end-hackathon) · Resolution 05 · Stop Procrastinating

[Try the interactive demo](https://sankalpfocus.plainsun10.chatgpt.site/) · [Watch the 64-second walkthrough](https://sankalpfocus.plainsun10.chatgpt.site/watch/) · [Download the interactive sample](demo/SankalpFocus.html) · [Run the Telegram bot](#run-the-telegram-bot)

## Problem and solution

A student opens a physics assignment, finds a lecture on YouTube and drifts into cricket highlights. SankalpFocus offers to bring them back to the exact question. They explain inertia in Telugu and English, correct the transcript and save it. Their next session starts with question two.

![The sample study room showing a five-question physics assignment and a Telugu coach](demo/study-room.png)

## Key features

- Speak or type a task in Telegram. Study sessions can open a matching PDF, a Word document or a scratchpad. Coding tasks can open VS Code.
- Upload an assignment and check its extracted questions. Ask for three small steps, translate a question to Telugu or try a short draft. Tap **This helped** to bring a preferred strategy to the top next time. **Forget** clears it.
- Try `/call` to discuss a shorter session with the coach. During a worksheet sprint, a nudge can bring the exact unfinished question back to the laptop.
- Review every answer before it counts. See how many returns led to saved work and take the Markdown sheet with you.

## Try it without accounts

Open the [browser sample](https://sankalpfocus.plainsun10.chatgpt.site/). Choose **Try a nudge**, then **Take me back**. Use **Try sample transcript**, change a word and confirm it. The timer shows elapsed seconds from your return request to the save. Try **I'm stuck**, select **Explain in Telugu** and save the strategy if it helped. The sample uses prepared examples and never reads your tabs or microphone.

The [narrated video](demo/walkthrough.mp4) shows the sample running on Windows. [English captions](demo/walkthrough.vtt) accompany its synthetic narration. The full Telegram bot below uses real APIs and requires your own credentials.


Download [SankalpFocus.html](demo/SankalpFocus.html) and open it in a modern browser. On GitHub, select **Download raw file**. Choose **I'm stuck**, pick a small step and try **Calm**. Type an answer or try the prepared transcript, review it and confirm. Reload to resume, expand a saved answer, then download your Markdown sheet.

The standalone sample uses browser storage when available. It makes no API calls. The sample transcript and hints are examples. To try the Python dashboard with a separate local sample database, run `python dashboard.py` from this folder. This also works without credentials or third-party packages.

## Windows demo check

1. Use Python 3.12 and run **test-windows.cmd** from the extracted folder. It uses the same local `.env` as the bot. On a new setup, enter your own settings when Notepad opens. Never paste keys into a chat or commit them.
2. The launcher installs dependencies and runs the offline tests in a separate process. It then checks the Telegram bot identity, webhook and private chat without sending messages, and spends Sarvam credits on sample text, generated Telugu speech and [a physics worksheet](demo/Physics.pdf). On Windows it checks whether an audio input is listed and whether the active window has a readable title. It never opens your microphone or uploads personal files. A local **SankalpFocus-check.txt** report lists outcomes and remaining manual checks. It excludes window titles, chat IDs, credentials and service responses. Share just this file for troubleshooting. If the private chat check fails, press **Start** in the bot chat and check the numeric user ID.
3. Start **run-windows.cmd** once. Send [Physics.pdf](demo/Physics.pdf) to the bot as a file. Check for three questions, tap **Focus 25 min** and try **Answer by voice** in Chrome. The browser asks for microphone permission. You can listen, cancel or send up to 30 seconds to Sarvam. The server wraps the recording in a WAV in memory. Check the transcript and save it.
4. In Telegram, send `/resume`. The question should now be about the 5 kg bag. Tap **Answer**, send a voice note, correct it and save. Download via `/notes`. Test a relevant YouTube lesson and an unrelated tab, then choose **Take me back** and save the final answer. Send `/stop` and check the return-to-save time. Confirm all three answers in the export.

For the same offline suite used by Windows CI, run `test-windows.cmd --offline`. This skips credential setup and live services. On other systems, run `python verify_laptop.py` after installing dependencies. To run the live checks separately use `python verify_laptop.py --live`. These checks cannot detect a second long-polling process, so close duplicate bot instances.

## Run the Telegram bot

Use Python 3.12 on Windows 10 or 11 for the full experience. On Snapdragon laptops use the ARM64 build of Python. On Linux or macOS the worksheet, dashboard and timer are available without Windows control. Use one running instance per bot token and a dedicated working folder per student.

1. Download the repository and extract it. On Windows, **double-click run-windows.cmd**. It creates a local virtual environment, installs dependencies and opens settings on the first run. You can also use the commands below.
2. In `.env`, set `SARVAM_API_KEY`, `TELEGRAM_BOT_TOKEN` from [BotFather](https://t.me/BotFather) and your own numeric `ALLOWED_USER_ID`. Keep the file private. Save and close Notepad.
3. Open the bot in a private Telegram chat. Send `/start`, then `/sample`. Tap **Focus 25 min** to open the laptop dashboard. The terminal also shows its private address.
4. Tap **Answer** or send `/answer`. Send a short voice note or type. Check the words and send a correction if needed. Only **Save** advances the question. Try `/notes` to download your answers, then `/stop` to end the sprint.

Manual setup in Windows Command Prompt, on a fresh checkout with no existing settings file

```bat
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
if not exist .env copy .env.example .env
notepad .env
.venv\Scripts\python bot.py
```

Keep the terminal open. Each allowed Telegram update prints its type, such as `Private Telegram update received (voice)`. Student messages, button data and chat IDs are omitted from these delivery logs. Stop with Ctrl+C. If Telegram reports a conflicting getUpdates request, stop any other running instance using the same token.

## Use your own assignment

Upload a PDF, image, Word document or text file up to 15 MB. The bot checks proposed questions against the extracted text and includes page references when available. It considers the first 24,000 characters and keeps up to 20 prompts. OCR, topic labels and due dates can be wrong. Check the prompts and tap **Correct question** before answering. If the upload fails, paste one task per line in a single message.

```text
/new
State Newton’s first law of motion in your own words.
Why do passengers lean forward when a moving bus stops suddenly?
```

| Goal | Command or action |
| --- | --- |
| Resume or switch worksheets | `/resume`, `/library` |
| Capture or cancel an answer | `/answer`, `/cancel` |
| Get unstuck | `/stuck` for translation, three small steps, a short break, a two-minute start or a return to the current question |
| Change coaching style | `/coach` for Anna, Strict or Calm |
| View or export work | `/dashboard`, `/notes` |
| Start a general sprint | Say “Focus on physics for 25 minutes” or “Focus on Python for 15 minutes” |
| Review a session | `/stats`, `/stop` |
| Use the other tools | `/call`, `/endcall`, `/translate`, `/autotranslate`, `/dictate`, `/podcast`, `/help` |

The dashboard shows worksheet sprints. A general sprint uses Telegram. Starting another sprint replaces the previous one. Tapping the same worksheet duration twice keeps the original timer. During an answer, `/resume` keeps your draft open and `/cancel` discards it. Confirmed answers and the coach setting survive restarts. Unconfirmed drafts and timers are in memory. On startup the bot discards queued Telegram updates to avoid running old laptop commands. The 8 AM local briefing includes the next open question on the selected sheet.

## What the agent measures

- **Saved work** counts student-confirmed answers. The bot does not grade them. Time to first save is wall time from import and includes breaks.
- **Distraction checks** run every five seconds on Windows. A local keyword match can pass a related YouTube lecture. Other YouTube, Instagram or Netflix titles can trigger a check after 30 seconds. Choose **Studying** to exempt that title for the session, **Ignore** to dismiss, or **Take me back**. There is a two-minute cooldown per title. Title matching is an estimate and can miss distractions or misidentify study material.
- **Recovery** measures elapsed seconds from the latest return request to the next confirmed answer during the worksheet sprint. Repeated requests before one save count as one completed return. The report counts requests separately and includes only flagged intervals the student chose to leave. Planned minutes describe timer settings.

## Sarvam AI products used

| Service | Role in the live bot |
| --- | --- |
| Document AI | Reads assignment pages and blocks |
| Sarvam 105B | Proposes questions and deadlines, suggests small steps and plans allowlisted actions |
| Saaras v4 | Transcribes voice commands and student answers |
| Bulbul v4 Flash | Speaks coaching prompts, check-ins and reports |
| Mayura | Translates a difficult prompt to Telugu |
| Prism | Classifies general messages before routing, with chat fallback when unavailable |

The six integrations also power the supporting features. `/dictate` saves a Saaras transcript as Markdown, `/call` combines Saaras, Sarvam 105B and Bulbul, and `/podcast` uses 105B and Bulbul to generate an audio briefing.

During answer capture, voice and text bypass the laptop command router. A version check inside a SQLite transaction prevents a second Save from filling in the next question. If transcription fails, type the answer instead. If speech synthesis fails, coaching remains available as text.

## Desktop controls and privacy

- Only the configured user in a private chat can operate the bot. Telegram processes chat content. Live Sarvam features send the corresponding audio, documents, prompts or text to Sarvam. Use non-sensitive samples for demos.
- The dashboard listens only on 127.0.0.1 at a random private path. Keep the terminal URL out of screenshots and never publish the live dashboard. Set `OPEN_DASHBOARD=0` to prevent automatic browser opening.
- The watcher keeps window titles in memory and stores only the site name, time and session counters. It never captures screenshots. `NUDGE_AFTER_SECONDS` defaults to 30, with a minimum of 5.
- Windows focus mode can pause media, minimize windows and open a matching PDF or Word file, a new scratchpad or VS Code. Forced closing of Discord and Steam requires `ALLOW_FORCE_CLOSE=1`. Sending Ctrl+W requires `ALLOW_CLOSE_TAB=1`. Leave both off to protect unsaved work. Even with tab closing enabled, the bot requires an explicit command such as “Close this tab”.
- Telegram input downloads are temporary. The local database `sankalp.db` contains worksheets, answers, deadlines and session data in plaintext. The Python demo uses `sample.db`. Notes and generated audio may remain in `Documents\SankalpNotes`. Keep personal files, tokens and databases out of Git.

## Development and checks

Run `python -m unittest discover -s tests -v` after installing dependencies. GitHub Actions runs on native ARM64 and x64 Windows. Each job extracts a clean ZIP into a Windows folder with spaces in its name. It runs the launcher, checks the dashboard with a synthetic microphone and opens the downloaded HTML directly in Chromium with networking off. No live keys are needed for CI. Install Playwright and Chromium with `python -m pip install playwright` and `python -m playwright install chromium`, then run `python checks/browser_voice.py` and `python checks/offline_demo.py`. The suite uses temporary databases, local HTTP requests and simulated external services. Run `python build_demo.py` after editing the dashboard to rebuild the offline HTML.

To record the standalone sample for a walkthrough, run `python checks/record_demo.py` after installing Chromium. The timestamped images are saved in `capture/`.

The bot and timers live in `bot.py`. Telegram worksheet controls live in `tutor.py`. The shared study logic is in `study.py` and `db.py`. The local dashboard uses `dashboard.py` and `web/`. Sarvam and Windows adapters live in `sarvam_suite.py` and `actions.py`.

Earlier short demos are also available for [20 seconds](sankalp_focus_demo_20s.mp4) and [30 seconds](sankalp_focus_demo_30s.mp4).

Before a live demo, test one actual upload, a short Telugu-English recording and an unrelated YouTube tab on the target Windows laptop. Download the result, restart and send `/resume`. Keep the offline walkthrough handy if the network is unavailable.
