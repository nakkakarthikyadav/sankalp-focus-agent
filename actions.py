"""Safe, allowlisted Windows automation actions."""

import os
import shutil
import subprocess
import tempfile
import time

import pyautogui

# Programs that focus mode is allowed to close.
DISTRACTION_PROCESSES = ("Discord.exe", "Steam.exe")

# Windows media helper. It pauses the media sessions directly and reports
# what happened, so focus mode does not depend on a keyboard media key.
_MEDIA_STATE_SCRIPT = r'''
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


def capture_proof_screenshot() -> str:
    """Take one screenshot of the screen and return the temp file path.

    The file goes to the system temp folder. Delete it with
    remove_temp_screenshot() when the check is done.
    """
    path = os.path.join(
        tempfile.gettempdir(), f"sankalp_proof_{int(time.time())}.png"
    )
    try:
        image = pyautogui.screenshot()
        image.save(path)
    except Exception as exc:
        raise RuntimeError(f"Screenshot failed: {exc}") from exc
    return path


def remove_temp_screenshot(path: str) -> None:
    """Delete a temp screenshot. This never raises."""
    try:
        if path and os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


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
