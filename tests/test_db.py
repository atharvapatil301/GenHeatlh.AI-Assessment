"""Storage, on a temporary SQLite file. The key property: users only ever see their own orders."""
import pytest

from app import db
from app.schemas import OrderFields

FIELDS = OrderFields(patient_first_name="Jane", patient_last_name="Doe", patient_dob="1962-03-14",
                     provider_name="Alan Smith", provider_npi="1234567893")


@pytest.fixture
def conn(tmp_path):
    path = str(tmp_path / "test.db")
    db.init(path)
    with db.session(path) as c:
        yield c


@pytest.fixture
def two_users(conn):
    return db.create_user(conn, "alice", "h1"), db.create_user(conn, "bob", "h2")


def test_usernames_are_unique(conn):
    assert db.create_user(conn, "alice", "h") is not None
    assert db.create_user(conn, "alice", "h") is None


def test_order_round_trip(conn, two_users):
    alice, _ = two_users
    oid = db.insert_order(conn, alice, FIELDS, "needs_review", ["NPI: bad"], "upload")
    order = db.get_order(conn, alice, oid)
    assert order.provider_npi == "1234567893" and order.review_reasons == ["NPI: bad"]
    assert order.status == "needs_review" and order.source == "upload"


def test_users_cannot_see_change_or_delete_each_others_orders(conn, two_users):
    alice, bob = two_users
    oid = db.insert_order(conn, alice, FIELDS, "verified", [], "manual")
    assert db.get_order(conn, bob, oid) is None
    assert db.list_orders(conn, bob) == []
    assert db.update_order(conn, bob, oid, OrderFields(), "needs_review", []) is None
    assert db.delete_order(conn, bob, oid) is False
    assert db.get_order(conn, alice, oid).patient_first_name == "Jane"


def test_list_filters_by_status_newest_first(conn, two_users):
    alice, _ = two_users
    first = db.insert_order(conn, alice, FIELDS, "verified", [], "manual")
    second = db.insert_order(conn, alice, FIELDS, "needs_review", ["x"], "manual")
    assert [o.id for o in db.list_orders(conn, alice)] == [second, first]
    assert [o.id for o in db.list_orders(conn, alice, status="verified")] == [first]


def test_update_and_delete(conn, two_users):
    alice, _ = two_users
    oid = db.insert_order(conn, alice, FIELDS, "needs_review", ["x"], "upload")
    updated = db.update_order(conn, alice, oid, FIELDS.model_copy(update={"provider_npi": None}),
                              "needs_review", ["NPI missing"])
    assert updated.provider_npi is None and updated.source == "upload"
    assert db.delete_order(conn, alice, oid) and db.get_order(conn, alice, oid) is None


def test_expired_tokens_do_not_log_in(conn, two_users):
    alice, _ = two_users
    db.save_token(conn, "live", alice, "2999-01-01T00:00:00+00:00")
    db.save_token(conn, "old", alice, "2000-01-01T00:00:00+00:00")
    assert db.user_for_token(conn, "live") == alice
    assert db.user_for_token(conn, "old") is None and db.user_for_token(conn, "nope") is None
