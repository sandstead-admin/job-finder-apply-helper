"""Filling an application form from the apply profile, in a page the person can see.

Rules, on purpose:
- Only EMPTY fields are filled; anything already there (the person's typing, the site's own) is kept.
- Password fields are never touched. Nothing is ever submitted: no submit button is clicked and no
  form is sent. The only things clicked are links that say "Apply" on the job's page, to reach the form.
- Fields in a newsletter/subscribe box, a job alert, a search box or a login form are left alone:
  the words around them (NOT_AN_APPLICATION_PATTERN) give them away.
- What a field is for is guessed from its label, name, id, placeholder and autocomplete words, in
  English and German (most of the starting job sites are German). Change FIELD_WORDS to teach it more.
"""
import json
import re
import time

import recording

# Profile field -> words that say an input is for it. Checked in this order; the first that fits wins.
FIELD_WORDS = {
    "email":      ["email", "e-mail", "mail"],
    "first_name": ["first name", "firstname", "first_name", "given name", "given-name", "vorname", "fname"],
    "last_name":  ["last name", "lastname", "last_name", "surname", "family name", "family-name", "nachname", "lname"],
    "full_name":  ["full name", "fullname", "full_name", "your name", "name", "vollständiger name"],
    "phone":      ["phone", "telephone", "mobile", "tel", "telefon", "handy"],
    "linkedin":   ["linkedin"],
    "website":    ["website", "portfolio", "github", "personal site", "url"],
    "city":       ["city", "town", "stadt", "ort", "location", "wohnort"],
    "country":    ["country", "land"],
}
CV_FILE_WORDS = ["cv", "resume", "résumé", "lebenslauf", "curriculum"]
NOT_A_CV_FILE_WORDS = ["cover", "anschreiben", "motivation", "photo", "foto", "picture", "zeugnis", "certificate"]
APPLY_LINK_WORDS = ["apply", "apply now", "apply for this job", "apply on company", "apply on employer", "easy apply",
                    "bewerben", "jetzt bewerben", "zur bewerbung", "online bewerben", "solliciteren", "postuler"]
# Words around a field (its form, its box) that say it isn't an application form. Checked in the page.
NOT_AN_APPLICATION_PATTERN = (r"subscri|newsletter|job ?alerts?\b|jobalert|e-?mail alert|notify me|abonn|benachrichtig|"
                              r"\bsearch\b|\bsuche\b|\blog ?in\b|\bsign ?in\b|\bsignin\b|einloggen|\banmelden\b|coupon")
# (\b = a whole word only, so "Research Engineer" isn't taken for a search box)

# Reads every visible form field with the words that describe it (label, name, id, placeholder...).
DESCRIBE_FIELDS_SCRIPT = """
(notAnApplicationPattern) => {
  const onlyACountryCode = (element) => /^\\s*\\+?\\d{0,4}\\s*$/.test(element.value || "") &&
    (element.type === "tel" || /phone|mobile|tel/i.test((element.name || "") + " " + (element.id || "") + " " + (element.autocomplete || "")));
  const notAnApplication = new RegExp(notAnApplicationPattern, "i");
  // The words around a field: its form's and up to 6 surrounding boxes' id, class, action and labels,
  // and the first words of its form. A small login form counts as not an application (below).
  const isOutsideTheApplication = (element) => {
    // A code the site emailed to prove you're human (Greenhouse's "Security code"): only the person types it.
    if (/security.?(code|input)|verification.?code|one-?time|\\botp\\b/i.test([element.name, element.id, element.getAttribute("aria-label"),
          element.getAttribute("autocomplete"), element.getAttribute("placeholder")].join(" "))) return true;
    if ((element.getAttribute("type") || "").toLowerCase() === "search") return true;
    const form = element.closest("form");
    // A small form with a password box and no CV upload is a login form. (Some application forms also
    // ask for a password to create an account; those are bigger, or have a CV upload, and still count.)
    if (form && form.querySelector("input[type=password]") && !form.querySelector("input[type=file]")) {
      const otherFields = form.querySelectorAll("input:not([type=hidden]):not([type=password]):not([type=submit])" +
                                                ":not([type=button]):not([type=checkbox]):not([type=radio]), textarea, select");
      if (otherFields.length < 4) return true;
    }
    const around = [];
    let box = element.parentElement;
    for (let level = 0; box && level < 6; level += 1, box = box.parentElement) {
      around.push(box.id, typeof box.className === "string" ? box.className : "", box.getAttribute("action"),
                  box.getAttribute("aria-label"), box.getAttribute("role") === "search" ? "search" : "");
    }
    if (form) around.push((form.innerText || "").slice(0, 300));
    return notAnApplication.test(around.filter(Boolean).join(" "));
  };
  const fields = [];
  document.querySelectorAll("input, textarea, select").forEach((element, index) => {
    const type = (element.getAttribute("type") || element.tagName).toLowerCase();
    if (["hidden", "submit", "button", "reset", "image", "password", "checkbox", "radio"].includes(type)) return;
    // A framework drop-down's search box: typing alone doesn't choose anything; the AI step opens and picks.
    if (element.getAttribute("role") === "combobox" || /^(list|both)$/.test(element.getAttribute("aria-autocomplete") || "")) return;
    const box = element.getBoundingClientRect();
    // An upload box is often a hidden input inside a visible drop zone: it counts when the box around it
    // is shown. One inside a hidden tab or a closed panel ("Apply" tab not opened yet) doesn't count.
    const shownAround = (start) => {
      for (let box = start, level = 0; box && level < 4; box = box.parentElement, level += 1) {
        const area = box.getBoundingClientRect();
        if (area.width > 0 && area.height > 0 && getComputedStyle(box).visibility !== "hidden") return true;
      }
      return false;
    };
    const visible = type === "file" ? shownAround(element)
      : (box.width > 0 && box.height > 0 && getComputedStyle(element).visibility !== "hidden");
    if (!visible) return;
    const labelTexts = [];
    if (element.id) document.querySelectorAll(`label[for="${CSS.escape(element.id)}"]`).forEach((label) => labelTexts.push(label.innerText));
    const wrappingLabel = element.closest("label");
    if (wrappingLabel) labelTexts.push(wrappingLabel.innerText);
    const describedWords = [labelTexts.join(" "), element.name, element.id, element.placeholder,
      element.getAttribute("autocomplete"), element.getAttribute("aria-label")].filter(Boolean).join(" | ");
    element.setAttribute("data-job-finder-field", String(index));
    // An upload box's question is often written around it ("Additional documents *"), not in a label.
    let aroundText = "";
    if (type === "file") {
      // The biggest box around it that holds no other field: its heading and drop-zone text.
      let box = element.parentElement;
      for (let level = 0; box && level < 5 && box.tagName !== "FORM"; level += 1, box = box.parentElement) {
        if (box.querySelectorAll("input:not([type=hidden]), textarea, select").length > 1) break;
        aroundText = (box.innerText || "").slice(0, 200);
      }
    }
    const required = element.required || element.getAttribute("aria-required") === "true" ||
      (type === "file" && /\\*|required|mandatory|pflicht|erforderlich|obligatoire|مطلوب/i.test(labelTexts.join(" ") + " " + aroundText));
    fields.push({ number: String(index), type, words: (describedWords + " | " + aroundText).toLowerCase(), is_empty: !element.value || onlyACountryCode(element),
                  required, tag: element.tagName.toLowerCase(), outside_the_application: isOutsideTheApplication(element) });
  });
  return fields;
}
"""


# On the server the browser has no window, and it may freeze the timers of a tab that isn't in front, so a pause
# made inside the page (wait_for_timeout) can last forever there. use_plain_sleep (set by --on-server) pauses
# in Python instead. On a PC, pausing inside Playwright lets the blue bar's buttons reach the helper meanwhile.
use_plain_sleep = False
on_progress = None          # called after every field filled (the server's watchdog: the helper isn't stuck)


def pause(page_or_frame, milliseconds: float) -> None:
    if use_plain_sleep:
        time.sleep(milliseconds / 1000)
    else:
        page_or_frame.wait_for_timeout(milliseconds)


def _has_word(text: str, word: str) -> bool:
    """True if the word appears on its own (so "tel" isn't found in "hotel")."""
    return re.search(r"(?<![a-z])" + re.escape(word) + r"(?![a-z])", text) is not None


def profile_field_for(words: str) -> str | None:
    for profile_field, field_words in FIELD_WORDS.items():
        if any(_has_word(words, word) for word in field_words):
            return profile_field
    return None


def value_for(profile_field: str, profile: dict) -> str:
    if profile_field == "full_name":
        return f"{profile.get('first_name', '')} {profile.get('last_name', '')}".strip()
    return profile.get(profile_field, "")


