"""The apply helper: runs on YOUR PC and opens your queued applications in a real browser you can see.

Before it starts and before each job it updates itself from the site if a newer version is there
(updating.py). For each application you queued on the job finder site (job page → "Apply with the helper"):
  1. it opens the job in Edge or Chrome, and follows an "Apply" link if the job page has one;
  2. it fills in the empty fields it recognises from your apply profile and attaches the CV;
  3. it STOPS. A bar at the top of the page says what it filled. You check everything, log in or
     solve a CAPTCHA if the site asks, fix anything, and press the site's Submit button YOURSELF;
  4. you click "I applied" or "Skip" on the bar, and it moves to the next one.
It never presses Submit and never sends anything to the job site on its own.

Start it with start-helper.ps1, or:  python apply_helper.py --server https://jobbot.tech
The first time it asks for your helper key (Account page → "Make a helper key") and keeps it in
helper-key.txt next to this file. The browser keeps its own profile in browser-profile/, so sites you
log in to stay logged in next time.
"""
import argparse
import os
from urllib.parse import urlsplit
import queue
import sys
import tempfile
import threading
import time
from pathlib import Path

import requests
from playwright.sync_api import sync_playwright

import form_filling
import answer_sense
import answers_file
import job_report
import local_answers
import recording
import server_screen
import storage_report
from local_answers import answers_map
import updating

HELPER_FOLDER = Path(__file__).resolve().parent
HELPER_KEY_FILE = HELPER_FOLDER / "helper-key.txt"
BROWSER_PROFILE_FOLDER = HELPER_FOLDER / "browser-profile"
SECONDS_BETWEEN_QUEUE_CHECKS = 15
# --on-server: the helper runs on the job finder's own server, with a browser nobody sees (headless). Nobody is
# there to press Submit or solve a CAPTCHA, so it always sends by itself and skips CAPTCHAs. Watch it on the
# site's Matching jobs page (live screenshots).
ON_SERVER = False
SERVER_WINDOW = {"width": 1280, "height": 900}
SERVER_BROWSER_ARGUMENTS = ["--disable-dev-shm-usage", "--disable-gpu", "--disable-extensions"]
# No "Restore pages? Chrome didn't shut down correctly" bubble in the window's top corner: the helper is often
# stopped with its browser open (restarts, updates), which Chrome counts as a crash.
NO_CRASH_BUBBLE = ["--hide-crash-restore-bubble"]


def mark_profile_closed_cleanly() -> None:
    """Before each start: the browser profile says it was closed normally, so no "restore pages" bubble shows."""
    import json
    preferences_file = BROWSER_PROFILE_FOLDER / "Default" / "Preferences"
    try:
        preferences = json.loads(preferences_file.read_text(encoding="utf-8"))
        preferences.setdefault("profile", {})["exit_type"] = "Normal"
        preferences["profile"]["exited_cleanly"] = True
        preferences_file.write_text(json.dumps(preferences), encoding="utf-8")
    except (OSError, ValueError):
        pass                                        # a new profile has no Preferences yet
# Some browser calls have no time limit of their own: on the server (nobody to notice) the helper starts again
# when it has made no progress for this long; the job goes back into the queue once.
MINUTES_WITHOUT_PROGRESS_BEFORE_RESTART = 5
last_progress_at = time.monotonic()


def made_progress() -> None:
    global last_progress_at
    last_progress_at = time.monotonic()


def restart_when_stuck() -> None:
    """Background thread (on the server): ends the helper when its loop has been stuck; systemd starts it again."""
    while True:
        time.sleep(30)
        stuck_for = time.monotonic() - last_progress_at
        if stuck_for > MINUTES_WITHOUT_PROGRESS_BEFORE_RESTART * 60:
            print(f"  Stuck for {stuck_for / 60:.0f} minutes inside the browser: starting again.", flush=True)
            os._exit(4)

# The bar shown at the top of every page of the application tab. Its buttons call back into this
# program (job_finder_answer) through Playwright; a fresh page load puts the bar back.
STATUS_BAR_SCRIPT = """
(() => {
  if (window.top !== window || document.getElementById("job-finder-bar")) return;
  const showBar = () => {
    if (!document.body || document.getElementById("job-finder-bar")) return;
    const bar = document.createElement("div");
    bar.id = "job-finder-bar";
    bar.style.cssText = "position:fixed;top:0;left:0;right:0;z-index:2147483647;background:#1f44c4;color:#fff;" +
      "font:14px Segoe UI,Arial,sans-serif;padding:8px 14px;display:flex;gap:10px;align-items:center;box-shadow:0 2px 8px #0004";
    bar.innerHTML = `<span style="flex:1"><b>Job Finder:</b> <span id="job-finder-message">${window.jobFinderMessage || ""}</span></span>
      <button id="job-finder-applied" style="background:#22a06b;color:#fff;border:0;border-radius:6px;padding:6px 12px;cursor:pointer">I applied</button>
      <button id="job-finder-skip" style="background:#fff;color:#1f44c4;border:0;border-radius:6px;padding:6px 12px;cursor:pointer">Skip this job</button>
      <button id="job-finder-hide" style="background:transparent;color:#fff;border:1px solid #fff8;border-radius:6px;padding:6px 8px;cursor:pointer" title="Hide this bar">▴</button>`;
    document.body.appendChild(bar);
    document.getElementById("job-finder-applied").onclick = () => window.job_finder_answer("applied");
    document.getElementById("job-finder-skip").onclick = () => window.job_finder_answer("skipped");
    document.getElementById("job-finder-hide").onclick = () => bar.remove();
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", showBar); else showBar();
})();
"""


