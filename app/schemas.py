"""Pydantic models: what the agent extracts, the graph's state, and the API's orders."""
from datetime import datetime
from typing import Literal, get_args

from pydantic import BaseModel, Field

FieldName = Literal[
    "patient_first_name", "patient_last_name", "patient_dob", "provider_name", "provider_npi"
]
FIELDS: tuple[str, ...] = get_args(FieldName)

Status = Literal["verified", "needs_review"]


# ---- extraction -------------------------------------------------------------

class ExtractedFields(BaseModel):
    """The five values the extractor agent read from the document. Null means not found."""
    patient_first_name: str | None = Field(
        None, description="The patient's first (given) name exactly as written, or null if not found")
    patient_last_name: str | None = Field(
        None, description="The patient's last (family) name exactly as written, or null if not found")
    patient_dob: str | None = Field(
        None, description="The patient's date of birth exactly as written, or null if not found")
    provider_name: str | None = Field(
        None, description="Full name of the ordering provider (not a referring provider or the "
                          "supplier), exactly as written, or null if not found")
    provider_npi: str | None = Field(
        None, description="The ordering provider's NPI as written, or null if not found")


class FieldFailure(BaseModel):
    """One field that failed a check, and who can fix it."""
    field: FieldName = Field(description="Which field failed")
    reason: str = Field(description="What went wrong, in plain English")
    kind: Literal["reread", "rule"] = Field(
        "reread", description="reread: missing, or not in the text read, so the agent searches "
                              "again. rule: the value is in the text but breaks a rule (check "
                              "digit, age), so code re-reads its page more sharply instead")


class OrderState(BaseModel):
    """The graph's state. Every node reads it and returns updates to it."""
    user_id: int = Field(description="Owner of the order being created")
    pdf_path: str = Field(description="Where the uploaded PDF was saved for this run")
    page_text: dict[int, str] = Field(
        default_factory=dict, description="Text read so far, by page number from 1; the verifier "
                                          "checks values against this")
    fields: ExtractedFields = Field(
        default_factory=ExtractedFields, description="The latest value of each field")
    failures: list[FieldFailure] = Field(
        default_factory=list, description="Fields that failed the last verification")
    handoffs: int = Field(0, description="Verifier -> extractor round trips used so far")
    sharpened: list[FieldName] = Field(
        default_factory=list, description="Rule failures whose pages code already re-read at "
                                          "higher resolution")
    confirmed: list[FieldName] = Field(
        default_factory=list, description="Failed fields the agent re-read and gave the same "
                                          "answer for: the document says that, so stop retrying")
    status: Status | None = Field(None, description="Set by the verifier when the loop ends")
    review_reasons: list[str] = Field(
        default_factory=list, description="Why a person must review the order; empty if verified")
    order_id: int | None = Field(None, description="Set by the writer after the row is saved")


# ---- API ----------------------------------------------------------------------

class OrderFields(BaseModel):
    """The five order fields as the API takes them. Any may be missing."""
    patient_first_name: str | None = Field(None, description="Patient's first name")
    patient_last_name: str | None = Field(None, description="Patient's last name")
    patient_dob: str | None = Field(None, description="Patient's date of birth, YYYY-MM-DD")
    provider_name: str | None = Field(None, description="Ordering provider's full name")
    provider_npi: str | None = Field(None, description="Ordering provider's 10-digit NPI")


class Order(OrderFields):
    """A saved order, as the API returns it."""
    id: int = Field(description="Order id")
    status: Status = Field(description="verified, or needs_review if a person must check it")
    review_reasons: list[str] = Field(description="Why it needs review; empty if verified")
    source: Literal["upload", "manual"] = Field(description="Extracted from a PDF, or typed in")
    created_at: datetime = Field(description="When the order was created (UTC)")
    updated_at: datetime = Field(description="When the order last changed (UTC)")


class UserCreate(BaseModel):
    """A new account."""
    username: str = Field(min_length=3, max_length=50, description="Login name, unique")
    password: str = Field(min_length=8, max_length=128, description="At least 8 characters")


class Token(BaseModel):
    """A bearer token returned at login."""
    access_token: str = Field(description="Send as 'Authorization: Bearer <token>'")
    token_type: Literal["bearer"] = Field("bearer", description="Always bearer")
