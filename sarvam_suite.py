"""Sarvam AI feature suite for the Voice-to-Action Laptop Focus Agent.

Six helpers built on the official `sarvamai` SDK:

1. fast_triage_prism        - quick 3-way triage of incoming text
2. speak_checkin_bulbul     - expressive voice check-in as a .wav file
3. translate_task_mayura    - translate task text to an Indian language
4. parse_assignment_doc     - read a PDF/image and pull out deadlines and tasks
5. dictate_study_note       - transcribe dictation into a formatted .md note
6. generate_study_podcast_script - two-speaker audio briefing from study text
7. extract_deadlines        - pull deadlines out of a summary and save them
8. transcribe_audio         - speech to text, used by the voice call mode
9. call_coach_reply         - one turn of the voice focus coach conversation

All file output goes to Documents\\SankalpNotes.
Set SARVAM_API_KEY in .env before you call any function.
"""

import base64
import io
import json
import logging
import os
import re
import time
import wave
from datetime import datetime

from dotenv import load_dotenv
from sarvamai import SarvamAI

import db

load_dotenv()

logger = logging.getLogger("sankalp.sarvam")

SARVAM_API_KEY = os.getenv("SARVAM_API_KEY")

# The client is created only when a key exists, so a missing key does not
# break imports. Call `client` through `get_client()`.
client = SarvamAI(api_subscription_key=SARVAM_API_KEY) if SARVAM_API_KEY else None

TRIAGE_LABELS = ("URGENT_TASK", "DISTRACTION_EXCUSE", "STUDY_QUERY")

NOTES_DIR = os.path.join(os.path.expanduser("~"), "Documents", "SankalpNotes")

# Bulbul accepts a short text per request. Longer text is split and joined.
TTS_CHUNK_CHARS = 450

DOC_TERMINAL_STATES = {"completed", "partially_completed", "failed", "cancelled"}
DOC_POLL_SECONDS = 3
DOC_TIMEOUT_SECONDS = 180


class SarvamSuiteError(RuntimeError):
    """Raised when a Sarvam suite call cannot finish."""


def get_client() -> SarvamAI:
    """Return the Sarvam client, or raise a clear error if the key is missing."""
    if client is None:
        raise SarvamSuiteError(
            "SARVAM_API_KEY is not set. Copy .env.example to .env and add your key."
        )
    return client


def ensure_notes_dir() -> str:
    """Create Documents\\SankalpNotes if needed and return the path."""
    os.makedirs(NOTES_DIR, exist_ok=True)
    return NOTES_DIR


# ---------------------------------------------------------------------------
# 1. Fast triage with Sarvam Prism
# ---------------------------------------------------------------------------


def fast_triage_prism(user_text: str) -> str:
    """Classify text as URGENT_TASK, DISTRACTION_EXCUSE, or STUDY_QUERY.

    Sarvam Prism is a decision model, not a chat model. The SDK route is
    `client.decisions.create`. If that call fails, this falls back to a
    Sarvam-105B chat call with the same labels.

    Returns one of the labels in TRIAGE_LABELS.
    """
    text = (user_text or "").strip()
    if not text:
        raise SarvamSuiteError("fast_triage_prism needs some text to classify.")

    try:
        response = get_client().decisions.create(
            model="sarvam-prism",
            state=text,
            questions={
                "triage": {
                    "type": "choice",
                    "instructions": "Pick the label that best fits this message.",
                    "criteria": {
                        "URGENT_TASK": "A real task with a deadline or real pressure.",
                        "DISTRACTION_EXCUSE": "An excuse to delay, scroll, or game instead of work.",
                        "STUDY_QUERY": "A question about study material or a plan.",
                    },
                }
            },
        )
        label = response.answers["triage"].choice
        if label in TRIAGE_LABELS:
            return label
    except Exception:
        # Prism may be unavailable on the current plan. Use chat as a backup.
        pass

    return _triage_with_chat(text)


def _triage_with_chat(text: str) -> str:
    """Backup triage through Sarvam-105B chat completions."""
    prompt = (
        "Classify the message below. Answer with one label only: "
        "URGENT_TASK, DISTRACTION_EXCUSE, or STUDY_QUERY. No other words."
    )
    try:
        response = get_client().chat.completions(
            model="sarvam-105b",
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": text},
            ],
            temperature=0.0,
            max_tokens=20,
            # Thinking mode uses the token budget and leaves content empty.
            reasoning_effort=None,
        )
        answer = (response.choices[0].message.content or "").strip().upper()
    except Exception as exc:
        raise SarvamSuiteError(f"Triage failed: {exc}") from exc

    for label in TRIAGE_LABELS:
        if label in answer:
            return label
    return "STUDY_QUERY"