class JobFinderServer:
    """The job finder site, called with the helper key."""

    def __init__(self, server_address: str, helper_key: str):
        self.server_address = server_address.rstrip("/")
        self.session = requests.Session()
        self.session.headers["X-Helper-Key"] = helper_key

    def next_application(self) -> dict | None:
        response = self.session.get(f"{self.server_address}/api/helper/next", timeout=30)
        if response.status_code == 401:
            HELPER_KEY_FILE.unlink(missing_ok=True)      # so the next start asks for the key again
            sys.exit("The helper key is wrong or old. Make a new one on the Account page, start the helper again "
                     "and paste the new key.")
        response.raise_for_status()
        return None if response.status_code == 204 else response.json()

    def download_cv(self, application_id: int, into_folder: Path) -> Path:
        response = self.session.get(f"{self.server_address}/api/helper/applications/{application_id}/cv", timeout=60)
        response.raise_for_status()
        disposition = response.headers.get("content-disposition", "")
        file_name = disposition.split('filename="')[-1].rstrip('"') if 'filename="' in disposition else "CV.pdf"
        cv_path = into_folder / Path(file_name).name
        cv_path.write_bytes(response.content)
        return cv_path

    def form_answers(self, application_id: int, page_title: str, page_text: str, fields: list) -> dict:
        """Sends a form's fields. Answers at once from saved answers, the apply profile and the CV's contact
        details; "ai_request_id" when the AI is answering the rest (ask with ai_answers_so_far)."""
        response = self.session.post(f"{self.server_address}/api/helper/applications/{application_id}/form-answers",
                                     json={"page_title": page_title, "page_text": page_text, "fields": fields}, timeout=60)
        if response.status_code == 429:
            raise RuntimeError(response.json().get("detail", "The daily limit of AI answers is reached."))
        response.raise_for_status()
        return response.json()

    def ai_answers_so_far(self, ai_request_id: int) -> dict:
        """{"status": waiting / answering / done / failed, "answers", "left_for_you", "fields_done", "fields_total"}"""
        response = self.session.get(f"{self.server_address}/api/helper/form-answers/{ai_request_id}", timeout=30)
        response.raise_for_status()
        return response.json()

    def save_answers(self, answers: list[dict]) -> None:
        if answers:
            self.session.post(f"{self.server_address}/api/helper/saved-answers", json={"answers": answers}, timeout=30)

    def current_settings(self) -> dict:
        """Send by itself, skip CAPTCHA sites, the CAPTCHA domains: as they are on the site now."""
        response = self.session.get(f"{self.server_address}/api/helper/settings", timeout=20)
        response.raise_for_status()
        return response.json()

    def registration_found(self, address: str, sign: str) -> dict:
        """The form would make an account there: the site marks it and skips the other queued jobs going there."""
        response = self.session.post(f"{self.server_address}/api/helper/registration-found",
                                     json={"url": address, "sign": sign[:60]}, timeout=30)
        response.raise_for_status()
        return response.json()

    def blocked_on_server(self, address: str, check_kind: str) -> dict:
        """The site's browser check doesn't let the server's browser through: its jobs go to the PC queue."""
        response = self.session.post(f"{self.server_address}/api/helper/blocked-on-server",
                                     json={"url": address, "captcha_kind": check_kind}, timeout=30)
        response.raise_for_status()
        return response.json()

    def captcha_found(self, address: str, captcha_kind: str) -> dict:
        """Marks the site as asking for a CAPTCHA; the site skips the person's other queued jobs there."""
        response = self.session.post(f"{self.server_address}/api/helper/captcha-found",
                                     json={"url": address, "captcha_kind": captcha_kind}, timeout=30)
        response.raise_for_status()
        return response.json()

    def report_failed_form(self, application_id: int, report: dict) -> None:
        """The site's Failed forms page: questions, answers, what stayed empty, the last page, what was printed."""
        response = self.session.post(f"{self.server_address}/api/helper/applications/{application_id}/failure",
                                     json=report, timeout=30)
        response.raise_for_status()

    def send_screenshot(self, application_id: int, picture: bytes, note: str, seconds_in: float) -> None:
        """One screenshot for the live preview on the site's Matching jobs page."""
        self.session.post(f"{self.server_address}/api/helper/applications/{application_id}/screenshots",
                          params={"note": note[:300], "seconds_in": f"{seconds_in:.1f}"}, data=picture,
                          headers={"Content-Type": "image/jpeg"}, timeout=30)

    def application_status(self, application_id: int) -> dict:
        """Assisted apply: the job's status on the site (the person may mark it sent or skipped there)."""
        response = self.session.get(f"{self.server_address}/api/helper/applications/{application_id}", timeout=20)
        response.raise_for_status()
        return response.json()

    def set_status(self, application_id: int, status: str, note: str = "") -> None:
        self.session.put(f"{self.server_address}/api/helper/applications/{application_id}",
                         json={"status": status, "note": note}, timeout=30)


def read_helper_key() -> str:
    if HELPER_KEY_FILE.exists():
        return HELPER_KEY_FILE.read_text(encoding="utf-8-sig").strip()
    helper_key = input("Paste your helper key (Account page → Make a helper key): ").strip()
    HELPER_KEY_FILE.write_text(helper_key, encoding="utf-8")
    return helper_key


SECONDS_BETWEEN_PAGE_CHECKS = 1.5
MAX_APPLY_CLICKS = 3             # "Apply" links followed by the helper for one job (stops loops)


