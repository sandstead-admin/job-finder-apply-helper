"""What happened during one application, sent to the site when the form fails (the site's Failed forms page):
the questions read and what was answered (and from where, and whether it went in), the last page with the
form, the required questions still empty, and everything the helper printed meanwhile."""
import sys

MOST_TERMINAL_CHARACTERS = 20000

questions: dict = {}          # question -> {question, type, choices, answer, from, went_in}
page_url = ""
empty_fields: list = []
_terminal: list[str] = []


class _PrintedToo:
    """Everything printed still goes to the window, and is kept for the report too."""

    def __init__(self, window):
        self.window = window

    def write(self, text):
        _terminal.append(text)
        if len(_terminal) > 4000:
            del _terminal[:1000]
        return self.window.write(text)

    def flush(self):
        self.window.flush()

    def __getattr__(self, name):
        return getattr(self.window, name)


def keep_what_is_printed() -> None:
    if not isinstance(sys.stdout, _PrintedToo):
        sys.stdout = _PrintedToo(sys.stdout)


def start() -> None:
    """A new application: an empty report."""
    global page_url, empty_fields
    questions.clear()
    page_url, empty_fields = "", []
    _terminal.clear()


def question(field: dict, answer: str = "", answered_from: str = "", went_in: bool | None = None) -> None:
    """Notes a question and what was done with it (called again when its answer arrives or goes in)."""
    entry = questions.setdefault(field["label"], {"question": field["label"], "type": field.get("type", ""),
                                                  "choices": field.get("options", [])[:40], "answer": "", "from": "",
                                                  "went_in": None})
    if field.get("options"):
        entry["choices"] = field["options"][:40]
    if answer:
        entry["answer"], entry["from"] = answer[:300], answered_from
    if went_in is not None:
        entry["went_in"] = went_in


def report(result: str, reason: str, recording_folder: str) -> dict:
    return {"result": result, "reason": reason, "page_url": page_url, "empty_fields": empty_fields,
            "questions": list(questions.values()), "terminal": "".join(_terminal)[-MOST_TERMINAL_CHARACTERS:],
            "recording": recording_folder}
