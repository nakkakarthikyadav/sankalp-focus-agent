"""Safe, allowlisted Windows automation actions."""

import os
import subprocess

import pyautogui

# Programs that focus mode is allowed to close.
DISTRACTION_PROCESSES = ("Discord.exe", "Steam.exe")


def start_focus_mode(task_name: str, minutes: int) -> str:
    """Open VS Code and close known distraction programs."""
    try:
        subprocess.Popen(["code"], shell=False)
        code_status = "VS Code opened"
    except FileNotFoundError:
        code_status = "VS Code not found on PATH"

    closed = []
    for process in DISTRACTION_PROCESSES:
        result = subprocess.run(
            ["taskkill", "/F", "/IM", process],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            closed.append(process)

    if closed:
        close_status = "closed: " + ", ".join(closed)
    else:
        close_status = "no distraction programs were running"

    return f"Focus mode on '{task_name}' for {minutes} min. {code_status}. {close_status}."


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
