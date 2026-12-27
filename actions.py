"""Safe, allowlisted Windows automation actions."""

import os
import shutil
import subprocess
import tempfile

import pyautogui

# Programs that focus mode is allowed to close.
DISTRACTION_PROCESSES = ("Discord.exe", "Steam.exe")

# Windows media state reader. It prints PLAYING only when a player is running.
_MEDIA_STATE_SCRIPT = r'''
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
try {
  [void][Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType = WindowsRuntime]
  $mgr = Await ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])
  $playing = $false
  foreach ($s in $mgr.GetSessions()) {
    if ($s.GetPlaybackInfo().PlaybackStatus -eq 'Playing') { $playing = $true }
  }
  if ($playing) { "PLAYING" } else { "NOTPLAYING" }
} catch {
  "UNKNOWN"
}
'''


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


def _media_is_playing() -> bool:
    """Return True when a media player on this computer is playing."""
    script = _media_state_script_path()
    if not script:
        return False
    try:
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                script,
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        return "PLAYING" in result.stdout
    except Exception:
        return False


def _pause_media() -> str:
    """Pause playing media. Return 'paused', 'idle' or 'failed'.

    The key is only pressed when a player is playing, because the same key
    starts playback when everything is paused.
    """
    if not _media_is_playing():
        return "idle"
    try:
        pyautogui.press("playpause")
    except Exception:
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


def start_focus_mode(task_name: str, minutes: int) -> str:
    """Pause media, close distractions, minimize windows, then open VS Code."""
    media = _pause_media()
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

    if media == "failed" or not minimized:
        media_status = "Background media or window control did not work"
    elif media == "idle":
        media_status = "No background media was playing; minimized distractions"
    else:
        media_status = "Paused background media & minimized distractions"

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
