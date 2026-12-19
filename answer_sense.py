"""Common sense for form answers, with no AI: which saved answers are junk, gender words, and where the
person lives. A copy of the site's app/answer_sense.py: change both."""
import re

# ---------------------------------------------------------------- junk answers
# What an AI writes when it doesn't know: never kept, never put into a form.
JUNK_ANSWER = re.compile(
    r"not (specified|mentioned|provided|available|stated|given|known|found|clear)|\bunknown\b|^n/?a$|^none$|^-+$|"
    r"based on (the |your |his |her )?(cv|resume|phone|name|profile)|\b(cv|resume) (doesn.?t|does not)|"
    r"as an ai|cannot (determine|tell)|can.?t (determine|tell)|no information|\(likely|\(guess|\(assum|"
    r"(not able|unable) to (provide|answer|give)", re.IGNORECASE)
YES_NO = re.compile(r"(?i)^\s*(yes|no|ja|nein|oui|non|true|false)\s*[.!]?\s*$")
# Questions a Yes or No can't answer: "Where are you based?", "How did you hear about us?", "Location", "Address".
# (Saved keywords like "over 18" or ticked boxes like "I certify that..." are yes / no and stay.)
NOT_A_YES_NO_QUESTION = re.compile(
    r"(?i)^\W*(what|where|which|how|why|when|who|describe|tell us|please (describe|provide|list|specify|explain|share))\b|"
    r"^\W*(current )?(location|address|city|town|state|province|region|country|postcode|zip|name|nationality|"
    r"citizenship|company|employer|job title|title|school|university|degree|salary)\b")


def is_junk_answer(question: str, answer: str) -> bool:
    """True for an answer that can't be right for the question: an AI's "Not specified in CV", or a bare Yes / No
    to a question that asks for something else ("Location: No", "How did you hear about us?: No")."""
    answer = (answer or "").strip()
    if not answer or JUNK_ANSWER.search(answer):
        return True
    return bool(YES_NO.match(answer)) and bool(NOT_A_YES_NO_QUESTION.search(question or ""))


# ---------------------------------------------------------------- gender words
GENDER_WORDS = {
    "male": r"male|man|men|he|him|his|he/him|cis ?(gender )?(male|man)|männlich|mann|homme|masculin|hombre|ذكر",
    "female": r"female|woman|women|she|her|she/her|cis ?(gender )?(female|woman)|weiblich|frau|femme|féminin|mujer|أنثى",
    "non-binary": r"non[ -]?binary|nonbinary|genderqueer|gender ?fluid|divers|enby|they|them|they/them",
}


def gender_of(text: str) -> str:
    """"He/Him", "Man", "Male (cisgender)" -> "male"; "" when the text isn't about one gender."""
    words = re.sub(r"[^\w/ -]+", " ", (text or "").lower()).strip()
    if not words or re.search(r"prefer|decline|rather|not (to )?(say|disclose)|self.?describe|other", words):
        return ""
    found = {gender for gender, pattern in GENDER_WORDS.items() if re.search(rf"(?<![\w-])({pattern})(?![\w-])", words)}
    return found.pop() if len(found) == 1 else ""


def gender_choice(choices: list[str], answer: str) -> str:
    """The choice meaning the same gender as the answer ("He/Him" -> "Man"), or ''."""
    wanted = gender_of(answer)
    if not wanted:
        return ""
    same = [choice for choice in choices if gender_of(choice) == wanted]
    return min(same, key=len) if same else ""


# ---------------------------------------------------------------- where the person lives
# Questions about where the person lives (not "relocation", not the job's location).
LOCATION_QUESTION = re.compile(
    r"(?i)(?<!re)\blocation\b(?! of the (job|role|office))|where (are|do) you (currently )?(based|located|live|living|reside)|"
    r"currently (based|located|living|reside)|place of residence|city.?(/|and|or)?.?(region|country|state)|"
    r"current (city|address)|\bwohnort\b|\bstandort\b|lieu de résidence")
CITY_QUESTION = re.compile(r"(?i)^\W*(your |current |home )?(city|town|stadt|ville)\b|\bwhich city\b|city of residence")
COUNTRY_QUESTION = re.compile(r"(?i)^\W*(your |current |home )?(country|land|pays)\b|country of residence|which country do you live")