# ---------------------------------------------------------------------------
# 2. Voice check-in with Bulbul
# ---------------------------------------------------------------------------


def speak_checkin_bulbul(text: str, target_lang: str = "te-IN") -> str:
    """Make a spoken check-in and return the path of the .wav file.

    Uses `client.text_to_speech.convert` with bulbul:v4-flash.
    The SDK parameter for the language is `language_code`.
    """
    spoken = (text or "").strip()
    if not spoken:
        raise SarvamSuiteError("speak_checkin_bulbul needs some text to speak.")

    folder = ensure_notes_dir()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = os.path.join(folder, f"checkin_{stamp}.wav")

    try:
        _synthesize_wav(spoken, target_lang, out_path)
    except Exception as exc:
        raise SarvamSuiteError(f"Bulbul voice check-in failed: {exc}") from exc

    return out_path


def _decode_audio(response) -> bytes:
    """Decode the first base64 audio clip in a Bulbul response."""
    audios = getattr(response, "audios", None) or []
    if not audios:
        raise SarvamSuiteError("Bulbul returned no audio.")
    return base64.b64decode(audios[0])


def _split_for_tts(text: str, limit: int = TTS_CHUNK_CHARS) -> list:
    """Split text into small pieces on sentence ends, then on spaces."""
    pieces = []
    remaining = text.strip()
    while len(remaining) > limit:
        window = remaining[:limit]
        cut = max(window.rfind(". "), window.rfind("? "), window.rfind("! "))
        if cut == -1:
            cut = window.rfind(" ")
        if cut == -1:
            cut = limit
        pieces.append(remaining[: cut + 1].strip())
        remaining = remaining[cut + 1 :].strip()
    if remaining:
        pieces.append(remaining)
    return pieces


def _synthesize_wav(text: str, language_code: str, out_path: str) -> str:
    """Synthesize text to one .wav file, joining chunks when text is long."""
    chunks = _split_for_tts(text)
    params = None
    frames = []

    for chunk in chunks:
        response = get_client().text_to_speech.convert(
            text=chunk,
            language_code=language_code,
            model="bulbul:v4-flash",
            output_audio_codec="wav",
        )
        raw = _decode_audio(response)
        with wave.open(io.BytesIO(raw), "rb") as wav_in:
            if params is None:
                params = wav_in.getparams()
            frames.append(wav_in.readframes(wav_in.getnframes()))

    if params is None:
        raise SarvamSuiteError("No audio data to write.")

    with wave.open(out_path, "wb") as wav_out:
        wav_out.setparams(params)
        for chunk_frames in frames:
            wav_out.writeframes(chunk_frames)

    return out_path


# ---------------------------------------------------------------------------
# 3. Translation with Mayura
# ---------------------------------------------------------------------------


def translate_task_mayura(
    text: str, source_lang: str = "en-IN", target_lang: str = "te-IN"
) -> str:
    """Translate task text into the user's preferred Indian language.

    Uses `client.text.translate` with model mayura:v1.
    Returns the translated text.
    """
    body = (text or "").strip()
    if not body:
        raise SarvamSuiteError("translate_task_mayura needs some text to translate.")

    try:
        response = get_client().text.translate(
            input=body,
            source_language_code=source_lang,
            target_language_code=target_lang,
            model="mayura:v1",
        )
    except Exception as exc:
        raise SarvamSuiteError(f"Mayura translation failed: {exc}") from exc

    translated = (getattr(response, "translated_text", "") or "").strip()
    if not translated:
        raise SarvamSuiteError("Mayura returned an empty translation.")
    return translated


# ---------------------------------------------------------------------------
# 4. Assignment parsing with Document Intelligence
# ---------------------------------------------------------------------------


TEXT_KEYS = {"content", "text", "markdown", "md", "transcript", "tables"}