def open_and_fill(browser_context, application: dict, cv_path: Path, answers: queue.Queue, server=None):
    """Open one application and stay with it until the person answers. Returns (status, note).

    Every 1.5 seconds it looks at all of this application's tabs: a new tab (the site opened the form
    there), a new address (sent on to the company's own site, or the next step of the form), or new
    fields on the same page. Each time an application form appears, it fills its empty fields: first
    from the apply profile, then the rest with the site's answers (the person's saved answers and the
    AI), outlined in orange. On a page without a form it follows an "Apply" link (at most 3 times per
    job). When the person clicks "I applied", what they typed into questions the AI left, or changed
    from the AI's answer, is saved on the site for next time."""
    title = f"{application['title']} at {application['company'] or 'the company'}"
    first_tab = browser_context.pages[0]            # the blank tab that stays open between jobs
    job_tab = browser_context.new_page()
    try:
        job_tab.goto(application["url"], wait_until="domcontentloaded", timeout=45000)
    except Exception as error:
        show_message(job_tab, f"{title}: couldn't open the job by myself ({type(error).__name__}). Open it by hand.")
    checked_signatures = {}                          # tab -> the form signature it was last checked with
    apply_clicks = 0
    pages_already_clicked_on = set()                 # addresses where an "Apply" link was followed once already
    everything_filled = []
    asked_the_ai = {}                                # tab -> labels already sent to the site (not asked twice)
    question_of_field = {}                           # field id -> its label, for the fields sent to the site
    ai_value_of_field = {}                           # field id -> the answer the site gave ('' = none)
    typed_value_of_field = {}                        # field id -> the last value seen in it
    ai_still_answering = {}                          # tab -> the AI request whose answers are still coming
    scan_number = 0
    human_check_seen_at = {}                         # tab -> when a "checking your browser" page was first seen
    browser_check_seen_at = {}                       # tab -> when an unpassed browser check was first seen (server)
    browser_check_looked_at = 0.0                    # when the pages were last judged for one
    browser_check_announced = set()                  # tabs whose browser check was already printed
    sign_ups_announced = set()                       # sites whose "make an account first" was already printed
    # Assisted apply: the person is at the screen for this one (a CAPTCHA). Fill it, then wait for them with no
    # time limit: no skipping the CAPTCHA, no sending by itself; done at the site's thank-you page, or when the
    # person marks it on the site's popup (looked at every few seconds) or on the bar here.
    assisted = bool(application.get("assisted"))
    status_looked_at = time.monotonic()
    by_itself = bool((application.get("apply_by_itself") or ON_SERVER) and server) and not assisted   # Settings: "Send applications by itself"
    if assisted:
        print("  Assisted apply: filling it, then waiting for you (solve the CAPTCHA and press the site's Submit).")
        try:
            job_tab.bring_to_front()
        except Exception:
            pass
    form_filling.seconds_between_fields = float(application.get("seconds_between_fields") or 0)
    if form_filling.seconds_between_fields:
        print(f"  Going slowly: {form_filling.seconds_between_fields:g} s between fields (Settings -> Applying).")
    started_at = time.monotonic()
    last_change_at = {}                              # tab -> when its form last changed (filled, next step)
    tabs_with_a_form = set()
    send_clicks = {}                                 # page address -> times its Send/Next button was clicked
    settings_read_at = time.monotonic()
    problems_shown = set()
    look_again_at = {}                               # tab without a form -> when to look at it again
    cookie_banner_answered = set()
    person_had_control = False
    while answers.empty():
        made_progress()
        if server and time.monotonic() - settings_read_at > (SECONDS_BETWEEN_SETTINGS_LOOKS_ON_SERVER if ON_SERVER
                                                             else SECONDS_BETWEEN_SETTINGS_LOOKS):
            # The person may turn "Send applications by itself" on (or off) while this job is open.
            settings_read_at = time.monotonic()
            try:
                application.update(server.current_settings())
                slowness = float(application.get("seconds_between_fields") or 0)
                if slowness != form_filling.seconds_between_fields:
                    form_filling.seconds_between_fields = slowness
                    print(f"  Seconds between fields: {slowness:g} now.")
                if bool(application.get("apply_by_itself") or ON_SERVER) != by_itself and not assisted:
                    by_itself = bool(application.get("apply_by_itself") or ON_SERVER)
                    started_at = time.monotonic()      # its time limits count from now
                    print(f"  Send applications by itself: {'on' if by_itself else 'off'} now.")
            except Exception:
                pass
        application_tabs = [tab for tab in browser_context.pages if tab is not first_tab and not tab.is_closed()]
        if not application_tabs:
            return "closed", "All the job's tabs were closed before an answer."
        recording.shot_while_waiting(application_tabs[-1])
        if assisted and server and time.monotonic() - status_looked_at > SECONDS_BETWEEN_ASSISTED_STATUS_LOOKS:
            status_looked_at = time.monotonic()
            try:
                on_the_site = server.application_status(application["id"])
                if on_the_site["status"] in ("applied", "skipped", "failed", "closed"):
                    answers.put((on_the_site["status"], on_the_site["note"] or "Marked on the site (Assisted apply)."))
                    continue
            except Exception:
                pass                                    # the site may be restarting: look again next time
        if ON_SERVER and application.get("person_in_control"):
            # The person took control on the live screen: the helper only watches (and notices a thank-you page)
            if not person_had_control:
                person_had_control = True
                print("  You took control on the live screen: the helper waits.")
                show_message(application_tabs[-1], f"{title}: you have control. Hand it back on the site when done.")
            if any(form_filling.application_sent(tab) and not form_filling.page_has_a_form(tab)
                   for tab in application_tabs if not tab.is_closed()):
                answers.put(("applied", "The site confirmed the application (sent by you on the live screen)."))
                continue
            form_filling.pause(first_tab, SECONDS_BETWEEN_PAGE_CHECKS * 1000)
            continue
        if person_had_control:
            person_had_control = False
            started_at = time.monotonic()               # its time limits count again from now
            checked_signatures.clear()                  # look at every tab afresh: the person may have changed things
            print("  Control handed back: the helper carries on.")
        # On the server's live screen the person solves CAPTCHAs. Only a browser check that doesn't let the server's
        # browser through (Cloudflare's "Just a moment / Verify you are human", Himalayas 2026-12-20) goes to the
        # helper on the person's PC, whose own browser at home gets through.
        every_seconds = float(application.get("browser_check_every_seconds") or BROWSER_CHECK_EVERY_SECONDS)
        if ON_SERVER and assisted and server and time.monotonic() - browser_check_looked_at >= every_seconds:
            browser_check_looked_at = time.monotonic()
            give_up_seconds = float(application.get("browser_check_give_up_seconds") or BROWSER_CHECK_GIVE_UP_SECONDS)
            blocked = browser_check_not_passed(application_tabs, browser_check_seen_at, give_up_seconds)
            # Say so while it waits (2026-12-20: CV-Library's box sat there 90 s with nothing on the screen)
            for tab, first_seen in browser_check_seen_at.items():
                seconds_left = max(0, round(give_up_seconds - (time.monotonic() - first_seen)))
                if not blocked and not tab.is_closed():
                    if tab not in browser_check_announced:
                        browser_check_announced.add(tab)
                        print(f"  A browser check (Cloudflare) on {urlsplit(tab.url).hostname}: waiting up to "
                              f"{give_up_seconds:g} s for it to pass, then the job goes to the helper on your PC.")
                    show_message(tab, f"{title}: Cloudflare check found. Tick it if you can; not passed in {seconds_left} s, "
                                      "this job (and the site's others) goes to the helper on your PC.")
            if blocked:
                address, check_kind = blocked
                try:
                    domain = server.blocked_on_server(address, check_kind)["domain"]
                except Exception:
                    domain = urlsplit(address).hostname or address
                close_job_tabs(browser_context, first_tab)
                print(f"  {check_kind} on {domain} didn't let the server's browser through in "
                      f"{give_up_seconds:g} s: handed to the helper on your PC, with the site's other jobs.")
                return "skipped", f"Skipped: {domain}'s browser check wasn't passed on the server ({check_kind})."
        if server and (application.get("skip_captcha_sites") or by_itself) and not assisted:      # nobody there to solve it
            captcha = captcha_to_skip(application_tabs, application, human_check_seen_at)
            if captcha:
                address, captcha_kind = captcha
                try:
                    domain = server.captcha_found(address, captcha_kind)["domain"]
                except Exception:
                    domain = address
                close_job_tabs(browser_context, first_tab)
                print(f"  {captcha_kind} on {domain}: skipped, with every queued job going there (Settings).")
                return "skipped", f"Skipped: {domain} asks for a CAPTCHA ({captcha_kind})."
        if by_itself and server:                     # making an account there is the person's own decision
            registration = registration_to_skip(application_tabs, application)
            if registration:
                address, sign = registration
                try:
                    domain = server.registration_found(address, sign)["domain"]
                except Exception:
                    domain = urlsplit(address).hostname or address
                close_job_tabs(browser_context, first_tab)
                print(f"  {domain} makes you an account to apply ({sign}): skipped, with every queued job going there.")
                return "skipped", f"Skipped: {domain} needs an account (registration); not done by itself."
        for tab in application_tabs:
            try:
                signature = form_filling.form_signature(tab)
                if checked_signatures.get(tab) == signature and time.monotonic() < look_again_at.get(tab, float("inf")):
                    continue                          # nothing new on this tab
                look_again_at.pop(tab, None)
                if checked_signatures.get(tab) != signature:
                    recording.shot(tab, f"page: {tab.url[:100]}", now=True)
                checked_signatures[tab] = signature
                last_change_at[tab] = time.monotonic()
                if tab not in cookie_banner_answered:
                    cookie_choice = form_filling.answer_cookie_banner(tab)
                    if cookie_choice:
                        cookie_banner_answered.add(tab)
                        print(f"  Cookie banner: “{cookie_choice}”.")
                        form_filling.pause(tab, 500)
                # The form, or a later step of it (no name or email there, only more questions)
                if form_filling.page_has_a_form(tab) or (tab in tabs_with_a_form and form_filling.has_questions(tab)):
                    tabs_with_a_form.add(tab)
                    job_report.page_url = tab.url
                    filled = form_filling.fill_form(tab, application["profile"], str(cv_path))
                    everything_filled += [item for item in filled if item not in everything_filled]
                    tab.bring_to_front()
                    message = f"{title}: done: {', '.join(filled) or 'nothing new'}."
                    if server:
                        scan_number += 1
                        message += " " + fill_the_rest_with_ai(tab, server, application, scan_number, asked_the_ai,
                                                               question_of_field, ai_value_of_field, ai_still_answering)
                    if by_itself:
                        message += " Sending it by myself once everything is in."
                    else:
                        message += (" Check everything, fill the rest and press the site's Submit button yourself, then "
                                    "click “I applied”. If there's a next step, I'll fill that too.")
                    show_message(tab, message)
                    print("  " + message)
                    checked_signatures[tab] = form_filling.form_signature(tab)
                    continue
                if tab in tabs_with_a_form:
                    # The form was here a moment ago: the page is busy (Ashby locks its boxes while it reads the
                    # CV, "Parsing your resume..."). Look again shortly instead of saying there's no form.
                    look_again_at[tab] = time.monotonic() + SECONDS_BEFORE_LOOKING_AGAIN
                    continue
                may_click = apply_clicks < MAX_APPLY_CLICKS and tab.url not in pages_already_clicked_on
                apply_link = form_filling.find_apply_link(tab) if may_click else None
                if apply_link:
                    page_clicked = tab.url
                    print(f"  Following “{(apply_link.inner_text(timeout=2000) or '').strip()}” on {tab.url}")
                    try:
                        apply_link.click(timeout=5000, no_wait_after=True)   # the loop sees the next page itself
                    except Exception:
                        # Something covers the button (a "create an account" box, a banner): click it from
                        # inside the page instead. Failing that too, the page is looked at again shortly,
                        # and it doesn't count as clicked (2026-12-20: a nofluffjobs job stayed on "no form").
                        try:
                            apply_link.evaluate("element => element.click()", timeout=3000)
                        except Exception:
                            look_again_at[tab] = time.monotonic() + SECONDS_BEFORE_LOOKING_AGAIN
                            raise
                    apply_clicks += 1
                    pages_already_clicked_on.add(page_clicked)
                    checked_signatures.pop(tab, None)  # look at this tab again once it has moved on
                else:
                    join_button = form_filling.join_button_on_page(tab)
                    if join_button:
                        # The way on is making an account there: the helper doesn't do that (2026-12-20, Talmatic)
                        site = urlsplit(tab.url).hostname or "this site"
                        if site not in sign_ups_announced:
                            sign_ups_announced.add(site)
                            print(f"  {site} wants you to make an account first (“{join_button}”): waiting for you.")
                        show_message(tab, f"{title}: {site} asks you to make an account first (“{join_button}”). "
                                          "I don't make accounts: join yourself and I'll fill the application "
                                          "after, or press Skip this job.")
                    else:
                        show_message(tab, f"{title}: no application form on this page yet. Go to the form (log in if "
                                          "the site asks); I'll fill it as soon as it appears, also in a new tab.")
                    # Pages drawn by JavaScript show their Apply button (or form) a little later, without a
                    # new address: look again in a few seconds instead of waiting for a change.
                    look_again_at[tab] = time.monotonic() + SECONDS_BEFORE_LOOKING_AGAIN
            except Exception as error:
                checked_signatures.pop(tab, None)      # the tab was busy loading: try again next round
                problem = f"{type(error).__name__}: {str(error).splitlines()[0][:160] if str(error) else ''}"
                if problem not in problems_shown:        # each problem once, so it can be found
                    problems_shown.add(problem)
                    print(f"  (on {tab.url[:80]}: {problem})")
        for tab in list(ai_still_answering):           # the AI's answers that arrived since the last look
            if tab.is_closed():
                del ai_still_answering[tab]
            elif time.monotonic() >= ai_still_answering[tab]["next_look"]:
                put_in_new_ai_answers(tab, server, title, ai_still_answering, ai_value_of_field)
        for tab in application_tabs:                  # remember what is in the answered fields (the person's typing)
            try:
                typed_value_of_field.update({field_id: value for field_id, value in form_filling.current_values(tab).items()
                                             if value and field_id in question_of_field})
            except Exception:
                pass
        # The site's thank-you page: the application went through (no "I applied" click needed).
        if everything_filled or send_clicks:
            # ...and the form is gone from that page (a form still there may just greet the person).
            if any(form_filling.application_sent(tab) and not form_filling.page_has_a_form(tab)
                   for tab in application_tabs if not tab.is_closed()):
                answers.put(("applied", "The site confirmed the application" + (" (sent by the helper)." if send_clicks else ".")))
                continue
        if not tabs_with_a_form and (time.monotonic() - started_at) / 60 > MINUTES_TO_FIND_A_FORM_WITH_YOU \
                and not by_itself and not assisted:
            # Never waiting forever: nothing to fill showed up (a sign-in wall, or a site the helper can't use).
            answers.put(("skipped", f"No application form showed within {MINUTES_TO_FIND_A_FORM_WITH_YOU} minutes; "
                                    "apply by hand (the site may need you to sign in)."))
            continue
        if by_itself:
            outcome = send_by_itself(application_tabs, tabs_with_a_form, ai_still_answering, last_change_at,
                                     send_clicks, checked_signatures, started_at, title)
            if outcome:
                answers.put(outcome)
                continue
        try:
            # Waiting inside Playwright (not time.sleep) lets the bar's buttons reach this program.
            form_filling.pause(first_tab, SECONDS_BETWEEN_PAGE_CHECKS * 1000)
        except Exception:
            return "closed", "The browser was closed before an answer."
    answer = answers.get()
    if answer[0] == "applied" and server:
        # The person's own answers: typed where the AI left a question empty, or changed from the AI's answer.
        own_answers = [{"question": question_of_field[field_id], "answer": value}
                       for field_id, value in typed_value_of_field.items()
                       if value and value != ai_value_of_field.get(field_id, "") and question_of_field.get(field_id)]
        for item in own_answers:
            answers_map.learn(item["question"], item["answer"], "you", save=False)
        answers_map.save()
        try:
            server.save_answers(own_answers)
            if own_answers:
                print(f"  Saved {len(own_answers)} of your answers on the site for next time (Account page).")
        except Exception as error:
            print(f"  Couldn't save your answers ({type(error).__name__}).")
    close_job_tabs(browser_context, first_tab)
    return answer


