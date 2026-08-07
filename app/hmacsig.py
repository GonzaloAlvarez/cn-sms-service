"""SMSGate webhook signature verification.

SMSGate signs: HMAC-SHA256(key, raw_request_body + X-Timestamp), hex-encoded
in the X-Signature header. Compare constant-time; never parse the body first.
No timestamp-window check: SMSGate retries for ~2 days and does not guarantee
a fresh timestamp per retry — dedup on the event id is the replay defense.
"""

import hashlib
import hmac


def verify(raw_body: bytes, timestamp: str | None, signature: str | None, key: str) -> bool:
    if not key or not timestamp or not signature:
        return False
    expected = hmac.new(key.encode(), raw_body + timestamp.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip().lower())
