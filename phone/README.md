# The SMS phone

The phone that runs SMSGate for this archive: a OnePlus 7T (HD1905, Android 12, not rooted) in Spain, on Wi-Fi and a charger, tailnet node `oneplus-7t` (`100.64.0.33`). This directory is everything that runs on it besides the apps: a watchdog, a metrics exporter, an ssh tunnel to the VPS and a few helpers, all inside Termux.

Why it exists: on 2026-10-08 a Play Store update of Tailscale stopped the app, nothing restarted the VPN, and the phone was off the tailnet for 68 days because nobody could reach it to tap "connect".

## Health checks

```sh
phone-status                         # on the phone: services, last watchdog results, last events
sv status cn-phone-watchdog cn-phone-exporter cn-phone-tunnel sshd      # with SVDIR=$PREFIX/var/service
curl -s http://100.64.0.33:9108/healthz                                  # exporter, from the tailnet
```

| What | Where |
|---|---|
| Dashboard | `https://grafana.lab.gn.al/d/phone` (Phone) |
| Alerts | group `cn-phone` in `cn-root-docker/tailnet/prometheus/alerts.yml` |
| Watchdog events | Loki `{stack="cn-phone"}`; on the phone `~/.local/state/cn-phone/events.log` |
| Service logs | `$PREFIX/var/log/sv/<service>/current` |

## Ways in

| Path | Command | Works when |
|---|---|---|
| Tailnet | `ssh phone` on klaus (= `ssh -i ~/.ssh/oneplus7t -p 8022 x@100.64.0.33`; any user name) | Tailscale is up on the phone |
| Second door | `ssh phone-oob` on klaus (= the same key to `127.0.0.1` with `ProxyCommand ssh -W 127.0.0.1:28022 gonzalo@hs.gn.al` and `HostKeyAlias [100.64.0.33]:8022`) | the phone has internet, with or without Tailscale |
| VNC | `http://100.64.0.33:5800/vnc.html?autoconnect=true&host=100.64.0.33&port=5900` or a VNC client on `:5900` | Tailscale and droidVNC-NG are up |
| Screen over adb | `phone/client/phone-screen` on klaus (scrcpy) | ssh works and adb is armed |

