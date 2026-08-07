import os
import sqlite3

from tests.conftest import make_event, post_event


def test_backup_once_copies_rows(app_env, client, tmp_path):
    from app import backup, config

    for i in range(3):
        post_event(client, make_event(event_id=f"evt-b{i}"))
    dest = backup.run_once()
    assert os.path.exists(dest)
    copy = sqlite3.connect(dest)
    try:
        assert copy.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 3
        assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        copy.close()
    assert os.path.dirname(dest) == config.BACKUP_DIR


def test_backup_while_writing_is_consistent(app_env, client):
    """Online backup of a live WAL db must be openable and internally consistent."""
    from app import backup

    post_event(client, make_event(event_id="evt-live"))
    dest = backup.run_once()
    copy = sqlite3.connect(dest)
    try:
        assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        copy.close()


def test_retention_prunes_to_n(app_env, tmp_path):
    from app import backup, config

    os.makedirs(config.BACKUP_DIR, exist_ok=True)
    for i in range(10):
        open(os.path.join(config.BACKUP_DIR, f"sms-2026010{i}T000000Z.db"), "w").close()
    open(os.path.join(config.BACKUP_DIR, "unrelated.txt"), "w").close()
    pruned = backup.prune(config.BACKUP_DIR, 7)
    assert pruned == 3
    remaining = sorted(f for f in os.listdir(config.BACKUP_DIR) if f.startswith("sms-"))
    assert len(remaining) == 7
    assert remaining[0] == "sms-20260103T000000Z.db"  # oldest pruned first
    assert os.path.exists(os.path.join(config.BACKUP_DIR, "unrelated.txt"))


def test_seconds_until_future():
    from app.backup import _seconds_until

    s = _seconds_until("03:15")
    assert 0 < s <= 86400