SECONDS_BETWEEN_SETTINGS_LOOKS = 30
SECONDS_BETWEEN_SETTINGS_LOOKS_ON_SERVER = 4     # "Take control" on the live screen stops the helper within seconds
SECONDS_BETWEEN_ASSISTED_STATUS_LOOKS = 4         # Assisted apply: "I sent it" on the site's popup reaches the helper quickly
MOST_MINUTES_PER_JOB_BY_ITSELF = 15
SECONDS_BEFORE_LOOKING_AGAIN = 5
MOST_TRIES_PER_QUESTION = 3              # a page that redraws a field (e.g. after the CV is attached) gets it again
MINUTES_TO_FIND_A_FORM_BY_ITSELF = 3
MINUTES_TO_FIND_A_FORM_WITH_YOU = 10     # "Send by itself" off: time for you to sign in or open the form
SECONDS_QUIET_BEFORE_SENDING = 4         # the form hasn't changed for this long (answers in, next step loaded)
MOST_SEND_CLICKS_PER_PAGE = 3


def send_by_itself(application_tabs, tabs_with_a_form, ai_still_answering, last_change_at, send_clicks,
                   checked_signatures, started_at, title) -> tuple[str, str] | None:
    """With "Send applications by itself" on: once a form is filled and the AI's answers are in, click its
    Send (or Next) button. Returns (status, note) when the job is over without a thank-you page."""
    minutes = (time.monotonic() - started_at) / 60
    if minutes > MOST_MINUTES_PER_JOB_BY_ITSELF:
        return "failed", f"Not sent by itself within {MOST_MINUTES_PER_JOB_BY_ITSELF} minutes; apply by hand."
    if not tabs_with_a_form and minutes > MINUTES_TO_FIND_A_FORM_BY_ITSELF:
        return "skipped", "No application form found by itself (the site may need you to sign in)."
    for tab in application_tabs:
        if tab.is_closed() or tab not in tabs_with_a_form or tab in ai_still_answering:
            continue
        if time.monotonic() - last_change_at.get(tab, 0) < SECONDS_QUIET_BEFORE_SENDING:
            continue
        clicks_here = send_clicks.get(tab.url, 0)
        if clicks_here >= MOST_SEND_CLICKS_PER_PAGE:
            empty = form_filling.empty_required_fields(tab)
            job_report.empty_fields = empty
            return "failed", ("The site didn't take the form" +
                              (f"; still empty: {', '.join(empty[:5])}" if empty else "") + ". Apply by hand.")
        button_text = form_filling.click_send_button(tab)
        if button_text:
            send_clicks[tab.url] = clicks_here + 1
            print(f"  Clicked “{button_text}” by myself.")
            form_filling.pause(tab, 800)
            recording.shot(tab, f"clicked {button_text}", now=True)
            show_message(tab, f"{title}: clicked “{button_text}” by myself.")
            last_change_at[tab] = time.monotonic()
            checked_signatures.pop(tab, None)        # look at the page again: a next step, errors, or thank you
    return None