# Settings -> Applying -> "Seconds between fields": the helper waits this long after each field, and scrolls
# to the next one first, so the person can watch, judge and record it. Set by apply_helper for each job.
seconds_between_fields = 0.0


def show_field(element) -> None:
    """Scrolls the field into the middle of the window before it is filled (only when going slowly)."""
    if seconds_between_fields <= 0:
        return
    try:
        element.evaluate("element => element.scrollIntoView({ block: 'center', behavior: 'smooth' })")
        pause(element.page, 300)
    except Exception:
        pass


def pause_after_field(page, note: str = "") -> None:
    """A screenshot of the field just filled (recording.py), then the wait set in Settings."""
    recording.shot(page, note)
    if on_progress:
        on_progress()
    if seconds_between_fields > 0:
        try:
            pause(page, seconds_between_fields * 1000)
        except Exception:
            pass


# ---------------------------------------------------------------- phone numbers in two parts (country + number)
# Country dial codes, longest first when matching: "+201011269465" -> ("20", "Egypt", "1011269465").
DIAL_CODES = {
    "20": "Egypt", "1": "United States", "44": "United Kingdom", "31": "Netherlands", "49": "Germany", "33": "France",
    "34": "Spain", "39": "Italy", "32": "Belgium", "41": "Switzerland", "43": "Austria", "45": "Denmark", "46": "Sweden",
    "47": "Norway", "48": "Poland", "351": "Portugal", "353": "Ireland", "358": "Finland", "971": "United Arab Emirates",
    "966": "Saudi Arabia", "974": "Qatar", "965": "Kuwait", "973": "Bahrain", "968": "Oman", "962": "Jordan",
    "961": "Lebanon", "212": "Morocco", "216": "Tunisia", "213": "Algeria", "90": "Turkey", "91": "India",
    "61": "Australia", "64": "New Zealand", "65": "Singapore", "27": "South Africa", "234": "Nigeria", "254": "Kenya",
    "55": "Brazil", "52": "Mexico", "54": "Argentina", "7": "Russia", "380": "Ukraine", "40": "Romania", "36": "Hungary",
    "420": "Czech Republic", "30": "Greece", "972": "Israel", "92": "Pakistan", "880": "Bangladesh", "63": "Philippines",
    "60": "Malaysia", "62": "Indonesia", "66": "Thailand", "84": "Vietnam", "81": "Japan", "82": "South Korea", "86": "China",
}
COUNTRY_NAME_WORDS = {"Egypt": "egypt|مصر|ägypten|egypte|égypte|egipto", "United States": "united states|usa|\\bus\\b",
                      "United Kingdom": "united kingdom|\\buk\\b|great britain"}


def split_phone_number(phone: str) -> tuple[str, str, str] | None:
    """'+20 101 126 9465' -> ('20', 'Egypt', '1011269465'); None when it isn't an international number."""
    if not phone.strip().startswith(("+", "00")):
        return None
    digits = re.sub(r"\D", "", phone).removeprefix("00") if phone.strip().startswith("00") else re.sub(r"\D", "", phone)
    for length in (3, 2, 1):
        code = digits[:length]
        if code in DIAL_CODES:
            return code, DIAL_CODES[code], digits[length:].lstrip("0")
    return None


# Marks the country part next to a phone box: a drop-down whose choices are countries or dial codes, or a country
# picker button (intl-tel-input's flag, "+31 ▾"). Looks in the phone box's surroundings, a few levels up.
FIND_COUNTRY_PART_SCRIPT = """
(phoneBox) => {
  document.querySelectorAll("[data-job-finder-country]").forEach((element) => element.removeAttribute("data-job-finder-country"));
  const shown = (element) => { const box = element.getBoundingClientRect(); return box.width > 0 && box.height > 0; };
  const dialCode = /\\+\\s?\\d{1,4}\\b/;
  let around = phoneBox.parentElement;
  for (let level = 0; around && level < 4 && around.tagName !== "FORM"; level += 1, around = around.parentElement) {
    for (const choice of around.querySelectorAll("select")) {
      if (choice === phoneBox || !shown(choice)) continue;
      const choices = [...choice.options].map((option) => option.text);
      const countryLike = choices.filter((text) => dialCode.test(text)).length >= 5 ||
                          choices.some((text) => /egypt|germany|netherlands|united kingdom/i.test(text));
      if (countryLike) { choice.setAttribute("data-job-finder-country", "select"); return "select"; }
    }
    const picker = around.querySelector(".iti__selected-country, .iti__selected-flag, .iti__flag-container button, " +
      "[class*='country-select' i] button, [class*='flag-dropdown' i], [aria-label*='country' i][role=combobox], " +
      "button[aria-label*='country' i], [class*='CountrySelect' i]");
    if (picker && picker !== phoneBox && shown(picker)) { picker.setAttribute("data-job-finder-country", "picker"); return "picker"; }
  }
  return "";
}
"""


def set_phone_country(frame, kind: str, code: str, country: str) -> bool:
    """Sets the marked country part to the phone's country (a drop-down choice, or a picker's list entry)."""
    country_part = frame.locator("[data-job-finder-country]").first
    name_words = re.compile(COUNTRY_NAME_WORDS.get(country, re.escape(country.lower())), re.I)
    code_words = re.compile(r"\+\s?" + code + r"(?!\d)")
    if kind == "select":
        choices = country_part.evaluate("select => [...select.options].map((option) => option.text)")
        wanted = next((text for text in choices if name_words.search(text) and code_words.search(text)), None) or \
            next((text for text in choices if name_words.search(text)), None) or \
            next((text for text in choices if code_words.search(text)), None)
        if not wanted:
            return False
        country_part.select_option(label=wanted)
        return True
    country_part.click(timeout=3000)                     # opens the picker's list of countries
    pause(frame.page, 400)
    for entry in (f'[data-dial-code="{code}"]:visible', f'[data-country-code="{country[:2].lower()}"]:visible'):
        options = frame.locator(entry)
        if options.count():
            options.first.click(timeout=3000)
            return True
    by_name = frame.get_by_role("option", name=name_words)
    if by_name.count():
        by_name.first.click(timeout=3000)
        return True
    frame.page.keyboard.press("Escape")
    return False


def fill_phone_in_two_parts(frame, element, phone: str) -> str:
    """A phone box with a country part beside it: the country (Egypt +20) goes in that part, and the rest of the
    number (1011269465) in the box. Returns what was done ('' when there's no country part or it couldn't be set)."""
    parts = split_phone_number(phone)
    if not parts:
        return ""
    code, country, national_number = parts
    try:
        kind = element.evaluate(FIND_COUNTRY_PART_SCRIPT)
        if not kind or not set_phone_country(frame, kind, code, country):
            return ""
        pause(frame.page, 300)
        element.fill("")
        element.press_sequentially(national_number, delay=40)
        if national_number[-6:] not in re.sub(r"\D", "", element.input_value() or ""):
            element.fill(national_number)
        return f"{country} (+{code}) and {national_number}"
    except Exception:
        return ""


def type_phone_number(element, phone: str) -> None:
    """Phone boxes with a country list beside them (often already "+31" for the Netherlands): the box is cleared
    and the international number typed in key by key, so the country list switches by itself (+20 -> Egypt).
    If the box then doesn't hold the number's digits, it's filled directly."""
    element.fill("")
    element.press_sequentially(phone, delay=40)
    pause(element.page, 300)
    digits_wanted = re.sub(r"\D", "", phone)[-6:]
    if digits_wanted not in re.sub(r"\D", "", element.input_value() or ""):
        element.fill(phone)