def _collect_text(value, bucket: list) -> None:
    """Walk a results object and collect readable text.

    Document AI returns pages of blocks: documents -> pages -> blocks -> text.
    The SDK gives Pydantic models, so dump them first, then walk the dict.
    """
    if value is None:
        return
    if isinstance(value, str):
        if value.strip():
            bucket.append(value.strip())
        return
    if isinstance(value, bytes):
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _collect_text(item, bucket)
        return

    dump = getattr(value, "model_dump", None)
    if callable(dump):
        try:
            _collect_text(dump(), bucket)
            return
        except Exception:
            pass

    if isinstance(value, dict):
        for key, item in value.items():
            if key in TEXT_KEYS:
                _collect_text(item, bucket)
            elif isinstance(item, (dict, list, tuple)):
                _collect_text(item, bucket)
            elif callable(getattr(item, "model_dump", None)):
                _collect_text(item, bucket)
        return


def parse_assignment_doc(file_path: str) -> str:
    """Read an assignment PDF or image and list deadlines, topics, and tasks.

    Uses `client.doc_ai.parse` (Document Intelligence vision OCR) to get text,
    then Sarvam-105B to pick out deadlines, syllabus topics, and action items.

    Fallback: for plain .txt or .md files, the text is read directly and sent
    to the chat model, if the vision job fails.
    """
    if not file_path or not os.path.exists(file_path):
        raise SarvamSuiteError(f"File not found: {file_path}")

    text = ""
    try:
        text = _parse_document_text(file_path)
    except Exception as exc:
        text = _read_plain_text_fallback(file_path)
        if not text:
            raise SarvamSuiteError(f"Document parsing failed: {exc}") from exc

    if not text.strip():
        raise SarvamSuiteError("No readable text found in the document.")

    summary = _summarise_assignment(text)
    _save_deadlines(summary)
    return summary


def _parse_document_text(file_path: str) -> str:
    """Run a Document Intelligence parse job and return the text."""
    name = os.path.basename(file_path)
    ext = os.path.splitext(file_path)[1].lower()
    mime = {
        ".pdf": "application/pdf",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }.get(ext, "application/octet-stream")

    with open(file_path, "rb") as doc:
        job = get_client().doc_ai.parse(
            file=[(name, doc, mime)],
            output_format="json",
        )

    job_id = job.job_id
    deadline = time.time() + DOC_TIMEOUT_SECONDS
    status = ""
    while time.time() < deadline:
        state = get_client().doc_ai.get_status(job_id)
        status = (state.status or "").lower()
        if status in DOC_TERMINAL_STATES:
            break
        time.sleep(DOC_POLL_SECONDS)

    if status not in {"completed", "partially_completed"}:
        raise SarvamSuiteError(f"Document job ended with status: {status or 'timeout'}")

    results = get_client().doc_ai.get_results(job_id)
    bucket = []
    _collect_text(results, bucket)
    return "\n\n".join(dict.fromkeys(bucket))


def _read_plain_text_fallback(file_path: str) -> str:
    """Read plain text files directly when the vision job is not available."""
    if not file_path.lower().endswith((".txt", ".md")):
        return ""
    try:
        with open(file_path, "r", encoding="utf-8", errors="ignore") as handle:
            return handle.read()
    except OSError:
        return ""


def _summarise_assignment(text: str) -> str:
    """Ask Sarvam-105B for deadlines, topics, and action items."""
    prompt = (
        "You read assignment documents for a student. From the document text, "
        "list:\n1. Deadlines (with dates if present)\n2. Syllabus topics\n"
        "3. Action items\nBe short and clear. Use markdown lists."
    )
    try:
        response = get_client().chat.completions(
            model="sarvam-105b",
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": text[:12000]},
            ],
            temperature=0.2,
            max_tokens=1200,
            reasoning_effort=None,
        )
        summary = (response.choices[0].message.content or "").strip()
    except Exception as exc:
        raise SarvamSuiteError(f"Assignment summary failed: {exc}") from exc

    if not summary:
        raise SarvamSuiteError("The model returned an empty assignment summary.")
    return summary


# ---------------------------------------------------------------------------
# 5. Study dictation to markdown
# ---------------------------------------------------------------------------