SECONDS_A_HUMAN_CHECK_MAY_TAKE = 12      # "Checking your browser..." pages often let you through by themselves
# On the server's live screen: every BROWSER_CHECK_EVERY_SECONDS the pages are judged again for a browser check
# (Cloudflare's box can appear late, after the page has loaded, or inside a sign-up form). One still not passed
# after BROWSER_CHECK_GIVE_UP_SECONDS (the person had time to tick it) didn't let the server's browser through.
# Both are in Settings -> Applying; these are the defaults.
BROWSER_CHECK_EVERY_SECONDS = 10
BROWSER_CHECK_GIVE_UP_SECONDS = 90


def browser_check_not_passed(application_tabs: list, seen_at: dict, give_up_seconds: float) -> tuple[str, str] | None:
    """(the tab's address, the kind of check) when a tab has shown a browser check, not passed, for give_up_seconds.
    Judged afresh at each look: a check that passed or went away starts its clock again if it comes back."""
    for tab in application_tabs:
        try:
            check_kind = form_filling.browser_check_on_page(tab)
        except Exception:
            continue                                   # the page is changing: look next time
        if not check_kind:
            seen_at.pop(tab, None)
            continue
        if time.monotonic() - seen_at.setdefault(tab, time.monotonic()) >= give_up_seconds:
            return tab.url or "", check_kind
    return None


def on_captcha_site(host: str, address: str, mark: str) -> bool:
    """A CAPTCHA mark is a domain ('careers.vinted.com', subdomains too) or, on a hosting service many companies
    share, one company there ('jobs.lever.co/sonarsource': only Sonar's forms, not all of Lever)."""
    if "/" in mark:
        mark_host, company = mark.split("/", 1)
        path_parts = [part for part in urlsplit(address).path.split("/") if part]
        return host == mark_host and bool(path_parts) and path_parts[0].lower() == company
    return host == mark or host.endswith("." + mark)


def captcha_to_skip(application_tabs: list, application: dict, human_check_seen_at: dict) -> tuple[str, str] | None:
    """(the tab's address, what kind of CAPTCHA) when a tab is on a site known to ask for one, or shows one now."""
    for tab in application_tabs:
        address = tab.url or ""
        host = urlsplit(address).hostname or ""
        host = host[4:] if host.startswith("www.") else host
        if any(on_captcha_site(host, address, mark) for mark in application.get("captcha_domains", [])):
            return address, "known CAPTCHA site"
        captcha_kind = form_filling.captcha_on_page(tab)
        if captcha_kind == "human check page":
            first_seen = human_check_seen_at.setdefault(tab, time.monotonic())
            if time.monotonic() - first_seen < SECONDS_A_HUMAN_CHECK_MAY_TAKE:
                continue
        elif not captcha_kind:
            human_check_seen_at.pop(tab, None)
        if captcha_kind:
            return address, captcha_kind
    return None