def fill_form(page, profile: dict, cv_file_path: str | None) -> list[str]:
    """Fill what fits in every frame of the page. Returns what was filled, for the bar at the top."""
    filled = []
    for frame in page.frames:
        fields = application_fields_in(frame)
        file_fields = [field for field in fields if field["type"] == "file"]
        for field in fields:
            element = frame.locator(f'[data-job-finder-field="{field["number"]}"]')
            try:
                if element.count() == 0:
                    # The form was drawn again since it was read (Okta's Greenhouse frame does): the marks are gone.
                    # Waiting for each field would take 30 s apiece; the next round (1.5 s) reads the form afresh.
                    print("     (the form changed while filling it: reading it again)")
                    break
                if field["type"] == "file":
                    if not field["is_empty"]:
                        continue                  # a file is there already: not again on every change of the page
                    looks_like_cv = any(_has_word(field["words"], word) for word in CV_FILE_WORDS)
                    looks_like_other = any(_has_word(field["words"], word) for word in NOT_A_CV_FILE_WORDS)
                    only_file_field = len(file_fields) == 1 and not looks_like_other
                    if cv_file_path and (looks_like_cv or only_file_field) and "CV attached" not in filled:
                        element.set_input_files(cv_file_path)
                        filled.append("CV attached")
                        print("     CV attached")
                        pause_after_field(page, "CV attached")
                    elif cv_file_path and field["required"] and field["is_empty"]:
                        # A required upload for something else (cover letter, certificates, other documents):
                        # the CV goes there too for now, so the form can be sent.
                        element.set_input_files(cv_file_path)
                        filled.append("CV attached to a required upload")
                        print("     CV attached to a required upload")
                        pause_after_field(page, "CV attached to a required upload")
                    continue
                if not field["is_empty"] or field["tag"] == "select":
                    continue
                profile_field = profile_field_for(field["words"])
                if field["type"] == "email":
                    profile_field = "email"
                elif field["type"] == "tel":
                    profile_field = "phone"
                value = value_for(profile_field, profile) if profile_field else ""
                if value and field["tag"] != "textarea":
                    show_field(element)
                    in_two_parts = fill_phone_in_two_parts(frame, element, value) if profile_field == "phone" else ""
                    if in_two_parts:
                        value = in_two_parts               # the country part and the rest of the number
                    elif field["type"] == "tel":
                        type_phone_number(element, value)
                    else:
                        element.fill(value)
                    filled.append(profile_field.replace("_", " "))
                    print(f"     {profile_field.replace('_', ' ')}  ->  {value[:60]}   (your profile)")
                    pause_after_field(page, f"{profile_field.replace('_', ' ')} -> {value[:60]}")
            except Exception:
                continue      # one awkward field mustn't stop the rest
    return filled


def application_fields_in(frame) -> list[dict]:
    """The form fields of one frame, without those in newsletter, search and login boxes."""
    try:
        fields = frame.evaluate(DESCRIBE_FIELDS_SCRIPT, NOT_AN_APPLICATION_PATTERN)
    except Exception:
        return []             # a frame from another site that can't be read, or one that went away
    return [field for field in fields if not field["outside_the_application"]]


def page_has_a_form(page) -> bool:
    """True if the page (or a frame in it) has an application form: a file box for the CV, or at least
    two of name / email / phone. A lone email box is usually a newsletter, so it doesn't count."""
    for frame in page.frames:
        fields = application_fields_in(frame)
        if any(field["type"] == "file" for field in fields):
            return True
        kinds = set()
        for field in fields:
            kind = "email" if field["type"] == "email" else "phone" if field["type"] == "tel" else profile_field_for(field["words"])
            if kind in ("first_name", "last_name", "full_name"):
                kind = "name"
            if kind in ("name", "email", "phone"):
                kinds.add(kind)
        if len(kinds) >= 2:
            return True
    return False


def form_signature(page) -> str:
    """Changes when the page shows a different form (a new address, or a next step with new fields)."""
    field_count = sum(len(application_fields_in(frame)) for frame in page.frames)
    return f"{page.url}#{field_count}"


FIND_APPLY_LINK_SCRIPT = """
(applyWords) => {
  document.querySelectorAll("[data-job-finder-apply]").forEach((element) => element.removeAttribute("data-job-finder-apply"));
  const candidates = document.querySelectorAll("a, button, [role=button], [role=tab], input[type=button]");
  for (const element of candidates) {
    if (element.closest("form") && element.closest("form").querySelector("input:not([type=hidden]), textarea")) continue;
    const text = (element.innerText || element.value || element.getAttribute("aria-label") || "").replace(/\\s+/g, " ").trim().toLowerCase();
    if (!text || text.length >= 40 || !applyWords.some((word) => text === word || text.startsWith(word))) continue;
    const box = element.getBoundingClientRect();
    if (!box.width || !box.height || getComputedStyle(element).visibility === "hidden") continue;
    // Not clickable yet (nofluffjobs keeps its Apply button disabled while the page starts): looked at again shortly
    if (element.disabled || element.getAttribute("aria-disabled") === "true") continue;
    element.setAttribute("data-job-finder-apply", "1");
    return text;
  }
  return "";
}
"""


def find_apply_link(page):
    """A link, button or tab that leads to the application form, in the page or a frame inside it. Only
    used on a page WITHOUT an application form, and never a button inside a form, so it sends nothing."""
    for frame in page.frames:
        try:
            if frame.evaluate(FIND_APPLY_LINK_SCRIPT, APPLY_LINK_WORDS):
                return frame.locator("[data-job-finder-apply]").first
        except Exception:
            continue
    return None


# Cookie banners cover the page and catch clicks: the most private choice is clicked ("necessary only").
COOKIE_CHOICE_SCRIPT = """
() => {
  const choices = /^(reject all|decline all|decline|deny|only necessary|necessary only|agree to necessary|accept necessary|use necessary|essential only|only essential|alle ablehnen|ablehnen|nur notwendige|nur erforderliche|tout refuser|refuser|weigeren|alleen noodzakelijk)/i;
  for (const button of document.querySelectorAll("button, [role=button], a")) {
    const text = (button.innerText || "").replace(/\\s+/g, " ").trim();
    const box = button.getBoundingClientRect();
    if (text && text.length < 40 && choices.test(text) && box.width && box.height) { button.click(); return text; }
  }
  return "";
}
"""


def answer_cookie_banner(page) -> str:
    for frame in page.frames:
        try:
            choice = frame.evaluate(COOKIE_CHOICE_SCRIPT)
            if choice:
                return choice
        except Exception:
            continue
    return ""


