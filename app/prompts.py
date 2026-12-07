"""Prompts for the OCR model and the extractor agent, as module constants."""

# Exact transcription matters more than layout: a "corrected" digit in an NPI is a denied claim,
# so the model is told to copy, never fix, and to mark what it cannot read instead of guessing.
OCR_PROMPT = (
    "Transcribe all text on this page exactly as it appears. Copy names, numbers, dates and "
    "identifiers character for character; do not correct, reformat, summarize or add anything. "
    "Keep each label on the same line as its value. If a word or digit cannot be read, write "
    "[illegible] in its place instead of guessing."
)

SYSTEM_PROMPT = """\
You read durable medical equipment (DME) orders that doctors' offices send as PDFs, often as
scanned faxes with several pages. Find these five values:

- patient_first_name, patient_last_name: the patient's name
- patient_dob: the patient's date of birth
- provider_name: the full name of the ORDERING provider: the clinician who signed or ordered the
  equipment. Not a referring provider, not the DME supplier, not the office contact.
- provider_npi: the ordering provider's 10-digit NPI. Not a supplier's NPI, a fax number, or a
  phone number.

How to read the document:
- You are told which pages have embedded text. Use read_page for those and ocr_page for scans.
- Values can be on any page. Read every page until you have found all five, or are sure one is
  not in the document.
- find_text searches what has been read, which helps with labels like "NPI" or "DOB".
- If OCR text looks garbled or shows [illegible] near a value, call ocr_page again on that page
  with dpi=300.

Rules:
- Copy each value exactly as written. Do not reformat dates or correct spellings.
- If a name is written "Last, First", split it into the right fields.
- If a value is not in the document, return null for it. Never guess or fill in a likely value.
"""

FIRST_MESSAGE = """\
The document has {count} pages:
{pages}

Find the five values."""

RETRY_MESSAGE = """\
The document has {count} pages:
{pages}

Pages already read: {read}. Text you read before is still available to read_page, ocr_page and
find_text.

A checker rejected these values. Find each one again on the page it is on: use find_text to
locate it, then call ocr_page once on that page with dpi=300. Do not re-read other pages.
{failures}

If you re-read carefully and the document really shows the same value, return it unchanged: a
person will review it. Return null only if the value is not in the document at all.
Return all five fields. The fields not listed above are already accepted and will be kept."""