def registration_to_skip(application_tabs: list, application: dict) -> tuple[str, str] | None:
    """(the tab's address, what showed it) when a tab's form would make an account on the site."""
    for tab in application_tabs:
        address = tab.url or ""
        host = urlsplit(address).hostname or ""
        host = host[4:] if host.startswith("www.") else host
        if any(on_captcha_site(host, address, mark) for mark in application.get("registration_domains", [])):
            return address, "known to need an account"
        sign = form_filling.registration_on_page(tab)
        if sign:
            return address, sign
    return None


def close_job_tabs(browser_context, first_tab) -> None:
    """Tidy up this job's tabs; the blank first tab stays."""
    for tab in browser_context.pages:
        if tab is not first_tab:
            try:
                tab.close()
            except Exception:
                pass


MOST_FAILED_LOOKS_FOR_AI_ANSWERS = 20  # 20 looks, 3 s apart: a minute of the site not answering before giving up
SECONDS_BETWEEN_AI_LOOKS = 3            # the site has each answer as soon as the AI writes its line


def describe_field(field: dict) -> str:
    """'[radio] Do you need visa sponsorship?  (Yes / No)' for the terminal."""
    choices = f"  ({' / '.join(field['options'][:8])}{' …' if len(field['options']) > 8 else ''})" \
        if field.get("options") and field["type"] != "checkbox" else ""
    required = " *" if field.get("required") else ""
    return f"[{field['type']}] {field['label'][:90]}{required}{choices}"


def seconds_since(moment: float) -> str:
    return f"+{time.monotonic() - moment:.1f} s"


def where_you_live_answer(field: dict, profile: dict) -> str:
    """For "City", "Country", "Location" / "Where are you based?": from the profile (with what the site read in the
    CV: a known city, the phone's country code), fitted to the choices if it has some. '' when it's not such a question."""
    label = field["label"]
    city, country = (profile.get("city") or "").strip(), (profile.get("country") or "").strip()
    if answer_sense.CITY_QUESTION.search(label):
        value = city
    elif answer_sense.COUNTRY_QUESTION.search(label):
        value = country
    elif answer_sense.LOCATION_QUESTION.search(label):
        value = ", ".join(part for part in (city, country) if part)
    else:
        return ""
    if field.get("options"):
        return form_filling.best_choice(field["options"], value) or (country and form_filling.best_choice(field["options"], country)) or ""
    return value


def contact_detail_of(field: dict) -> str | None:
    """"email", "phone", "full_name", "first_name" or "last_name" when the question asks for one, else None."""
    if field.get("options"):
        return None
    if field.get("type") == "email":
        return "email"
    if field.get("type") == "tel":
        return "phone"
    kind = form_filling.profile_field_for(field["label"].lower())
    return kind if kind in ("email", "phone", "full_name", "first_name", "last_name") else None


def fill_the_rest_with_ai(tab, server, application: dict, scan_number: int, asked_the_ai: dict,
                          question_of_field: dict, ai_value_of_field: dict, ai_still_answering: dict) -> str:
    """The page's still-empty questions: first from the answers map on this PC (no network, no AI), then the
    rest go to the site, which answers what it can at once; its AI's answers come later
    (put_in_new_ai_answers). Everything is printed in the terminal. Returns a line for the bar."""
    fields, page_text = form_filling.fields_for_ai(tab, scan_number)
    already_asked = asked_the_ai.setdefault(tab, set())          # questions filled, or tried MOST_TRIES_PER_QUESTION times
    tries = asked_the_ai.setdefault(("tries", tab), {})
    known_answers = asked_the_ai.setdefault(("answers", tab), {})   # question -> answer already given for it
    fields = [field for field in fields if field["label"] and field["label"] not in already_asked]
    for field in fields:
        tries[field["label"]] = tries.get(field["label"], 0) + 1
        if tries[field["label"]] >= MOST_TRIES_PER_QUESTION:
            already_asked.add(field["label"])            # the page didn't take it: no more tries
    if not fields:
        return ""
    print(f"  Questions still empty on {tab.url[:90]} ({len(fields)}):")
    for field in fields:
        print(f"     {describe_field(field)}")
        job_report.question(field)

    # 1. The answers map on this PC
    from_this_pc = {}
    for field in fields:
        if known_answers.get(field["label"]) and field.get("options") and \
                not form_filling.nearest_choice(field["options"], known_answers[field["label"]]):
            known_answers.pop(field["label"])            # not one of its choices: the site picks from them
        if known_answers.get(field["label"]):
            from_this_pc[field["id"]] = (known_answers[field["label"]], "tried before: the page redrew it")
            continue
        where = where_you_live_answer(field, application.get("profile") or {})
        if where:
            from_this_pc[field["id"]] = (where, "your profile and CV (where you live)")
            continue
        contact = contact_detail_of(field)
        if contact:
            # Name, email and phone come from the profile only: a saved answer may hold an old email.
            value = form_filling.value_for(contact, application.get("profile") or {})
            if value:
                from_this_pc[field["id"]] = (value, "your profile")
            continue
        if application.get("answer_mode") == "hard":
            continue          # Settings -> Applying, hard: the AI answers everything but the profile (the site keeps your own answers)
        found = answers_map.best_answer(field)
        if found:
            from_this_pc[field["id"]] = found
    if from_this_pc:
        print(f"  From the answers map on this PC ({len(from_this_pc)}):")
        for field in fields:
            if field["id"] in from_this_pc:
                value, how = from_this_pc[field["id"]]
                print(f"     {field['label'][:70]}  ->  {value[:80]}   ({how})")
        filled_here = form_filling.put_in_ai_answers(tab, {field_id: value for field_id, (value, _) in from_this_pc.items()})
        for field in fields:
            if field["id"] in from_this_pc:
                job_report.question(field, from_this_pc[field["id"]][0], "answers map on this PC: " + from_this_pc[field["id"]][1],
                                    field["id"] in filled_here)
            if field["id"] in filled_here:
                question_of_field[field["id"]] = field["label"]
                ai_value_of_field[field["id"]] = from_this_pc[field["id"]][0]
                already_asked.add(field["label"])
            elif field["id"] in from_this_pc:
                print(f"     (didn't go in: {field['label'][:60]}; trying again on the next look)")
                known_answers[field["label"]] = from_this_pc[field["id"]][0]
        fields = [field for field in fields if field["id"] not in from_this_pc]
    filled_from_this_pc = [field_id for field_id in from_this_pc if field_id in question_of_field and ai_value_of_field.get(field_id)]
    if not fields:
        return f"Filled {len(filled_from_this_pc)} from the answers map on this PC (orange: check them)." if filled_from_this_pc else ""

    # 2. The rest go to the site (its answers map, profile, CV, then its AI)
    print(f"  Sending {len(fields)} to the site at {time.strftime('%H:%M:%S')}:")
    for field in fields:
        print(f"     {field['label'][:90]}")
    sent_at = time.monotonic()
    try:
        site_answer = server.form_answers(application["id"], tab.title(), page_text, fields)
    except Exception as error:
        print(f"  The site didn't answer ({type(error).__name__}: {error}).")
        return f"Couldn't ask the site for the other fields ({error})."
    label_of = {field["id"]: field["label"] for field in fields}
    for field in fields:
        question_of_field[field["id"]] = field["label"]
        ai_value_of_field[field["id"]] = site_answer["answers"].get(field["id"], "")
    if site_answer["answers"]:
        print(f"  {seconds_since(sent_at)}  the site answered {len(site_answer['answers'])} at once:")
        for field_id, value in site_answer["answers"].items():
            if field_id in site_answer.get("from_rule", []):
                # a fallback guess for a choice nothing answered: used here, not kept as the answer to that
                # question (2026-12-20: "Tile" for "existing employee?" was kept and reused)
                print(f"     {label_of.get(field_id, field_id)[:70]}  ->  {value[:80]}   (a rule, not saved)")
                continue
            print(f"     {label_of.get(field_id, field_id)[:70]}  ->  {value[:80]}")
            answers_map.learn(label_of.get(field_id, ""), value, "site", save=False)
        answers_map.save()
    filled_ids = form_filling.put_in_ai_answers(tab, site_answer["answers"])
    for field in fields:
        if field["id"] in site_answer["answers"]:
            job_report.question(field, site_answer["answers"][field["id"]], "site (saved answers, profile, CV)", field["id"] in filled_ids)
        if field["id"] in filled_ids or field["id"] not in site_answer["answers"]:
            already_asked.add(field["label"])           # filled, or left to the AI / the person
        else:
            known_answers[field["label"]] = site_answer["answers"][field["id"]]
            print(f"     (didn't go in: {field['label'][:60]}; trying again on the next look)")
    line = f"Filled {len(filled_ids) + len(filled_from_this_pc)} from your answers, profile and CV (orange: check them)." \
        if filled_ids or filled_from_this_pc else ""
    left = [item["label"] for item in site_answer["left_for_you"]][:6]
    if left:
        line += " Left for you: " + "; ".join(label[:50] for label in left) + "."
    if site_answer.get("ai_request_id"):
        print(f"  {seconds_since(sent_at)}  the AI is answering {site_answer['ai_fields']}:")
        for field in fields:
            if field["id"] not in site_answer["answers"] and field["id"] not in [item["id"] for item in site_answer["left_for_you"]]:
                print(f"     {field['label'][:90]}")
        ai_still_answering[tab] = {"request_id": site_answer["ai_request_id"], "put_in": set(filled_ids),
                                   "next_look": time.monotonic() + SECONDS_BETWEEN_AI_LOOKS, "fields": site_answer["ai_fields"],
                                   "sent_at": sent_at, "label_of": label_of, "last_said": 0, "retry": known_answers,
                                   "asked": already_asked}
        line += (f" The AI is answering the other {site_answer['ai_fields']} question(s) (guessing where your CV doesn't "
                 "tell): they appear here as they're ready. You can type meanwhile; it never changes what you typed.")
    return line


