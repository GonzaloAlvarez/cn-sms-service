"""Prometheus metrics. Counts and timestamps only — never SMS content."""

from prometheus_client import CollectorRegistry, Counter
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.exposition import generate_latest

from app import db

REGISTRY = CollectorRegistry()

REJECTIONS = Counter(
    "sms_archive_webhook_rejections_total",
    "Webhook requests rejected before storage",
    ["reason"],
    registry=REGISTRY,
)
# Pre-initialize label values so increase() works from a zero baseline.
for _reason in ("bad_signature", "wrong_device", "malformed", "oversized"):
    REJECTIONS.labels(reason=_reason)

DB_WRITE_FAILURES = Counter(
    "sms_archive_database_write_failures_total",
    "SQLite write failures (webhook answered 500; SMSGate will retry)",
    registry=REGISTRY,
)


class _DbCollector:
    """Reads aggregates from SQLite at scrape time."""

    def collect(self):
        try:
            conn = db.connect()
            try:
                s = db.stats(conn)
            finally:
                conn.close()
        except Exception:
            return
        yield GaugeMetricFamily(
            "sms_archive_messages_total", "Stored SMS messages", value=s["messages_total"]
        )
        yield GaugeMetricFamily(
            "sms_archive_last_message_timestamp_seconds",
            "receivedAt of the newest stored message",
            value=s["last_message_epoch"],
        )
        yield GaugeMetricFamily(
            "sms_archive_phone_last_seen_timestamp_seconds",
            "Last webhook of any type from the phone",
            value=s["phone_last_seen_epoch"],
        )
        yield GaugeMetricFamily(
            "sms_archive_last_app_started_timestamp_seconds",
            "Last app:started event (unexpected SMSGate/phone restarts)",
            value=s["last_app_started_epoch"],
        )


REGISTRY.register(_DbCollector())


def render() -> bytes:
    return generate_latest(REGISTRY)
