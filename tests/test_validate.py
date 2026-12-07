"""The verifier's checks, on hand-written values. 1234567893 is the CMS example of a valid NPI."""
from datetime import date

import pytest

from app.schemas import ExtractedFields, OrderFields
from app.validate import (check_dob, check_name, check_npi, in_source, npi_checksum_ok,
                          parse_date, verify)

TODAY = date(2026, 12, 7)
PAGES = {1: "Patient: Doe, Jane\nDOB: 03/14/1962\nOrdering: Dr. Alan Smith, MD\nNPI: 1234 567 893"}
GOOD = ExtractedFields(patient_first_name="Jane", patient_last_name="Doe", patient_dob="03/14/1962",
                       provider_name="Dr. Alan Smith, MD", provider_npi="1234567893")


# ---- NPI ------------------------------------------------------------------------

def test_valid_npi_passes_with_or_without_spaces():
    assert check_npi("1234567893") is None
    assert check_npi("1234 567 893") is None
    assert check_npi("123-456-7893") is None


@pytest.mark.parametrize("value, problem", [
    ("123456789", "9 digits"), ("12345678933", "11 digits"),
    ("12345678O3", "other than digits"), ("1234567890", "check digit"),
])
def test_bad_npis_fail_with_a_reason(value, problem):
    assert problem in check_npi(value)


def test_checksum_catches_a_single_misread_digit():
    assert npi_checksum_ok("1234567893")
    assert not any(npi_checksum_ok(f"1234567{d}93") for d in "012345679")


# ---- date of birth -----------------------------------------------------------------

@pytest.mark.parametrize("written", [
    "03/14/1962", "3/14/1962", "03-14-1962", "1962-03-14", "March 14, 1962", "Mar. 14, 1962",
    "14 March 1962",
])
def test_common_date_formats_parse_to_the_same_day(written):
    assert parse_date(written) == date(1962, 3, 14)


@pytest.mark.parametrize("value, problem", [
    ("03/14/62", "four-digit year"), ("13/14/1962", "four-digit year"), ("", "four-digit year"),
    ("01/01/2027", "future"), ("01/01/1900", "over 120"),
])
def test_bad_dates_fail_with_a_reason(value, problem):
    assert problem in check_dob(value, TODAY)


# ---- names ---------------------------------------------------------------------------

@pytest.mark.parametrize("value, field", [
    ("Jane", "patient_first_name"), ("O'Brien", "patient_last_name"),
    ("Mary-Jane", "patient_first_name"), ("José", "patient_first_name"),
    ("Dr. Alan Smith, MD", "provider_name"), ("Alan J. Smith", "provider_name"),
])
def test_real_names_pass(value, field):
    assert check_name(value, field) is None


@pytest.mark.parametrize("value, field, problem", [
    ("Patient", "patient_first_name", "placeholder"), ("N/A", "patient_last_name", "placeholder"),
    ("J4ne", "patient_first_name", "digits"), ("Dr.", "provider_name", "only a title"),
    ("Smith", "provider_name", "first and last"),
    ("Jane Doe Alan Smith", "patient_first_name", "more than one"),
])
def test_bad_names_fail_with_a_reason(value, field, problem):
    assert problem in check_name(value, field)


# ---- appears in the source ---------------------------------------------------------

def test_values_found_in_the_text_pass():
    assert in_source("provider_npi", "1234567893", PAGES) is None
    assert in_source("patient_dob", "1962-03-14", PAGES) is None
    assert in_source("provider_name", "Alan Smith", PAGES) is None
    assert in_source("patient_last_name", "doe", PAGES) is None


def test_npi_inside_a_longer_number_does_not_count():
    assert in_source("provider_npi", "1234567893", {1: "Fax 912345678931"}) is not None


def test_made_up_values_fail():
    assert in_source("patient_first_name", "Janet", PAGES) is not None
    assert in_source("patient_dob", "03/15/1962", PAGES) is not None
    assert in_source("provider_npi", "1245319599", PAGES) is not None


# ---- verify ----------------------------------------------------------------------------

def test_verify_cleans_good_values_and_reports_no_failures():
    clean, failures = verify(GOOD, PAGES, TODAY)
    assert failures == []
    assert clean.patient_dob == "1962-03-14" and clean.provider_npi == "1234567893"


def test_missing_field_fails_and_stays_null():
    clean, failures = verify(GOOD.model_copy(update={"provider_npi": None}), PAGES, TODAY)
    assert [f.field for f in failures] == ["provider_npi"]
    assert "not found" in failures[0].reason and clean.provider_npi is None


def test_failed_field_keeps_what_was_read_for_the_reviewer():
    clean, failures = verify(GOOD.model_copy(update={"provider_npi": "1234567890"}), PAGES, TODAY)
    assert failures[0].field == "provider_npi" and clean.provider_npi == "1234567890"


def test_typed_in_orders_skip_the_source_check():
    typed = OrderFields(**GOOD.model_dump(), ).model_copy(update={"patient_first_name": "Janet"})
    assert verify(typed, None, TODAY)[1] == []
    assert verify(typed, PAGES, TODAY)[1][0].field == "patient_first_name"


def test_reasons_never_repeat_the_value():
    bad = ExtractedFields(patient_first_name="Zelda9", patient_last_name="Qx",
                          patient_dob="02/30/1971", provider_name="Kip", provider_npi="99887766")
    for failure in verify(bad, PAGES, TODAY)[1]:
        assert not any(v in failure.reason for v in ["Zelda9", "Qx", "02/30/1971", "Kip", "99887766"])


def test_a_value_in_the_text_that_breaks_a_rule_is_a_rule_failure():
    pages = {1: "NPI: 1234567890  DOB: 03/14/1962"}
    _, failures = verify(GOOD.model_copy(update={"provider_npi": "1234567890"}), pages, TODAY)
    kinds = {f.field: f.kind for f in failures}
    assert kinds["provider_npi"] == "rule" and kinds["patient_first_name"] == "reread"
