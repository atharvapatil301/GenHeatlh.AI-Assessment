"""The API end to end on a temporary database, with the extraction graph's agent scripted."""
import pytest
from fastapi.testclient import TestClient

from app import agent, config
from app.main import app
from app.schemas import ExtractedFields
from tests.conftest import TEXT_PAGE

GOOD = {"patient_first_name": "Jane", "patient_last_name": "Doe", "patient_dob": "03/14/1962",
        "provider_name": "Alan Smith", "provider_npi": "1234567893"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "api.db"))
    with TestClient(app) as c:
        yield c


def login(client, name):
    client.post("/auth/register", json={"username": name, "password": "password123"})
    token = client.post("/auth/token", data={"username": name, "password": "password123"})
    return {"Authorization": f"Bearer {token.json()['access_token']}"}


def test_orders_need_a_login(client):
    assert client.get("/orders").status_code == 401
    assert client.get("/orders", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_wrong_password_and_taken_username(client):
    login(client, "alice")
    assert client.post("/auth/token", data={"username": "alice", "password": "x"}).status_code == 401
    again = client.post("/auth/register", json={"username": "alice", "password": "password123"})
    assert again.status_code == 409


def test_crud_and_checks_on_typed_in_orders(client):
    alice = login(client, "alice")
    made = client.post("/orders", json=GOOD, headers=alice).json()
    assert made["status"] == "verified" and made["patient_dob"] == "1962-03-14"
    bad = client.patch(f"/orders/{made['id']}", json={"provider_npi": "1234567890"}, headers=alice)
    assert bad.json()["status"] == "needs_review" and bad.json()["patient_first_name"] == "Jane"
    fixed = client.patch(f"/orders/{made['id']}", json={"provider_npi": "1234567893"}, headers=alice)
    assert fixed.json()["status"] == "verified" and fixed.json()["review_reasons"] == []
    assert [o["id"] for o in client.get("/orders?status=verified", headers=alice).json()] == [made["id"]]
    assert client.delete(f"/orders/{made['id']}", headers=alice).status_code == 204
    assert client.get(f"/orders/{made['id']}", headers=alice).status_code == 404


def test_a_missing_field_is_saved_empty_and_flagged(client):
    alice = login(client, "alice")
    order = client.post("/orders", json={**GOOD, "provider_npi": None}, headers=alice).json()
    assert order["provider_npi"] is None and order["status"] == "needs_review"
    assert "not found" in order["review_reasons"][0]


def test_users_only_see_their_own_orders(client):
    alice, bob = login(client, "alice"), login(client, "bob")
    oid = client.post("/orders", json=GOOD, headers=alice).json()["id"]
    assert client.get(f"/orders/{oid}", headers=bob).status_code == 404
    assert client.patch(f"/orders/{oid}", json={"provider_npi": None}, headers=bob).status_code == 404
    assert client.delete(f"/orders/{oid}", headers=bob).status_code == 404
    assert client.get("/orders", headers=bob).json() == []


def test_upload_runs_the_graph_and_saves_the_order(client, monkeypatch, two_page_pdf):
    def fake_agent(model, ocr_model, doc, page_text, message):
        page_text[1] = TEXT_PAGE
        return ExtractedFields(**GOOD)

    monkeypatch.setattr(agent, "run_agent", fake_agent)
    monkeypatch.setattr(config, "chat", lambda: None)
    monkeypatch.setattr(config, "ocr", lambda: None)
    alice = login(client, "alice")
    reply = client.post("/orders/upload", headers=alice,
                        files={"file": ("x.pdf", two_page_pdf.tobytes(), "application/pdf")})
    assert reply.status_code == 201
    order = reply.json()
    assert order["status"] == "verified" and order["source"] == "upload"
    assert order["provider_npi"] == "1234567893"


def test_upload_refuses_files_that_are_not_pdfs(client):
    alice = login(client, "alice")
    not_pdf = client.post("/orders/upload", headers=alice, files={"file": ("x.pdf", b"hello")})
    assert not_pdf.status_code == 415
    broken = client.post("/orders/upload", headers=alice, files={"file": ("x.pdf", b"%PDF-1.7 junk")})
    assert broken.status_code == 400


def test_the_bare_address_goes_to_the_docs(client):
    reply = client.get("/", follow_redirects=False)
    assert reply.status_code == 307 and reply.headers["location"] == "/docs"