def put_in_new_ai_answers(tab, server, title: str, ai_still_answering: dict, ai_value_of_field: dict) -> None:
    """Ask the site for the AI's answers so far, put in the new ones and print them with the time."""
    waiting = ai_still_answering[tab]
    waiting["next_look"] = time.monotonic() + SECONDS_BETWEEN_AI_LOOKS
    try:
        so_far = server.ai_answers_so_far(waiting["request_id"])
        waiting["failed_looks"] = 0
    except Exception as error:
        # The site can be away for a few seconds (restarting after an update): keep looking for a minute.
        waiting["failed_looks"] = waiting.get("failed_looks", 0) + 1
        if waiting["failed_looks"] < MOST_FAILED_LOOKS_FOR_AI_ANSWERS:
            print(f"  (the site didn't answer: {type(error).__name__}; looking again)")
            return
        del ai_still_answering[tab]
        print(f"  The AI's answers didn't arrive ({type(error).__name__}).")
        show_message(tab, f"{title}: the AI's answers didn't arrive ({type(error).__name__}). Fill the rest yourself.")
        return
    label_of = waiting.get("label_of", {})
    new_answers = {field_id: value for field_id, value in so_far["answers"].items() if field_id not in waiting["put_in"]}
    if new_answers:
        ai_value_of_field.update(new_answers)
        waiting["put_in"].update(new_answers)
        went_in = form_filling.put_in_ai_answers(tab, new_answers)
        for field_id, value in new_answers.items():
            if label_of.get(field_id):
                job_report.question({"label": label_of[field_id]}, value, "AI", field_id in went_in)
            if field_id not in went_in and label_of.get(field_id):
                print(f"     (didn't go in: {label_of[field_id][:60]}; trying again on the next look)")
                waiting["retry"][label_of[field_id]] = value
                waiting["asked"].discard(label_of[field_id])     # so the next look tries it again
            print(f"  {seconds_since(waiting['sent_at'])}  AI: {label_of.get(field_id, field_id)[:70]}  ->  {value[:80]}")
            answers_map.learn(label_of.get(field_id, ""), value, "ai", save=False)
        answers_map.save()
    elif so_far["status"] in ("waiting", "answering") and time.monotonic() - waiting["last_said"] > 30:
        waiting["last_said"] = time.monotonic()
        print(f"  {seconds_since(waiting['sent_at'])}  the AI is {'reading the CV and the job' if not so_far['fields_done'] else 'answering'}"
              f"… {so_far['fields_done']} of {so_far['fields_total']} done")
    if so_far["status"] == "failed":
        del ai_still_answering[tab]
        print(f"  {seconds_since(waiting['sent_at'])}  the AI couldn't answer: {so_far.get('error', '')[:120]}")
        show_message(tab, f"{title}: the AI couldn't answer ({so_far['error'][:120]}). Fill the rest yourself, then "
                          "press the site's Submit button and click “I applied”.")
    elif so_far["status"] == "done":
        del ai_still_answering[tab]
        left = [item["label"][:50] for item in so_far["left_for_you"]][:6]
        print(f"  {seconds_since(waiting['sent_at'])}  the AI is done: {len(so_far['answers'])} of {so_far['fields_total']} answered"
              + (f"; no answer for: {'; '.join(left)}" if left else ""))
        message = (f"{title}: the AI answered {len(so_far['answers'])} of {so_far['fields_total']} question(s), outlined in "
                   "orange: check them." + (f" Left for you: {'; '.join(left)}." if left else "") +
                   " Then it's sent: by you (press the site's Submit button), or by itself when that's on in Settings.")
        show_message(tab, message)
    elif new_answers or so_far["status"] == "answering":
        show_message(tab, f"{title}: the AI is answering… {so_far['fields_done']} of {so_far['fields_total']} question(s) "
                          f"done{', filled the new ones (orange)' if new_answers else ''}. You can type meanwhile.")