# ---------------------------------------------------------------- AI answers for the rest of the form (phase 10)
# Reads the still-empty fields of one frame for the AI: each gets data-job-finder-ai="<id>" (a radio
# group shares one id). Text boxes, text areas, drop-downs, radio groups and single checkboxes; never
# passwords, files, hidden or locked fields, or fields in a newsletter, search or login box.
DESCRIBE_FIELDS_FOR_AI_SCRIPT = """
([idPrefix, notAnApplicationPattern]) => {
  const onlyACountryCode = (element) => /^\\s*\\+?\\d{0,4}\\s*$/.test(element.value || "") &&
    (element.type === "tel" || /phone|mobile|tel/i.test((element.name || "") + " " + (element.id || "") + " " + (element.autocomplete || "")));
  const notAnApplication = new RegExp(notAnApplicationPattern, "i");
  const clean = (text) => (text || "").replace(/\\s+/g, " ").trim();
  const labelOf = (element) => {
    const parts = [];
    if (element.id) document.querySelectorAll(`label[for="${CSS.escape(element.id)}"]`).forEach((label) => parts.push(label.innerText));
    const wrapping = element.closest("label");
    if (wrapping) parts.push(wrapping.innerText);
    const labelledBy = element.getAttribute("aria-labelledby");
    if (labelledBy) labelledBy.split(/\\s+/).forEach((id) => { const part = document.getElementById(id); if (part) parts.push(part.innerText); });
    parts.push(element.getAttribute("aria-label") || "", element.placeholder || "");
    const once = [];
    parts.map(clean).filter(Boolean).forEach((part) => {
      if (!once.some((kept) => kept.toLowerCase().includes(part.toLowerCase()))) once.push(part);
    });
    return once.join(" ") || clean(element.name) || clean(element.id);
  };
  const isOutsideTheApplication = (element) => {
    // A code the site emailed to prove you're human (Greenhouse's "Security code"): only the person types it.
    if (/security.?(code|input)|verification.?code|one-?time|\\botp\\b/i.test([element.name, element.id, element.getAttribute("aria-label"),
          element.getAttribute("autocomplete"), element.getAttribute("placeholder")].join(" "))) return true;
    const form = element.closest("form");
    if (form && form.querySelector("input[type=password]") && !form.querySelector("input[type=file]") &&
        form.querySelectorAll("input:not([type=hidden]):not([type=password]):not([type=submit]):not([type=button]), textarea, select").length < 5) return true;
    const around = [];
    let box = element.parentElement;
    for (let level = 0; box && level < 6; level += 1, box = box.parentElement) {
      around.push(box.id, typeof box.className === "string" ? box.className : "", box.getAttribute("role") === "search" ? "search" : "");
    }
    return notAnApplication.test(around.filter(Boolean).join(" "));
  };
  const visible = (element) => { const box = element.getBoundingClientRect(); return box.width > 0 && box.height > 0; };
  // The question a field belongs to, written above it in the page (e.g. Lever: "Are you authorized to
  // work...?" above a select named "cards[...][field0]"): the first line of the nearest box around it.
  const comparable = (text) => clean(text).toLowerCase().replace(/[^\\p{L}\\p{N}]+/gu, "");
  const questionAround = (element, ownLabel) => {
    let box = element.parentElement;
    for (let level = 0; box && level < 6 && box.tagName !== "FORM" && box !== document.body; level += 1, box = box.parentElement) {
      // Lines that are answers, not the question: the choices and labels of the fields in this box.
      const answerLines = new Set([comparable(ownLabel)]);
      box.querySelectorAll("input, select, textarea").forEach((field) => {
        answerLines.add(comparable(labelOf(field)));
        if (field.tagName === "SELECT") [...field.options].forEach((option) => answerLines.add(comparable(option.text)));
      });
      const legend = box.tagName === "FIELDSET" && box.querySelector("legend");
      const lines = (legend ? legend.innerText : box.innerText || "").split("\\n").map(clean).filter(Boolean);
      const question = lines.find((line) => {
        const lineKey = comparable(line);
        return lineKey && !answerLines.has(lineKey) && !comparable(ownLabel).includes(lineKey) && line.length <= 300;
      });
      if (question) return question;
    }
    return "";
  };
  const looksTechnical = (label, element) => !label || /[\\[\\]]/.test(label) || label === element.name || label === element.id ||
    /^(type your (response|answer)|your answer|answer|response|select\\b.*|choose\\b.*|please select\\b.*)$/i.test(label);
  const fullLabel = (element, ownLabel, isOption) => {
    const question = questionAround(element, ownLabel);
    if (looksTechnical(ownLabel, element)) return question || ownLabel;
    if (isOption && question) return `${question}: ${ownLabel}`;
    return ownLabel;
  };
  const fields = [];
  const radioGroups = new Map();
  let number = 0;
  // ---- Drop-downs made by JavaScript frameworks (React-Select, MUI, select2, Headless UI, Workday...):
  // not a <select>, so found by their roles and classes. Their choices only appear once opened: the
  // helper opens each one to read them (custom: true).
  const widgetBox = (element) => element.tagName !== "INPUT" ? element :
    (element.closest("[class*='__control'], [class*='-control']:not([class*='-controls']), [class*='MuiAutocomplete-root'], [class*='MuiInputBase-root']") ||
     element.closest("[class*='container'], [class*='Container'], [class*='wrapper']") || element.parentElement.parentElement || element);
  const shownText = (widget) => {
    const box = widgetBox(widget);
    const placeholder = box.querySelector("[class*='placeholder'], [class*='Placeholder']");
    if (placeholder && visible(placeholder)) return "";
    const value = clean((widget.tagName === "INPUT" ? widget.value + " " : "") + (box.innerText || box.textContent || ""));
    return /^(select|choose|please|bitte|wählen|auswählen|start typing|type to search|search|--|—)/i.test(value) ? "" : value;
  };
  const widgets = new Set();
  document.querySelectorAll("input[role=combobox], input[aria-autocomplete=list], input[aria-autocomplete=both]").forEach((input) => {
    if (input.type !== "hidden" && visible(input) && !input.disabled) widgets.add(input);
  });
  document.querySelectorAll("[role=combobox]:not(input):not(select), [aria-haspopup=listbox]:not(input):not(select), " +
                            ".select2-selection--single, .chosen-single, [data-automation-id=selectWidget]").forEach((element) => {
    if (!visible(element) || element.getAttribute("aria-disabled") === "true") return;
    if ([...widgets].some((input) => element.contains(input) || input.contains(element))) return;   // the input inside is used
    if (element.closest("nav, header, footer, [role=search], [role=menubar]")) return;
    widgets.add(element);
  });
  widgets.forEach((widget) => {
    if (isOutsideTheApplication(widget) || shownText(widget)) return;          // outside, or already chosen
    const container = widget.closest("[class*='container'], [class*='Container'], [class*='wrapper']") || widget.parentElement;
    const nativeSelect = container && container.parentElement && container.parentElement.querySelector("select");
    const ownLabel = clean(labelOf(widget).replace(/^(select|choose|please select|start typing)\\.*/i, ""));
    const id = `${idPrefix}-${number++}`;
    widget.setAttribute("data-job-finder-ai", id);
    widget.setAttribute("data-job-finder-custom", "select");
    fields.push({ id, label: fullLabel(widget, ownLabel, false), type: "select", options: [], custom: true,
                  typing: widget.tagName === "INPUT",
                  required: widget.getAttribute("aria-required") === "true" || !!(nativeSelect && nativeSelect.required) });
  });
  const insideAWidget = (element) => [...widgets].some((widget) => widget === element || widget.contains(element));
  // ---- Radio buttons and checkboxes made of other elements (role="radio" / role="checkbox")
  document.querySelectorAll("[role=radiogroup]").forEach((group) => {
    const radios = [...group.querySelectorAll("[role=radio]")].filter(visible);
    if (!radios.length || radios.some((radio) => radio.getAttribute("aria-checked") === "true")) return;
    if (radios.some((radio) => radio.tagName === "INPUT") || isOutsideTheApplication(group)) return;   // real radios: below
    const id = `${idPrefix}-${number++}`;
    radios.forEach((radio) => radio.setAttribute("data-job-finder-ai", id));
    const groupLabel = clean(group.getAttribute("aria-label") || labelOf(group)) || questionAround(group, "");
    fields.push({ id, label: looksTechnical(groupLabel, group) ? questionAround(group, "") || groupLabel : groupLabel,
                  type: "radio", options: radios.map((radio) => clean(radio.innerText || radio.getAttribute("aria-label"))),
                  required: group.getAttribute("aria-required") === "true" });
  });
  // ---- A row of toggle buttons answers one question (Ashby's "Yes" / "No": <button aria-pressed>)
  const toggleRows = new Set([...document.querySelectorAll("button[aria-pressed]")].map((button) => button.parentElement));
  toggleRows.forEach((row) => {
    const buttons = [...row.children].filter((child) => child.matches("button[aria-pressed]") && visible(child));
    if (buttons.length < 2 || buttons.some((button) => button.getAttribute("aria-pressed") === "true")) return;
    if (isOutsideTheApplication(row)) return;
    const id = `${idPrefix}-${number++}`;
    buttons.forEach((button) => { button.setAttribute("data-job-finder-ai", id); button.setAttribute("data-job-finder-toggle", "1"); });
    const heading = row.parentElement && row.parentElement.querySelector("label, legend");
    const label = clean(heading ? heading.innerText : "") || questionAround(row, "");
    fields.push({ id, label, type: "radio", options: buttons.map((button) => clean(button.innerText)),
                  required: !!heading && (/required/i.test(heading.className) || /\\*\\s*$/.test(heading.innerText)) });
  });
  document.querySelectorAll("[role=checkbox]:not(input), [role=switch]:not(input)").forEach((box) => {
    if (!visible(box) || box.getAttribute("aria-checked") === "true" || isOutsideTheApplication(box)) return;
    const id = `${idPrefix}-${number++}`;
    box.setAttribute("data-job-finder-ai", id);
    const ownLabel = clean(box.getAttribute("aria-label") || labelOf(box) || box.innerText);
    fields.push({ id, label: fullLabel(box, ownLabel, true), type: "checkbox", options: ["Yes", "No"],
                  required: box.getAttribute("aria-required") === "true" });
  });
  document.querySelectorAll("input, textarea, select").forEach((element) => {
    const type = (element.getAttribute("type") || element.tagName).toLowerCase();
    if (["hidden", "submit", "button", "reset", "image", "password", "file", "search"].includes(type)) return;
    if (insideAWidget(element)) return;            // a framework drop-down's own search box: handled above
    if (element.getAttribute("aria-hidden") === "true" && element.tabIndex < 0) return;   // a drop-down's hidden stand-in
    if (element.disabled || element.readOnly || !visible(element) || isOutsideTheApplication(element)) return;
    if (type === "radio") {
      const groupName = element.name || element.id;
      if (!radioGroups.has(groupName)) {
        const group = [...document.querySelectorAll(`input[type=radio][name="${CSS.escape(groupName)}"]`)];
        if (group.some((radio) => radio.checked)) { radioGroups.set(groupName, null); return; }
        const fieldset = element.closest("fieldset");
        const groupLabel = clean(fieldset && fieldset.querySelector("legend") ? fieldset.querySelector("legend").innerText
          : (element.closest("[role=radiogroup]") || {}).ariaLabel || groupName);
        const question = looksTechnical(groupLabel, element)
          ? (questionAround(group.length > 1 ? group[0].closest("label") || group[0] : element, labelOf(element)) || groupLabel) : groupLabel;
        const id = `${idPrefix}-${number++}`;
        group.forEach((radio) => radio.setAttribute("data-job-finder-ai", id));
        radioGroups.set(groupName, id);
        fields.push({ id, label: question, type: "radio", options: group.map(labelOf), required: group.some((radio) => radio.required) });
      }
      return;
    }
    if (type === "checkbox") {
      const sameName = element.name ? [...document.querySelectorAll(`input[type=checkbox][name="${CSS.escape(element.name)}"]`)].filter(visible) : [];
      if (sameName.length > 1) {
        if (radioGroups.has("checkboxes:" + element.name)) return;
        radioGroups.set("checkboxes:" + element.name, true);
        if (sameName.some((box) => box.checked)) return;          // answered already
        const id = `${idPrefix}-${number++}`;
        sameName.forEach((box) => { box.setAttribute("data-job-finder-ai", id); box.setAttribute("data-job-finder-group", "1"); });
        const question = clean(element.getAttribute("description") || "") ||
          questionAround(sameName[0].closest("fieldset") || sameName[0].parentElement.parentElement, labelOf(element)) || element.name;
        fields.push({ id, label: question, type: "select", options: sameName.map(labelOf), required: sameName.some((box) => box.required) });
        return;
      }
      if (element.checked) return;
      const id = `${idPrefix}-${number++}`;
      element.setAttribute("data-job-finder-ai", id);
      fields.push({ id, label: fullLabel(element, labelOf(element), true), type: "checkbox", options: ["Yes", "No"], required: element.required });
      return;
    }
    if (element.tagName === "SELECT") {
      if (element.selectedIndex > 0 && element.value) return;
      const id = `${idPrefix}-${number++}`;
      element.setAttribute("data-job-finder-ai", id);
      const options = [...element.options].filter((option) => option.value && !option.disabled).map((option) => clean(option.text));
      // A label wrapping the drop-down also holds its options' text: take that out.
      let ownLabel = labelOf(element);
      [...element.options].forEach((option) => { if (clean(option.text)) ownLabel = ownLabel.replace(clean(option.text), " "); });
      ownLabel = clean(ownLabel);
      fields.push({ id, label: fullLabel(element, ownLabel, false), type: "select", options, required: element.required });
      return;
    }
    if (element.value && !onlyACountryCode(element)) return;
    const id = `${idPrefix}-${number++}`;
    element.setAttribute("data-job-finder-ai", id);
    fields.push({ id, label: fullLabel(element, labelOf(element), false), type: element.tagName === "TEXTAREA" ? "textarea" : type, options: [],
                  required: element.required || element.getAttribute("aria-required") === "true" });
  });
  const firstField = document.querySelector("[data-job-finder-ai]");
  const formBox = firstField ? (firstField.closest("form") || document.body) : document.body;
  return { fields, page_text: clean(formBox.innerText).slice(0, 1500) };
}
"""

