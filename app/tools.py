"""The extractor agent's page tools: read a page's text layer, search the pages, OCR a page.

Every page the agent reads is recorded in `page_text`, so the verifier can check that each
extracted value appears in what was actually read.

Try it from the project folder:

    python -m app.tools path/to/order.pdf
"""
import base64
import re
import sys

import pymupdf
from langchain.tools import tool
from langchain_core.messages import HumanMessage

from app import config
from app.prompts import OCR_PROMPT

# deepseek-ocr sometimes leaks chat-template tokens like <|im_end|> into its output.
SPECIAL_TOKEN = re.compile(r"<\|[^|>]*\|>")
# An empty table row, e.g. "|   |   |" or "|---|---|", which OCR can repeat a hundred times.
EMPTY_ROW = re.compile(r"^[\s|:-]*$")
# The model keeps the page's columns with long runs of spaces; a few are enough to separate them.
WIDE_GAP = re.compile(r" {4,}")


def has_text_layer(text: str) -> bool:
    """A page with almost no embedded text is a scan or a fax image and needs OCR."""
    return len(text.strip()) >= config.MIN_TEXT_CHARS


def record(page_text: dict[int, str], page: int, text: str) -> None:
    """Keep every distinct reading of a page, so a value from any reading can be verified."""
    text = text.strip()
    if not text:
        return
    old = page_text.get(page, "")
    if text not in old:
        page_text[page] = f"{old}\n{text}".strip()


def ocr_image(ocr_model, png: bytes) -> str:
    """Send one page image to the vision model and return the text it reads."""
    image = base64.b64encode(png).decode()
    message = HumanMessage(content=[
        {"type": "text", "text": OCR_PROMPT},
        {"type": "image", "base64": image, "mime_type": "image/png"},
    ])
    # .text, not .content: Gemini replies with a list of content blocks, Ollama with a string.
    return clean_ocr(ocr_model.invoke([message]).text)


def clean_ocr(text: str) -> str:
    """Drop leaked template tokens, empty table rows and immediately repeated lines."""
    lines = []
    for line in SPECIAL_TOKEN.sub("", text).splitlines():
        if EMPTY_ROW.match(line) and "|" in line:
            continue
        line = WIDE_GAP.sub("   ", line.rstrip())
        if lines and line.strip() and line.strip() == lines[-1].strip():
            continue
        lines.append(line)
    return "\n".join(lines).strip()


def make_page_tools(doc: pymupdf.Document, ocr_model, page_text: dict[int, str]) -> list:
    """Build the tools for one document. Pages are numbered from 1, as a person reads them."""
    count = doc.page_count
    sharp_reads: dict[tuple[int, int], str] = {}

    def bad_page(page: int) -> str | None:
        if not 1 <= page <= count:
            return f"There is no page {page}. The document has pages 1 to {count}."
        return None

    @tool
    def read_page(page: int) -> str:
        """Return the embedded text of one page (numbered from 1). Fast and exact, but scanned or
        faxed pages have no embedded text: if this says so, call ocr_page for that page."""
        if error := bad_page(page):
            return error
        text = doc[page - 1].get_text()
        if not has_text_layer(text):
            return f"Page {page} has no usable embedded text (likely a scan). Call ocr_page({page})."
        record(page_text, page, text)
        return text

    @tool
    def ocr_page(page: int, dpi: int = config.OCR_DPI) -> str:
        """Read one page (numbered from 1) as an image with OCR. Use it for scanned or faxed
        pages. If the text comes back garbled or a value looks misread, call it again with a
        higher dpi (up to 400)."""
        if error := bad_page(page):
            return error
        dpi = max(72, min(int(dpi), config.MAX_OCR_DPI))
        if dpi <= config.OCR_DPI and page in page_text:
            # Already read on an earlier pass; OCR takes ~15 s a page, so reuse it.
            return (f"(Read earlier; call ocr_page({page}, dpi=300) for a fresh, sharper read.)\n"
                    + page_text[page])
        if (page, dpi) in sharp_reads:
            return "(Already read at this dpi in this run.)\n" + sharp_reads[(page, dpi)]
        png = doc[page - 1].get_pixmap(dpi=dpi).tobytes("png")
        text = sharp_reads[(page, dpi)] = ocr_image(ocr_model, png)
        if not text.strip():
            return f"OCR found no text on page {page} at {dpi} dpi."
        record(page_text, page, text)
        return text

    @tool
    def find_text(query: str) -> str:
        """Search every page read so far for a word or phrase, ignoring case, e.g. 'NPI' or
        'DOB'. Returns each matching line with its page number. Pages not read yet are not
        searched, except for their embedded text."""
        query = query.strip().lower()
        if not query:
            return "Give a word or phrase to search for."
        hits = []
        for page in range(1, count + 1):
            texts = [page_text.get(page, ""), doc[page - 1].get_text()]
            lines = {line.strip() for t in texts for line in t.splitlines() if line.strip()}
            hits += [f"page {page}: {line}" for line in sorted(lines) if query in line.lower()]
        if not hits:
            return f"No line containing '{query}' in the pages read so far."
        return "\n".join(hits[:20])

    return [read_page, ocr_page, find_text]


def describe_pages(doc: pymupdf.Document) -> str:
    """One line per page saying whether it has embedded text, for the agent's first message."""
    lines = []
    for i, page in enumerate(doc, start=1):
        kind = "embedded text" if has_text_layer(page.get_text()) else "no embedded text (scan)"
        lines.append(f"page {i}: {kind}")
    return "\n".join(lines)


if __name__ == "__main__":
    document = pymupdf.open(sys.argv[1])
    print(describe_pages(document))
    read = {}
    tools = {t.name: t for t in make_page_tools(document, config.ocr(), read)}
    first = tools["read_page"].invoke({"page": 1})
    if first.startswith("Page 1 has no usable"):
        first = tools["ocr_page"].invoke({"page": 1})
    print(first)
