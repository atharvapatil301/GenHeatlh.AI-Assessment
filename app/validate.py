"""Deterministic checks on extracted values. The model proposes; these decide.

Each check returns None when the value passes, or a reason in plain English when it does not.
Reasons never repeat the value itself, so they are safe to log and to send back to the agent.
`verify` runs every check and returns the cleaned values plus one failure per bad field.
"""
import re
from datetime import date, datetime

from app.schemas import FIELDS, ExtractedFields, FieldFailure, OrderFields

LABELS = {
    "patient_first_name": "patient first name",
    "patient_last_name": "patient last name",
    "patient_dob": "patient date of birth",
    "provider_name": "ordering provider name",
    "provider_npi": "ordering provider NPI",
}

# Words a model may copy from a form's labels instead of the value next to them.
PLACEHOLDERS = {"patient", "name", "first", "last", "provider", "physician", "doctor", "n/a",
                "na", "none", "unknown", "null", "not provided", "see attached"}
# Credentials and titles that are not part of a person's name.
TITLES = {"dr", "md", "do", "np", "pa", "pa-c", "rn", "aprn", "fnp", "dpm", "phd", "mr", "mrs",
          "ms", "jr", "sr"}
NAME_CHARS = re.compile(r"^[^\W\d_]+(?:[ .,'’-]+[^\W\d_]+)*\.?$")

# US order forms write dates month first. Two-digit years are refused: 01/02/03 is ambiguous.
DATE_FORMATS = ["%m/%d/%Y", "%m-%d-%Y", "%m.%d.%Y", "%Y-%m-%d", "%Y/%m/%d",
                "%B %d, %Y", "%b %d, %Y", "%B %d %Y", "%b %d %Y", "%d %B %Y", "%d %b %Y"]
DATE_IN_TEXT = re.compile(
    r"\b\d{1,2}[/.-]\d{1,2}[/.-]\d{4}\b|\b\d{4}[/-]\d{1,2}[/-]\d{1,2}\b"
    r"|\b[A-Za-z]{3,9}\.? \d{1,2},? \d{4}\b|\b\d{1,2} [A-Za-z]{3,9}\.? \d{4}\b")
MAX_AGE_YEARS = 120


# ---- values ---------------------------------------------------------------------

def parse_date(text: str) -> date | None:
    """Read a written date, or None if it is not a full, unambiguous date."""
    text = " ".join(text.replace(".", " ").split()) if re.search(r"[A-Za-z]", text) else text.strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def npi_digits(value: str) -> str:
    """An NPI as digits only: OCR and forms put spaces or dashes inside it."""
    return re.sub(r"[\s-]", "", value)


def npi_checksum_ok(npi: str) -> bool:
    """Luhn check over the NPI with the 80840 prefix, as CMS defines it."""
    digits = [int(d) for d in "80840" + npi]
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 1:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def name_words(value: str) -> list[str]:
    """The words of a name in lower case, without titles or credentials."""
    words = re.findall(r"[^\W\d_]+(?:['’-][^\W\d_]+)*", value.lower())
    return [w for w in words if w not in TITLES]


# ---- checks ------------------------------------------------------------------------

def check_npi(value: str) -> str | None:
    npi = npi_digits(value)
    if not npi.isdigit():
        return "The NPI contains characters other than digits. Re-read it."
    if len(npi) != 10:
        return f"The NPI has {len(npi)} digits; an NPI has exactly 10. Re-read it."
    if not npi_checksum_ok(npi):
        return "The NPI fails its check digit: a digit was misread, or the NPI on the order is wrong."
    return None


def check_dob(value: str, today: date) -> str | None:
    dob = parse_date(value)
    if dob is None:
        return ("The date of birth is not a full date with a four-digit year. "
                "Re-read it exactly as written.")
    if dob > today:
        return "The date of birth is in the future: it was misread, or it is another date."
    if today.year - dob.year > MAX_AGE_YEARS:
        return f"The date of birth gives an age over {MAX_AGE_YEARS}: misread, or wrong on the order."
    return None


def check_name(value: str, field: str) -> str | None:
    label = LABELS[field]
    if value.strip().lower() in PLACEHOLDERS:
        return f"The {label} is a form label or placeholder, not a name. Find the actual name."
    if not NAME_CHARS.match(value.strip()):
        return f"The {label} contains digits or symbols a name does not have. Re-read it."
    words = name_words(value)
    if not words:
        return f"The {label} has only a title or credential. Find the actual name."
    if field == "provider_name" and len(words) < 2:
        return "The ordering provider name needs a first and last name. Find the full name."
    if field != "provider_name" and len(words) > 3:
        return f"The {label} looks like more than one name. Give only the {label}."
    return None


def in_source(field: str, value: str, page_text: dict[int, str]) -> str | None:
    """Does the value appear in the text that was read? Catches values the model made up."""
    text = "\n".join(page_text.values())
    label = LABELS[field]
    if field == "provider_npi":
        joined = re.sub(r"(?<=\d)[\s-](?=\d)", "", text)
        found = re.search(rf"(?<!\d){re.escape(npi_digits(value))}(?!\d)", joined)
    elif field == "patient_dob":
        dob = parse_date(value)
        found = any(parse_date(m) == dob for m in DATE_IN_TEXT.findall(text))
    else:
        words = set(name_words(text))
        found = all(w in words for w in name_words(value))
    if not found:
        return (f"The {label} does not appear in the pages read so far. Read or OCR the page it "
                "is on, and copy it exactly as written.")
    return None


def pages_with(field: str, value: str, page_text: dict[int, str]) -> list[int]:
    """The pages whose text contains the value."""
    return [p for p, text in sorted(page_text.items()) if in_source(field, value, {p: text}) is None]


# ---- verify all five -----------------------------------------------------------------

def verify(fields: ExtractedFields | OrderFields, page_text: dict[int, str] | None,
           today: date | None = None) -> tuple[OrderFields, list[FieldFailure]]:
    """Check every field. Without page_text (an order typed in by hand) the source check is skipped.

    Returns the cleaned values (NPI as digits, date of birth as YYYY-MM-DD) and the failures.
    A field that fails keeps its value as given, so a person can see what was read.
    """
    today = today or date.today()
    values = fields.model_dump()
    clean = dict(values)
    failures = []
    for field in FIELDS:
        value = (values[field] or "").strip()
        if not value:
            failures.append(FieldFailure(field=field, reason=(
                f"The {LABELS[field]} was not found. Search the other pages; if it is truly not "
                "in the document, leave it null.")))
            clean[field] = None
            continue
        if field == "provider_npi":
            reason = check_npi(value)
        elif field == "patient_dob":
            reason = check_dob(value, today)
        else:
            reason = check_name(value, field)
        kind = "reread"
        if page_text is not None:
            if reason is None:
                reason = in_source(field, value, page_text)
            elif in_source(field, value, page_text) is None:
                # Read exactly so, yet breaks a rule: a misread digit, or the document is wrong.
                kind = "rule"
        if reason:
            failures.append(FieldFailure(field=field, reason=reason, kind=kind))
            clean[field] = value
        elif field == "provider_npi":
            clean[field] = npi_digits(value)
        elif field == "patient_dob":
            clean[field] = parse_date(value).isoformat()
        else:
            clean[field] = " ".join(value.split())
    return OrderFields(**clean), failures
