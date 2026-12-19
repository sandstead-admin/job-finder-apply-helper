"""Your answers map on this PC: answers-map.json in the helper folder (the updater never replaces it).

Before the helper sends a form's questions to the site (and its AI), it looks here first. A question is
answered at once, with no network and no AI, when an entry is:
  1. the SAME question (case and punctuation don't count),
  2. an entry whose KEYWORDS are all in the question ("notice period" fits "What is your notice period?"),
     or a saved question whose telling words (3 or more) are all in this one,
  3. a CLOSE question: a score from 0 to 1 that mixes the words they share (Jaccard) and how alike
     the two texts are letter by letter (difflib); at least CLOSE_ENOUGH counts.
The answer must also fit the field: for a drop-down or radio buttons it must be (close to) one of its choices.

The map grows by itself: it takes the site's answers map at every sync, and every answer the site or
the AI sends back, and what you type into forms. Your own answers ('you') are never replaced by others.
"""
import difflib
import json
import re
from pathlib import Path

import answer_sense
import form_filling

MAP_FILE = Path(__file__).resolve().parent / "answers-map.json"
CLOSE_ENOUGH = 0.75
STOP_WORDS = set("""a an the and or of to in on at for with by from as is are was be been do does did have has
had will would can could should may might your you yours we our us i me my this that these those it its
what which who whom how when where why if any please there their they them than then here about into
select choose enter type current currently der die das und oder ein eine ist sind sie ihr ihre bitte zu
mit für von le la les de des du et ou un une est vous votre vos""".split())
SOURCE_RANK = {"you": 3, "default": 2, "site": 1, "ai": 1}


def question_key(question: str) -> str:
    """'First name *' and 'first name:' are the same question."""
    return re.sub(r"[^\w]+", " ", (question or "").lower()).strip()


def word_stem(word: str) -> str:
    """'expectations' -> 'expectation'; 'authorised' -> 'authorized' (British and American spelling)."""
    word = re.sub(r"is(e|ed|es|ing|ation)$", r"iz\1", word) if len(word) > 5 else word
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def telling_words(text: str) -> set[str]:
    """The words that carry the question's meaning: 'What is your notice period?' -> {'notice', 'period'}."""
    return {word_stem(word) for word in question_key(text).split() if word not in STOP_WORDS and len(word) > 1}


def answer_for_field(field: dict, answer: str) -> str:
    """The answer as it can go into this field, or '' when it doesn't fit (e.g. not one of its choices)."""
    answer = (answer or "").strip()
    if not answer:
        return ""
    if field["type"] == "checkbox":
        return answer if re.fullmatch(r"(?i)yes|no|ja|nein|true|false", answer) else ""
    if field.get("options"):
        return form_filling.best_choice(field["options"], answer) or answer_sense.gender_choice(field["options"], answer)
    if field["type"] == "number":
        number = re.search(r"\d+(\.\d+)?", answer)
        return number.group(0) if number else ""
    return answer


