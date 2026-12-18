"""The watchdog's decision logic, kept free of I/O so it can be tested as a table.

`decide(obs, state, now)` looks at one round of observations, updates `state`
(a plain dict that the caller persists) and returns the repairs that are due
and the transitions worth logging. It never runs anything.

What is deliberately absent: toggling Wi-Fi, force-stopping an app, rebooting.
Wi-Fi is the phone's only data path, a force-stopped app loses its
accessibility service, and the boot path is not something to bet on. When the
ladder is exhausted the answer is an alert, raised on the VPS side.
"""

from collections import namedtuple

Action = namedtuple("Action", "target name")
Event = namedtuple("Event", "target kind detail")

# at:     seconds after the target went down at which the first attempts fire
# retry:  gaps between later attempts; the last gap repeats (bounded backoff)
# ladder: action per attempt, cycling
# fails:  consecutive failed checks before the target counts as down
POLICY = {
    # Down means no interface holds the tailnet address. A failed ping alone can be the VPS.
    "tailscale": {"at": (120, 300), "retry": (900, 1800, 3600),
                  "ladder": ("broadcast_connect", "activity_connect"), "fails": 1, "needs_adb": False},
    "vnc": {"at": (0,), "retry": (600, 1800, 3600),
            "ladder": ("vnc_start",), "fails": 3, "needs_adb": False},
    "vnc_input": {"at": (0,), "retry": (600, 1800, 3600),
                  "ladder": ("vnc_enable_accessibility",), "fails": 1, "needs_adb": True},
    "smsgate": {"at": (0,), "retry": (600, 1800, 3600),
                "ladder": ("smsgate_start",), "fails": 3, "needs_adb": True},
    "adb": {"at": (60,), "retry": (300,),
            "ladder": ("adb_rearm",), "fails": 1, "needs_adb": False},
    # runit's own processes are gone (OxygenOS's cleaner kills them once they are
    # re-parented to init). The services still run, so this is the only target the
    # watchdog can lose while it works itself. Two checks: a runsv being replaced
    # is briefly absent.
    "supervisor": {"at": (0,), "retry": (300, 900, 1800, 3600),
                   "ladder": ("supervise",), "fails": 2, "needs_adb": False},
}

# observation key -> target. A value of None means "not checked this round".
HEALTH_KEYS = {
    "tailscale": "vpn_up",
    "vnc": "vnc_ok",
    "vnc_input": "vnc_accessibility",
    "smsgate": "smsgate_ok",
    "adb": "adb_armed",
    "supervisor": "supervisor_ok",
}


def new_state():
    return {"targets": {}}


def due_at(policy, attempt):
    """Seconds after `down_since` at which attempt number `attempt` (0-based) is due."""
    at, retry = policy["at"], policy["retry"]
    if attempt < len(at):
        return at[attempt]
    when = at[-1]
    for i in range(attempt - len(at) + 1):
        when += retry[min(i, len(retry) - 1)]
    return when


def decide(obs, state, now):
    actions, events = [], []
    targets = state.setdefault("targets", {})
    adb_armed = bool(obs.get("adb_armed"))
    for name, policy in POLICY.items():
        t = targets.setdefault(name, {"fails": 0, "down_since": None, "attempts": 0, "blocked": False})
        healthy = obs.get(HEALTH_KEYS[name])
        if healthy is None:  # not checked: keep what we knew, but still act if it is down
            pass
        elif healthy:
            if t["down_since"] is not None:
                events.append(Event(name, "up", "after %ds, %d repair attempt(s)" % (now - t["down_since"], t["attempts"])))
            t.update(fails=0, down_since=None, attempts=0, blocked=False)
        else:
            t["fails"] += 1
            if t["down_since"] is None and t["fails"] >= policy["fails"]:
                t["down_since"] = now
                events.append(Event(name, "down", "%d failed check(s)" % t["fails"]))
        if t["down_since"] is None:
            continue
        if now - t["down_since"] < due_at(policy, t["attempts"]):
            continue
        if policy["needs_adb"] and not adb_armed:
            if not t["blocked"]:
                t["blocked"] = True
                events.append(Event(name, "blocked", "repair needs adb, which is not armed"))
            continue
        t["blocked"] = False
        action = policy["ladder"][t["attempts"] % len(policy["ladder"])]
        t["attempts"] += 1
        actions.append(Action(name, action))
    return actions, events
