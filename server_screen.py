"""The live screen of the helper on the server (Settings -> "a live screen you can control").

On the server there is no monitor. In this mode the helper starts, as its own child processes:
  - Xvnc (TigerVNC): a virtual screen of SCREEN_SIZE that a VNC viewer can watch and control, listening
    inside the server only (127.0.0.1:VNC_PORT);
  - websockify: noVNC's web page and the bridge from the browser's WebSocket to that VNC port
    (127.0.0.1:WEB_PORT). nginx shows it at https://<site>:3001/remote-screen/, only to the signed-in owner.
The browser then opens a real window on that screen (not headless), so the person can watch it on the site's
Matching jobs page and take control (mouse, keyboard) to sign in, solve a CAPTCHA or fix a field.
When the helper stops, systemd stops these with it. Installed by setup-server.sh:
    apt install tigervnc-standalone-server novnc websockify
"""
import os
import shutil
import subprocess
import time
from pathlib import Path

DISPLAY_NUMBER = 99
SCREEN_SIZE = (1280, 900)
VNC_PORT = 5917
WEB_PORT = 6097
NOVNC_FOLDER = "/usr/share/novnc"
SECONDS_TO_WAIT_FOR_THE_SCREEN = 15

_children: list[subprocess.Popen] = []


def browser_window_arguments() -> list[str]:
    """The browser window fills the virtual screen (there is no window manager to place it)."""
    return [f"--window-size={SCREEN_SIZE[0]},{SCREEN_SIZE[1]}", "--window-position=0,0"]


def start() -> str:
    """Starts the screen and its web view. Returns '' when ready, or what is missing or went wrong."""
    xvnc, websockify = shutil.which("Xvnc"), shutil.which("websockify")
    if not xvnc or not websockify or not Path(NOVNC_FOLDER, "vnc.html").exists():
        return "Xvnc, websockify or noVNC isn't installed (apt install tigervnc-standalone-server novnc websockify)."
    Path(f"/tmp/.X{DISPLAY_NUMBER}-lock").unlink(missing_ok=True)       # left by a helper that was stopped
    Path(f"/tmp/.X11-unix/X{DISPLAY_NUMBER}").unlink(missing_ok=True)
    width, height = SCREEN_SIZE
    # Only programs on this server can reach the VNC port; people reach it through nginx, which checks the sign-in.
    _children.append(subprocess.Popen(
        [xvnc, f":{DISPLAY_NUMBER}", "-geometry", f"{width}x{height}", "-depth", "24", "-interface", "127.0.0.1",
         "-rfbport", str(VNC_PORT), "-SecurityTypes", "None", "-AlwaysShared", "-nolisten", "tcp"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    socket_file = Path(f"/tmp/.X11-unix/X{DISPLAY_NUMBER}")
    deadline = time.monotonic() + SECONDS_TO_WAIT_FOR_THE_SCREEN
    while not socket_file.exists():
        if time.monotonic() > deadline or _children[0].poll() is not None:
            stop()
            return "The virtual screen (Xvnc) didn't start."
        time.sleep(0.2)
    _children.append(subprocess.Popen(
        [websockify, "--web", NOVNC_FOLDER, f"127.0.0.1:{WEB_PORT}", f"127.0.0.1:{VNC_PORT}"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    os.environ["DISPLAY"] = f":{DISPLAY_NUMBER}"
    return ""


def stop() -> None:
    for child in _children:
        if child.poll() is None:
            child.terminate()
    _children.clear()
