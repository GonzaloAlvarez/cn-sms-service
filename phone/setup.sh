#!/data/data/com.termux/files/usr/bin/bash
# cn-sms-service/phone/setup.sh — install or refresh the phone-side tooling in Termux.
# Idempotent: run it again after every `git pull`.
#
#   phone/setup.sh                              install/refresh; new services stay disabled
#   phone/setup.sh --enable tunnel,exporter     enable services (watchdog | exporter | tunnel)
#   phone/setup.sh --disable watchdog           disable services
#   phone/setup.sh --mode enforce               let the watchdog repair (default: observe)
#   phone/setup.sh --restart                    restart the enabled services (after a git pull)
#
# What it installs:
#   * Termux packages it needs and that are missing (it never upgrades the rest)
#   * helpers on PATH: phone-adb, phone-adb-rearm, phone-vnc, phone-ui, phone-status, phone-supervise
#   * runit services cn-phone-watchdog, cn-phone-exporter, cn-phone-tunnel
#   * ~/.termux/boot/00-services for Termux:Boot
#   * the supervision tree itself when it is gone (phone-supervise), and the
#     15-minute Android job that brings it back later
#   * ~/.config/cn-phone: mode, the tunnel key (generated here, never leaves the
#     phone) and the pinned host key of the VPS
# It does not change any Android setting; those steps are in README.md.
set -euo pipefail

[ -n "${TERMUX_VERSION:-}" ] || { echo "setup.sh runs inside Termux only" >&2; exit 1; }
HERE=$(cd "$(dirname "$0")" && pwd)
export SVDIR="$PREFIX/var/service"
CONF="$HOME/.config/cn-phone"
STATE="$HOME/.local/state/cn-phone"
SERVICES="cn-phone-watchdog cn-phone-exporter cn-phone-tunnel"
PACKAGES="python termux-api termux-services android-tools nmap openssh curl"
JOB_ID=9108

ENABLE="" DISABLE="" MODE="" RESTART=0
while [ $# -gt 0 ]; do
  case "$1" in
    --enable) ENABLE="${2//,/ }"; shift 2 ;;
    --disable) DISABLE="${2//,/ }"; shift 2 ;;
    --mode) MODE="$2"; shift 2 ;;
    --restart) RESTART=1; shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
case "$MODE" in ""|observe|enforce) ;; *) echo "--mode takes observe or enforce" >&2; exit 2 ;; esac
log() { printf '[cn-phone] %s\n' "$*"; }

# 1. packages -------------------------------------------------------------------------
missing=""
for p in $PACKAGES; do dpkg -s "$p" >/dev/null 2>&1 || missing="$missing $p"; done
if [ -n "$missing" ]; then
  log "installing:$missing"
  # No recommended packages: python would otherwise bring pip, clang and tk along.
  # Termux is a rolling distribution, so a package installed long after the last
  # full upgrade can need newer libraries than the phone has: see README.md
  # ("Termux upgrades") before installing on an old package index.
  apt-get update -q
  # shellcheck disable=SC2086
  apt-get install -y --no-install-recommends $missing
fi

# 2. configuration and state ----------------------------------------------------------
mkdir -p "$CONF" "$STATE" "$HOME/.termux/boot"
chmod 700 "$CONF"
[ -f "$CONF/mode" ] || echo observe > "$CONF/mode"
[ -n "$MODE" ] && echo "$MODE" > "$CONF/mode"
[ -f "$CONF/rearm-exclude" ] || printf '46888\n47888\n' > "$CONF/rearm-exclude"
install -m 600 "$HERE/tunnel_known_hosts" "$CONF/tunnel_known_hosts"
if [ ! -f "$CONF/tunnel_key" ]; then
  ssh-keygen -q -t ed25519 -N '' -C "client=oneplus-7t" -f "$CONF/tunnel_key"
  log "generated the tunnel key (register $CONF/tunnel_key.pub on the VPS)"
fi

