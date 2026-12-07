"""The REST API: accounts, order CRUD, and PDF upload with extraction.

Run from the project folder, then open http://127.0.0.1:8000/docs:

    uvicorn app.main:app
"""
import logging
import os
import tempfile
from contextlib import asynccontextmanager
from typing import Annotated, Literal

import httpx
import pymupdf
from fastapi import Depends, FastAPI, HTTPException, Query, UploadFile, status
from fastapi.responses import RedirectResponse
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm

from app import agent, auth, config, db
from app.schemas import Order, OrderFields, Token, UserCreate
from app.validate import LABELS, verify

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("app")


@asynccontextmanager
async def lifespan(_app):
    db.init()
    yield


app = FastAPI(title="Order intake", lifespan=lifespan,
              description="Upload a DME order PDF; the patient and ordering-provider fields are "
                          "extracted, checked, and saved as an order only you can see.")
oauth2 = OAuth2PasswordBearer(tokenUrl="/auth/token")


def current_user(token: Annotated[str, Depends(oauth2)]) -> int:
    with db.session() as conn:
        user_id = db.user_for_token(conn, auth.token_hash(token))
    if user_id is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token",
                            headers={"WWW-Authenticate": "Bearer"})
    return user_id


User = Annotated[int, Depends(current_user)]


# ---- accounts ----------------------------------------------------------------------

@app.post("/auth/register", status_code=201, tags=["auth"])
def register(body: UserCreate) -> dict:
    with db.session() as conn:
        user_id = db.create_user(conn, body.username, auth.hash_password(body.password))
    if user_id is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Username is taken")
    return {"id": user_id, "username": body.username}


@app.post("/auth/token", tags=["auth"])
def login(form: Annotated[OAuth2PasswordRequestForm, Depends()]) -> Token:
    with db.session() as conn:
        user = db.find_user(conn, form.username)
        if user is None or not auth.check_password(form.password, user["password_hash"]):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong username or password")
        token, hashed, expires = auth.new_token()
        db.save_token(conn, hashed, user["id"], expires)
    return Token(access_token=token)


# ---- orders ------------------------------------------------------------------------------

def checked(fields: OrderFields) -> tuple[OrderFields, str, list[str]]:
    """Run the same checks as extraction (minus 'appears in the document') on typed-in values."""
    clean, failures = verify(fields, None)
    reasons = [f"{LABELS[f.field]}: {f.reason}" for f in failures]
    return clean, "needs_review" if failures else "verified", reasons


def found(order: Order | None) -> Order:
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")
    return order


@app.post("/orders", status_code=201, tags=["orders"])
def create_order(body: OrderFields, user: User) -> Order:
    fields, state, reasons = checked(body)
    with db.session() as conn:
        order_id = db.insert_order(conn, user, fields, state, reasons, "manual")
        return db.get_order(conn, user, order_id)


@app.get("/orders", tags=["orders"])
def list_orders(user: User, status_: Annotated[Literal["verified", "needs_review"] | None,
                                                Query(alias="status")] = None,
                limit: Annotated[int, Query(ge=1, le=200)] = 50,
                offset: Annotated[int, Query(ge=0)] = 0) -> list[Order]:
    with db.session() as conn:
        return db.list_orders(conn, user, status_, limit, offset)


@app.get("/orders/{order_id}", tags=["orders"])
def get_order(order_id: int, user: User) -> Order:
    with db.session() as conn:
        return found(db.get_order(conn, user, order_id))


@app.patch("/orders/{order_id}", tags=["orders"])
def update_order(order_id: int, body: OrderFields, user: User) -> Order:
    """Change any of the five fields; the others keep their values. The checks run again, so a
    reviewer's correction can move an order to verified."""
    with db.session() as conn:
        current = found(db.get_order(conn, user, order_id))
        merged = OrderFields(**{**current.model_dump(include=set(OrderFields.model_fields)),
                                **body.model_dump(exclude_unset=True)})
        fields, state, reasons = checked(merged)
        return found(db.update_order(conn, user, order_id, fields, state, reasons))


@app.delete("/orders/{order_id}", status_code=204, tags=["orders"])
def delete_order(order_id: int, user: User) -> None:
    with db.session() as conn:
        if not db.delete_order(conn, user, order_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")


# ---- upload ---------------------------------------------------------------------------------

def save_upload(user_id: int, fields: OrderFields, state: str, reasons: list[str]) -> int:
    """The graph's writer: open a connection, insert one row, close."""
    with db.session() as conn:
        return db.insert_order(conn, user_id, fields, state, reasons, "upload")


def run_extraction(pdf_path: str, user_id: int) -> int:
    final = agent.process(pdf_path, user_id, config.chat(), config.ocr(), save_upload)
    return final.order_id


@app.post("/orders/upload", status_code=201, tags=["orders"])
def upload_order(file: UploadFile, user: User) -> Order:
    """Upload a PDF order. Extraction can take a few minutes on a local model. The order is
    always saved: verified if every field passed its checks, otherwise needs_review with the
    reasons, and missing fields left empty rather than guessed."""
    data = file.file.read(config.MAX_UPLOAD_MB * 2**20 + 1)
    if len(data) > config.MAX_UPLOAD_MB * 2**20:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            f"PDF is larger than {config.MAX_UPLOAD_MB} MB")
    if not data.startswith(b"%PDF"):
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "The file is not a PDF")
    # A temp file with a random name: the uploaded file name may contain patient details.
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "upload.pdf")
        with open(path, "wb") as out:
            out.write(data)
        try:
            with pymupdf.open(path) as doc:
                pages = doc.page_count
        except (pymupdf.FileDataError, RuntimeError):
            pages = 0
        if pages == 0:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "The PDF is damaged or has no pages")
        try:
            order_id = run_extraction(path, user)
        except (ConnectionError, httpx.ConnectError) as error:
            log.error("extraction failed: %s", type(error).__name__)
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                                "The extraction model is not reachable. Is Ollama running?")
    with db.session() as conn:
        return found(db.get_order(conn, user, order_id))


@app.get("/", include_in_schema=False)
def root() -> RedirectResponse:
    """People open the bare address first; send them to the interactive docs."""
    return RedirectResponse("/docs")


@app.get("/health", tags=["health"])
def health() -> dict:
    return {"status": "ok", "backend": config.BACKEND}
