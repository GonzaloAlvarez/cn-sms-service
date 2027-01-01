# The SMS phone

The phone that runs SMSGate for this archive: a OnePlus 7T (HD1905, Android 12, not rooted) in Spain, on Wi-Fi and a charger, tailnet node `oneplus-7t` (`100.64.0.33`). This directory is everything that runs on it besides the apps: a watchdog, a metrics exporter, an ssh tunnel to the VPS and a few helpers, all inside Termux.

Why it exists: on 2026-10-08 a Play Store update of Tailscale stopped the app, nothing restarted the VPN, and the phone was off the tailnet for 68 days because nobody could reach it to tap "connect".

## Health checks

```sh
phone-status                         # on the phone: services, supervision, last watchdog results, last events
phone-supervise status               # runsvdir, a runsv per service, nothing left without a parent; exit 0 = healthy
sv status cn-phone-watchdog cn-phone-exporter cn-phone-tunnel sshd      # with SVDIR=$PREFIX/var/service
curl -s http://100.64.0.33:9108/healthz                                  # exporter, from the tailnet
```

| What | Where |
|---|---|
| Dashboard | `https://grafana.lab.gn.al/d/phone` (Phone) |
| Alerts | group `cn-phone` in `cn-root-docker/tailnet/prometheus/alerts.yml` |
| Watchdog events | Loki `{stack="cn-phone"}`; on the phone `~/.local/state/cn-phone/events.log` |
| Service logs | `$PREFIX/var/log/sv/<service>/current` |
| Supervision log | `~/.local/state/cn-phone/supervise.log` (every start of the tree and what it stopped first) |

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

