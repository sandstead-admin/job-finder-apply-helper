"""Your answers map as a text file on your Desktop: "Job Finder answers.txt".

The job finder site keeps a map of form questions to your answers (Account page). The helper uses it to
fill fields at once, with no AI: a question that contains all of an entry's keywords gets its answer.
New entries are learned from the AI's answers and from what you type into forms.

This file is a copy you can read and change. One entry per line:   keywords = answer
Before it starts and before each job, the helper:
  1. sends the file to the site if you changed it since the helper last wrote it (your lines become
     the whole map: changed and new lines are yours, deleted lines are deleted), then
  2. writes the site's map back into the file.
"""
import ctypes
import hashlib
from pathlib import Path

import local_answers

HELPER_FOLDER = Path(__file__).resolve().parent
LAST_WRITTEN_FILE = HELPER_FOLDER / ".answers-file-state"     # checksum of what the helper wrote last
FILE_NAME = "Job Finder answers.txt"
SECTION_TITLES = {
    "you": "# ---------- Your answers",
    "default": "# ---------- Guesses: change any that is wrong for you",
    "ai": "# ---------- Learned from the AI's answers: change any that is wrong",
}
HEADER = """# Job Finder: your answers for application forms. The apply helper fills a form question that
# contains ALL the keywords of a line (in any order, small words like "your" or "the" don't count).
# One per line:   keywords = answer          e.g.   salary = 70000 EUR a year
# For a drop-down or a choice, write the choice as the form shows it, e.g.   gender = Female
# Change, add or delete lines and save: the helper sends this file to the site before its next job.
"""


def desktop_folder() -> Path:
    """Your Desktop, also when Windows keeps it in OneDrive."""
    try:
        path_buffer = ctypes.create_unicode_buffer(260)
        ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, path_buffer)    # 0x10 = the Desktop folder
        if path_buffer.value and Path(path_buffer.value).is_dir():
            return Path(path_buffer.value)
    except (AttributeError, OSError):
        pass
    return Path.home() / "Desktop"


def answers_file_path() -> Path:
    return desktop_folder() / FILE_NAME


def checksum_of_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def entries_in_file(text: str) -> list[dict]:
    entries = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        keywords, answer = line.split("=", 1)
        if keywords.strip() and answer.strip():
            entries.append({"keywords": keywords.strip(), "answer": answer.strip()})
    return entries


def file_text_for(entries: list[dict]) -> str:
    lines = [HEADER]
    for source, title in SECTION_TITLES.items():
        section = [entry for entry in entries if entry.get("source", "you") == source]
        if section:
            lines.append(title)
            lines += [f"{entry['keywords']} = {entry['answer']}" for entry in section]
            lines.append("")
    return "\n".join(lines)


def sync_answers_file(session, server_address: str) -> None:
    """Send your changes in the Desktop file to the site, then write the site's map into the file."""
    path = answers_file_path()
    try:
        if path.exists() and LAST_WRITTEN_FILE.exists():
            file_text = path.read_text(encoding="utf-8-sig")
            if checksum_of_text(file_text) != LAST_WRITTEN_FILE.read_text(encoding="utf-8").strip():
                response = session.put(f"{server_address}/api/helper/answers-map",
                                       json={"entries": entries_in_file(file_text)}, timeout=30)
                response.raise_for_status()
                print(f"Sent your changes in “{FILE_NAME}” to the site ({response.json()['entries']} answers).")
        response = session.get(f"{server_address}/api/helper/answers-map", timeout=30)
        response.raise_for_status()
        site_entries = response.json()["entries"]
        changed = local_answers.answers_map.take_the_sites_map(site_entries)   # this PC's map (answers-map.json)
        if changed:
            print(f"Answers map on this PC: {changed} new or changed from the site ({len(local_answers.answers_map.entries)} in all).")
        new_text = file_text_for(site_entries)
        if not path.exists() or path.read_text(encoding="utf-8-sig") != new_text:
            path.write_text(new_text, encoding="utf-8")
        LAST_WRITTEN_FILE.write_text(checksum_of_text(new_text), encoding="utf-8")
    except Exception as error:
        print(f"Couldn't update “{FILE_NAME}” on your Desktop ({type(error).__name__}: {error}); carrying on.")
