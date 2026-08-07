import json

from tests.conftest import TEST_DEVICE, make_event, post_event, sign


def _count(app_env):
    from app import db

    conn = db.connect()
    try:
        return conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    finally:
        conn.close()


def test_valid_event_stored(app_env, client):
    resp = post_event(client, make_event())
    assert resp.status_code == 204
    from app import db

    conn = db.connect()
    try:
        row = conn.execute("SELECT * FROM messages WHERE event_id = 'evt-0001'").fetchone()
    finally:
        conn.close()
    assert row["body"] == "hello world"
    assert row["sender"] == "+34123456789"
    assert row["device_id"] == TEST_DEVICE
    assert row["sim_number"] == 1
    assert row["received_at"] == "2026-08-07T12:42:00.000+02:00"
    assert json.loads(row["raw_event_json"])["id"] == "evt-0001"


def test_replay_dedupes(app_env, client):
    event = make_event(event_id="evt-replay")
    assert post_event(client, event).status_code == 204
    assert post_event(client, event).status_code == 204
    assert _count(app_env) == 1


def test_missing_signature_401(app_env, client):
    resp = post_event(client, make_event(), headers={"Content-Type": "application/json"})
    assert resp.status_code == 401
    assert _count(app_env) == 0


def test_bad_signature_401(app_env, client):
    resp = post_event(
        client,
        make_event(),
        headers={"X-Signature": "deadbeef", "X-Timestamp": "1", "Content-Type": "application/json"},
    )
    assert resp.status_code == 401


def test_wrong_key_401(app_env, client):
    resp = post_event(client, make_event(), key="not-the-key")
    assert resp.status_code == 401


def test_malformed_json_400(app_env, client):
    raw = b"{this is not json"
    resp = post_event(client, {}, raw=raw)
    assert resp.status_code == 400


def test_missing_required_fields_400(app_env, client):
    raw = json.dumps({"event": "sms:received"}).encode()
    resp = post_event(client, {}, raw=raw)
    assert resp.status_code == 400


def test_wrong_device_403(app_env, client):
    resp = post_event(client, make_event(device_id="intruder-device"))
    assert resp.status_code == 403
    assert _count(app_env) == 0


def test_empty_allowed_device_accepts_and_logs(app_env, client, monkeypatch, caplog):
    from app import config

    monkeypatch.setattr(config, "ALLOWED_DEVICE_ID", "")
    with caplog.at_level("WARNING"):
        resp = post_event(client, make_event(event_id="evt-boot", device_id="any-device"))
    assert resp.status_code == 204
    assert any("allowed_device_id=UNSET" in r.getMessage() for r in caplog.records)


def test_oversized_413(app_env, client):
    event = make_event(event_id="evt-big", body="x" * 70000)
    resp = post_event(client, event)
    assert resp.status_code == 413
    assert _count(app_env) == 0


def test_ping_updates_device_state_only(app_env, client):
    event = {"deviceId": TEST_DEVICE, "event": "system:ping", "id": "evt-ping-1",
             "payload": {"health": {}}, "webhookId": "wh-2"}
    assert post_event(client, event).status_code == 204
    assert _count(app_env) == 0
    from app import db

    conn = db.connect()
    try:
        state = db.get_device_state(conn)
    finally:
        conn.close()
    assert state["device_id"] == TEST_DEVICE
    assert state["last_ping_epoch"] is not None
    assert state["last_app_started_epoch"] is None


def test_app_started_updates_device_state(app_env, client):
    event = {"deviceId": TEST_DEVICE, "event": "app:started", "id": "evt-start-1",
             "payload": {}, "webhookId": "wh-3"}
    assert post_event(client, event).status_code == 204
    from app import db

    conn = db.connect()
    try:
        state = db.get_device_state(conn)
    finally:
        conn.close()
    assert state["last_app_started_epoch"] is not None


def test_unknown_event_type_204_no_message(app_env, client):
    event = {"deviceId": TEST_DEVICE, "event": "sms:delivered", "id": "evt-unk-1",
             "payload": {}, "webhookId": "wh-4"}
    assert post_event(client, event).status_code == 204
    assert _count(app_env) == 0


def test_db_failure_500_and_counter(app_env, client, monkeypatch):
    import sqlite3

    from app import webhook

    def boom(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(webhook.db, "store_message", boom)
    before = webhook.DB_WRITE_FAILURES._value.get()
    resp = post_event(client, make_event(event_id="evt-fail"))
    assert resp.status_code == 500
    assert webhook.DB_WRITE_FAILURES._value.get() == before + 1


def test_no_body_in_logs(app_env, client, caplog):
    secret_word = "XyZZy-secret-otp-98765"
    with caplog.at_level("DEBUG"):
        resp = post_event(client, make_event(event_id="evt-log", body=secret_word))
    assert resp.status_code == 204
    all_logs = " ".join(r.getMessage() for r in caplog.records)
    assert secret_word not in all_logs


def test_metrics_endpoint_names(app_env, client):
    post_event(client, make_event(event_id="evt-m1"))
    resp = client.get("/metrics")
    assert resp.status_code == 200
    for name in (
        "sms_archive_messages_total",
        "sms_archive_last_message_timestamp_seconds",
        "sms_archive_phone_last_seen_timestamp_seconds",
        "sms_archive_last_app_started_timestamp_seconds",
        "sms_archive_webhook_rejections_total",
        "sms_archive_database_write_failures_total",
    ):
        assert name in resp.text
    assert "sms_archive_messages_total 1.0" in resp.text
