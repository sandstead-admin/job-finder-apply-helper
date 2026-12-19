"""Low-resolution screenshots of each application, to make a video of what the helper did.

Each application gets a folder in recordings/ (in the helper folder), sorted by how it ended:
    recordings/applied/            the site confirmed it
    recordings/captcha-skipped/    skipped for a CAPTCHA
    recordings/registration-skipped/  skipped: the form would make an account on the site (sending by itself)
    recordings/failed-skipped/     failed, skipped for another reason, or closed (also on the site's Failed forms page)
    recordings/applied/2026-12-18 0612 Staffbase - Staff Product Designer/
        0001.jpg, 0002.jpg ...   half-size JPEG screenshots (about 25-50 KB each)
        notes.txt                when each one was taken and what had just happened
        frames.txt               the list ffmpeg reads to make a video in real time
A screenshot is taken after every field the helper fills, on every new page or step, after each Send
click, and every SECONDS_BETWEEN_WAITING_SHOTS while it waits (e.g. for the AI).

When ffmpeg is installed (winget install Gyan.FFmpeg), the helper makes video.mp4 there by itself, in the
background, at the end of each application. By hand, inside the folder:
    ffmpeg -f concat -i frames.txt -vf "scale=W:H:force_original_aspect_ratio=decrease,pad=W:H:(ow-iw)/2:(oh-ih)/2,fps=10,format=yuv420p" -c:v libx264 -crf 32 video.mp4
with W and H the first screenshot's width and height made even (video needs even sizes: a 1358-pixel
window gives 679-pixel screenshots).
Settings -> Applying -> "Save screenshots of each application" turns it off.

LIVE PREVIEW: each screenshot is also sent to the site (in the background, so the helper never waits for it),
where the Matching jobs page plays them back: rewind, 1x to 100x, full screen. It is sent even with saving
turned off. The site keeps only the last minutes (its setting) and shrinks the older ones.
"""
import queue
import base64
import re
import struct
import threading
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
live_preview_to = None               # the site (JobFinderServer) that gets every screenshot for its live preview
_application_id = None
_pictures_to_send: queue.Queue = queue.Queue(maxsize=50)     # full: the oldest waiting ones are dropped
_sender_started = False
_folder: Path | None = None
_frames: list[tuple[float, str, str]] = []       # (time, file name, note)
_started_at = 0.0
_last_shot_at = 0.0


def folder_name(application: dict) -> str:
    words = f"{time.strftime('%Y-%m-%d %H%M')} {application.get('company') or 'company'} - {application.get('title') or 'job'}"
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", words).strip()[:110]


def _send_pictures_forever() -> None:
    """Background thread: sends the waiting screenshots to the site, one by one."""
    while True:
        server, application_id, picture, note, seconds_in = _pictures_to_send.get()
        try:
            server.send_screenshot(application_id, picture, note, seconds_in)
        except Exception:
            pass                                  # the preview misses one picture; the application goes on


def _send_to_live_preview(picture: bytes, note: str, seconds_in: float) -> None:
    global _sender_started
    if live_preview_to is None or _application_id is None:
        return
    if not _sender_started:
        threading.Thread(target=_send_pictures_forever, daemon=True).start()
        _sender_started = True
    while _pictures_to_send.full():
        try:
            _pictures_to_send.get_nowait()
        except queue.Empty:
            break
    _pictures_to_send.put((live_preview_to, _application_id, picture, note, seconds_in))


def start(application: dict) -> None:
    global _folder, _frames, _started_at, _last_shot_at, _application_id
    _frames, _started_at, _last_shot_at = [], time.monotonic(), 0.0
    _folder = None
    _application_id = application.get("id")
    if not turned_on:
        return
    _folder = RECORDINGS_FOLDER / folder_name(application)
    try:
        _folder.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        print(f"  (no screenshots: couldn't make {_folder} ({error}))")
        _folder = None


# True when the browser has a window someone sees (the PC, the server's live screen). There a shrunk capture
# makes Chrome shrink the page for a moment (the page flickers smaller and back), so the screenshot is taken
# as the page is, and only headless browsers get the half-size one.
window_visible = False
VISIBLE_WINDOW_JPEG_QUALITY = 45


def _half_size_jpeg(page) -> bytes:
    """The visible part of the page: half size from a browser with no window (DevTools shrinks it, which keeps the
    files small), full size and a little lower quality from a visible one; other browsers get Playwright's."""
    try:
        session = page.context.new_cdp_session(page)
        try:
            if window_visible:
                result = session.send("Page.captureScreenshot", {"format": "jpeg", "quality": VISIBLE_WINDOW_JPEG_QUALITY})
            else:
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
    live = live_preview_to is not None and _application_id is not None
    if (_folder is None and not live) or page is None or len(_frames) >= MOST_SHOTS_PER_APPLICATION:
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
    if _folder is not None:
        (_folder / file_name).write_bytes(picture)
    _frames.append((moment - _started_at, file_name, note))
    _last_shot_at = moment
    _send_to_live_preview(picture, note, moment - _started_at)


def shot_while_waiting(page) -> None:
    """Called on every round of the helper's loop: a frame every few seconds, so the video shows the waits."""
    if time.monotonic() - _last_shot_at >= SECONDS_BETWEEN_WAITING_SHOTS:
        shot(page, "waiting")


