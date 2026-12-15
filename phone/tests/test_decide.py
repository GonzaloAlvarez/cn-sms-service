"""The watchdog ladder as a table: what is due, when, and what is never done."""

from cnphone.decide import POLICY, Action, decide, due_at, new_state

HEALTHY = {"tun0_up": True, "vnc_ok": True, "vnc_accessibility": True, "smsgate_ok": True, "adb_armed": True}


def run(timeline, state=None):
    """timeline: [(now, overrides)]. Returns [(now, [action names], [event kinds])]."""
    state = state if state is not None else new_state()
    out = []
    for now, overrides in timeline:
        actions, events = decide(dict(HEALTHY, **overrides), state, now)
        out.append((now, [a.name for a in actions], [(e.target, e.kind) for e in events]))
    return out


def test_healthy_phone_does_nothing():
    for _, actions, events in run([(t, {}) for t in range(0, 3600, 60)]):
        assert actions == [] and events == []


def test_tailscale_ladder_timing():
    down = {"tun0_up": False}
    result = run([(t, down) for t in range(0, 1300, 60)])
    fired = [(now, a) for now, actions, _ in result for a in actions]
    assert fired == [(120, "broadcast_connect"), (300, "activity_connect"), (1200, "broadcast_connect")]
    assert result[0][2] == [("tailscale", "down")]


def test_tailscale_backoff_is_bounded():
    policy = POLICY["tailscale"]
    assert [due_at(policy, n) for n in range(7)] == [120, 300, 1200, 3000, 6600, 10200, 13800]


def test_recovery_resets_the_ladder_and_logs_it():
    state = new_state()
    run([(0, {"tun0_up": False}), (120, {"tun0_up": False})], state)
    back = run([(180, {})], state)
    assert back[0][1] == [] and back[0][2] == [("tailscale", "up")]
    again = run([(1000, {"tun0_up": False}), (1120, {"tun0_up": False})], state)
    assert again[1][1] == ["broadcast_connect"], "a new outage starts at the first rung"


def test_failed_ping_alone_never_triggers_a_repair():
    # the ping result is not an input of decide() at all: only the interface is
    for _, actions, _ in run([(t, {"tailnet_ping_ok": False}) for t in range(0, 7200, 60)]):
        assert actions == []


def test_vnc_needs_three_failed_checks_and_unchecked_rounds_do_not_count():
    result = run([
        (0, {"vnc_ok": False}), (60, {"vnc_ok": None}), (120, {"vnc_ok": False}),
        (180, {"vnc_ok": None}), (240, {"vnc_ok": False}), (300, {"vnc_ok": None}),
    ])
    assert [a for _, a, _ in result] == [[], [], [], [], ["vnc_start"], []]


def test_vnc_retries_with_backoff():
    result = run([(t, {"vnc_ok": False}) for t in range(0, 3000, 60)])
    fired = [now for now, actions, _ in result if "vnc_start" in actions]
    assert fired == [120, 720, 2520]


def test_repairs_that_need_adb_wait_for_it_without_burning_attempts():
    state = new_state()
    no_adb = {"smsgate_ok": False, "adb_armed": False}
    result = run([(t, no_adb) for t in range(0, 600, 60)], state)
    assert all("smsgate_start" not in actions for _, actions, _ in result)
    blocked = [e for _, _, events in result for e in events if e == ("smsgate", "blocked")]
    assert len(blocked) == 1, "said once, not every minute"
    armed = run([(600, {"smsgate_ok": False})], state)
    assert armed[0][1] == ["smsgate_start"]


def test_accessibility_repair_is_adb_only():
    assert POLICY["vnc_input"]["needs_adb"] is True
    unknown = run([(t, {"vnc_accessibility": None}) for t in range(0, 600, 60)])
    assert all(a == [] for _, a, _ in unknown), "unknown is not broken"
    off = run([(0, {"vnc_accessibility": False})])
    assert off[0][1] == ["vnc_enable_accessibility"]


def test_adb_rearm_every_five_minutes():
    result = run([(t, {"adb_armed": False}) for t in range(0, 1000, 60)])
    fired = [now for now, actions, _ in result if "adb_rearm" in actions]
    assert fired == [60, 360, 660, 960]


def test_nothing_destructive_exists_in_the_policy():
    names = {a for p in POLICY.values() for a in p["ladder"]}
    assert names == {"broadcast_connect", "activity_connect", "vnc_start",
                     "vnc_enable_accessibility", "smsgate_start", "adb_rearm"}
    for bad in ("wifi", "reboot", "force", "stop", "clear", "kill"):
        assert not any(bad in n for n in names)


def test_state_survives_a_restart():
    import json
    state = new_state()
    run([(0, {"tun0_up": False})], state)
    state = json.loads(json.dumps(state))
    result = run([(120, {"tun0_up": False})], state)
    assert result[0][1] == ["broadcast_connect"]
    assert Action("tailscale", "broadcast_connect").target == "tailscale"
