"""Safe, allowlisted Windows automation actions."""

import os
import secrets
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime

if os.name == "nt":
    import pyautogui

# Programs that focus mode is allowed to close.
DISTRACTION_PROCESSES = ("Discord.exe", "Steam.exe")

# A task with these words gets a coding workspace (VS Code).
CODING_WORDS = re.compile(
    r"\b(python|c\+\+|java|javascript|typescript|dsa|coding|code|git|github|"
    r"program|programming|debug|algorithm|leetcode|sql|html|css|react|node|"
    r"hackathon|api|function|script)\b",
    re.IGNORECASE,
)

DOCUMENT_EXTENSIONS = (".pdf", ".docx")

# Words that do not help a folder search. Common study words are here, so a
# generic task like "chapter 5" does not open an unrelated file.
STOP_WORDS = {
    "the",
    "for",
    "and",
    "with",
    "from",
    "about",
    "this",
    "that",
    "study",
    "session",
    "revision",
    "revise",
    "notes",
    "note",
    "task",
    "focus",
    "today",
    "tomorrow",
    "exam",
    "exams",
    "test",
    "quiz",
    "chapter",
    "chapters",
    "unit",
    "units",
    "part",
    "parts",
    "section",
    "sections",
    "topic",
    "topics",
    "assignment",
    "assignments",
    "question",
    "questions",
    "answer",
    "answers",
    "important",
    "material",
    "content",
    "subject",
    "book",
    "books",
    "textbook",
    "page",
    "pages",
    "problem",
    "problems",
    "solve",
    "practice",
    "class",
    "college",
    "sem",
    "semester",
    "mid",
    "internal",
    "external",
    "module",
    "model",
    "paper",
    "papers",
    "record",
    "lab",
    "work",
    "learn",
    "read",
    "prepare",
    "preparation",
    "complete",
    "finish",
    "review",
    "pdf",
    "docx",
    "doc",
    "file",
    "files",
    "document",
}

# Windows media helper. It pauses the media sessions directly and reports
# what happened, so focus mode does not depend on a keyboard media key.
_MEDIA_STATE_SCRIPT = r"""
param([string]$Mode = "pause")
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function Await($op, $type) {
  $task = $asTask.MakeGenericMethod($type).Invoke($null, @($op))
  $task.Wait(-1) | Out-Null
  $task.Result
}
function Get-Playing($mgr) {
  @($mgr.GetSessions() | Where-Object { $_.GetPlaybackInfo().PlaybackStatus -eq 'Playing' })
}
try {
  [void][Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType = WindowsRuntime]
  $mgr = Await ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])
  $playing = Get-Playing $mgr
  if ($Mode -eq "state") {
    if ($playing.Count -gt 0) { "PLAYING" } else { "NOTPLAYING" }
    exit 0
  }
  if ($playing.Count -eq 0) { "NOTPLAYING"; exit 0 }
  foreach ($s in $playing) {
    try { [void](Await ($s.TryPauseAsync()) ([bool])) } catch { }
  }
  Start-Sleep -Milliseconds 500
  if ((Get-Playing $mgr).Count -eq 0) { "PAUSED" } else { "STILLPLAYING" }
} catch {
  "UNKNOWN"
}
"""


def _media_state_script_path():
    """Write the PowerShell helper to a temp file and return its path."""
    path = os.path.join(tempfile.gettempdir(), "sankalp_media_state.ps1")
    try:
        with open(path, "w", encoding="utf-8") as script:
            script.write(_MEDIA_STATE_SCRIPT)
    except OSError:
        return None
    return path