# 3. helpers and boot script ----------------------------------------------------------
for f in "$HERE"/bin/*; do ln -sf "$f" "$PREFIX/bin/$(basename "$f")"; done
install -m 700 "$HERE/boot/00-services" "$HOME/.termux/boot/00-services"

# 4. runit services -------------------------------------------------------------------
for s in $SERVICES; do
  d="$SVDIR/$s"
  fresh=0; [ -d "$d" ] || fresh=1
  mkdir -p "$d/log"
  [ "$fresh" = 1 ] && touch "$d/down"          # a new service waits for --enable
  sed "s|__PHONE_DIR__|$HERE|g" "$HERE/services/$s/run" > "$d/run.new"
  chmod 700 "$d/run.new"
  changed=0
  cmp -s "$d/run.new" "$d/run" 2>/dev/null || changed=1
  mv "$d/run.new" "$d/run"
  if [ -f "$HERE/services/$s/finish" ]; then install -m 700 "$HERE/services/$s/finish" "$d/finish"; fi
  ln -sf "$PREFIX/share/termux-services/svlogger" "$d/log/run"
  if [ "$changed" = 1 ] && [ "$fresh" = 0 ] && [ ! -f "$d/down" ]; then
    log "$s: run script changed, restarting"
    sv restart "$s" >/dev/null 2>&1 || true
  fi
done

# 5. supervision ----------------------------------------------------------------------
# Without runsvdir and a runsv per service nothing below can start, stop or restart
# anything, and a service that dies stays dead. The Termux app starts the tree as one
# of its own tasks (see bin/phone-supervise); this is also the recovery after
# OxygenOS's cleaner has killed it.
if ! phone-supervise status >/dev/null 2>&1; then
  log "supervision is not healthy:"
  phone-supervise status 2>&1 | sed 's/^/[cn-phone]   /' || true
  if phone-supervise request; then
    log "asked the Termux app to start it; waiting"
    for _ in $(seq 1 45); do sleep 2; phone-supervise status >/dev/null 2>&1 && break; done
  fi
  if phone-supervise status >/dev/null 2>&1; then log "supervision restored"
  else log "WARNING: supervision is still not healthy (phone-supervise status; open Termux, or reboot)"; fi
fi
# The same check every 15 minutes, from Android's JobScheduler through Termux:API:
# it runs even when every Termux process but the app itself is gone.
if command -v termux-job-scheduler >/dev/null 2>&1; then
  if pending=$(timeout 15 termux-job-scheduler -p 2>/dev/null); then
    case "$pending" in
      *"$HERE/bin/phone-supervise"*) ;;
      *) if timeout 30 termux-job-scheduler --job-id "$JOB_ID" --script "$HERE/bin/phone-supervise" \
              --period-ms 900000 --persisted true --network none --battery-not-low false >/dev/null 2>&1
         then log "scheduled the supervision job (every 15 minutes, job $JOB_ID)"
         else log "WARNING: could not schedule the supervision job"; fi ;;
    esac
  else
    log "WARNING: Termux:API does not answer; the supervision job is not scheduled"
  fi
fi

wait_supervised() {  # runsvdir picks a new directory up within a few seconds
  for _ in 1 2 3 4 5 6 7 8 9 10 11 12; do [ -e "$SVDIR/$1/supervise/ok" ] && return 0; sleep 1; done
  return 1
}
short() { case "$1" in cn-phone-*) echo "$1" ;; *) echo "cn-phone-$1" ;; esac; }
for s in $DISABLE; do
  s=$(short "$s"); [ -d "$SVDIR/$s" ] || { echo "no such service: $s" >&2; exit 2; }
  touch "$SVDIR/$s/down"; sv down "$s" >/dev/null 2>&1 || true; log "$s disabled"
done
for s in $ENABLE; do
  s=$(short "$s"); [ -d "$SVDIR/$s" ] || { echo "no such service: $s" >&2; exit 2; }
  rm -f "$SVDIR/$s/down"
  if wait_supervised "$s"; then sv up "$s" >/dev/null 2>&1 || true; log "$s enabled"
  else log "$s enabled; it starts when the service daemon runs (open Termux, or after a reboot)"; fi
done

if [ "$RESTART" = 1 ]; then
  for s in $SERVICES; do
    [ -f "$SVDIR/$s/down" ] && continue
    [ "$s" = cn-phone-tunnel ] && continue     # a shell script only: restarting it would just drop the tunnel
    sv restart "$s" >/dev/null 2>&1 || true; log "$s restarted"
  done
fi

# 6. report ---------------------------------------------------------------------------
log "mode: $(cat "$CONF/mode")"
log "supervision: $(phone-supervise status 2>&1 | head -1)"
for s in $SERVICES; do
  if [ -f "$SVDIR/$s/down" ]; then log "$s: disabled"; else log "$s: $(sv status "$s" 2>&1 | cut -d';' -f1)"; fi
done
log "tunnel public key: $(cat "$CONF/tunnel_key.pub")"
