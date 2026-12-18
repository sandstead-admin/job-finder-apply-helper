"""Low-resolution screenshots of each application, to make a video of what the helper did.

Each application gets a folder in recordings/ (in the helper folder):
    recordings/2026-12-18 0612 Staffbase - Staff Product Designer/
        0001.jpg, 0002.jpg ...   half-size JPEG screenshots (about 25-50 KB each)
        notes.txt                when each one was taken and what had just happened
        frames.txt               the list ffmpeg reads to make a video in real time
A screenshot is taken after every field the helper fills, on every new page or step, after each Send
click, and every SECONDS_BETWEEN_WAITING_SHOTS while it waits (e.g. for the AI).

When ffmpeg is installed (winget install Gyan.FFmpeg), the helper makes video.mp4 there by itself, in the
background, at the end of each application. By hand, inside the folder:
    ffmpeg -f concat -i frames.txt -vf "fps=10,format=yuv420p" -c:v libx264 -crf 32 video.mp4
Settings -> Applying -> "Save screenshots of each application" turns it off.
"""
import base64
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

RECORDINGS_FOLDER = Path(__file__).resolve().parent / "recordings"
SCREENSHOT_SCALE = 0.5               # half the window's size: 1280x900 -> 640x450
JPEG_QUALITY = 45
SECONDS_BETWEEN_WAITING_SHOTS = 5    # while nothing happens
LEAST_SECONDS_BETWEEN_SHOTS = 0.4    # two events at once make one frame
MOST_SHOTS_PER_APPLICATION = 600

turned_on = True                     # from the site's settings, for each job
_folder: Path | None = None
_frames: list[tuple[float, str, str]] = []       # (time, file name, note)
_started_at = 0.0
_last_shot_at = 0.0


def folder_name(application: dict) -> str:
    words = f"{time.strftime('%Y-%m-%d %H%M')} {application.get('company') or 'company'} - {application.get('title') or 'job'}"
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", words).strip()[:110]


def start(application: dict) -> None:
    global _folder, _frames, _started_at, _last_shot_at
    _frames, _started_at, _last_shot_at = [], time.monotonic(), 0.0
    _folder = None
    if not turned_on:
        return
    _folder = RECORDINGS_FOLDER / folder_name(application)
    try:
        _folder.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        print(f"  (no screenshots: couldn't make {_folder} ({error}))")
        _folder = None


def _half_size_jpeg(page) -> bytes:
    """The visible part of the page at half size. Edge and Chrome can shrink it themselves (DevTools), which
    keeps the files small; other browsers get a full-size JPEG."""
    try:
        session = page.context.new_cdp_session(page)
        try:
            view = page.evaluate("() => ({ x: scrollX, y: scrollY, width: innerWidth, height: innerHeight })")
            result = session.send("Page.captureScreenshot", {
                "format": "jpeg", "quality": JPEG_QUALITY,
                "clip": {"x": view["x"], "y": view["y"], "width": view["width"], "height": view["height"], "scale": SCREENSHOT_SCALE}})
            return base64.b64decode(result["data"])
        finally:
            session.detach()
    except Exception:
        return page.screenshot(type="jpeg", quality=JPEG_QUALITY // 2)


def shot(page, note: str = "", now: bool = False) -> None:
    """One screenshot of this tab. Skipped when one was taken a moment ago (unless now=True)."""
    global _last_shot_at
    if _folder is None or page is None or len(_frames) >= MOST_SHOTS_PER_APPLICATION:
        return
    moment = time.monotonic()
    if not now and moment - _last_shot_at < LEAST_SECONDS_BETWEEN_SHOTS:
        return
    try:
        if page.is_closed() or page.url in ("about:blank", ""):
            return
        picture = _half_size_jpeg(page)
    except Exception:
        return                                   # the page was busy loading: the next one will do
    file_name = f"{len(_frames) + 1:04d}.jpg"
    (_folder / file_name).write_bytes(picture)
    _frames.append((moment - _started_at, file_name, note))
    _last_shot_at = moment


def shot_while_waiting(page) -> None:
    """Called on every round of the helper's loop: a frame every few seconds, so the video shows the waits."""
    if time.monotonic() - _last_shot_at >= SECONDS_BETWEEN_WAITING_SHOTS:
        shot(page, "waiting")


def finish(status: str, note: str) -> None:
    """Writes frames.txt and notes.txt, and says how big the recording is."""
    global _folder
    if _folder is None or not _frames:
        return
    lines = []
    for number, (moment, file_name, _) in enumerate(_frames):
        next_moment = _frames[number + 1][0] if number + 1 < len(_frames) else moment + 3
        lines += [f"file '{file_name}'", f"duration {max(next_moment - moment, 0.1):.2f}"]
    lines.append(f"file '{_frames[-1][1]}'")          # ffmpeg needs the last one twice
    (_folder / "frames.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (_folder / "notes.txt").write_text(
        "\n".join(f"{moment:7.1f} s  {file_name}  {note}" for moment, file_name, note in _frames)
        + f"\n\nResult: {status}: {note}\n", encoding="utf-8")
    size = sum(path.stat().st_size for path in _folder.glob("*.jpg"))
    print(f"  Screenshots: {len(_frames)} in {_frames[-1][0]:.0f} s, {size / 1024 / 1024:.1f} MB, in recordings/{_folder.name}")
    make_video(_folder)
    _folder = None


VIDEO_COMMAND = ["-loglevel", "error", "-y", "-f", "concat", "-i", "frames.txt",
                 "-vf", "fps=10,format=yuv420p", "-c:v", "libx264", "-crf", "32", "video.mp4"]


def make_video(folder: Path) -> None:
    """video.mp4 from the screenshots, made in the background (the next job doesn't wait for it)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return
    try:
        subprocess.Popen([ffmpeg, *VIDEO_COMMAND], cwd=folder, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0)
        print("  Making video.mp4 there (ffmpeg).")
    except OSError as error:
        print(f"  (couldn't start ffmpeg: {error})")