def dictate_study_note(audio_path: str, title: str = "StudyNote") -> str:
    """Transcribe an audio file and save a formatted .md note.

    Uses `client.speech_to_text.transcribe` with saaras:v4.
    Returns the path of the saved markdown file.
    """
    if not audio_path or not os.path.exists(audio_path):
        raise SarvamSuiteError(f"Audio file not found: {audio_path}")

    try:
        with open(audio_path, "rb") as audio_file:
            response = get_client().speech_to_text.transcribe(
                file=audio_file,
                model="saaras:v4",
                mode="transcribe",
            )
    except Exception as exc:
        raise SarvamSuiteError(f"Dictation transcription failed: {exc}") from exc

    transcript = (getattr(response, "transcript", "") or "").strip()
    if not transcript:
        raise SarvamSuiteError("The transcript is empty. Please speak closer to the mic.")

    language = getattr(response, "language_code", "") or "unknown"
    folder = ensure_notes_dir()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_title = "".join(c for c in title if c.isalnum() or c in " -_").strip() or "StudyNote"
    out_path = os.path.join(folder, f"{safe_title}_{stamp}.md")

    body = (
        f"# {title}\n\n"
        f"- Date: {datetime.now().strftime('%d %b %Y, %H:%M')}\n"
        f"- Audio file: {os.path.basename(audio_path)}\n"
        f"- Language: {language}\n\n"
        f"## Transcript\n\n{transcript}\n\n"
        f"## To review\n\n- [ ] Re-read this note today.\n- [ ] Make 3 flash cards from it.\n"
    )

    with open(out_path, "w", encoding="utf-8") as note:
        note.write(body)

    return out_path


# ---------------------------------------------------------------------------
# 6. Study podcast script and audio briefing
# ---------------------------------------------------------------------------


def generate_study_podcast_script(topic_text: str) -> str:
    """Turn dense study text into a short two-speaker audio briefing.

    Steps:
    1. Sarvam-105B writes a short script between "Aarav" and "Meera".
    2. Bulbul (v4-flash) speaks the script.

    Saves the script (.md) and the audio (.wav) in Documents\\SankalpNotes.
    Returns the path of the audio file.
    """
    source = (topic_text or "").strip()
    if not source:
        raise SarvamSuiteError("generate_study_podcast_script needs study text.")

    script = _write_podcast_script(source)

    folder = ensure_notes_dir()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    script_path = os.path.join(folder, f"podcast_script_{stamp}.md")
    audio_path = os.path.join(folder, f"podcast_{stamp}.wav")

    with open(script_path, "w", encoding="utf-8") as handle:
        handle.write(f"# Study podcast script\n\n{script}\n")

    spoken = _script_to_speech(script)
    try:
        _synthesize_wav(spoken, "en-IN", audio_path)
    except Exception as exc:
        raise SarvamSuiteError(f"Podcast audio failed: {exc}") from exc

    return audio_path


def _write_podcast_script(source: str) -> str:
    """Ask Sarvam-105B for a two-speaker educational script."""
    prompt = (
        "You write short study podcasts for a student. Turn the study text into "
        "a friendly conversation between two speakers, Aarav and Meera. "
        "Use about 10 to 14 turns. Each line must start with 'Aarav:' or 'Meera:'. "
        "Keep it simple, accurate, and under 350 words. No headings, no notes."
    )
    try:
        response = get_client().chat.completions(
            model="sarvam-105b",
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": source[:12000]},
            ],
            temperature=0.4,
            max_tokens=1500,
            reasoning_effort=None,
        )
        script = (response.choices[0].message.content or "").strip()
    except Exception as exc:
        raise SarvamSuiteError(f"Podcast script failed: {exc}") from exc

    if not script:
        raise SarvamSuiteError("The model returned an empty podcast script.")
    return script


def _script_to_speech(script: str) -> str:
    """Remove speaker labels so Bulbul reads only the words."""
    lines = []
    for line in script.splitlines():
        clean = line.strip()
        if not clean or clean.startswith("#"):
            continue
        for speaker in ("Aarav:", "Meera:"):
            if clean.startswith(speaker):
                clean = clean[len(speaker) :].strip()
                break
        if clean:
            lines.append(clean)
    return " ".join(lines)


# ---------------------------------------------------------------------------
# 7. Deadline extraction into the local database
# ---------------------------------------------------------------------------

DEADLINE_PROMPT = (
    "From this assignment summary, list the real deadlines as a JSON list. "
    'Each item must be {"title": "short task name", "due_info": "date or time text"}. '
    "Use [] if there is no deadline. Answer with JSON only, no other words."
)


