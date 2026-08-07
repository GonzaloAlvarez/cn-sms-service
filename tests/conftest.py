import hashlib
import hmac as hmac_mod
import importlib
import json

import pytest


TEST_KEY = "test-signing-key"
TEST_DEVICE = "device-abc123"


def make_event(event_id="evt-0001", event_type="sms:received", device_id=TEST_DEVICE,
               body="hello world", sender="+34123456789", **payload_extra):
    payload = {
        "messageId": "msg-" + event_id,
        "message": body,
        "phoneNumber": sender,
        "simNumber": 1,
        "receivedAt": "2026-08-07T12:42:00.000+02:00",
    }
    payload.update(payload_extra)
    return {
        "deviceId": device_id,
        "event": event_type,
        "id": event_id,
        "payload": payload,
        "webhookId": "wh-1",
    }


def sign(raw_body: bytes, timestamp: str = "1754567890", key: str = TEST_KEY) -> dict:
    sig = hmac_mod.new(key.encode(), raw_body + timestamp.encode(), hashlib.sha256).hexdigest()
    return {"X-Signature": sig, "X-Timestamp": timestamp, "Content-Type": "application/json"}


@pytest.fixture()
def app_env(tmp_path, monkeypatch):
    """Fresh config + DB per test. Reloads app modules so config picks up env."""
    monkeypatch.setenv("SMS_DB_PATH", str(tmp_path / "sms.db"))
    monkeypatch.setenv("SMS_BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setenv("SMS_WEBHOOK_SIGNING_KEY", TEST_KEY)
    monkeypatch.setenv("SMS_ALLOWED_DEVICE_ID", TEST_DEVICE)
    monkeypatch.setenv("SMS_UI_HOST", "")
    monkeypatch.setenv("SMS_WEBHOOK_HOST", "")

    import app.config
    importlib.reload(app.config)
    import app.db
    importlib.reload(app.db)
    # metrics keeps module-level counters; reload after db so its registry is fresh
    import app.metrics
    importlib.reload(app.metrics)
    import app.webhook
    importlib.reload(app.webhook)
    import app.ui
    importlib.reload(app.ui)
    import app.backup
    importlib.reload(app.backup)
    import app.main
    importlib.reload(app.main)
    return app.main


@pytest.fixture()
def client(app_env, monkeypatch):
    import os

    from fastapi.testclient import TestClient

    # StaticFiles needs ./static relative to CWD
    monkeypatch.chdir(os.path.dirname(os.path.dirname(__file__)))
    application = app_env.create_app()
    return TestClient(application)


def post_event(client, event: dict, key: str = TEST_KEY, timestamp: str = "1754567890",
               raw: bytes | None = None, headers: dict | None = None):
    raw_body = raw if raw is not None else json.dumps(event).encode()
    hdrs = headers if headers is not None else sign(raw_body, timestamp, key)
    return client.post("/v1/webhooks/smsgate", content=raw_body, headers=hdrs)