# Puts the AI's answers in and outlines each one in orange, so the person sees what to check.
APPLY_AI_ANSWER_SCRIPT = """
([id, value]) => {
  const elements = [...document.querySelectorAll(`[data-job-finder-ai="${id}"]`)];
  if (!elements.length) return false;
  const clean = (text) => (text || "").replace(/\\s+/g, " ").trim().toLowerCase();
  const labelOf = (element) => {
    const parts = [];
    if (element.id) document.querySelectorAll(`label[for="${CSS.escape(element.id)}"]`).forEach((label) => parts.push(label.innerText));
    const wrapping = element.closest("label");
    if (wrapping) parts.push(wrapping.innerText);
    parts.push(element.getAttribute("aria-label") || "", element.value || "");
    return clean(parts.join(" "));
  };
  const mark = (element) => {
    element.style.outline = "2px solid #f59e0b";
    element.style.outlineOffset = "1px";
    element.title = "Filled by Job Finder's AI: check it";
  };
  const tell = (element) => {
    element.dispatchEvent(new Event("input", { bubbles: true }));
    element.dispatchEvent(new Event("change", { bubbles: true }));
  };
  const first = elements[0];
  if (first.getAttribute("data-job-finder-custom") === "select") return "custom";     // opened and clicked by Python
  const role = first.getAttribute("role");
  if (first.hasAttribute("data-job-finder-toggle")) {
    if (elements.some((element) => element.getAttribute("aria-pressed") === "true")) return false;   // already answered
    const wanted = clean(value);
    const button = elements.find((element) => clean(element.innerText) === wanted) || elements.find((element) => clean(element.innerText).startsWith(wanted));
    if (!button) return false;
    button.click(); mark(button); return true;
  }
  if (role === "radio") {
    const wanted = clean(value);
    const textOf = (element) => clean(element.innerText || element.getAttribute("aria-label"));
    const radio = elements.find((element) => textOf(element) === wanted) || elements.find((element) => textOf(element).startsWith(wanted));
    if (!radio) return false;
    radio.click(); mark(radio); return true;
  }
  if (role === "checkbox" || role === "switch") {
    if (!/^(yes|ja|true|oui|si)$/i.test(value.trim())) return false;
    if (first.getAttribute("aria-checked") !== "true") first.click();
    mark(first); return true;
  }
  const type = (first.getAttribute("type") || first.tagName).toLowerCase();
  if (type === "radio") {
    if (elements.some((element) => element.checked)) return false;      // already answered
    const wanted = clean(value);
    const radio = elements.find((element) => labelOf(element).startsWith(wanted)) || elements.find((element) => labelOf(element).includes(wanted));
    if (!radio) return false;
    radio.click(); mark(radio.closest("label") || radio); return true;
  }
  if (type === "checkbox" && first.getAttribute("data-job-finder-group")) {
    const wanted = value.split(/\\s*[,;]\\s*/).map(clean).filter(Boolean);
    const ticked = elements.filter((box) => wanted.some((part) => labelOf(box).startsWith(part) || part.startsWith(labelOf(box).trim())));
    if (!ticked.length) return false;
    ticked.forEach((box) => { if (!box.checked) box.click(); mark(box.closest("label") || box.parentElement || box); });
    return true;
  }
  if (type === "checkbox") {
    if (!/^(yes|ja|true|oui|si)$/i.test(value.trim())) return false;
    if (!first.checked) first.click();
    mark(first.closest("label") || first); return true;
  }
  if (first.tagName === "SELECT") {
    if (first.selectedIndex > 0 && first.value) return false;              // already chosen
    const option = [...first.options].find((choice) => clean(choice.text) === clean(value));
    if (!option) return false;
    first.value = option.value; tell(first); mark(first); return true;
  }
  const onlyACountryCode = (element) => /^\\s*\\+?\\d{0,4}\\s*$/.test(element.value || "") && element.type === "tel";
  if (first.value && !onlyACountryCode(first)) return false;              // the person typed something already
  const setter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(first), "value").set;
  setter.call(first, value);           // so sites built with React notice the new value too
  tell(first); mark(first); return true;
}
"""

# What is in the marked fields now (the person's own typing included), for saving their answers.
CURRENT_VALUES_SCRIPT = """
() => {
  const widgetBox = (element) => element.tagName !== "INPUT" ? element :
    (element.closest("[class*='__control'], [class*='-control']:not([class*='-controls']), [class*='MuiAutocomplete-root'], [class*='MuiInputBase-root']") ||
     element.closest("[class*='container'], [class*='Container'], [class*='wrapper']") || element.parentElement.parentElement || element);
  const values = {};
  document.querySelectorAll("[data-job-finder-ai]").forEach((element) => {
    const id = element.getAttribute("data-job-finder-ai");
    const type = (element.getAttribute("type") || element.tagName).toLowerCase();
    const role = element.getAttribute("role");
    if (element.getAttribute("data-job-finder-custom") === "select") {
      const box = widgetBox(element);
      // A list you type into (Ashby's Location) holds its answer as the box's value, not as text around it
      const shown = (box.innerText || "").replace(/\\s+/g, " ").trim() || (element.tagName === "INPUT" ? (element.value || "").trim() : "");
      values[id] = /^(select|choose|please|bitte|--)/i.test(shown) ? "" : shown;
    } else if (element.hasAttribute("data-job-finder-toggle")) {
      if (element.getAttribute("aria-pressed") === "true") values[id] = (element.innerText || "").trim();
    } else if (role === "radio") {
      if (element.getAttribute("aria-checked") === "true") values[id] = (element.innerText || "").trim();
    } else if (role === "checkbox" || role === "switch") {
      values[id] = element.getAttribute("aria-checked") === "true" ? "Yes" : "";
    } else if (type === "radio") {
      if (element.checked) {
        const label = element.closest("label") || (element.id && document.querySelector(`label[for="${CSS.escape(element.id)}"]`));
        values[id] = ((label && label.innerText) || element.value || "").trim();
      }
    } else if (type === "checkbox" && element.getAttribute("data-job-finder-group")) {
      const label = element.id && document.querySelector(`label[for="${CSS.escape(element.id)}"]`);
      const kept = values[id] ? values[id].split(", ") : [];
      if (element.checked) kept.push(((label && label.innerText) || element.value || "").trim());
      values[id] = kept.filter(Boolean).join(", ");
    } else if (type === "checkbox") {
      values[id] = element.checked ? "Yes" : "";
    } else if (element.tagName === "SELECT") {
      values[id] = element.selectedIndex > 0 ? element.options[element.selectedIndex].text.trim() : "";
    } else {
      const value = (element.value || "").trim();
      values[id] = element.type === "tel" && /^\\+?\\d{0,4}$/.test(value) ? "" : value;
    }
  });
  return values;
}
"""