RESULT_FOLDERS = ("applied", "captcha-skipped", "registration-skipped", "failed-skipped")


def result_folder(status: str, note: str) -> str:
    if status == "applied":
        return "applied"
    if "CAPTCHA" in note:
        return "captcha-skipped"
    return "registration-skipped" if "needs an account" in note else "failed-skipped"


def move_into_result_folder(folder: Path, status: str, note: str) -> Path:
    """recordings/<name> -> recordings/<applied | captcha-skipped | failed-skipped>/<name>."""
    target = RECORDINGS_FOLDER / result_folder(status, note) / folder.name
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            target = target.with_name(f"{target.name} ({time.strftime('%S')})")
        shutil.move(str(folder), str(target))
        return target
    except OSError as error:
        print(f"  (couldn't move the screenshots into {target.parent.name}: {error})")
        return folder


def finish(status: str, note: str) -> str:
    """Writes frames.txt and notes.txt, moves the folder into its result folder, and starts the video.
    Returns the folder's place under recordings/ (e.g. 'failed-skipped/2026-12-18 0612 ...'), or ''."""
    global _folder, _application_id
    _application_id = None
    if _folder is None or not _frames:
        if _folder is not None and not any(_folder.iterdir()):
            _folder.rmdir()                          # nothing was shown: no empty folder
        _folder = None
        return ""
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
    folder = move_into_result_folder(_folder, status, note)
    _folder = None
    place = folder.relative_to(RECORDINGS_FOLDER).as_posix() if folder.is_relative_to(RECORDINGS_FOLDER) else folder.name
    print(f"  Screenshots: {len(_frames)} in {_frames[-1][0]:.0f} s, {size / 1024 / 1024:.1f} MB, in recordings/{place}")
    make_video(folder)
    return place


def picture_size(path: Path) -> tuple[int, int] | None:
    """(width, height) of a JPEG, read from its header."""
    data = path.read_bytes()
    position = 2
    while position + 9 < len(data):
        marker, length = data[position + 1], struct.unpack(">H", data[position + 2:position + 4])[0]
        if marker in (0xC0, 0xC1, 0xC2):
            height, width = struct.unpack(">HH", data[position + 5:position + 9])
            return width, height
        position += 2 + length
    return None


def video_command(folder: Path) -> list[str]:
    """ffmpeg's arguments. Every frame is fitted onto one picture the size of the first screenshot, made even:
    H.264 refuses odd sizes, and screenshots change size when the window is resized."""
    width, height = picture_size(folder / "0001.jpg") or (640, 450)
    width, height = width // 2 * 2, height // 2 * 2
    fit = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
           f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=white,fps=10,format=yuv420p")
    return ["-loglevel", "error", "-y", "-f", "concat", "-i", "frames.txt", "-vf", fit,
            "-c:v", "libx264", "-crf", "32", "video.mp4"]


def make_video(folder: Path) -> None:
    """video.mp4 from the screenshots, made in the background (the next job doesn't wait for it). If ffmpeg
    fails, the empty video is removed and its message kept in video-error.txt."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return

    def run():
        try:
            finished = subprocess.run([ffmpeg, *video_command(folder)], cwd=folder, capture_output=True, text=True,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0)
        except OSError as error:
            (folder / "video-error.txt").write_text(str(error), encoding="utf-8")
            return
        video = folder / "video.mp4"
        if finished.returncode != 0 or not video.exists() or video.stat().st_size == 0:
            video.unlink(missing_ok=True)
            (folder / "video-error.txt").write_text(finished.stderr[-3000:], encoding="utf-8")
            print(f"  (the video of {folder.name} failed: see video-error.txt there)")

    threading.Thread(target=run, daemon=False).start()
    print("  Making video.mp4 there (ffmpeg).")


def sort_old_recordings() -> int:
    """At start: recordings made before the result folders existed go into them (read from notes.txt)."""
    if not RECORDINGS_FOLDER.exists():
        return 0
    moved = 0
    for folder in list(RECORDINGS_FOLDER.iterdir()):
        if not folder.is_dir() or folder.name in RESULT_FOLDERS:
            continue
        notes = folder / "notes.txt"
        result = notes.read_text(encoding="utf-8", errors="replace").rsplit("Result: ", 1)[-1] if notes.exists() else ""
        status, _, note = result.partition(": ")
        move_into_result_folder(folder, status.strip() or "failed", note)
        moved += 1
    return moved


def all_recordings() -> list[Path]:
    return [folder for result in RESULT_FOLDERS if (RECORDINGS_FOLDER / result).exists()
            for folder in (RECORDINGS_FOLDER / result).iterdir() if folder.is_dir()]


def make_missing_videos() -> int:
    """At start: a video for every recording that has none (e.g. the helper stopped, or ffmpeg failed before)."""
    sort_old_recordings()
    if not shutil.which("ffmpeg") or not RECORDINGS_FOLDER.exists():
        return 0
    missing = [folder for folder in all_recordings() if (folder / "frames.txt").exists()
               and (not (folder / "video.mp4").exists() or (folder / "video.mp4").stat().st_size == 0)]
    for folder in missing:
        (folder / "video-error.txt").unlink(missing_ok=True)
        make_video(folder)
    return len(missing)