def _parse_json(value: str):
    """Parse a JSON object or list from model text. Return None on failure."""
    cleaned = (value or "").strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`").strip()
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    for opener, closer in (("[", "]"), ("{", "}")):
        first = cleaned.find(opener)
        last = cleaned.rfind(closer)
        if first != -1 and last > first:
            try:
                return json.loads(cleaned[first : last + 1])
            except json.JSONDecodeError:
                continue
    return None


def extract_deadlines(summary: str) -> list:
    """List deadlines from an assignment summary.

    Returns a list of dicts with "title" and "due_info". At most 5 items.
    """
    body = (summary or "").strip()
    if not body:
        return []

    try:
        response = get_client().chat.completions(
            model="sarvam-105b",
            messages=[
                {"role": "system", "content": DEADLINE_PROMPT},
                {"role": "user", "content": body[:8000]},
            ],
            temperature=0.0,
            max_tokens=600,
            reasoning_effort=None,
        )
        content = (response.choices[0].message.content or "").strip()
    except Exception as exc:
        raise SarvamSuiteError(f"Deadline extraction failed: {exc}") from exc

    data = _parse_json(content)
    if not isinstance(data, list):
        return []

    items = []
    for entry in data[:5]:
        if not isinstance(entry, dict):
            continue
        title = str(entry.get("title") or "").strip()
        if not title:
            continue
        items.append(
            {"title": title[:120], "due_info": str(entry.get("due_info") or "").strip()[:120]}
        )
    return items


def _save_deadlines(summary: str) -> list:
    """Save the deadlines in a summary to the database. Return saved ids."""
    saved = []
    try:
        items = extract_deadlines(summary)
    except Exception:
        return saved

    for item in items:
        try:
            saved.append(db.save_deadline(item["title"], item["due_info"]))
        except Exception:
            continue
    return saved


# ---------------------------------------------------------------------------
# 8. Five-minute micro-starter steps
# ---------------------------------------------------------------------------

MICRO_STARTER_PROMPT = """You help a student start work in the next 5 minutes.
The topic of the task decides the steps. Do not give a generic plan.
Topic rules:
- Physics or Chemistry: give 3 named formulas, numericals or reactions from the topic to write or solve now.
- Math: give 3 sums, derivations or proofs from the topic to do now.
- Coding (Python, C, Java, DSA): give 3 concrete code sub-tasks, like a function or a loop to write.
- Theory or any other subject: give 3 real questions or note tasks from the topic.
Other rules:
- Each step takes 5 minutes or less and starts with a real action.
- Write in crisp Telugu-English code-mix, like a friend talking.
- One short sentence per step, under 20 words.
- Name the exact formula, chapter, problem or function when you know it.
- Use only real, standard formulas. If you are not sure, give a chapter question instead.
Return one JSON list of exactly 3 strings. No other words and no headings.
Example: ["Newton second law F = ma ray, 3 numericals solve chey.", "Kinetic energy formula KE = 1/2 mv2 ray.", "Chapter 5 ke 3 old questions answers check chey."]
"""

# Used when the model call fails or returns too few steps.
FALLBACK_STARTERS = (
    "Pani ni chinna piece ga split chey, okka piece select chey.",
    "Phone silent lo pettu, ee file or page matrame open chey.",
    "5 minutes timer pettu, first line or first task start chey.",
)


def generate_micro_starters(task_name: str, detail: str = "") -> list:
    """Give three topic-specific 5-minute starter steps for a task.

    Uses Sarvam-105B for crisp Telugu-English code-mix steps. Thinking mode is
    off with reasoning_effort=None, because Sarvam-105B counts its reasoning
    tokens inside max_tokens: with thinking on, 600 tokens go to the hidden
    trace and `content` comes back empty with finish_reason "length". When the
    model fails or returns fewer than three steps, the local FALLBACK_STARTERS
    fill the rest, so the user never stares at a blank screen.

    Returns a list of three short strings.
    """
    name = (task_name or "").strip() or "study"
    notes = (detail or "").strip()[:1500]
    steps = []
    content = ""
    finish = None

    # Sarvam-105B sometimes answers with an empty message, so try two times.
    for attempt in range(2):
        response = None
        try:
            response = get_client().chat.completions(
                model="sarvam-105b",
                messages=[
                    {"role": "system", "content": MICRO_STARTER_PROMPT},
                    {"role": "user", "content": f"Task: {name}\nNotes: {notes}"},
                ],
                temperature=0.3,
                max_tokens=600,
                reasoning_effort=None,
            )
            choice = response.choices[0]
            content = (choice.message.content or "").strip()
            finish = getattr(choice, "finish_reason", None)
        except Exception:
            logger.exception(
                "Micro starter steps failed (attempt %d); using the local steps",
                attempt + 1,
            )
            content = ""
        if content:
            break
        # Log the whole answer, so an empty or cut answer is easy to see.
        logger.warning(
            "Micro starter steps were empty (attempt %d, finish_reason=%r); "
            "raw response: %r",
            attempt + 1,
            finish,
            response,
        )

    data = _parse_json(content)
    if content and not isinstance(data, list):
        logger.warning("Micro starter steps were not a JSON list: %r", content[:200])
    if isinstance(data, list):
        for item in data:
            step = str(item).strip()
            if step:
                steps.append(step[:160])

    steps = steps[:3]
    for line in FALLBACK_STARTERS:
        if len(steps) >= 3:
            break
        steps.append(line)
    return steps


def starter_tip_text(task: str, step: str) -> str:
    """One short spoken tip that points at the first starter step."""
    name = (task or "").strip() or "study"
    first = (step or "").strip()
    return f"Blank screen chudaku! {name} ki first step: {first} Ippude start chey, nenu wait chestanu."


# ---------------------------------------------------------------------------
# 9. Proof-of-work check for a finished focus sprint
# ---------------------------------------------------------------------------

PROOF_PROMPT = """You check one screenshot from a student's laptop.
Decide if the screen shows real work on the given task and topic.
Valid work for a coding task: an editor with code, a terminal, a code file,
or a coding practice site.
Valid work for a study task: a textbook PDF, class notes, equations, a solved
problem, a Word or Markdown note from SankalpNotes, or a study site for that
subject. VS Code is NOT needed for a study task.
A game, a video player, YouTube, Instagram, WhatsApp, Netflix, or an empty
desktop is a distraction, not work.
Answer with one JSON object only, no other words:
{"study_visible": true or false, "on_task": true or false, "what": "3 to 6 words about the screen"}
"""

STUDY_WORDS = re.compile(
    r"visual studio code|vscode|monaco|pycharm|intellij|jupyter|notebook|"
    r"\.py\b|\.js\b|\.ts\b|\.ipynb\b|assignment|lecture|chapter|syllabus|"
    r"notes|sankalpnotes|pdf|document|python|code|terminal|equation|formula|"
    r"theorem|solution|question 1|marks",
    re.IGNORECASE,
)

DISTRACTION_WORDS = re.compile(
    r"youtube|instagram|netflix|whatsapp|facebook|twitter|\bx\b|spotify|"
    r"pubg|free fire|valo|minecraft|steam|discord",
    re.IGNORECASE,
)


def _topic_words(task_name: str) -> list:
    """Return the subject words of a task, for the local proof check."""
    words = re.findall(r"[a-z]{4,}", (task_name or "").lower())
    skip = {"with", "from", "this", "that", "study", "session", "notes", "chapter"}
    return [word for word in words if word not in skip][:4]


def verify_proof_of_work(
    image_path: str, task_name: str = "", workspace_type: str = "auto"
) -> dict:
    """Check a screenshot for work on this task and topic.

    Sarvam Vision (Document Intelligence) reads the screen text first. Then
    Sarvam-105B decides if the screen shows work on the task. A study task
    counts equations, notes, a PDF or the SankalpNotes scratchpad as proof,
    and does not need VS Code. When the chat call fails, a local keyword check
    decides instead.

    Returns {"study_visible": bool, "on_task": bool, "what": short text}.
    """
    if not image_path or not os.path.exists(image_path):
        raise SarvamSuiteError(f"File not found: {image_path}")

    try:
        on_screen = _parse_document_text(image_path)
    except Exception as exc:
        raise SarvamSuiteError(f"Screenshot check failed: {exc}") from exc

    text = (on_screen or "").strip()
    if not text:
        return {
            "study_visible": False,
            "on_task": False,
            "what": "nothing readable on the screen",
        }

    name = (task_name or "study").strip()
    kind = (workspace_type or "auto").strip().lower()
    if kind not in ("coding", "study"):
        kind = "study"
    prompt = (
        f"{PROOF_PROMPT}\nThe task is '{name}'. This is a {kind} task.\n"
    )

    try:
        response = get_client().chat.completions(
            model="sarvam-105b",
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": text[:4000]},
            ],
            temperature=0.0,
            max_tokens=300,
            reasoning_effort=None,
        )
        decision = _parse_json((response.choices[0].message.content or "").strip())
    except Exception:
        logger.exception("Proof-of-work model check failed; using the local check")
        decision = None

    if isinstance(decision, dict) and "study_visible" in decision:
        what = str(decision.get("what") or "").strip()[:120]
        visible = bool(decision.get("study_visible"))
        on_task = bool(decision.get("on_task", visible))
        return {
            "study_visible": visible and on_task,
            "on_task": on_task,
            "what": what or "a screen with text on it",
        }

    # Local check: study windows or the task topic on screen is proof of work.
    topics = _topic_words(name)
    topic_hit = any(word in text.lower() for word in topics)
    visible = bool(STUDY_WORDS.search(text) or topic_hit or "sankalpnotes" in text.lower())
    if DISTRACTION_WORDS.search(text) and not topic_hit:
        visible = False
    return {
        "study_visible": visible,
        "on_task": visible,
        "what": "work on the task" if visible else "no work for this task",
    }


# ---------------------------------------------------------------------------
# 10. Transcription helper for the voice call mode
# ---------------------------------------------------------------------------


def transcribe_audio(audio_path: str) -> str:
    """Transcribe an audio file with Saaras and return the text."""
    if not audio_path or not os.path.exists(audio_path):
        raise SarvamSuiteError(f"Audio file not found: {audio_path}")

    try:
        with open(audio_path, "rb") as audio_file:
            response = get_client().speech_to_text.transcribe(
                file=audio_file,
                model="saaras:v4",
                mode="transcribe",
            )
    except Exception as exc:
        raise SarvamSuiteError(f"Transcription failed: {exc}") from exc

    return (getattr(response, "transcript", "") or "").strip()


# ---------------------------------------------------------------------------
# 11. Voice focus coach for the call mode
# ---------------------------------------------------------------------------

CALL_COACH_PROMPT = """You are a friendly focus coach on a voice call with a student.
The student speaks Telugu, English, or a mix of both.
Speak back in simple Telugu mixed with English, like a real phone call.
Keep every reply to 1 or 2 short sentences.
Your goal: help the student pick one clear task and a focus duration.
Ask short questions. Do not lecture. Do not use headings or lists.

Answer with one JSON object only, with these keys:
- "reply": the words you say back
- "start_focus": true only when the student clearly agrees to a task and a duration
- On your first reply, always ask one short confirming question and set "start_focus" false
- "task_name": the agreed task, "" if not agreed yet
- "minutes": agreed focus minutes, default 25

Example:
{"reply": "Super! Physics revision, 25 minutes. Ready ah?", "start_focus": true, "task_name": "Physics revision", "minutes": 25}
"""


def call_coach_reply(history: list, user_text: str) -> dict:
    """Run one turn of the voice call and return the coach reply.

    `history` is a list of {"role": "user"|"assistant", "content": str}.
    Returns {"reply", "start_focus", "task_name", "minutes"}.
    """
    spoken = (user_text or "").strip()
    if not spoken:
        raise SarvamSuiteError("call_coach_reply needs some text to answer.")

    messages = [{"role": "system", "content": CALL_COACH_PROMPT}]
    for item in (history or [])[-10:]:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        if role in {"user", "assistant"} and isinstance(content, str) and content.strip():
            messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": spoken})

    try:
        response = get_client().chat.completions(
            model="sarvam-105b",
            messages=messages,
            temperature=0.4,
            max_tokens=600,
            reasoning_effort=None,
        )
        content = (response.choices[0].message.content or "").strip()
    except Exception as exc:
        raise SarvamSuiteError(f"Call reply failed: {exc}") from exc

    data = _parse_json(content)
    if not isinstance(data, dict):
        data = {"reply": content}

    reply = str(data.get("reply") or "").strip() or "Cheppu, enti pani cheyali?"
    task_name = str(data.get("task_name") or "").strip() or "study"
    try:
        minutes = int(data.get("minutes", 25))
    except (TypeError, ValueError):
        minutes = 25
    if minutes <= 0:
        minutes = 25

    return {
        "reply": reply,
        "start_focus": bool(data.get("start_focus")),
        "task_name": task_name,
        "minutes": minutes,
    }
