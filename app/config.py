"""Environment-driven configuration. Read once at import; no runtime reloads."""

import os


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name, "")
    return int(raw) if raw.strip() else default


DB_PATH = os.environ.get("SMS_DB_PATH", "/data/sms.db")
BACKUP_DIR = os.environ.get("SMS_BACKUP_DIR", "/data/backups")

# HMAC key for SMSGate webhook signatures. Empty = refuse all webhooks
# (fail closed; a misdeployed container must not become an open sink).
WEBHOOK_SIGNING_KEY = os.environ.get("SMS_WEBHOOK_SIGNING_KEY", "")

# Empty = phase-1 bootstrap: accept any device but log its id loudly so the
# operator can pin it. Non-empty = enforce (403 on mismatch).
ALLOWED_DEVICE_ID = os.environ.get("SMS_ALLOWED_DEVICE_ID", "")

# Hostname pinning (defense in depth behind traefik's path-scoped routers).
# Empty = no enforcement (local dev / tests).
UI_HOST = os.environ.get("SMS_UI_HOST", "")
WEBHOOK_HOST = os.environ.get("SMS_WEBHOOK_HOST", "")

BIND_HOST = os.environ.get("SMS_BIND_HOST", "127.0.0.1")
BIND_PORT = _int("SMS_BIND_PORT", 8092)

MAX_BODY_BYTES = _int("SMS_MAX_BODY_BYTES", 65536)

PAGE_SIZE = _int("SMS_PAGE_SIZE", 50)
