"""Password hashing and tokens."""
from app.auth import check_password, hash_password, new_token, token_hash


def test_right_password_passes_and_wrong_one_fails():
    stored = hash_password("correct horse")
    assert check_password("correct horse", stored)
    assert not check_password("correct hors", stored)


def test_same_password_hashes_differently_each_time():
    assert hash_password("pw123456") != hash_password("pw123456")


def test_only_the_token_hash_is_stored():
    token, stored, expires = new_token()
    assert stored == token_hash(token) and token not in stored and expires
