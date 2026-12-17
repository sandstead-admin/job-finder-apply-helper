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
import re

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
  const notAnApplication = new RegExp(notAnApplicationPattern, "i");
  // The words around a field: its form's and up to 6 surrounding boxes' id, class, action and labels,
  // and the first words of its form. A small login form counts as not an application (below).
  const isOutsideTheApplication = (element) => {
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
    const box = element.getBoundingClientRect();
    const visible = type === "file" || (box.width > 0 && box.height > 0 && getComputedStyle(element).visibility !== "hidden");
    if (!visible) return;
    const labelTexts = [];
    if (element.id) document.querySelectorAll(`label[for="${CSS.escape(element.id)}"]`).forEach((label) => labelTexts.push(label.innerText));
    const wrappingLabel = element.closest("label");
    if (wrappingLabel) labelTexts.push(wrappingLabel.innerText);
    const describedWords = [labelTexts.join(" "), element.name, element.id, element.placeholder,
      element.getAttribute("autocomplete"), element.getAttribute("aria-label")].filter(Boolean).join(" | ");
    element.setAttribute("data-job-finder-field", String(index));
    fields.push({ number: String(index), type, words: describedWords.toLowerCase(), is_empty: !element.value,
                  tag: element.tagName.toLowerCase(), outside_the_application: isOutsideTheApplication(element) });
  });
  return fields;
}
"""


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


def fill_form(page, profile: dict, cv_file_path: str | None) -> list[str]:
    """Fill what fits in every frame of the page. Returns what was filled, for the bar at the top."""
    filled = []
    for frame in page.frames:
        fields = application_fields_in(frame)
        file_fields = [field for field in fields if field["type"] == "file"]
        for field in fields:
            element = frame.locator(f'[data-job-finder-field="{field["number"]}"]')
            try:
                if field["type"] == "file":
                    looks_like_cv = any(_has_word(field["words"], word) for word in CV_FILE_WORDS)
                    looks_like_other = any(_has_word(field["words"], word) for word in NOT_A_CV_FILE_WORDS)
                    only_file_field = len(file_fields) == 1 and not looks_like_other
                    if cv_file_path and (looks_like_cv or only_file_field) and "CV attached" not in filled:
                        element.set_input_files(cv_file_path)
                        filled.append("CV attached")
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
                    element.fill(value)
                    filled.append(profile_field.replace("_", " "))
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


def find_apply_link(page):
    """A link or button that leads to the application form. Only used on a page WITHOUT an application
    form, and never a button inside a form, so it can't send anything."""
    candidates = page.locator("a, button:not(form button), [role=button]:not(form [role=button])")
    for candidate in candidates.all()[:400]:
        try:
            text = (candidate.inner_text(timeout=500) or "").strip().lower()
        except Exception:
            continue
        if text and len(text) < 40 and any(text == word or text.startswith(word) for word in APPLY_LINK_WORDS):
            if candidate.is_visible():
                return candidate
    return None


# ---------------------------------------------------------------- AI answers for the rest of the form (phase 10)
# Reads the still-empty fields of one frame for the AI: each gets data-job-finder-ai="<id>" (a radio
# group shares one id). Text boxes, text areas, drop-downs, radio groups and single checkboxes; never
# passwords, files, hidden or locked fields, or fields in a newsletter, search or login box.
DESCRIBE_FIELDS_FOR_AI_SCRIPT = """
([idPrefix, notAnApplicationPattern]) => {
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
    return clean(parts.filter(Boolean).join(" ")) || clean(element.name) || clean(element.id);
  };
  const isOutsideTheApplication = (element) => {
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
  document.querySelectorAll("input, textarea, select").forEach((element) => {
    const type = (element.getAttribute("type") || element.tagName).toLowerCase();
    if (["hidden", "submit", "button", "reset", "image", "password", "file", "search"].includes(type)) return;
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
    if (element.value) return;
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
  const type = (first.getAttribute("type") || first.tagName).toLowerCase();
  if (type === "radio") {
    if (elements.some((element) => element.checked)) return false;      // already answered
    const wanted = clean(value);
    const radio = elements.find((element) => labelOf(element).startsWith(wanted)) || elements.find((element) => labelOf(element).includes(wanted));
    if (!radio) return false;
    radio.click(); mark(radio.closest("label") || radio); return true;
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
  if (first.value) return false;                                           // the person typed something already
  const setter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(first), "value").set;
  setter.call(first, value);           // so sites built with React notice the new value too
  tell(first); mark(first); return true;
}
"""

# What is in the marked fields now (the person's own typing included), for saving their answers.
CURRENT_VALUES_SCRIPT = """
() => {
  const values = {};
  document.querySelectorAll("[data-job-finder-ai]").forEach((element) => {
    const id = element.getAttribute("data-job-finder-ai");
    const type = (element.getAttribute("type") || element.tagName).toLowerCase();
    if (type === "radio") {
      if (element.checked) {
        const label = element.closest("label") || (element.id && document.querySelector(`label[for="${CSS.escape(element.id)}"]`));
        values[id] = ((label && label.innerText) || element.value || "").trim();
      }
    } else if (type === "checkbox") {
      values[id] = element.checked ? "Yes" : "";
    } else if (element.tagName === "SELECT") {
      values[id] = element.selectedIndex > 0 ? element.options[element.selectedIndex].text.trim() : "";
    } else {
      values[id] = (element.value || "").trim();
    }
  });
  return values;
}
"""


def fields_for_ai(page, scan_number: int) -> tuple[list[dict], str]:
    """The still-empty fields of every frame of the page, and the text of the form around them."""
    all_fields, page_texts = [], []
    for frame_number, frame in enumerate(page.frames):
        try:
            found = frame.evaluate(DESCRIBE_FIELDS_FOR_AI_SCRIPT, [f"p{scan_number}f{frame_number}", NOT_AN_APPLICATION_PATTERN])
        except Exception:
            continue
        if found["fields"]:
            all_fields += found["fields"]
            page_texts.append(found["page_text"])
    return all_fields, "\n".join(page_texts)[:1500]


def put_in_ai_answers(page, answers: dict) -> list[str]:
    """Fills each answered field (in whichever frame it is). Returns the ids that were filled."""
    filled = []
    for field_id, value in answers.items():
        for frame in page.frames:
            try:
                if frame.evaluate(APPLY_AI_ANSWER_SCRIPT, [field_id, value]):
                    filled.append(field_id)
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
  return "";
}
"""


def captcha_on_page(page) -> str:
    try:
        return page.evaluate(CAPTCHA_ON_PAGE_SCRIPT) or ""
    except Exception:
        return ""
