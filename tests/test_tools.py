"""Page tools, run on in-memory PDFs with a fake OCR model."""
from app.tools import describe_pages, make_page_tools, record
from tests.conftest import FakeOCR


def tools_for(doc, ocr=None):
    page_text = {}
    tools = {t.name: t for t in make_page_tools(doc, ocr or FakeOCR(), page_text)}
    return tools, page_text


def test_read_page_returns_embedded_text_and_records_it(two_page_pdf):
    tools, page_text = tools_for(two_page_pdf)
    text = tools["read_page"].invoke({"page": 1})
    assert "1234567893" in text
    assert "1234567893" in page_text[1]


def test_read_page_on_a_scan_points_to_ocr_and_records_nothing(two_page_pdf):
    tools, page_text = tools_for(two_page_pdf)
    assert "ocr_page(2)" in tools["read_page"].invoke({"page": 2})
    assert 2 not in page_text


def test_page_numbers_out_of_range_are_refused(two_page_pdf):
    tools, _ = tools_for(two_page_pdf)
    assert "pages 1 to 2" in tools["read_page"].invoke({"page": 3})
    assert "pages 1 to 2" in tools["ocr_page"].invoke({"page": 0})


def test_ocr_page_sends_an_image_and_records_the_text(two_page_pdf):
    ocr = FakeOCR()
    tools, page_text = tools_for(two_page_pdf, ocr)
    assert "John Roe" in tools["ocr_page"].invoke({"page": 2})
    assert "John Roe" in page_text[2]
    blocks = ocr.calls[0][0].content
    assert blocks[1]["type"] == "image" and blocks[1]["mime_type"] == "image/png"


def test_empty_ocr_says_so(two_page_pdf):
    tools, page_text = tools_for(two_page_pdf, FakeOCR(text="  "))
    assert "no text" in tools["ocr_page"].invoke({"page": 2})
    assert 2 not in page_text


def test_find_text_reports_page_numbers(two_page_pdf):
    tools, _ = tools_for(two_page_pdf)
    tools["ocr_page"].invoke({"page": 2})
    result = tools["find_text"].invoke({"query": "patient"})
    assert "page 1: Patient: Jane Q. Doe" in result
    assert "page 2: Patient: John Roe" in result


def test_record_keeps_each_distinct_reading():
    page_text = {}
    record(page_text, 1, "NPI 1234567B93")
    record(page_text, 1, "NPI 1234567893")
    record(page_text, 1, "NPI 1234567893")
    assert page_text[1] == "NPI 1234567B93\nNPI 1234567893"


def test_describe_pages_marks_scans(two_page_pdf):
    assert describe_pages(two_page_pdf) == "page 1: embedded text\npage 2: no embedded text (scan)"


def test_ocr_strips_leaked_template_tokens(two_page_pdf):
    tools, page_text = tools_for(two_page_pdf, FakeOCR(text="<|im_end|>\n\nNPI: 1234567893"))
    assert tools["ocr_page"].invoke({"page": 2}) == "NPI: 1234567893"


def test_ocr_drops_empty_table_rows_and_repeated_lines():
    from app.tools import clean_ocr
    raw = "| Temp | Ht |\n|---|---|\n|   |   |\n|   |   |\nDOB: 12/05/1900\nDOB: 12/05/1900\n\nEnd"
    assert clean_ocr(raw) == "| Temp | Ht |\nDOB: 12/05/1900\n\nEnd"


def test_a_page_read_on_an_earlier_pass_is_not_ocrd_again_unless_sharper(two_page_pdf):
    ocr = FakeOCR()
    page_text = {2: "Patient: John Roe"}
    tools = {t.name: t for t in make_page_tools(two_page_pdf, ocr, page_text)}
    assert "John Roe" in tools["ocr_page"].invoke({"page": 2}) and ocr.calls == []
    tools["ocr_page"].invoke({"page": 2, "dpi": 300})
    assert len(ocr.calls) == 1


def test_ocr_narrows_column_gaps_but_keeps_columns_apart():
    from app.tools import clean_ocr
    assert clean_ocr("Name: Jane Doe                    DOB: 12/05/1900   ") == "Name: Jane Doe   DOB: 12/05/1900"


def test_a_sharper_read_runs_once_per_page_and_dpi(two_page_pdf):
    ocr = FakeOCR()
    tools, _ = tools_for(two_page_pdf, ocr)
    for _ in range(3):
        tools["ocr_page"].invoke({"page": 2, "dpi": 300})
    assert len(ocr.calls) == 1