# The choices of an open framework drop-down. They are often drawn elsewhere in the page (a "portal"),
# so the whole page is searched, for the visible ones.
OPEN_CHOICES_SCRIPT = """
() => {
  const selectors = "[role=option], [class*='__option'], [class*='-option']:not([class*='-options']), .select2-results__option, " +
                    "li.active-result, [data-automation-id=promptOption], .MuiMenuItem-root, .MuiAutocomplete-option";
  const seen = new Set();
  const choices = [];
  document.querySelectorAll(selectors).forEach((option) => {
    const box = option.getBoundingClientRect();
    const text = (option.innerText || option.textContent || "").replace(/\\s+/g, " ").trim();
    if (!box.width || !box.height || !text || seen.has(text) || option.getAttribute("aria-disabled") === "true") return;
    if (/^(no options|no results|loading|searching|keine|nothing found)/i.test(text)) return;
    if (option.matches("button[aria-pressed], [data-job-finder-toggle]")) return;   // Yes / No buttons of other questions
    const tickInput = "input[type=radio], input[type=checkbox]";             // radio and tick-box choices of other questions
    if (option.querySelector(tickInput) || (option.parentElement && option.parentElement.querySelector(tickInput))) return;
    if (option.tagName === "LABEL" && option.htmlFor && document.getElementById(option.htmlFor) && document.getElementById(option.htmlFor).matches(tickInput)) return;
    seen.add(text);
    choices.push(text);
  });
  return choices.slice(0, 300);
}
"""
MOST_CHOICES_SENT_TO_THE_AI = 80           # more (e.g. every country): the AI writes the answer, the helper searches it


def remember_choices(widget, choices: list[str]) -> None:
    """Kept on the drop-down, so the next look sends its question with its choices, even if it opens slowly."""
    try:
        widget.evaluate("(element, choices) => element.setAttribute('data-job-finder-choices', JSON.stringify(choices))",
                        choices[:MOST_CHOICES_SENT_TO_THE_AI])
    except Exception:
        pass


def remembered_choices(frame, field_id: str) -> list[str]:
    try:
        saved = frame.locator(f'[data-job-finder-ai="{field_id}"]').first.get_attribute("data-job-finder-choices", timeout=1000)
        return json.loads(saved) if saved else []
    except Exception:
        return []


REFUSAL_WORDS = re.compile(r"(?i)prefer not|rather not|decline|don.t wish|do not wish|not to say|not to answer|not disclose")
OTHER_CHOICE = re.compile(r"(?i)^(other|others|something else|another|else|sonstige|andere|autre)\b")


def nearest_choice(choices: list[str], value: str) -> str:
    """When the answer isn't one of the choices: the choice sharing the most words with it; a refusal
    ("I prefer not to answer") takes the list's own refusal, else "Other"; nothing close: "Other" if there is one."""
    found = best_choice(choices, value)
    if found:
        return found
    if REFUSAL_WORDS.search(value):
        refusal = next((choice for choice in choices if REFUSAL_WORDS.search(choice)), "")
        if refusal:
            return refusal
    else:
        value_words = set(re.findall(r"\w{3,}", value.lower()))
        shared = max(choices, key=lambda choice: len(value_words & set(re.findall(r"\w{3,}", choice.lower()))), default="")
        if shared and value_words & set(re.findall(r"\w{3,}", shared.lower())):
            return shared
    return next((choice for choice in choices if OTHER_CHOICE.search(choice.strip())), "")


def choices_of_custom_drop_down(frame, field_id: str) -> list[str]:
    """Opens a framework drop-down, reads its choices and closes it again."""
    widget = frame.locator(f'[data-job-finder-ai="{field_id}"]').first
    try:
        widget.scroll_into_view_if_needed(timeout=3000)
        widget.click(timeout=3000, no_wait_after=True)
        pause(frame, 500)
        choices = frame.evaluate(OPEN_CHOICES_SCRIPT)
        if not choices:                              # slow lists, or lists that open with the arrow key
            frame.page.keyboard.press("ArrowDown")
            pause(frame, 1000)
            choices = frame.evaluate(OPEN_CHOICES_SCRIPT)
    except Exception:
        choices = []
    if choices:
        remember_choices(widget, choices)
    try:
        frame.page.keyboard.press("Escape")
        pause(frame, 150)
    except Exception:
        pass
    return choices


def fields_for_ai(page, scan_number: int) -> tuple[list[dict], str]:
    """The still-empty fields of every frame of the page, and the text of the form around them."""
    all_fields, page_texts = [], []
    for frame_number, frame in enumerate(page.frames):
        try:
            found = frame.evaluate(DESCRIBE_FIELDS_FOR_AI_SCRIPT, [f"p{scan_number}f{frame_number}", NOT_AN_APPLICATION_PATTERN])
        except Exception:
            continue
        for field in found["fields"]:
            if field.pop("custom", False):
                choices = choices_of_custom_drop_down(frame, field["id"]) or remembered_choices(frame, field["id"])
                if len(choices) <= MOST_CHOICES_SENT_TO_THE_AI:
                    field["options"] = choices
                if not field["options"]:
                    field["type"] = "text"           # a search-as-you-type list: the AI writes, we search it
            field.pop("typing", None)
        if found["fields"]:
            all_fields += found["fields"]
            page_texts.append(found["page_text"])
    return all_fields, "\n".join(page_texts)[:1500]


def best_choice(choices: list[str], value: str) -> str:
    """The choice that is the answer: the same text, then one starting with it, then one containing it."""
    wanted = " ".join(value.lower().split())
    lowered = {choice: " ".join(choice.lower().split()) for choice in choices}
    def holds(longer: str, shorter: str) -> bool:      # whole words: "man" isn't in "woman", "male" isn't in "female"
        return bool(re.search(rf"(?<!\w){re.escape(shorter)}(?!\w)", longer))
    for test in (lambda text: text == wanted, lambda text: holds(text, wanted) and text.startswith(wanted),
                 lambda text: holds(text, wanted), lambda text: len(text) > 2 and holds(wanted, text)):
        found = [choice for choice in choices if test(lowered[choice])]
        if found:
            return min(found, key=len)
    return ""


