"""The field list, the extraction schema and the API schema must name the same five fields."""
from app.schemas import FIELDS, ExtractedFields, OrderFields, OrderState


def test_extraction_and_api_fields_match_the_field_list():
    assert tuple(ExtractedFields.model_fields) == FIELDS
    assert tuple(OrderFields.model_fields) == FIELDS


def test_missing_fields_default_to_none_not_a_guess():
    assert all(v is None for v in ExtractedFields().model_dump().values())


def test_new_state_starts_with_no_handoffs_and_no_status():
    state = OrderState(user_id=1, pdf_path="x.pdf")
    assert state.handoffs == 0 and state.status is None and state.failures == []
