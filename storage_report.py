"""Tells the site how big the helper's folder is, for Settings -> Server & storage (the site can't look into this
folder itself: on the server it belongs to another user, on a PC it is on the PC).

Every MINUTES_BETWEEN_REPORTS, from the helper's main loop, between jobs:
  - recordings/ per result (applied, captcha-skipped, failed-skipped): how many applications, files, videos,
    bytes, and the newest one;
  - the browser profile (sign-ins, cookies, cache) and the whole helper folder;
  - the free space on the disk the folder is on.
A report that fails is simply tried again next time.
"""
import os
import shutil
import time
from pathlib import Path

import recording

MINUTES_BETWEEN_REPORTS = 10
HELPER_FOLDER = Path(__file__).resolve().parent
VIDEO_ENDINGS = (".mp4", ".webm", ".mkv")
_last_report_at = 0.0


def size_of(folder: Path) -> dict:
    files = size = 0
    for root, _, names in os.walk(folder):
        for name in names:
            try:
                size += os.path.getsize(os.path.join(root, name))
                files += 1
            except OSError:
                pass
    return {"files": files, "bytes": size}


def recordings_by_result() -> list[dict]:
    results = []
    for result in recording.RESULT_FOLDERS:
        folder = recording.RECORDINGS_FOLDER / result
        applications = [entry for entry in folder.iterdir() if entry.is_dir()] if folder.is_dir() else []
        newest = max(applications, key=lambda entry: entry.stat().st_mtime, default=None)
        videos = sum(1 for entry in applications for file in entry.iterdir() if file.suffix.lower() in VIDEO_ENDINGS)
        results.append({"result": result, "applications": len(applications), "videos": videos, **size_of(folder),
                        "newest": newest.name if newest else "",
                        "newest_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(newest.stat().st_mtime)) + "+00:00"
                        if newest else ""})
    return results


def report() -> dict:
    disk = shutil.disk_usage(HELPER_FOLDER)
    return {"recordings": recordings_by_result(),
            "recordings_total": size_of(recording.RECORDINGS_FOLDER),
            "browser_profile": size_of(HELPER_FOLDER / "browser-profile"),
            "helper_folder": size_of(HELPER_FOLDER),
            "disk": {"total": disk.total, "used": disk.used, "free": disk.free},
            "folder": str(HELPER_FOLDER)}


def send_if_due(server) -> None:
    global _last_report_at
    if time.monotonic() - _last_report_at < MINUTES_BETWEEN_REPORTS * 60:
        return
    _last_report_at = time.monotonic()
    try:
        server.session.post(f"{server.server_address}/api/helper/storage-report", json=report(), timeout=30)
    except Exception as error:                        # an older site, or no connection: try again next time
        print(f"  (couldn't send the folder sizes to the site: {type(error).__name__})")
