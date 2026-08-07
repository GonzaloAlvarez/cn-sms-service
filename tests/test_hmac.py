from app import hmacsig


def test_known_vector():
    # Pin the algorithm: HMAC-SHA256(key=b"secret", b'{"a":1}' + b"1700000000")
    # computed independently — if the concat order or encoding changes, this fails.
    assert hmacsig.verify(
        b'{"a":1}',
        "1700000000",
        "5bfb71b792ec829c706a4d9bf7e6cb063d5abc4336963b9ecdb01288e5befb5b",
        "secret",
    )


def test_self_computed_roundtrip():
    import hashlib
    import hmac

    body, ts, key = b'{"x": "y"}', "1754567890", "another-key"
    sig = hmac.new(key.encode(), body + ts.encode(), hashlib.sha256).hexdigest()
    assert hmacsig.verify(body, ts, sig, key)
    assert hmacsig.verify(body, ts, sig.upper(), key)  # case-insensitive hex


def test_wrong_key_fails():
    import hashlib
    import hmac

    body, ts = b"{}", "1"
    sig = hmac.new(b"key-a", body + ts.encode(), hashlib.sha256).hexdigest()
    assert not hmacsig.verify(body, ts, sig, "key-b")


def test_tampered_body_fails():
    import hashlib
    import hmac

    ts, key = "1", "k"
    sig = hmac.new(key.encode(), b"original" + ts.encode(), hashlib.sha256).hexdigest()
    assert not hmacsig.verify(b"tampered", ts, sig, key)


def test_tampered_timestamp_fails():
    import hashlib
    import hmac

    key = "k"
    sig = hmac.new(key.encode(), b"body" + b"1111", hashlib.sha256).hexdigest()
    assert not hmacsig.verify(b"body", "2222", sig, key)


def test_missing_inputs_fail():
    assert not hmacsig.verify(b"x", None, "aa", "k")
    assert not hmacsig.verify(b"x", "1", None, "k")
    assert not hmacsig.verify(b"x", "1", "aa", "")
