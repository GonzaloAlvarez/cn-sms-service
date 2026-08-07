"""Online SQLite backups via sqlite3.Connection.backup() (WAL-safe).

  python -m app.backup --once [--retain 7]
  python -m app.backup --loop --at 03:15 [--retain 7]

Never copy a live WAL database with cp; this uses the online-backup API.
The --loop mode self-schedules (the homelab's offen exec-pre-backup hook is
dead — this service replaces it).
"""

import argparse
import logging
import os
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone

from app import config

log = logging.getLogger("sms.backup")

PREFIX = "sms-"
SUFFIX = ".db"


def run_once(db_path: str | None = None, backup_dir: str | None = None, retain: int = 7) -> str:
    src_path = db_path or config.DB_PATH
    out_dir = backup_dir or config.BACKUP_DIR
    os.makedirs(out_dir, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest_path = os.path.join(out_dir, f"{PREFIX}{stamp}{SUFFIX}")

    src = sqlite3.connect(src_path, timeout=5)
    try:
        dst = sqlite3.connect(dest_path)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()

    pruned = prune(out_dir, retain)
    log.info("backup written dest=%s pruned=%d", dest_path, pruned)
    return dest_path


def prune(out_dir: str, retain: int) -> int:
    backups = sorted(
        f for f in os.listdir(out_dir) if f.startswith(PREFIX) and f.endswith(SUFFIX)
    )
    excess = backups[:-retain] if retain > 0 else []
    for name in excess:
        os.unlink(os.path.join(out_dir, name))
    return len(excess)


def _seconds_until(at: str) -> float:
    hour, minute = (int(x) for x in at.split(":"))
    now = datetime.now(timezone.utc)
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


def run_loop(at: str, retain: int) -> None:
    log.info("backup loop started at=%s retain=%d", at, retain)
    while True:
        time.sleep(_seconds_until(at))
        try:
            run_once(retain=retain)
        except Exception as exc:  # keep the loop alive; alerting sees stale files
            log.error("backup failed error=%s", type(exc).__name__, exc_info=exc)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--once", action="store_true")
    mode.add_argument("--loop", action="store_true")
    parser.add_argument("--at", default="03:15", help="UTC HH:MM for --loop")
    parser.add_argument("--retain", type=int, default=7)
    args = parser.parse_args()

    if args.once:
        try:
            run_once(retain=args.retain)
        except Exception as exc:
            log.error("backup failed error=%s", type(exc).__name__, exc_info=exc)
            return 1
        return 0
    run_loop(args.at, args.retain)
    return 0


if __name__ == "__main__":
    sys.exit(main())
