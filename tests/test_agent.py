"""The graph's routing and loop, with the agent replaced by scripted answers. No model calls."""
import pytest

from app import agent, config
from app.agent import after_verifier, build_graph, merge
from app.schemas import ExtractedFields, FieldFailure, OrderState
from app.tools import record
from tests.conftest import TEXT_PAGE, FakeOCR

GOOD = ExtractedFields(patient_first_name="Jane", patient_last_name="Doe", patient_dob="03/14/1962",
                       provider_name="Alan Smith", provider_npi="1234567893")
BAD_NPI = GOOD.model_copy(update={"provider_npi": "1234567890"})
FAIL = [FieldFailure(field="provider_npi", reason="bad")]


def state(**kw):
    return OrderState(user_id=1, pdf_path="x.pdf", **kw)


# ---- routing -------------------------------------------------------------------------

def test_all_checks_pass_goes_to_the_writer():
    assert after_verifier(state(failures=[], handoffs=0)) == "write"


def test_a_failure_goes_back_while_handoffs_remain():
    assert after_verifier(state(failures=FAIL, handoffs=config.MAX_HANDOFFS - 1)) == "extract"


def test_a_failure_after_the_last_handoff_goes_to_the_writer():
    assert after_verifier(state(failures=FAIL, handoffs=config.MAX_HANDOFFS)) == "write"


def test_merge_takes_only_the_failed_fields():
    new = ExtractedFields(patient_first_name="WRONG", provider_npi="1234567893")
    merged, confirmed = merge(BAD_NPI, new, {"provider_npi"})
    assert merged.provider_npi == "1234567893" and merged.patient_first_name == "Jane"
    assert confirmed == set()


def test_the_same_answer_again_confirms_the_field():
    merged, confirmed = merge(BAD_NPI, ExtractedFields(provider_npi="1234 567890"), {"provider_npi"})
    assert confirmed == {"provider_npi"} and merged.provider_npi == "1234567890"


def test_a_retry_cannot_erase_a_reading():
    merged, confirmed = merge(BAD_NPI, ExtractedFields(), {"provider_npi"})
    assert merged.provider_npi == "1234567890" and confirmed == {"provider_npi"}


def test_no_reply_from_the_agent_confirms_nothing():
    assert merge(BAD_NPI, None, {"provider_npi"}) == (BAD_NPI, set())


def test_confirmed_failures_do_not_go_back():
    assert after_verifier(state(failures=FAIL, confirmed=["provider_npi"])) == "write"


# ---- the whole loop, with scripted agent answers ----------------------------------------

@pytest.fixture
def pdf_path(tmp_path, two_page_pdf):
    path = tmp_path / "order.pdf"
    two_page_pdf.save(path)
    return str(path)


def run_with_path(pdf_path, monkeypatch, answers, ocr=None, read={1: TEXT_PAGE}):
    """Run the graph; the agent returns the next scripted answer and 'reads' the given pages."""
    calls, saved = [], []

    def fake_agent(model, ocr_model, doc, page_text, message):
        calls.append(message)
        for page, text in read.items():
            record(page_text, page, text)  # as the real tools do: add a reading, never replace
        return answers[min(len(calls), len(answers)) - 1]

    def save(user_id, fields, status, reasons):
        saved.append((user_id, fields, status, reasons))
        return 42

    monkeypatch.setattr(agent, "run_agent", fake_agent)
    graph = build_graph(None, ocr or FakeOCR(), save)
    final = OrderState(**graph.invoke(OrderState(user_id=1, pdf_path=pdf_path)))
    return final, calls, saved


def test_clean_extraction_is_saved_verified_in_one_pass(pdf_path, monkeypatch):
    final, calls, saved = run_with_path(pdf_path, monkeypatch, [GOOD])
    assert len(calls) == 1 and final.status == "verified" and final.order_id == 42
    assert saved[0][1].patient_dob == "1962-03-14" and saved[0][3] == []


def test_a_failed_field_is_retried_with_its_reason_then_verified(pdf_path, monkeypatch):
    final, calls, saved = run_with_path(pdf_path, monkeypatch, [BAD_NPI, GOOD])
    assert len(calls) == 2 and final.handoffs == 1 and final.status == "verified"
    assert "provider_npi" in calls[1] and "check digit" in calls[1]


def test_a_value_read_the_same_way_twice_goes_to_review_after_one_retry(pdf_path, monkeypatch):
    final, calls, saved = run_with_path(pdf_path, monkeypatch, [BAD_NPI])
    assert len(calls) == 2 and final.status == "needs_review"
    assert saved[0][1].provider_npi == "1234567890"
    assert "Confirmed by a second read" in saved[0][3][0]


def test_still_failing_after_the_cap_is_saved_for_review(pdf_path, monkeypatch):
    # A different wrong NPI on every pass: never confirmed, so the cap ends the loop.
    answers = [GOOD.model_copy(update={"provider_npi": f"123456789{d}"}) for d in "012456"]
    final, calls, saved = run_with_path(pdf_path, monkeypatch, answers)
    assert len(calls) == config.MAX_HANDOFFS + 1
    assert final.status == "needs_review" and saved[0][2] == "needs_review"
    assert saved[0][3] == ["ordering provider NPI: " + final.failures[0].reason]


def test_an_agent_that_gives_no_answer_ends_in_review_not_a_guess(pdf_path, monkeypatch):
    final, _, saved = run_with_path(pdf_path, monkeypatch, [None])
    assert final.status == "needs_review" and len(saved[0][3]) == 5
    assert all(v is None for v in saved[0][1].model_dump().values())


# ---- rule failures: code re-reads the page more sharply ------------------------------------

# Page 2 of the test PDF is a scan. The agent "read" this NPI there; it fails the check digit.
SCAN_READ = {1: TEXT_PAGE.replace("1234567893", ""), 2: "Prescriber NPI: 1234567890"}


def test_a_value_in_the_text_that_breaks_a_rule_is_sharpened_not_sent_back():
    s = state(failures=[FieldFailure(field="provider_npi", reason="x", kind="rule")])
    assert after_verifier(s) == "sharpen"
    assert after_verifier(s.model_copy(update={"sharpened": ["provider_npi"]})) == "extract"


def test_sharper_read_showing_the_same_value_confirms_it_without_the_agent(pdf_path, monkeypatch):
    ocr = FakeOCR(text="Prescriber NPI: 1234567890")
    final, calls, saved = run_with_path(pdf_path, monkeypatch, [BAD_NPI], ocr=ocr, read=SCAN_READ)
    assert len(calls) == 1 and len(ocr.calls) == 1
    assert final.status == "needs_review" and final.confirmed == ["provider_npi"]
    assert "Confirmed by a second read" in saved[0][3][0]


def test_sharper_read_showing_another_value_goes_back_to_the_agent(pdf_path, monkeypatch):
    ocr = FakeOCR(text="Prescriber NPI: 1234567893")
    final, calls, _ = run_with_path(pdf_path, monkeypatch, [BAD_NPI, GOOD], ocr=ocr, read=SCAN_READ)
    assert len(calls) == 2 and len(ocr.calls) == 1
    assert final.status == "verified" and final.fields.provider_npi == "1234567893"