KNOWN_CITIES = {   # city -> country; the CV's first one that is in this list is where the person lives
    "cairo": "Egypt", "giza": "Egypt", "alexandria": "Egypt", "new cairo": "Egypt", "6th of october": "Egypt",
    "mansoura": "Egypt", "tanta": "Egypt", "zagazig": "Egypt", "port said": "Egypt", "suez": "Egypt", "ismailia": "Egypt",
    "luxor": "Egypt", "aswan": "Egypt", "assiut": "Egypt", "hurghada": "Egypt", "sharm el sheikh": "Egypt",
    "dubai": "United Arab Emirates", "abu dhabi": "United Arab Emirates", "sharjah": "United Arab Emirates",
    "riyadh": "Saudi Arabia", "jeddah": "Saudi Arabia", "dammam": "Saudi Arabia", "khobar": "Saudi Arabia",
    "doha": "Qatar", "kuwait city": "Kuwait", "manama": "Bahrain", "muscat": "Oman", "amman": "Jordan",
    "beirut": "Lebanon", "casablanca": "Morocco", "rabat": "Morocco", "tunis": "Tunisia", "algiers": "Algeria",
    "istanbul": "Turkey", "ankara": "Turkey", "london": "United Kingdom", "manchester": "United Kingdom",
    "berlin": "Germany", "munich": "Germany", "hamburg": "Germany", "frankfurt": "Germany", "cologne": "Germany",
    "amsterdam": "Netherlands", "rotterdam": "Netherlands", "paris": "France", "lyon": "France", "madrid": "Spain",
    "barcelona": "Spain", "lisbon": "Portugal", "rome": "Italy", "milan": "Italy", "zurich": "Switzerland",
    "geneva": "Switzerland", "vienna": "Austria", "dublin": "Ireland", "stockholm": "Sweden", "copenhagen": "Denmark",
    "oslo": "Norway", "helsinki": "Finland", "warsaw": "Poland", "prague": "Czech Republic", "brussels": "Belgium",
    "new york": "United States", "san francisco": "United States", "toronto": "Canada", "karachi": "Pakistan",
    "lahore": "Pakistan", "bangalore": "India", "mumbai": "India", "delhi": "India",
}
PHONE_COUNTRY_CODES = {   # longest first when matching
    "+971": "United Arab Emirates", "+966": "Saudi Arabia", "+974": "Qatar", "+965": "Kuwait", "+973": "Bahrain",
    "+968": "Oman", "+962": "Jordan", "+961": "Lebanon", "+212": "Morocco", "+216": "Tunisia", "+213": "Algeria",
    "+20": "Egypt", "+44": "United Kingdom", "+49": "Germany", "+31": "Netherlands", "+33": "France", "+34": "Spain",
    "+39": "Italy", "+41": "Switzerland", "+43": "Austria", "+353": "Ireland", "+46": "Sweden", "+45": "Denmark",
    "+47": "Norway", "+358": "Finland", "+48": "Poland", "+32": "Belgium", "+351": "Portugal", "+90": "Turkey",
    "+92": "Pakistan", "+91": "India", "+1": "United States",
}


# "Alexandria University", "Startup Weekend Cairo 2014", "University of London": the city names something else.
NAMED_AFTER_A_CITY = re.compile(
    r"(?i)\b(university|universität|université|college|institute|school|academy|weekend|summit|conference|"
    r"hackathon|meetup|expo|marathon|festival|bank|hospital|airport|club|league|chapter)\b")


def where_the_person_lives(cv_text: str, phone: str = "") -> dict:
    """{"city", "country"} found without AI: the phone number's country code, and the first known city in the CV
    (the top first, where the contact details are) in that country (any country when there's no phone). A city
    of another country (a past employer's) isn't taken when the phone says otherwise. Only the ones found."""
    phone = re.sub(r"[^\d+]", "", phone or "")
    if phone.startswith("00"):
        phone = "+" + phone[2:]
    phone_country = next((PHONE_COUNTRY_CODES[code] for code in sorted(PHONE_COUNTRY_CODES, key=len, reverse=True)
                          if phone.startswith(code)), "")
    text = (cv_text or "").lower()
    top = "\n".join(text.splitlines()[:40])
    for part in (top, text):
        hits = sorted((match.start(), city) for city in KNOWN_CITIES
                      for match in re.finditer(rf"(?<![\w-]){re.escape(city)}(?![\w-])", part)
                      if not NAMED_AFTER_A_CITY.search(part[max(0, match.start() - 40):match.end() + 25]))
        hits = [city for _, city in hits if not phone_country or KNOWN_CITIES[city] == phone_country]
        if hits:
            return {"city": hits[0].title(), "country": KNOWN_CITIES[hits[0]]}
    return {"country": phone_country} if phone_country else {}