def choose_in_custom_drop_down(frame, field_id: str, value: str) -> bool:
    """Opens a framework drop-down (typing the answer when it searches as you type) and clicks the answer."""
    widget = frame.locator(f'[data-job-finder-ai="{field_id}"]').first
    try:
        widget.scroll_into_view_if_needed(timeout=3000)
        widget.click(timeout=3000, no_wait_after=True)
        pause(frame, 400)
        choices = frame.evaluate(OPEN_CHOICES_SCRIPT)
        choice = best_choice(choices, value)
        typing_box = widget if widget.evaluate("element => element.tagName === 'INPUT'") else \
            widget.locator("input:not([type=hidden])").first if widget.locator("input:not([type=hidden])").count() else None
        if not choice and typing_box is not None:
            typing_box.press_sequentially(value[:40], delay=40)     # search-as-you-type lists load their choices now
            pause(frame, 1200)
            choices = frame.evaluate(OPEN_CHOICES_SCRIPT)
            choice = best_choice(choices, value) or (choices[0] if len(choices) == 1 else "")
            if not choice and "," in value:
                # Place searches ("Cairo, Egypt" finds nothing, "Cairo" does): type the first part and take the
                # suggestion that also names the rest ("Cairo, Cairo Governorate, Egypt"), else the first one.
                first_part, rest = value.split(",", 1)
                typing_box.press("Control+a")
                typing_box.press_sequentially(first_part.strip()[:40], delay=40)
                pause(frame, 1500)
                choices = frame.evaluate(OPEN_CHOICES_SCRIPT)
                naming_it = [option for option in choices if first_part.strip().lower() in option.lower()]
                choice = next((option for option in naming_it if rest.strip().lower() in option.lower()), "") or \
                    (naming_it[0] if naming_it else "")
            if not choice:
                # The answer isn't in the list (e.g. "I prefer not to answer" learned from a text field): take the
                # typing out, read the whole list and take the nearest choice instead of typing it again and again.
                typing_box.press("Control+a")
                typing_box.press("Backspace")
                pause(frame, 300)
                choices = frame.evaluate(OPEN_CHOICES_SCRIPT)
                if not choices:
                    frame.page.keyboard.press("ArrowDown")
                    pause(frame, 800)
                    choices = frame.evaluate(OPEN_CHOICES_SCRIPT)
                choice = nearest_choice(choices, value)
                if choices:
                    remember_choices(widget, choices)
                if choice:
                    print(f"     (“{value[:40]}” isn't a choice there: took “{choice}”)")
        elif choices and not choice:
            choice = nearest_choice(choices, value)
            remember_choices(widget, choices)
        if not choice:
            frame.page.keyboard.press("Escape")
            return False
        frame.locator(
            "[role=option], [class*='__option'], [class*='-option'], .select2-results__option, li.active-result, "
            "[data-automation-id=promptOption], .MuiMenuItem-root, .MuiAutocomplete-option"
        ).filter(has_text=choice).locator("visible=true").first.click(timeout=3000, no_wait_after=True)
        pause(frame, 300)
        if not frame.evaluate(CURRENT_VALUES_SCRIPT).get(field_id) and typing_box is not None:
            typing_box.click(timeout=3000, no_wait_after=True)
            typing_box.press_sequentially(choice[:40], delay=30)
            pause(frame, 500)
            typing_box.press("Enter")
            pause(frame, 300)
        if not frame.evaluate(CURRENT_VALUES_SCRIPT).get(field_id):
            print(f"  (couldn't choose “{choice}” in a drop-down: it stays empty)")
            frame.page.keyboard.press("Escape")
            return False
        widget.evaluate("""element => { const box = element.closest("[class*='__control'], [class*='-control'], [class*='container']") || element;
            box.style.outline = "2px solid #f59e0b"; box.title = "Filled by Job Finder's AI: check it"; }""")
        return True
    except Exception:
        try:
            frame.page.keyboard.press("Escape")
        except Exception:
            pass
        return False


def put_in_ai_answers(page, answers: dict) -> list[str]:
    """Fills each answered field (in whichever frame it is). Returns the ids that were filled."""
    filled = []
    for field_id, value in answers.items():
        for frame in page.frames:
            try:
                field = frame.locator(f'[data-job-finder-ai="{field_id}"]').first
                if not field.count():
                    continue
                show_field(field)
                result = frame.evaluate(APPLY_AI_ANSWER_SCRIPT, [field_id, value])
                if result == "custom":
                    result = choose_in_custom_drop_down(frame, field_id, value)
                if result:
                    filled.append(field_id)
                    pause_after_field(page, f"answer -> {value[:60]}")
                    break
            except Exception:
                continue
    return filled


def current_values(page) -> dict:
    values = {}
    for frame in page.frames:
        try:
            values.update(frame.evaluate(CURRENT_VALUES_SCRIPT))
        except Exception:
            continue
    return values


# ---------------------------------------------------------------- CAPTCHAs
# What kind of CAPTCHA the page shows the person, or "" for none. Only VISIBLE ones count: many forms carry
# an invisible reCAPTCHA / hCaptcha that never asks anything, and those sites work fine.
CAPTCHA_ON_PAGE_SCRIPT = """
() => {
  const shown = (element) => {
    const box = element.getBoundingClientRect();
    const style = getComputedStyle(element);
    return box.width > 30 && box.height > 30 && style.visibility !== "hidden" && style.display !== "none"
           && Number(style.opacity || 1) > 0.1;
  };
  const captchaFrames = [
    [/google\\.com\\/recaptcha\\/.*(anchor|bframe)/, /size=invisible/, "reCAPTCHA"],
    [/recaptcha\\.net\\/recaptcha\\/.*(anchor|bframe)/, /size=invisible/, "reCAPTCHA"],
    [/hcaptcha\\.com\\/captcha/, /frame=checkbox-invisible/, "hCaptcha"],
    [/challenges\\.cloudflare\\.com/, null, "Cloudflare Turnstile"],
    [/arkoselabs\\.com|funcaptcha\\.com/, null, "Arkose (FunCaptcha)"],
    [/geetest\\.com/, null, "GeeTest"],
    [/captcha-delivery\\.com/, null, "DataDome"],
  ];
  for (const frame of document.querySelectorAll("iframe")) {
    const address = frame.src || "";
    for (const [pattern, invisiblePattern, kind] of captchaFrames) {
      if (pattern.test(address) && !(invisiblePattern && invisiblePattern.test(address)) && shown(frame)) return kind;
    }
  }
  for (const element of document.querySelectorAll("#px-captcha, .px-captcha, [id^='captcha-container'], img[src*='captcha' i]")) {
    if (shown(element)) return "picture CAPTCHA";
  }
  const pageWords = (document.title + " " + (document.body ? document.body.innerText.slice(0, 600) : "")).toLowerCase();
  if (/just a moment|attention required|verify you are human|checking your browser|press & hold|are you a robot/.test(pageWords)) {
    return "human check page";
  }
  // Greenhouse and others: "A verification code was sent to you@... enter the code to confirm you're a human"
  const allWords = (document.body ? document.body.innerText : "").toLowerCase();
  if (/(verification|security) code (was|has been) sent|code to confirm you.?re (a )?human/.test(allWords)) return "code sent by email";
  return "";
}
"""


def captcha_on_page(page) -> str:
    try:
        return page.evaluate(CAPTCHA_ON_PAGE_SCRIPT) or ""
    except Exception:
        return ""


# Cloudflare's Turnstile box ("Verify you are human") sits in a frame inside a closed shadow root, which the
# page's own document.querySelectorAll("iframe") can't see (RemoteOK's sign-up box, 2026-12-20). Playwright lists
# every frame, so it is found from here. Passed, Cloudflare puts its token in the page's hidden
# cf-turnstile-response field.
TURNSTILE_ANSWERED_SCRIPT = """
() => [...document.querySelectorAll('input[name="cf-turnstile-response"], textarea[name="cf-turnstile-response"]')]
        .some((field) => (field.value || "").length > 0)
"""
FULL_PAGE_CHECK_KINDS = ("human check page", "DataDome")


def browser_check_on_page(page) -> str:
    """A browser check shown and not passed yet on this tab: 'Cloudflare Turnstile' (a box, also inside a form),
    a full-page check ('human check page': "Just a moment", "Verify you are human"), or "" when there's none."""
    for frame in page.frames:
        if "challenges.cloudflare.com" not in (frame.url or ""):
            continue
        try:
            box = frame.frame_element().bounding_box()
        except Exception:
            box = None
        if not box or box["width"] < 30 or box["height"] < 30:
            continue                          # an invisible check (it passes by itself) or one that went away
        answered = False
        for other_frame in page.frames:
            if "challenges.cloudflare.com" in (other_frame.url or ""):
                continue
            try:
                answered = answered or bool(other_frame.evaluate(TURNSTILE_ANSWERED_SCRIPT))
            except Exception:
                pass
        if not answered:
            return "Cloudflare Turnstile"
    check_kind = captcha_on_page(page)
    if check_kind in FULL_PAGE_CHECK_KINDS and not page_has_a_form(page):
        return check_kind
    return ""


# ---------------------------------------------------------------- forms that make an account on the site
# Some "apply" forms are a sign-up (lemon.io: "By registering, I agree to the Terms of Use"). Sending one makes an
# account and agrees to that site's terms: the helper doesn't do that by itself. The signs, on visible elements:
#   - a box or text that says agreeing happens by registering / signing up / creating an account,
#   - a field for a new password (or one to repeat it),
#   - the form's own button says Register / Sign up / Create account.
REGISTRATION_ON_PAGE_SCRIPT = """
() => {
  const visible = (element) => { const box = element.getBoundingClientRect(); return box.width > 0 && box.height > 0; };
  const textOf = (element) => (element.innerText || element.value || element.getAttribute("aria-label") || "").replace(/\\s+/g, " ").trim();
  const agreeing = /\\bby (registering|signing up|creating (an |your )?account|joining)\\b|\\bregistration (terms|agreement)\\b/i;
  for (const element of document.querySelectorAll("label, span, p, div")) {
    if (element.children.length > 3 || !visible(element)) continue;
    const text = textOf(element);
    if (text.length < 300 && agreeing.test(text)) return `"${text.slice(0, 80)}"`;
  }
  const passwords = [...document.querySelectorAll("input[type=password]")].filter(visible);
  if (passwords.some((field) => /new-password/i.test(field.autocomplete || "")) || passwords.length >= 2)
    return "a field for a new password";
  const buttonWords = /^(register|sign ?up|create (an |my |your )?account|join( now| for free)?)$/i;
  for (const button of document.querySelectorAll("form button, form input[type=submit]")) {
    if (visible(button) && buttonWords.test(textOf(button))) return `a "${textOf(button)}" button`;
  }
  return "";
}
"""