def show_message(page, message: str) -> None:
    try:
        page.evaluate("""(message) => {
            window.jobFinderMessage = message;
            const span = document.getElementById("job-finder-message");
            if (span) span.textContent = message;
        }""", message)
    except Exception:
        pass


def main():
    parser = argparse.ArgumentParser(description="Open your queued job applications in a browser you can see.")
    parser.add_argument("--server", default="https://jobbot.tech", help="the job finder site's address")
    parser.add_argument("--browser", default="msedge", choices=["msedge", "chrome"], help="which installed browser to use")
    parser.add_argument("--on-server", action="store_true",
                        help="on the job finder's server: a browser nobody sees, always sending by itself")
    arguments = parser.parse_args()
    global ON_SERVER
    ON_SERVER = arguments.on_server
    form_filling.use_plain_sleep = ON_SERVER
    form_filling.on_progress = made_progress
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")     # so “quotes” show right in PowerShell
    job_report.keep_what_is_printed()          # for the Failed forms page

    server = JobFinderServer(arguments.server, read_helper_key())
    server.next_application()          # checks the key before opening a browser (stops here if it's wrong)
    if updating.update_if_needed(server.session, server.server_address):
        sys.exit(updating.UPDATED_EXIT_CODE)       # start-helper.ps1 starts the new version
    answers_file.sync_answers_file(server.session, server.server_address)
    print(f"Your answers for forms: “{answers_file.answers_file_path()}” (change it any time).")
    remade = recording.make_missing_videos()
    if remade:
        print(f"Making the {remade} missing video(s) in recordings (ffmpeg).")
    cv_folder = Path(tempfile.mkdtemp(prefix="job-finder-cvs-"))
    answers: queue.Queue = queue.Queue()
    server_browser = asked_for = "headless"     # asked_for: the setting; server_browser: what runs (no screen: headless)
    if ON_SERVER:
        threading.Thread(target=restart_when_stuck, daemon=True).start()
        server_browser = asked_for = server.current_settings().get("server_browser", "headless")
        if server_browser == "screen":
            problem = server_screen.start()
            if problem:
                print(f"No live screen: {problem} Using a browser with no window instead.")
                server_browser = "headless"
        server.session.headers["X-Helper-Browser"] = server_browser        # the site shows which one runs
        if server_browser == "screen":
            print("On the server, with a live screen: watch it and take control on Matching jobs.")
        else:
            print("On the server: a browser nobody sees; every application is sent by itself; watch it on Matching jobs.")
    print(f"Apply helper started. Checking {arguments.server} for queued applications every "
          f"{SECONDS_BETWEEN_QUEUE_CHECKS} seconds. Press Ctrl+C to stop.")

    mark_profile_closed_cleanly()
    recording.window_visible = not (ON_SERVER and server_browser == "headless")
    with sync_playwright() as playwright:
        if ON_SERVER and server_browser == "screen":     # Playwright's Chromium, in a window on the live screen
            browser_context = playwright.chromium.launch_persistent_context(
                str(BROWSER_PROFILE_FOLDER), headless=False, no_viewport=True, accept_downloads=False,
                args=SERVER_BROWSER_ARGUMENTS + NO_CRASH_BUBBLE + server_screen.browser_window_arguments())
        elif ON_SERVER:          # Playwright's own Chromium (playwright install chromium), no window
            browser_context = playwright.chromium.launch_persistent_context(
                str(BROWSER_PROFILE_FOLDER), headless=True, viewport=SERVER_WINDOW, accept_downloads=False,
                args=SERVER_BROWSER_ARGUMENTS)
        else:
            browser_context = playwright.chromium.launch_persistent_context(
                str(BROWSER_PROFILE_FOLDER), channel=arguments.browser, headless=False, no_viewport=True,
                accept_downloads=False, args=NO_CRASH_BUBBLE)
        browser_context.expose_binding("job_finder_answer", lambda source, answer: answers.put((answer, "")))
        browser_context.add_init_script(STATUS_BAR_SCRIPT)
        try:
            while True:
                made_progress()
                if ON_SERVER:
                    try:
                        now_set = server.current_settings()
                    except Exception:
                        now_set = {}
                    wanted = now_set.get("server_browser", asked_for)
                    if wanted != asked_for:
                        print(f"Settings: the server's browser is now “{now_set['server_browser']}”: starting again.")
                        browser_context.close()
                        sys.exit(updating.UPDATED_EXIT_CODE)        # systemd starts it again in the new mode
                    if now_set.get("person_in_control"):
                        time.sleep(3)                                 # the person has the screen: no new job
                        continue
                storage_report.send_if_due(server)          # folder sizes for Settings -> Server & storage
                application = server.next_application()
                if not application:
                    time.sleep(SECONDS_BETWEEN_QUEUE_CHECKS)
                    continue
                # A newer helper first: the job stays queued and the new version takes it.
                if updating.update_if_needed(server.session, server.server_address):
                    browser_context.close()
                    sys.exit(updating.UPDATED_EXIT_CODE)
                answers_file.sync_answers_file(server.session, server.server_address)   # your edits, the AI's new answers
                if not browser_context.pages:
                    browser_context.new_page()     # the blank tab that stays open between jobs
                print(f"Opening: {application['title']} ({application['url']})")
                server.set_status(application["id"], "opened")
                while not answers.empty():
                    answers.get()
                try:
                    cv_path = server.download_cv(application["id"], cv_folder)
                    job_report.start()
                    recording.turned_on = application.get("save_screenshots", True)
                    recording.live_preview_to = server if application.get("live_preview", True) else None
                    recording.start(application)
                    status, note = open_and_fill(browser_context, application, cv_path, answers, server)
                except Exception as error:
                    status, note = "failed", f"{type(error).__name__}: {error}"[:400]
                recording_folder = recording.finish(status, note)
                server.set_status(application["id"], status, note)
                if (status == "failed" or (status == "skipped" and "CAPTCHA" not in note)) and not application.get("assisted"):
                    try:                                  # kept on the site's Failed forms page
                        server.report_failed_form(application["id"], job_report.report(status, note, recording_folder))
                        print("  Kept on the site's Failed forms page, with what it saw.")
                    except Exception as error:
                        print(f"  (couldn't send the failed form's details: {type(error).__name__})")
                print(f"  -> {status}")
        except KeyboardInterrupt:
            print("Stopped.")
        finally:
            browser_context.close()


if __name__ == "__main__":
    main()
