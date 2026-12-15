# cn-sms-service

SMS archive for the homelab: receives [SMSGate for Android](https://docs.sms-gate.app/)
webhooks from the phone over the tailnet, verifies the HMAC signature, stores
messages in SQLite (WAL), and serves a read-only server-rendered UI.

- **Ingest**: `https://smsgw.lab.gn.al/v1/webhooks/smsgate` — machine endpoint,
  HMAC-SHA256 over `raw_body + X-Timestamp` (hex in `X-Signature`), dedup on the
  webhook event `id`, no auth middleware.
- **UI**: `https://sms.lab.gn.al` — behind Authentik forward-auth at traefik-lab
  (`infra-admins`). List / LIKE search / sender + date filters / pagination /
  detail page / phone last-seen status.
- **Deployed by** [`cn-root-docker`](https://github.com/GonzaloAlvarez/cn-root-docker)
  as `sms-archive` (+ `sms-backup` nightly online SQLite backup, + `sms-offsite`
  weekly offen tarball → S3 + WebDAV). This repo is cloned as a sibling
  (`/opt/cn-sms-service` on the VPS) and built by compose (`build.context: ../cn-sms-service`).

## Design decisions

- Python 3.12 + FastAPI + stdlib `sqlite3` + Jinja2. One uvicorn worker (single
  writer process; WAL lets browser reads run alongside).
- Webhook status contract: 204 stored **and** 204 duplicate; 401 bad HMAC; 403
  wrong device; 400 malformed; 413 oversized; **500 on SQLite failure** so
  SMSGate keeps retrying (~2 days) instead of dropping the message.
- No timestamp-window check: SMSGate retries don't guarantee fresh timestamps;
  the HMAC + unique event id is the protection.
- Logs never contain SMS bodies, raw JSON, keys, or full metadata — only
  `event_id event_type device_id result status duration_ms`.
- `/metrics` (Prometheus) exposes counts/timestamps only.
- Container runs read-only as uid 10001 (`sms`), `cap_drop: ALL`; the only
  writable paths are `/data` (bind mount) and tmpfs `/tmp`.

## Configuration (env)

| Var | Default | Purpose |
|---|---|---|
| `SMS_DB_PATH` | `/data/sms.db` | SQLite file |
| `SMS_BACKUP_DIR` | `/data/backups` | online-backup output dir |
| `SMS_WEBHOOK_SIGNING_KEY` | *(empty = reject all)* | SMSGate signing key |
| `SMS_ALLOWED_DEVICE_ID` | *(empty = accept any + log loudly)* | pin after first ping |
| `SMS_UI_HOST` / `SMS_WEBHOOK_HOST` | *(empty = no enforcement)* | host pinning, defense-in-depth |
| `SMS_BIND_HOST` / `SMS_BIND_PORT` | `127.0.0.1` / `8092` | listener |
| `SMS_MAX_BODY_BYTES` | `65536` | webhook body cap (413 above) |

## Local dev

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest                       # unit + integration tests
docker compose -f compose.local.yml up -d --build   # hardened smoke on :18092
curl -s http://127.0.0.1:18092/healthz
docker compose -f compose.local.yml down
```

## Backups

`python -m app.backup --once` writes a WAL-safe online copy via
`sqlite3.Connection.backup()` to `$SMS_BACKUP_DIR/sms-<UTC>.db` and prunes to 7.
The `sms-backup` compose service runs `--loop --at 03:15` (UTC, daily);
`sms-offsite` (offen) ships the backups dir weekly to S3 + raidnas WebDAV.
Never `cp` the live DB.

## Phone-side setup

The phone itself (watchdog, metrics, the ssh tunnel that keeps it reachable when
Tailscale is down, VNC upkeep, the ways in and the repairs) has its own runbook:
[phone/README.md](phone/README.md). What follows is only the SMSGate part.

SMSGate app in Local Server mode; webhook signing key = `SMS_WEBHOOK_SIGNING_KEY`;
register `sms:received`, `system:ping`, `app:started` → the ingest URL (see
cn-root-docker README / homelab docs for the Termux registration one-liners).