EMAIL_ADDRESS = re.compile(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", re.I)


# Choice questions on the same topic share an answer even when worded differently ("Will you require visa
# sponsorship?" and "Do you need sponsorship to work in the UK?"). Topics are narrow on purpose: "needs
# sponsorship" and "allowed to work" are opposite questions (Yes to one is usually No to the other), so they
# never lend each other answers. The first topic that fits the question wins.
QUESTION_TOPICS = [
    # "Are you allowed to work here WITHOUT sponsorship?" is a right-to-work question (Yes = no sponsorship needed)
    ("allowed to work there", r"without (any |a |the |visa |the need for |needing |requiring )*(visa )?sponsor"),
    ("needs visa sponsorship", r"sponsor"),
    ("allowed to work there", r"authori[sz]|right to work|eligible to work|legally (allowed|able|entitled|permitted)|"
                              r"work permit|permit status|visa status|arbeitserlaubnis|aufenthalt"),
    ("relocation", r"relocat|umzug|move to"),
    ("working in the office", r"in (the )?office|on-?site|onsite|hybrid|days (a|per) week|commut"),
    ("notice period / start", r"notice period|kündigungsfrist|start date|earliest|when can you start|available to start"),
    ("salary", r"salary|compensation|pay expectation|gehalt|rémunération"),
    ("where you heard of the job", r"hear(d)? (about|of)|find out about|how did you (find|learn)|where did you (find|see|learn)|referr"),
    ("age 18 or over", r"18 years|over 18|at least 18|age of 18"),
    ("gender", r"gender|geschlecht"),
    ("ethnicity", r"ethnic|race\b|racial"),
    ("disability", r"disabilit|behinderung"),
    ("veteran", r"veteran|military"),
    ("criminal record", r"criminal|convict"),
    ("background check", r"background check|screening"),
    ("english level", r"english (level|proficien|skill)"),
    ("german level", r"german (level|proficien|skill)|deutschkenntnisse"),
    ("non-compete", r"non-?compete|restrictive covenant"),
    ("worked here before", r"(previously|ever) (been )?(employed|worked)|former employee"),
]
YES_WORDS = re.compile(r"(?i)^\s*(yes|ja|oui|si|sí|true)\b")
NO_WORDS = re.compile(r"(?i)^\s*(no|nein|non|false)\b|\bnot\b|\bdon.?t\b|\bnever\b")


def topic_of(question: str) -> str | None:
    for topic, pattern in QUESTION_TOPICS:
        if re.search(pattern, question or "", re.I):
            return topic
    return None


def choice_from_topic_answer(choices: list[str], answer: str) -> str:
    """An answer given to another question on the same topic, as one of these choices, or '' if it can't be:
    the same choice, a yes / no meaning ("I do not have a permit" -> "No"), or a choice sharing its words."""
    found = form_filling.best_choice(choices, answer) or answer_sense.gender_choice(choices, answer)
    if found:
        return found
    meaning = "yes" if YES_WORDS.search(answer) else "no" if NO_WORDS.search(answer) else ""
    if meaning:
        same_meaning = [choice for choice in choices if re.match(rf"(?i)\s*{meaning}\b", choice)]
        if len(same_meaning) == 1:
            return same_meaning[0]
    answer_words = telling_words(answer)
    best = max(choices, key=lambda choice: len(answer_words & telling_words(choice)), default="")
    return best if best and answer_words & telling_words(best) else ""


class LocalAnswersMap:
    def __init__(self, path: Path = MAP_FILE):
        self.path = path
        self.entries: list[dict] = []          # {"question", "keywords", "answer", "source"}
        try:
            self.entries = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.entries = []
        # Emails come from the profile: an old one learned here (the login email) must never go into a form.
        # Junk an AI once wrote ("Not specified in CV", "Location: No") is dropped too.
        self.entries = [entry for entry in self.entries if not EMAIL_ADDRESS.fullmatch((entry.get("answer") or "").strip())
                        and not (entry.get("source") != "you" and
                                 answer_sense.is_junk_answer(entry.get("question") or entry.get("keywords", ""), entry.get("answer")))]

    def save(self) -> None:
        try:
            self.path.write_text(json.dumps(self.entries, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError as error:
            print(f"  (couldn't save {self.path.name}: {error})")

    def learn(self, question: str, answer: str, source: str, keywords: str = "", save: bool = True) -> bool:
        """Adds or changes one entry. Returns True when the map changed."""
        key = question_key(question)
        answer = (answer or "").strip()
        if not key or not answer or EMAIL_ADDRESS.fullmatch(answer):
            return False
        if source != "you" and answer_sense.is_junk_answer(question, answer):
            return False
        for entry in self.entries:
            if question_key(entry["question"]) == key:
                if entry["answer"] == answer or SOURCE_RANK.get(source, 0) < SOURCE_RANK.get(entry["source"], 0):
                    return False                     # the same, or a better source answered it already
                entry.update(answer=answer, source=source, keywords=keywords or entry.get("keywords", ""))
                break
        else:
            self.entries.append({"question": question.strip(), "keywords": keywords, "answer": answer, "source": source})
        if save:
            self.save()
        return True

    def take_the_sites_map(self, site_entries: list[dict]) -> int:
        """The site's answers map (Account / CVs page, Desktop file) into this PC's map. Returns how many changed."""
        changed = sum(self.learn(entry.get("question") or entry["keywords"], entry["answer"],
                                 "you" if entry.get("source") == "you" else entry.get("source", "site"),
                                 keywords=entry.get("keywords", ""), save=False)
                      for entry in site_entries)
        if changed:
            self.save()
        return changed

    def best_answer(self, field: dict) -> tuple[str, str] | None:
        """(the answer, how it was found) for this field, or None. Tries same question, keywords, close question."""
        label = field["label"]
        key = question_key(label)
        label_words = telling_words(label)
        best = None                                  # (score, answer, how)
        for entry in self.entries:
            value = answer_for_field(field, entry["answer"])
            if not value:
                continue
            rank = SOURCE_RANK.get(entry["source"], 0) / 100          # a tie goes to your own answer
            if question_key(entry["question"]) == key:
                score, how = 1.0, "same question"
            else:
                entry_keywords = telling_words(entry.get("keywords", ""))
                if entry_keywords and entry_keywords <= label_words:
                    score, how = 0.9 + min(len(entry_keywords), 5) / 100, f'keywords "{entry["keywords"]}"'
                elif len(telling_words(entry["question"])) >= 3 and telling_words(entry["question"]) <= label_words:
                    # Every telling word of the saved question is in this one ("How many years of experience
                    # with Python...?" holds "years experience python"). At least 3, so "Years of experience"
                    # alone doesn't answer "Years of experience with Java".
                    score, how = 0.85, f'holds every word of "{entry["question"][:50]}"'
                else:
                    entry_words = telling_words(entry["question"])
                    if not entry_words or not label_words:
                        continue
                    shared = len(label_words & entry_words) / len(label_words | entry_words)
                    alike = difflib.SequenceMatcher(None, key, question_key(entry["question"])).ratio()
                    score = 0.6 * shared + 0.4 * alike
                    if score < CLOSE_ENOUGH:
                        continue
                    how = f'close {score:.2f} to "{entry["question"][:50]}"'
            if not best or score + rank > best[0]:
                best = (score + rank, value, how)
        if best:
            return best[1], best[2]
        return self.answer_from_the_same_topic(field)

    def answer_from_the_same_topic(self, field: dict) -> tuple[str, str] | None:
        """For choice questions only: the answer to the most alike saved question on the same topic
        (QUESTION_TOPICS), fitted to this question's choices. Text questions are left to the closer matching."""
        choices = field.get("options") or (["Yes", "No"] if field["type"] == "checkbox" else [])
        topic = topic_of(field["label"])
        if not choices or not topic:
            return None
        label_words = telling_words(field["label"])
        best = None                                  # (score, answer, saved question)
        for entry in self.entries:
            if topic_of(entry["question"]) != topic:
                continue
            value = choice_from_topic_answer(choices, entry["answer"])
            if not value:
                continue
            entry_words = telling_words(entry["question"])
            score = len(label_words & entry_words) / max(len(label_words | entry_words), 1) + SOURCE_RANK.get(entry["source"], 0) / 10
            if not best or score > best[0]:
                best = (score, value, entry["question"])
        return (best[1], f'same topic ({topic}) as "{best[2][:50]}"') if best else None


answers_map = LocalAnswersMap()