def _vscode_command():
    """Return a command that starts VS Code on Windows, or None.

    `code` on PATH is often a shell script, so Python cannot run it directly.
    Try the usual Code.exe paths first, then the .cmd launcher.
    """
    local = os.environ.get("LOCALAPPDATA", "")
    program_files = os.environ.get("PROGRAMFILES", "")
    candidates = [
        os.path.join(local, "Programs", "Microsoft VS Code", "Code.exe"),
        os.path.join(program_files, "Microsoft VS Code", "Code.exe"),
    ]
    for path in candidates:
        if path and os.path.exists(path):
            return [path], False

    launcher = shutil.which("code.cmd") or shutil.which("code")
    if launcher:
        # A .cmd file needs cmd.exe to start it.
        return [launcher], True
    return None, False


def _run_media_script(mode: str) -> str:
    """Run the media helper and return the word it prints."""
    script = _media_state_script_path()
    if not script:
        return "UNKNOWN"
    try:
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                script,
                "-Mode",
                mode,
            ],
            capture_output=True,
            text=True,
            timeout=25,
        )
    except Exception:
        return "UNKNOWN"
    for word in ("STILLPLAYING", "NOTPLAYING", "UNKNOWN", "PAUSED", "PLAYING"):
        if word in result.stdout:
            return word
    return "UNKNOWN"


def _media_is_playing() -> bool:
    """Return True when a media player on this computer is playing."""
    return _run_media_script("state") == "PLAYING"


def _pause_media() -> str:
    """Pause playing media. Return 'paused', 'idle' or 'failed'.

    The player is asked to pause through the Windows media session first.
    The media key is only pressed when the player is still playing, because
    the same key starts playback when everything is paused.
    """
    result = _run_media_script("pause")
    if result == "NOTPLAYING":
        # A player can report its state late, so look once more before we
        # tell the user that nothing was playing.
        time.sleep(0.8)
        result = _run_media_script("pause")
    if result == "PAUSED":
        return "paused"
    if result == "NOTPLAYING":
        return "idle"
    if result != "STILLPLAYING":
        return "failed"

    try:
        pyautogui.press("playpause")
    except Exception:
        return "failed"
    time.sleep(1.5)
    if _media_is_playing():
        return "failed"
    return "paused"


def _minimize_windows() -> bool:
    """Minimize every window with Win+D so the desktop is clear."""
    try:
        pyautogui.hotkey("win", "d")
        return True
    except Exception:
        return False