Helpers on PATH: `phone-status`, `phone-supervise`, `phone-adb` (adb to the phone's own adbd on `127.0.0.1:5555`), `phone-adb-rearm`, `phone-vnc status|start|stop|restart`, `phone-ui` (wake, tap, key, screenshot).

### Supervision

runit restarts a service that dies; nothing restarts runit. OxygenOS's process cleaner (Athena, `com.oplus.athena`) kills, besides cached apps, Termux child processes whose parent is gone (`o-kill(71)` in `logcat -b events`). It was caught once, on 2026-12-18 at 02:10 phone time after a day in which nobody had touched the phone; the following night, half an hour after the screen had been used, it did not run at that time, and what decides when it runs is not known. termux-services starts `runsvdir` as a daemon, so it is the first to go; the `runsv` processes it leaves behind follow at the cleaner's next run. The services survive both and look healthy, but the next one that dies stays dead. That is how the tunnel stayed down on 2026-12-18, with sshd, the exporter and the watchdog one cleaner run away from the same end.

`phone-supervise` therefore starts `runsvdir` in the foreground and stays its parent, and it is itself a task of the Termux app, so nothing in the tree is re-parented to init. Once the new `runsvdir` runs it stops what an old tree left without a parent (a new `runsv` cannot take the lock of an old one, a new sshd cannot bind the port of an old one); ssh sessions are not touched, only the listener is replaced. If sshd has not settled under runit after 40 seconds it starts a plain `sshd`, so that a door exists.

| Runs `phone-supervise ensure` | When |
|---|---|
| Termux:Boot, `~/.termux/boot/00-services` (after the wake lock; falls back to termux-services' own start) | after a reboot |
| Android's JobScheduler, job 9108 of Termux:API (`termux-job-scheduler -p` lists it) | once in every 15-minute period (two runs are at most 30 minutes apart), in any watchdog mode, even when every Termux process but the app is gone |
| the watchdog (`phone-supervise request`) | at the second failed check, in `enforce` mode |
| `setup.sh` | on every run that finds the tree unhealthy |

From a terminal or an ssh session `phone-supervise ensure` hands over to the Termux app (`request`) instead of starting the tree itself, where it would hang off that session. Opening Termux still runs termux-services' own start; it does nothing while the tree is up, because `phone-supervise` keeps `$PREFIX/var/run/service-daemon.pid` current.

### The watchdog

Mode is in `~/.config/cn-phone/mode`: `observe` (default: it logs what it would do and runs nothing) or `enforce`. Switch with `phone/setup.sh --mode enforce`; the watchdog reads the mode on every loop, so nothing is restarted. This phone has been in `enforce` since 2026-12-30, after twelve days in `observe` in which the only thing it proposed was launching SMSGate during a network outage.

| Target | Down when | Repair, in order |
|---|---|---|
| Tailscale | no interface holds `100.64.0.33` (the interface is `tun0`, `tun1`, … : Android renames it on every start) | after 2 min the `CONNECT_VPN` broadcast to Tailscale; after 5 min Tailscale's `AutomationActivity`; then again after 15, 30, 60 min |
| droidVNC-NG | three failed requests for its web page, two minutes apart | start it through its intent interface (`phone-vnc start`) |
| VNC input | its accessibility service is switched off | switch it on again (adb only) |
| SMSGate | three failed `/health` checks | launch the app (adb only) |
| adb | not armed | `phone-adb-rearm` every 5 minutes |
| Supervision | `phone-supervise status` fails at two checks in a row | `phone-supervise request`, then again after 5, 15, 30, 60 min |

It never toggles Wi-Fi, force-stops an app or reboots: Wi-Fi is the only data path, a force-stopped app loses its accessibility service, and a failed reboot needs a person. When the ladder is exhausted the alert on the VPS is the next step. A failed ping to the VPS alone triggers nothing; it can be the VPS.

### Settings made by hand on the phone (once, over adb)

| Setting | Why |
|---|---|
| Always-on VPN = Tailscale (Settings → VPN → Tailscale ⓘ), "Block connections" off | Android restarts the VPN after an update of the app and at boot |
| Battery optimisation exemption for Termux, Termux:API, Termux:Boot, droidVNC-NG (`dumpsys deviceidle whitelist +<package>`) | Android's own Doze leaves them alone |
| App info → Battery usage → **Allow background activity** and **Allow auto launch** (OxygenOS's own switches, UI only) for droidVNC-NG, Termux, Termux:Boot, SMSGate and Tailscale | OxygenOS freezes a background app about 30 s after the screen turns off (a frozen droidVNC-NG accepts connections and never answers, which is what "VNC does not connect" looked like), and it does not start an app at boot without auto launch. On 2026-12-16 droidVNC-NG had neither, Termux:Boot had neither and Termux had no auto launch; SMSGate and Tailscale already had both |
| `device_config put activity_manager max_phantom_processes 2147483647` (with sync disabled) | Android 12 kills Termux's child processes otherwise |
| droidVNC-NG: Start on Boot on; Intent API access key = the content of `~/.config/cn-phone/vnc-access-key` | VNC returns after a reboot and can be restarted without a tap |
| Termux:Boot and Termux:API installed from F-Droid, same source as Termux | boot start; battery and Wi-Fi readings without adb; the supervision job |
| SMSGate: Settings → Ping → Interval 300 s, then Home → Stop service, Start service (the running service keeps the old interval) | the heartbeat behind `SmsPhoneSilent` (two hours); it was 20 s until 2026-12-19, and every ping costs the queue worker a run |

## Install and update

```sh
# first time, in Termux (the repo is public; the phone needs no credentials)
pkg install git && git clone https://github.com/GonzaloAlvarez/cn-sms-service ~/cn-sms-service
~/cn-sms-service/phone/setup.sh                              # installs; new services stay disabled
~/cn-sms-service/phone/setup.sh --enable tunnel,exporter,watchdog

# later
git -C ~/cn-sms-service pull && ~/cn-sms-service/phone/setup.sh --restart
```

`setup.sh` is idempotent. When the supervision tree is not healthy it has the Termux app start it, and it schedules the 15-minute job if that is missing, so the update command above is also the recovery after the tree was lost. It generates the tunnel key on the phone (`~/.config/cn-phone/tunnel_key`, never leaves it); the public half goes into `cn-root-docker/phone-tunnel/sshd/authorized_keys`, then `sudo phone-tunnel/sshd/install.sh` on the VPS.

Changes on the VPS side (`cn-root-docker`): the `phonetunnel` sshd account, `tailnet-peer-exporter`, Prometheus jobs `phone` and `tailnet-peers`, the alert group, two ACL rules (`tag:infra → oneplus7t:9108`, `oneplus7t → tag:infra:3100`) and `phone.json`, which `phone/grafana/build-dashboard.py` generates.

## Repairs

**Tailscale is down** (alert `PhoneOffTailnet`). Wait five minutes for the watchdog if it is enforcing. Otherwise go in through the second door and run, as the Termux user, no adb needed:

```sh
am broadcast -n com.tailscale.ipn/.IPNReceiver -a com.tailscale.ipn.CONNECT_VPN
```

The session drops when the VPN comes up; reconnect over the tailnet. If the broadcast does nothing, with adb armed: `phone-adb shell am start -n com.tailscale.ipn/.AutomationActivity -a com.tailscale.ipn.CONNECT_VPN`, or look at the screen (`phone-ui wake; phone-ui shot s.png`).

**VNC does not answer.** `phone-vnc status`, then `phone-vnc restart`. If the port accepts connections and nothing comes back, the app is frozen: `phone-adb shell 'grep freezer /proc/$(pidof net.christianbeier.droidvnc_ng)/cgroup'` shows `/frozen`, and `phone-ui wake` thaws it at once. The lasting fix is the "Allow background activity" switch in the table above; check that it is still on.

**adb is not armed** (after every reboot). In VNC: Settings → System settings → Developer options → Wireless debugging: on. The watchdog re-arms adb within five minutes; by hand `phone-adb-rearm`. Pairing is not needed again.

**Supervision is lost** (alert `PhoneSupervisionLost`, `phone_service_up{service="supervisor"}` 0). `phone-supervise status` names what is missing; `phone-supervise ensure` restores it and `~/.local/state/cn-phone/supervise.log` says what it did. The job does the same within 30 minutes, so the alert (45 minutes) means that did not work: `termux-job-scheduler -p` must list job 9108 (`setup.sh` schedules it), and `logcat -d -b events | grep o-kill` shows what the cleaner killed, if it ran within the last few hours (the buffer holds no more).

**sshd is gone.** It is supervised, so the supervision tree is gone and sshd died after it. Open Termux on the phone (VNC), which starts termux-services' own daemon, then run `phone-supervise ensure` over ssh.

**The tunnel does not come up.** `sv status cn-phone-tunnel` first: `runsv not running` is lost supervision (above), not the tunnel. Otherwise `tail $PREFIX/var/log/sv/cn-phone-tunnel/current`. A refused key means the VPS side changed: `sudo phone-tunnel/sshd/install.sh --check` there.

**Webhooks arrive in a burst every five hours** (`SmsPhoneSilent` fires and resolves on that rhythm; `docker logs cloudnet-sms-archive-1` on the VPS shows some 900 `system:ping` within two minutes, then nothing). SMSGate 1.70.0 sends every webhook from one queue worker, and the worker ends each run by deleting the queue rows that are older than seven days in a single statement. After a long outage there are more of them than SQLite accepts bind variables: `logcat` has `SQLiteLog: (1) too many SQL variables in "DELETE FROM webhook_queue WHERE id IN (?,?,…` and `WM-WorkerWrapper: Worker result RETRY for Work [ … WebhookQueueProcessorWorker ]`. Android then reschedules the worker five hours later (WorkManager's longest backoff) and a new event does not start it sooner, so a real SMS waits for the next run too. The 68 days off the tailnet in 2026 are the source: three pings a minute, every one failed for good, some 290,000 rows by arithmetic (the table itself cannot be read). Prompt delivery stopped on 2026-12-16 at 22:55 phone time, which by the app's source is when the worker first got as far as its clean-up again. The rows are in the app's private database, which only root or a wipe of the app's data reaches, and no release up to 1.80.2 changes the clean-up. From 1.71.1 on a new event replaces the waiting worker, which brings delivery back without curing the clean-up.

That is what was done on 2026-12-19: SMSGate was upgraded in place to 1.79.7 (below) and pings arrive within two seconds again. The clean-up still fails after every run (the two `logcat` lines above remain, 7 to 15 seconds of work each time), which is why the ping interval went from 20 to 300 seconds. The failing clean-up was not harmless: from that day SMSGate's data grew by 5.2 GiB a day until the phone was full on 2026-12-31 ("Storage is filling", below). The app's data was wiped on 2027-01-01, which removed the old rows, and the clean-up has not failed since. Should a long outage fill the queue again, the cure is a release that deletes in batches, or the same wipe followed by setting the app up again: local server and its credentials, the webhook signing key (`SMS_WEBHOOK_SIGNING_KEY` in Kauket's `vps.cn_root_docker_env`), the three webhooks, the ping interval and the SMS permission. The device ID is stored, so it survives an upgrade; after a wipe, 1.79.1 and later derive a new, shorter one, and `SMS_ALLOWED_DEVICE_ID` on the VPS has to follow it.

**Storage is filling** (alerts `PhoneStorageFilling`, `PhoneStorageLow`). `df -h /data`, then `phone-adb shell dumpsys diskstats` for the size of every app (its lists `Package Names` and `App Data Sizes` line up) and `phone-adb shell 'du -sm /sdcard/*'` for shared storage; Termux itself is about 350 MB.

On 2026-12-31 the phone reached 0 bytes free. SMSGate's data had grown by 5.2 GiB a day since the upgrade to 1.79.7 on 2026-12-19, to 66 GB. It is in the app's private directory, which only root can read, so what it consisted of is an inference: the queue clean-up that failed after every run (above) is what changed that day, and the app keeps its own log in the same place for 30 days (`logs.lifetime_days`). With no space left SMSGate could not open its database (`SQLITE_IOERR_SHMSIZE` in `logcat -b crash`) and crashed every hour or two; the watchdog died at every write of its state file and runit restarted it, and in `enforce` it still relaunched SMSGate each time. Nothing watched storage until the two alerts above, and the failing clean-up had been called harmless here.

What was done on 2027-01-01, in this order:

1. Two OnePlus update packages from 2023 in `/sdcard/.Ota` (7.7 GiB, versions already installed) deleted with `phone-adb shell rm`: room for the watchdog and SMSGate at once.
2. Watchdog to `observe` (`setup.sh --mode observe`) for the work on the screen: its SMSGate repair opens the app and presses HOME three seconds later, which dismisses whatever dialog is open.
3. SMSGate's data cleared on the screen, because `pm clear` is refused for the shell user on this ROM (`CLEAR_APP_USER_DATA`): `phone-adb shell am start -a android.settings.APPLICATION_DETAILS_SETTINGS -d package:me.capcom.smsgateway`, Storage usage, Clear data, OK. The OxygenOS switches (background activity, auto launch) and the battery exemption survive it; the runtime permissions, every setting, the webhooks and the queue do not.
4. In the app, with `phone-ui shot` and `phone-ui tap` (the screen turns off after a minute: `phone-ui wake` before each step): Settings, Local Server, Password, typed by `phone-adb shell input text` from `~/.config/cn-phone/smsgate-api-password`, a file generated on the phone. Then Home: Local server on, Start on boot on, Start service, Allow twice (phone, SMS).
5. Through the local API, from Termux (`curl -u "sms:$(cat ~/.config/cn-phone/smsgate-api-password)" http://127.0.0.1:8080/…`): `PATCH /settings` with `webhooks.signing_key` and `ping.interval_seconds` 300, then `POST /webhooks` for `sms:received`, `system:ping` and `app:started`, all to `https://smsgw.lab.gn.al/v1/webhooks/smsgate`. The key is the value of `SMS_WEBHOOK_SIGNING_KEY`, piped from Kauket on the operator's Mac into a file on the phone that is removed after the call; `GET /settings` does not return it.
6. Stop service and Start service on the Home tab, which arms the ping schedule.
7. The device ID is a new one after a wipe (`GET /device`): `SMS_ALLOWED_DEVICE_ID` in Kauket's `vps.cn_root_docker_env` and in `/opt/cloudnet/.env`, then `docker compose up -d --no-deps sms-archive` on the VPS.
8. Watchdog back to `enforce`.

Proof that it worked: `app:started` and `system:ping` with `status=204` in `docker logs cloudnet-sms-archive-1`, no `too many SQL variables` in `logcat` after a run, 73 GiB free. No SMS had arrived during the outage (`phone-adb shell content query --uri content://sms/inbox --projection date --where "date>…"` lists dates only).

**Upgrading SMSGate.** It is not a Play Store app: download `app-release.apk` of the release from GitHub in Termux, compare `sha256sum` with the digest GitHub shows for the asset, then `phone-adb install -r app-release.apk`. The command waits while Play Protect shows "Harmful app blocked" on the screen; `phone-ui wake; phone-ui shot`, then "More details" and "Install anyway". Settings, webhooks and the device ID are kept and the app starts again by itself (an `app:started` webhook arrives). There is no way back to an older version without wiping the app's data. Read the release notes first: 1.80.0 carries its author's warning not to use it in local-server mode.

## Termux upgrades

Termux is a rolling distribution: a package installed long after the last full upgrade can need newer libraries than the phone has. Upgrade everything together, detached, and test the new sshd before replacing the running one; `~/phone-setup/upgrade.sh` on the phone is the script used on 2026-12-15 (openssh 10.4 → 10.6, openssl 3 → 4). Never update Termux or its companion apps from the Play Store: the installed ones are the F-Droid builds and the two do not mix.

## Tests

```sh
.venv/bin/pytest phone/tests        # parsers against captured outputs, the ladder as a table, exporter, Loki spool
phone/test                          # smoke test in termux/termux-docker with Android replaced by fakes (needs Docker);
                                    # it also kills the supervision tree the way the cleaner does and has phone-supervise restore it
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
| 2026-12-18 | `setup.sh` on the phone after the cleaner had killed the tree (every service still running, without a parent) | the Termux app started the tree, the six leftovers were stopped, sshd, exporter, watchdog and tunnel were back under runit within five seconds; the ssh session that ran it stayed up; `ssh phone-oob` worked again |
| 2026-12-18 | Drill: `kill -9` of `runsvdir` and every `runsv`, nobody connected | the watchdog reported it at its second check (observe mode, so it only said what it would do); job 9108 restored the tree 14 minutes later |
| 2026-12-19 | SMSGate 1.70.0 → 1.79.7 in place, Play Protect answered with "Install anyway" | settings, webhooks and device ID kept; the app restarted by itself; pings reached the archive within two seconds instead of once in five hours |
| 2026-12-19 | Ping interval 300 s, service stopped and started in the app | the next ping arrived 300 s after the start |
| 2026-12-22 | A Play Store update of Tailscale (to 1.106.7) with Always-on VPN set: the event behind the 68 days | the watchdog saw the VPN down at one check and up at the next, 60 s later; Android restarted it and no repair was needed |
| 2026-12-26 | 42 minutes without a network path, 02:10 to 02:52 phone time (the VPS could neither ping nor scrape the phone; `PhoneOffTailnet` fired and cleared) | the VPN interface kept its address, so nothing was proposed for Tailscale; SMSGate's `/health` failed meanwhile and the watchdog proposed `smsgate_start` three times (observe mode); everything came back by itself. What cut the network is not known |
| 2026-12-30 | Watchdog switched to `enforce` (`setup.sh --mode enforce` through the second door) | `mode: now enforce` in the events at the next loop, `phone_watchdog_enforcing` 1, `PhoneWatchdogObserveOnly` resolved |
| 2026-12-30 | Drill in `enforce`: `phone-vnc stop` | down at the third failed check (5 min 16 s after the stop), `vnc_start` ran at once with result ok, up at the following check two minutes later; the accessibility service stayed on |
| 2026-12-30 | Drill in `enforce`: `DISCONNECT_VPN` broadcast through the second door | Always-on VPN does not undo a disconnect asked of the app: the VPN stayed down until the watchdog sent `CONNECT_VPN` at two minutes (result ok); up was logged 180 s after down. The second door answered throughout |
| 2026-12-31 | Storage at 0 bytes (SMSGate's data at 66 GB), watchdog in `enforce` | the watchdog died at each write of its state and runit restarted it; between two deaths it relaunched SMSGate (`smsgate_start`, result ok), which ran until its database could not grow; `PhoneWatchdogStale` and `SmsPhoneSilent` fired, and no alert had watched storage |
| 2027-01-01 | SMSGate's data cleared on the settings screen, the app set up again over adb and its local API | 73 GiB free; `app:started` and `system:ping` accepted by the archive under the new device ID as soon as the service started; the OxygenOS switches and the battery exemption were still set |

Not yet verified: a reboot (Termux:Boot, which now starts the tree through `phone-supervise`, Always-on VPN and droidVNC-NG's start on boot; the OxygenOS auto-launch switches they need are set); a run of the cleaner against the new tree (the tree has run with the same processes since 2026-12-18, but whether the cleaner ran in that time is not known); and, in `enforce` mode, every repair other than the two drilled above and the launch of SMSGate, which ran for real on 2026-12-31: switching the accessibility service back on, re-arming adb, restoring supervision, Tailscale's second step (`AutomationActivity`), and a Tailscale that was force-stopped or reinstalled.

## Deliberate deviations from the homelab conventions

- No Compose stack, sidecar, Consul registration or `resiliency.yml`: it is an unrooted phone. runit under Termux, `phone-supervise` with its Android job, and Termux:Boot stand in for them.
- The phone is an untagged operator device, not `tag:svc`, so its monitoring needs its own two ACL rules.
- No backup: nothing here is state except the tunnel key, the VNC access key and the password of SMSGate's local API (`~/.config/cn-phone/smsgate-api-password`), all regenerable (`setup.sh`, the app's panel, SMSGate's Local Server settings).
- No secrets in Kauket: those three are generated on the phone and stay there.

## Known limits

- adb on `127.0.0.1:5555` does not survive a reboot (the shell user cannot make it persistent). One switch in the UI brings it back.
- The phone has no mobile-data fallback: both SIMs have voice and SMS only. If its Wi-Fi goes, nothing reaches it.
- `phone-ui dump` (uiautomator) fails on this phone with "could not get idle state"; use `phone-ui shot`.
- OxygenOS's "Allow background activity" and "Allow auto launch" exist only in its settings UI; they cannot be read or set through adb, so after an app reinstall they have to be set again by hand (screenshots and taps).
- adbd listens on port 5555 on the phone's Wi-Fi as well as on loopback. It accepts authorised keys only.
- `pm clear` is refused for the shell user on this ROM (`CLEAR_APP_USER_DATA`), and `pm grant` threw as well when it was tried: app data is cleared and permissions are granted on the screen.
- The watchdog does not survive a full disk by itself: it exits when it cannot write its state file and depends on runit to start it again.
- The adb server in Termux is a daemon, so the cleaner kills it whenever it runs. The next `phone-adb` call starts it again; nothing needs it in between.
- What the cleaner picks is inferred from the kills of 2026-12-18 (every process it killed had init as its parent, every survivor had not). The job and the alert do not depend on that being the whole rule.
