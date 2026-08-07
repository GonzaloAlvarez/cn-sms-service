"""SMSGate webhook receiver.

Decision ladder (order matters — raw-body checks before any parsing):
  oversized -> 413 | bad HMAC -> 401 | malformed -> 400 | wrong device -> 403
  duplicate -> 204 | stored -> 204 | SQLite failure -> 500 (SMSGate retries).

Logs carry event_id/event_type/device_id/result only — never bodies or keys.
"""

import json
import logging
import sqlite3
import time

from fastapi import APIRouter, Request, Response

from app import config, db, hmacsig
from app.metrics import DB_WRITE_FAILURES, REJECTIONS

log = logging.getLogger("sms.webhook")
router = APIRouter()


def _reject(reason: str, status: int, detail: str) -> Response:
    REJECTIONS.labels(reason=reason).inc()
    log.warning("result=rejected_%s status=%d %s", reason, status, detail)
    return Response(status_code=status)


@router.post("/v1/webhooks/smsgate")
async def receive(request: Request) -> Response:
    start = time.monotonic()

    if int(request.headers.get("content-length") or 0) > config.MAX_BODY_BYTES:
        return _reject("oversized", 413, "content-length over limit")
    raw_body = await request.body()
    if len(raw_body) > config.MAX_BODY_BYTES:
        return _reject("oversized", 413, "body over limit")

    if not hmacsig.verify(
        raw_body,
        request.headers.get("x-timestamp"),
        request.headers.get("x-signature"),
        config.WEBHOOK_SIGNING_KEY,
    ):
        return _reject("bad_signature", 401, "hmac verification failed")

    try:
        event = json.loads(raw_body)
        event_id = event["id"]
        event_type = event["event"]
        device_id = event["deviceId"]
        if not (isinstance(event_id, str) and isinstance(event_type, str) and isinstance(device_id, str)):
            raise ValueError("id/event/deviceId must be strings")
    except (ValueError, KeyError, TypeError) as exc:
        return _reject("malformed", 400, f"unparseable event: {type(exc).__name__}")

    if config.ALLOWED_DEVICE_ID:
        if device_id != config.ALLOWED_DEVICE_ID:
            return _reject("wrong_device", 403, f"device_id={device_id}")
    else:
        log.warning(
            "device_id=%s allowed_device_id=UNSET accepting (phase-1 bootstrap — pin this id)",
            device_id,
        )

    result = "stored"
    try:
        conn = db.connect()
        try:
            if event_type == "sms:received":
                db.store_message(conn, event, raw_body)
            else:
                # system:ping / app:started / future event types: presence only.
                db.record_device_event(conn, event)
        finally:
            conn.close()
    except db.DuplicateEvent:
        result = "duplicate"
    except sqlite3.Error as exc:
        DB_WRITE_FAILURES.inc()
        log.error(
            "event_id=%s event_type=%s device_id=%s result=db_error status=500 error=%s",
            event_id, event_type, device_id, type(exc).__name__,
        )
        return Response(status_code=500)

    log.info(
        "event_id=%s event_type=%s device_id=%s result=%s status=204 duration_ms=%d",
        event_id, event_type, device_id, result, (time.monotonic() - start) * 1000,
    )
    return Response(status_code=204)