def _close_processes() -> list:
    """Force close the allowlisted distraction programs."""
    closed = []
    for process in DISTRACTION_PROCESSES:
        result = subprocess.run(
            ["taskkill", "/F", "/IM", process],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            closed.append(process)
    return closed


def detect_workspace_type(task_name: str) -> str:
    """Return "coding" for code tasks, else "study".

    This is the local fallback. The model can send its own choice in the plan.
    """
    text = task_name or ""
    if CODING_WORDS.search(text):
        return "coding"
    return "study"


def _coding_folder() -> str:
    """Return an existing folder for code work, or ""."""
    home = os.path.expanduser("~")
    candidates = [
        os.path.join(home, "Documents", "Code"),
        os.path.join(home, "Documents", "Projects"),
        os.path.join(home, "Documents", "GitHub"),
        os.path.join(home, "Projects"),
        os.path.join(home, "Code"),
    ]
    for path in candidates:
        if os.path.isdir(path):
            return path
    return ""


def _task_keywords(task_name: str) -> list:
    """Return the subject words of a task, for a file search.

    A task with only generic words gives an empty list, so no file is opened.
    """
    words = re.findall(r"[a-z0-9+#]{3,}", (task_name or "").lower())
    found = []
    for word in words:
        if not re.search(r"[a-z]", word):
            continue  # a bare number like "5" is not a subject
        if word in STOP_WORDS or word in found:
            continue
        found.append(word)
    return found[:5]


def _name_words(file_name: str) -> list:
    """Split a file name into lower-case words."""
    return [part for part in re.split(r"[^a-z0-9]+", file_name.lower()) if part]


def _name_has_word(name_parts: list, keyword: str) -> bool:
    """True when a whole file-name word is the keyword, or its plural."""
    forms = {keyword, keyword + "s", keyword + "es"}
    return any(part in forms for part in name_parts)


def _search_roots() -> list:
    """Return the folders that hold student material."""
    home = os.path.expanduser("~")
    roots = [os.path.join(home, "Documents"), os.path.join(home, "Downloads")]
    return [path for path in roots if os.path.isdir(path)]


def find_study_file(task_name: str) -> str:
    """Return the newest PDF or Word file whose name has a task word.

    The search runs on Documents and Downloads, two folder levels deep.
    It returns "" when nothing matches.
    """
    keywords = _task_keywords(task_name)
    if not keywords:
        return ""

    newest = ""
    newest_time = 0.0
    for root in _search_roots():
        for folder, subdirs, files in os.walk(root):
            depth = len(os.path.relpath(folder, root).split(os.sep))
            if depth >= 2:
                subdirs[:] = []
            else:
                subdirs[:] = [name for name in subdirs if not name.startswith((".", "$"))]
            for name in files:
                lower = name.lower()
                if not lower.endswith(DOCUMENT_EXTENSIONS):
                    continue
                parts = _name_words(name)
                if not any(_name_has_word(parts, word) for word in keywords):
                    continue
                path = os.path.join(folder, name)
                try:
                    changed = os.path.getmtime(path)
                except OSError:
                    continue
                if changed > newest_time:
                    newest = path
                    newest_time = changed
    return newest


def sanitize_name(task_name: str) -> str:
    """Turn a task name into a safe file name part."""
    safe = re.sub(r"[^A-Za-z0-9]+", "_", (task_name or "").strip()).strip("_")
    return safe[:40] or "study"


def session_note_path(task_name: str) -> str:
    """Return the scratchpad path for a task, and create its folder."""
    folder = os.path.join(os.path.expanduser("~"), "Documents", "SankalpNotes")
    os.makedirs(folder, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f") + "_" + secrets.token_hex(6)
    return os.path.join(folder, f"{sanitize_name(task_name)}_{stamp}.md")


def write_session_note(task_name: str, minutes: int, starter_content: str = "") -> str:
    """Write the study scratchpad with the date, task and starter steps.

    Returns the file path, or "" when the file cannot be written.
    """
    try:
        path = session_note_path(task_name)
    except OSError:
        return ""

    today = datetime.now().strftime("%d %B %Y, %H:%M")
    starters = (starter_content or "").strip()
    if not starters:
        starters = "1. \n2. \n3. "

    text = (
        f"# {task_name or 'Study'} session\n\n"
        f"- Date: {today}\n"
        f"- Task: {task_name or 'study'}\n"
        f"- Planned: {minutes} minutes\n\n"
        "## Starter steps\n\n"
        f"{starters}\n\n"
        "## Work notes\n\n"
        "- \n\n"
        "## Done\n\n"
        "- [ ] Finish the task\n"
    )
    try:
        with open(path, "x", encoding="utf-8") as note:
            note.write(text)
    except OSError:
        return ""
    return path


def _startfile(path: str) -> bool:
    """Open a file or folder with its default Windows program."""
    opener = getattr(os, "startfile", None)
    if opener is None or not path:
        return False
    try:
        opener(path)
        return True
    except OSError:
        return False


def _open_coding_workspace() -> str:
    """Open VS Code, in the coding folder when there is one."""
    command, needs_shell = _vscode_command()
    if command is None:
        return "VS Code not found on this computer"

    folder = _coding_folder()
    try:
        if folder:
            subprocess.Popen(command + [folder], shell=needs_shell)
            return f"VS Code opened in {os.path.basename(folder)}"
        subprocess.Popen(command, shell=needs_shell)
        return "VS Code opened"
    except OSError:
        return "VS Code could not start"


def _open_study_workspace(task_name: str, minutes: int, starter_content: str) -> str:
    """Open a matching textbook file, then the study scratchpad."""
    parts = []

    match = find_study_file(task_name)
    if match:
        if _startfile(match):
            parts.append(f"opened {os.path.basename(match)}")
        else:
            parts.append(f"found {os.path.basename(match)} but could not open it")
    else:
        parts.append("no matching PDF or Word file in Documents or Downloads")

    note = write_session_note(task_name, minutes, starter_content)
    if note and _startfile(note):
        parts.append(f"scratchpad ready: {os.path.basename(note)}")
    else:
        parts.append("the scratchpad could not open")

    return "Study workspace: " + "; ".join(parts) + "."


def start_focus_mode(
    task_name: str,
    minutes: int,
    workspace_type: str = "auto",
    starter_content: str = "",
) -> str:
    """Pause media, close distractions, then open the right workspace.

    workspace_type is "coding" for code tasks, "study" for subjects, or
    "auto" to pick from the task name.
    """
    if os.name != "nt":
        return "Timer only. Desktop controls require Windows."
    media = _pause_media()
    allow_close = os.getenv("ALLOW_FORCE_CLOSE", "0") == "1"
    closed = _close_processes() if allow_close else []
    minimized = _minimize_windows()

    kind = (workspace_type or "auto").strip().lower()
    if kind not in ("coding", "study"):
        kind = detect_workspace_type(task_name)

    if kind == "coding":
        workspace_status = _open_coding_workspace()
    else:
        workspace_status = _open_study_workspace(task_name, minutes, starter_content)

    if closed:
        close_status = "closed: " + ", ".join(closed)
    else:
        close_status = "no apps closed" if allow_close else "force-close disabled"

    if media == "failed" or not minimized:
        media_status = "Background media or window control did not work"
    elif media == "idle":
        media_status = "No background media was playing; minimized distractions"
    else:
        media_status = "Paused background media & minimized distractions"

    if not workspace_status.endswith((".", "!")):
        workspace_status = workspace_status + "."

    return (
        f"Focus mode on '{task_name}' for {minutes} min. "
        f"{media_status}. {workspace_status} {close_status}."
    )


def active_window_title() -> str:
    """Return the title of the window in front, or "" when it is unknown.

    The title stays on this laptop. Callers must not send it away.
    """
    try:
        import ctypes

        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
        user32.GetWindowTextW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_int,
        ]
        handle = user32.GetForegroundWindow()
        if not handle:
            return ""
        length = user32.GetWindowTextLengthW(handle)
        if length <= 0:
            return ""
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(handle, buffer, length + 1)
        return buffer.value.strip()
    except Exception:
        return ""


def close_distraction_tab() -> str:
    """Close the active browser tab."""
    if os.name != "nt" or os.getenv("ALLOW_CLOSE_TAB") != "1":
        return "Tab close disabled. Use ALLOW_CLOSE_TAB=1 on Windows to enable it."
    pyautogui.hotkey("ctrl", "w")
    return "Closed the active browser tab."


def open_study_folder(folder_path: str = None) -> str:
    """Open a folder in Windows Explorer. Default is the Documents folder."""
    if os.name != "nt":
        return "Explorer requires Windows."
    if not folder_path:
        folder_path = os.path.join(os.path.expanduser("~"), "Documents")

    subprocess.Popen(["explorer", folder_path])
    return f"Opened folder: {folder_path}"


def reopen_workspace(task, kind):
    """Return without force-closing apps or overwriting a scratchpad."""
    if os.name != "nt":
        return False
    if kind == "coding":
        return _open_coding_workspace()
    match = find_study_file(task)
    if match:
        return _startfile(match)
    folder = os.path.join(os.path.expanduser("~"), "Documents", "SankalpNotes")
    prefix = sanitize_name(task) + "_"
    if os.path.isdir(folder):
        for filename in sorted(os.listdir(folder), reverse=True):
            if filename.startswith(prefix) and filename.endswith(".md"):
                return _startfile(os.path.join(folder, filename))
    return False
