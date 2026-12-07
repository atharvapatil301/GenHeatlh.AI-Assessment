"""Shared test helpers: synthetic PDFs built in memory and a fake OCR model. No model calls."""
import pymupdf
import pytest
from langchain_core.messages import AIMessage

TEXT_PAGE = (
    "DME ORDER\nPatient: Jane Q. Doe\nDOB: 03/14/1962\n"
    "Ordering provider: Dr. Alan Smith, MD  NPI: 1234567893\n"
)


class FakeOCR:
    """Stands in for the vision model: returns fixed text and records each call's message."""

    def __init__(self, text="Patient: John Roe\nDOB: 01/02/1950"):
        self.text, self.calls = text, []

    def invoke(self, messages):
        self.calls.append(messages)
        return AIMessage(content=self.text)


@pytest.fixture
def two_page_pdf():
    """Page 1 has embedded text; page 2 is only an image, like a faxed page."""
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), TEXT_PAGE)
    scan_source = pymupdf.open()
    scan_source.new_page().insert_text((72, 72), "Patient: John Roe")
    png = scan_source[0].get_pixmap(dpi=100).tobytes("png")
    doc.new_page().insert_image(doc[1].rect, stream=png)
    return doc