# A page with no form whose way forward is a Join / Sign up button (Talmatic's "Apply as a contractor" page,
# 2026-12-20): applying there starts with making an account, which is the person's own decision.
JOIN_BUTTON_SCRIPT = """
() => {
  const visible = (element) => { const box = element.getBoundingClientRect(); return box.width > 0 && box.height > 0; };
  const words = /^(join( us| now| for free| talent pool| our network)?|sign ?up|register|create (an |my |your )?account|become a member)$/i;
  for (const element of document.querySelectorAll("a, button, [role=button]")) {
    const text = (element.innerText || element.getAttribute("aria-label") || "").replace(/\\s+/g, " ").trim();
    if (visible(element) && words.test(text)) return text;
  }
  return "";
}
"""


def join_button_on_page(page) -> str:
    """The text of a visible Join / Sign up button on the page, or ''."""
    try:
        return page.evaluate(JOIN_BUTTON_SCRIPT)
    except Exception:
        return ""


def registration_on_page(page) -> str:
    """What shows that this page's form makes an account on the site, or ''. Every frame is looked at."""
    for frame in page.frames:
        try:
            sign = frame.evaluate(REGISTRATION_ON_PAGE_SCRIPT)
        except Exception:
            continue
        if sign:
            return sign
    return ""


# ---------------------------------------------------------------- sending the form, and the site's "thank you"
# The site's own confirmation once an application was sent (the person no longer clicks "I applied").
APPLICATION_SENT_PATTERN = (
    r"thank(s| you) for (applying|your application|submitting)|application (has been |was )?"
    r"(received|submitted|sent|complete)|we (have|'ve) received your application|successfully (applied|submitted)|"
    r"you (have )?applied|bewerbung (ist |wurde )?(eingegangen|erhalten|versendet|gesendet|abgeschickt)|"
    r"vielen dank für (ihre|deine) bewerbung|candidature (a bien été |a été )?(envoyée|reçue|transmise)|"
    r"merci pour votre candidature|تم (استلام|إرسال) (طلبك|طلب)|شكرا (لك )?على (التقديم|تقديمك)")


def application_sent(page) -> bool:
    """True when a page or frame shows the site's confirmation that the application went through."""
    for frame in page.frames:
        try:
            text = frame.evaluate("() => document.body ? document.body.innerText.slice(0, 4000) : ''")
        except Exception:
            continue
        if re.search(APPLICATION_SENT_PATTERN, text, re.IGNORECASE):
            return True
    return False


# The form's own Send button (or "Next" on a form with steps): marked so Python can click it.
SEND_BUTTON_SCRIPT = """
() => {
  const sendWords = /submit|send|apply|bewerb|absenden|abschicken|senden|envoyer|postuler|finish|complete|done|تقديم|إرسال/i;
  const nextWords = /^(next|continue|weiter|suivant|save (and|&) continue|review|proceed|التالي)/i;
  const notThese = /linkedin|indeed|google|facebook|xing|seek|sign ?in|log ?in|register|create account|save (for later|job)|back|zurück|cancel|abbrechen|upload|attach|subscribe|alert|share|print|withdraw|delete|remove/i;
  const visible = (element) => { const box = element.getBoundingClientRect(); return box.width > 0 && box.height > 0; };
  const candidates = [...document.querySelectorAll("button, input[type=submit], [role=button], a.button, a[class*='btn']")]
    .filter((element) => visible(element) && !element.disabled && element.getAttribute("aria-disabled") !== "true")
    .map((element) => ({ element, text: (element.innerText || element.value || element.getAttribute("aria-label") || "").replace(/\\s+/g, " ").trim() }))
    .filter(({ text }) => text && text.length < 60 && !notThese.test(text));
  // The best Send button is in the same form as the filled fields, is a submit button and comes after the
  // last field: not the "Apply" button at the top of a job page that only scrolls down to the form.
  const filledFields = [...document.querySelectorAll("[data-job-finder-ai]")];
  const lastField = filledFields[filledFields.length - 1];
  const formsWithFields = new Set(filledFields.map((field) => field.closest("form")).filter(Boolean));
  const scoreOf = ({ element, text }) => {
    if (!sendWords.test(text) && !nextWords.test(text)) return -1;
    let score = 0;
    if (element.closest("form") && formsWithFields.has(element.closest("form"))) score += 4;
    if (element.type === "submit") score += 2;
    if (lastField && (lastField.compareDocumentPosition(element) & Node.DOCUMENT_POSITION_FOLLOWING)) score += 3;
    if (sendWords.test(text)) score += 1;
    return score;
  };
  let pick = null, bestScore = -1;
  candidates.forEach((candidate) => {
    const score = scoreOf(candidate);
    if (score >= bestScore && score >= 0) { pick = candidate; bestScore = score; }    // a tie: the later one
  });
  document.querySelectorAll("[data-job-finder-send]").forEach((element) => element.removeAttribute("data-job-finder-send"));
  if (!pick) return "";
  pick.element.setAttribute("data-job-finder-send", "1");
  return pick.text;
}
"""

# Required fields still empty (their questions), after everything was filled.
EMPTY_REQUIRED_SCRIPT = """
() => {
  const visible = (element) => { const box = element.getBoundingClientRect(); return box.width > 0 && box.height > 0; };
  const empty = [];
  new Set([...document.querySelectorAll("button[aria-pressed]")].map((button) => button.parentElement)).forEach((row) => {
    const buttons = [...row.children].filter((child) => child.matches("button[aria-pressed]") && visible(child));
    const heading = row.parentElement && row.parentElement.querySelector("label, legend");
    if (buttons.length < 2 || !heading || !(/required/i.test(heading.className) || /\\*\\s*$/.test(heading.innerText))) return;
    if (!buttons.some((button) => button.getAttribute("aria-pressed") === "true")) empty.push(heading.innerText.trim().slice(0, 60));
  });
  document.querySelectorAll("input[required], textarea[required], select[required], [aria-required=true]").forEach((element) => {
    if (!visible(element) || element.type === "hidden") return;
    if (element.tagName === "INPUT" && (element.getAttribute("role") === "combobox" || element.getAttribute("aria-hidden") === "true")) {
      const box = element.closest("[class*='__control'], [class*='-control'], [class*='select-shell'], [class*='MuiAutocomplete-root']");
      if (box && /\\S/.test((box.innerText || "").replace(/^(select|choose|please select|bitte)\\S*/i, ""))) return;
    }
    const isEmpty = element.type === "checkbox"
        ? !(element.checked || (element.name && document.querySelector(`input[type=checkbox][name="${CSS.escape(element.name)}"]:checked`)))
      : element.type === "radio" ? !document.querySelector(`input[name="${CSS.escape(element.name)}"]:checked`)
      : element.type === "tel" ? /^\\s*\\+?\\d{0,4}\\s*$/.test(element.value || "")
      : !(element.value || "").trim() && !(element.innerText || "").trim();
    if (isEmpty) empty.push((element.getAttribute("aria-label") || element.name || element.id || element.type || "").slice(0, 60));
  });
  return [...new Set(empty)];
}
"""


def click_send_button(page) -> str:
    """Clicks the form's Send (or Next) button in whichever frame has one. Returns its text, or ''."""
    for frame in page.frames:
        try:
            button_text = frame.evaluate(SEND_BUTTON_SCRIPT)
            if button_text:
                frame.locator("[data-job-finder-send]").first.click(timeout=5000, no_wait_after=True)
                return button_text
        except Exception:
            continue
    return ""


def empty_required_fields(page) -> list[str]:
    empty = []
    for frame in page.frames:
        try:
            empty += frame.evaluate(EMPTY_REQUIRED_SCRIPT)
        except Exception:
            continue
    return empty


HAS_QUESTIONS_SCRIPT = """
() => [...document.querySelectorAll("input, select, textarea, [role=combobox], [role=radiogroup], [aria-haspopup=listbox]")]
  .some((element) => {
    if (/^(hidden|submit|button|reset|image|search|password)$/i.test(element.type || "")) return false;
    const box = element.getBoundingClientRect();
    return box.width > 0 && box.height > 0 && !element.closest("header, nav, footer, [role=search]");
  })
"""


def has_questions(page) -> bool:
    """True when the page has any question to answer: the next step of a form that started earlier."""
    for frame in page.frames:
        try:
            if frame.evaluate(HAS_QUESTIONS_SCRIPT):
                return True
        except Exception:
            continue
    return False