Only klaus holds the key the phone accepts (`~/.ssh/oneplus7t`); its `~/.ssh/config` has the hosts `phone` and `phone-oob`, and `~/bin/phone-screen` is `phone/client/phone-screen` (scrcpy 5.1 from Homebrew; klaus's adb key is accepted on the phone). The work Mac reaches the tailnet through `cn-socksnode` and hops through klaus.

The second door is `cn-phone-tunnel`: an outbound `ssh -N -R 127.0.0.1:28022:127.0.0.1:8022 phonetunnel@hs.gn.al`. The account on the VPS can do nothing else (`cn-root-docker/phone-tunnel/`). Every change of VPN state on the phone resets all its connections, the tunnel included; it is back about 35 seconds later, so wait that long before trying the door after Tailscale went down or came up.

## What runs on the phone

| Service (runit, `$PREFIX/var/service`) | Does |
|---|---|
| `sshd` | Termux's sshd on 8022, restarted by runit if it dies |
| `cn-phone-watchdog` | every minute: is the tailnet address present, do SMSGate, droidVNC-NG, sshd and the tunnel answer, is adb armed; repairs what it may (below); writes events |
| `cn-phone-exporter` | Prometheus metrics on `100.64.0.33:9108` (tailnet address only) |
| `cn-phone-tunnel` | the second door |

Termux:Boot runs `~/.termux/boot/00-services` after a reboot (wake lock, then the services). Opening Termux starts them as well.

Helpers on PATH: `phone-status`, `phone-adb` (adb to the phone's own adbd on `127.0.0.1:5555`), `phone-adb-rearm`, `phone-vnc status|start|stop|restart`, `phone-ui` (wake, tap, key, screenshot).

### The watchdog

Mode is in `~/.config/cn-phone/mode`: `observe` (default: it logs what it would do and runs nothing) or `enforce`. Switch with `phone/setup.sh --mode enforce`.

| Target | Down when | Repair, in order |
|---|---|---|
| Tailscale | no interface holds `100.64.0.33` (the interface is `tun0`, `tun1`, … : Android renames it on every start) | after 2 min the `CONNECT_VPN` broadcast to Tailscale; after 5 min Tailscale's `AutomationActivity`; then again after 15, 30, 60 min |
| droidVNC-NG | three failed requests for its web page, two minutes apart | start it through its intent interface (`phone-vnc start`) |
| VNC input | its accessibility service is switched off | switch it on again (adb only) |
| SMSGate | three failed `/health` checks | launch the app (adb only) |
| adb | not armed | `phone-adb-rearm` every 5 minutes |

It never toggles Wi-Fi, force-stops an app or reboots: Wi-Fi is the only data path, a force-stopped app loses its accessibility service, and a failed reboot needs a person. When the ladder is exhausted the alert on the VPS is the next step. A failed ping to the VPS alone triggers nothing; it can be the VPS.

### Settings made by hand on the phone (once, over adb)

| Setting | Why |
|---|---|
| Always-on VPN = Tailscale (Settings → VPN → Tailscale ⓘ), "Block connections" off | Android restarts the VPN after an update of the app and at boot |
| Battery optimisation exemption for Termux, Termux:API, Termux:Boot, droidVNC-NG (`dumpsys deviceidle whitelist +<package>`) | Android's own Doze leaves them alone |
| App info → Battery usage → **Allow background activity** and **Allow auto launch** (OxygenOS's own switches, UI only) for droidVNC-NG, Termux, Termux:Boot, SMSGate and Tailscale | OxygenOS freezes a background app about 30 s after the screen turns off (a frozen droidVNC-NG accepts connections and never answers, which is what "VNC does not connect" looked like), and it does not start an app at boot without auto launch. On 2026-12-16 droidVNC-NG had neither, Termux:Boot had neither and Termux had no auto launch; SMSGate and Tailscale already had both |
| `device_config put activity_manager max_phantom_processes 2147483647` (with sync disabled) | Android 12 kills Termux's child processes otherwise |
| droidVNC-NG: Start on Boot on; Intent API access key = the content of `~/.config/cn-phone/vnc-access-key` | VNC returns after a reboot and can be restarted without a tap |
| Termux:Boot and Termux:API installed from F-Droid, same source as Termux | boot start; battery and Wi-Fi readings without adb |

## Install and update

```sh
# first time, in Termux (the repo is public; the phone needs no credentials)
pkg install git && git clone https://github.com/GonzaloAlvarez/cn-sms-service ~/cn-sms-service
~/cn-sms-service/phone/setup.sh                              # installs; new services stay disabled
~/cn-sms-service/phone/setup.sh --enable tunnel,exporter,watchdog

# later
git -C ~/cn-sms-service pull && ~/cn-sms-service/phone/setup.sh --restart
```

`setup.sh` is idempotent. It generates the tunnel key on the phone (`~/.config/cn-phone/tunnel_key`, never leaves it); the public half goes into `cn-root-docker/phone-tunnel/sshd/authorized_keys`, then `sudo phone-tunnel/sshd/install.sh` on the VPS.

Changes on the VPS side (`cn-root-docker`): the `phonetunnel` sshd account, `tailnet-peer-exporter`, Prometheus jobs `phone` and `tailnet-peers`, the alert group, two ACL rules (`tag:infra → oneplus7t:9108`, `oneplus7t → tag:infra:3100`) and `phone.json`, which `phone/grafana/build-dashboard.py` generates.

## Repairs

**Tailscale is down** (alert `PhoneOffTailnet`). Wait five minutes for the watchdog if it is enforcing. Otherwise go in through the second door and run, as the Termux user, no adb needed:

```sh
am broadcast -n com.tailscale.ipn/.IPNReceiver -a com.tailscale.ipn.CONNECT_VPN
```

The session drops when the VPN comes up; reconnect over the tailnet. If the broadcast does nothing, with adb armed: `phone-adb shell am start -n com.tailscale.ipn/.AutomationActivity -a com.tailscale.ipn.CONNECT_VPN`, or look at the screen (`phone-ui wake; phone-ui shot s.png`).

**VNC does not answer.** `phone-vnc status`, then `phone-vnc restart`. If the port accepts connections and nothing comes back, the app is frozen: `phone-adb shell 'grep freezer /proc/$(pidof net.christianbeier.droidvnc_ng)/cgroup'` shows `/frozen`, and `phone-ui wake` thaws it at once. The lasting fix is the "Allow background activity" switch in the table above; check that it is still on.

**adb is not armed** (after every reboot). In VNC: Settings → System settings → Developer options → Wireless debugging: on. The watchdog re-arms adb within five minutes; by hand `phone-adb-rearm`. Pairing is not needed again.

**sshd is gone.** It is supervised, so this means the service daemon is not running: open Termux on the phone (VNC), which starts it.

**The tunnel does not come up.** `tail $PREFIX/var/log/sv/cn-phone-tunnel/current`. A refused key means the VPS side changed: `sudo phone-tunnel/sshd/install.sh --check` there.

## Termux upgrades

Termux is a rolling distribution: a package installed long after the last full upgrade can need newer libraries than the phone has. Upgrade everything together, detached, and test the new sshd before replacing the running one; `~/phone-setup/upgrade.sh` on the phone is the script used on 2026-12-15 (openssh 10.4 → 10.6, openssl 3 → 4). Never update Termux or its companion apps from the Play Store: the installed ones are the F-Droid builds and the two do not mix.

## Tests

```sh
.venv/bin/pytest phone/tests        # parsers against captured outputs, the ladder as a table, exporter, Loki spool
phone/test                          # smoke test in termux/termux-docker with Android replaced by fakes (needs Docker)
```

Android itself cannot be tested off the device. What was exercised on the real phone is listed below.

## Verified on the phone

| Date | What | Result |
|---|---|---|
| 2026-12-15 | Second door with Tailscale deliberately disconnected | login through the VPS worked; tunnel back 30 s after each VPN change |
| 2026-12-15 | `CONNECT_VPN` broadcast as the Termux user, no adb | VPN up within seconds |
| 2026-12-15 | `phone-vnc stop` / `start` through the intent interface; wrong key | stops and starts without a dialog; wrong key refused |
| 2026-12-15 | Always-on VPN set through the settings screen | `always_on_vpn_app=com.tailscale.ipn`, lockdown 0 |
| 2026-12-16 | droidVNC-NG with the screen off, before and after "Allow background activity" | before: frozen 30 s after screen-off (`freezer:/frozen`), requests queue unanswered; after: still serving after 4 minutes of screen-off |
| 2026-12-15 | adb from klaus through an ssh forward (the path scrcpy uses) | accepted after the one-time dialog; the scrcpy window itself was not looked at |

Not yet verified: a reboot (Termux:Boot, Always-on VPN and droidVNC-NG's start on boot; the OxygenOS auto-launch switches they need are set), an update of Tailscale with Always-on VPN set, and the watchdog in `enforce` mode.

## Deliberate deviations from the homelab conventions

- No Compose stack, sidecar, Consul registration or `resiliency.yml`: it is an unrooted phone. runit under Termux and Termux:Boot stand in for them.
- The phone is an untagged operator device, not `tag:svc`, so its monitoring needs its own two ACL rules.
- No backup: nothing here is state except the tunnel key and the VNC access key, both regenerable (`setup.sh`, the app's panel).
- No secrets in Kauket: the two keys are generated on the phone and stay there.

## Known limits

- adb on `127.0.0.1:5555` does not survive a reboot (the shell user cannot make it persistent). One switch in the UI brings it back.
- The phone has no mobile-data fallback: both SIMs have voice and SMS only. If its Wi-Fi goes, nothing reaches it.
- `phone-ui dump` (uiautomator) fails on this phone with "could not get idle state"; use `phone-ui shot`.
- OxygenOS's "Allow background activity" and "Allow auto launch" exist only in its settings UI; they cannot be read or set through adb, so after an app reinstall they have to be set again by hand (screenshots and taps).
- adbd listens on port 5555 on the phone's Wi-Fi as well as on loopback. It accepts authorised keys only.
