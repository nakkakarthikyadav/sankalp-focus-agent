"""Safe, allowlisted Windows automation actions."""

import os
import shutil
import subprocess

import pyautogui

# Programs that focus mode is allowed to close.
DISTRACTION_PROCESSES = ("Discord.exe", "Steam.exe")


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


def _pause_media() -> bool:
    """Press the play/pause key so any background video or music stops."""
    try:
        pyautogui.press("playpause")
        return True
    except Exception:
        return False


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


def start_focus_mode(task_name: str, minutes: int) -> str:
    """Pause media, close distractions, minimize windows, then open VS Code."""
    paused = _pause_media()
    closed = _close_processes()
    minimized = _minimize_windows()

    command, needs_shell = _vscode_command()
    try:
        if command is None:
            code_status = "VS Code not found on this computer"
        else:
            subprocess.Popen(command, shell=needs_shell)
            code_status = "VS Code opened"
    except OSError:
        code_status = "VS Code could not start"

    if closed:
        close_status = "closed: " + ", ".join(closed)
    else:
        close_status = "no distraction programs were running"

    media_status = (
        "Paused background media & minimized distractions"
        if paused and minimized
        else "Background media or window control did not work"
    )

    return (
        f"Focus mode on '{task_name}' for {minutes} min. "
        f"{media_status}. {code_status}. {close_status}."
    )


def close_distraction_tab() -> str:
    """Close the active browser tab."""
    pyautogui.hotkey("ctrl", "w")
    return "Closed the active browser tab."


def open_study_folder(folder_path: str = None) -> str:
    """Open a folder in Windows Explorer. Default is the Documents folder."""
    if not folder_path:
        folder_path = os.path.join(os.path.expanduser("~"), "Documents")

    subprocess.Popen(["explorer", folder_path])
    return f"Opened folder: {folder_path}"
