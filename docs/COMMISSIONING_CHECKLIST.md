# SpecAC-HT v3.0-rc2: commissioning checklist (print me)

Section numbers refer to `docs/DEPLOY_AND_TEST.md`. Tick each box, and write values on the lines provided.
- **⚠** means empty chambers or a test rig only.
- **STOP** means do not continue until the issue is resolved.

| Date | Operator | Pi hostname | Backup folder (A3) |
|---|---|---|---|
| | | | |

## A. Preparation (old app in charge)

- [ ] A1: All Lights label ______. Scheduler label ______. Fan box ___ %, fans turning yes / no. Photos of every page taken. Protocol values recorded.
- [ ] A2: `~/Documents/pre-upgrade-settings.json` exported and copied off the Pi.
- [ ] A3: old commit `git rev-parse HEAD` = ____________. Backup made of the app, the autostart, the data folder and the crontab.
- [ ] A4: `pgrep -af led_control_gui` shows exactly one process. Other autostarts noted: ________.
- [ ] A5: next transition at ______, at least 90 min away.

## B. Install from Git

- [ ] B1: `git clone --branch v3.0-rc2 https://github.com/Ajwaldsouza/SpecAC-HT.git ~/SpecAC-HT-candidate`
- [ ] B2: `git describe --tags --exact-match` = `v3.0-rc2`. HEAD = ____________, the same as `git ls-remote origin 'refs/tags/v3.0-rc2^{}'` and the published hash. `git status --short` is empty.
- [ ] B3: `diff -s` reports firmware (`main.py`, `pca9685.py`) and mapping identical to `~/SpecAC-HT`. SHA-256 of `main.py` starts `e89f8eb0`. **Do not reflash.**
- [ ] B4: prints `python 3.11.x pyserial 3.5 tk 8.6`. `dialout` is listed.

## C. Preflight

- [ ] C1: `timedatectl`: local time within 1 min, zone ______, `NTPSynchronized` = `yes`. **STOP if not `yes`** for unattended plans.
- [ ] C4: `env | grep '^SPECAC_'` prints nothing. `python3 tools/preflight.py; echo $?` gives exit **0**.
  - Exit 1: fix the identity or the mapping.
  - Exit 2: saved state or an OFF marker (see H6). **STOP.**
- [ ] Physical chamber labels match the mapping (spot check of serial numbers against labels).

## D. Software tests (in `~/SpecAC-HT-candidate`)

- [ ] D1: `compile OK`, `shell OK`, `deploy/*.sh` executable.
- [ ] D2: `python3 -B -m unittest discover -s host/tests` gives **Ran 189 … OK**.
- [ ] D3: `python3 -B tools/regression.py --long` gives **65/65 checks passed.** (desktop, 15–25 min)
- [ ] D4: `python3 -B tools/mutation_check.py` gives **53/53 detected** (20–40 min).
- [ ] D5: legacy report on your export: exit 0. Every warning resolved on paper.
- [ ] D6: simulator rehearsal done (optional).

## E. Migration (operator present)

- [ ] C1 and C4 repeated just now: `yes` and exit 0.
- [ ] E1: old app closed. `pgrep -af led_control_gui` prints nothing.
- [ ] E2: candidate started. "Found 16 board(s)". All panels "(not set)". `CMD` count unchanged. No chamber changed.
- [ ] E2: every panel shows a fan reading within 30 s. Chambers showing 0 rpm while they should turn: ________.
- [ ] E3: OFF re-held if needed (16/16). Scheduler restarted if needed. No `CMD` from the scheduler.
- [ ] E4: old export imported. Panels blue. No `CMD`.
- [ ] E5: corrections typed and every panel reviewed. **Apply All**: one `SETALL … OK` per chamber.
- [ ] E6: OFF released only if the protocol needs light. Meter check done.
- [ ] E7: protocol fan speed ___ % applied. Panels show N or N−1 % with rpm above 0.
- [ ] E8: `settings.json` checked. `post-upgrade-settings.json` exported and copied off the Pi.

## F. Hardware commissioning

| Test | Scope | Pass | Initials |
|---|---|---|---|
| F1 Pending edits send nothing | none | ☐ | |
| F2 Six channels × 16 chambers, meter | 1 chamber at a time ⚠ | ☐ | |
| F3 Apply versus Apply All (all or nothing) | ALL ⚠ | ☐ | |
| F4 All Lights OFF: 16/16, meter-dark, dark after restart | ALL ⚠ | ☐ | |
| F5 OFF with one board unplugged: 15/16, then dark on return | ALL ⚠ | ☐ | |
| F6 Unmapped spare board reported, never commanded | none | ☐ | |
| F7 Fans 100 / 50 / protocol, tach on all 16, restart from stop | ALL ⚠ | ☐ | |
| F8 Fan control during an LED driver fault | rig only | ☐ / n.a. | |
| F9 Unplug 40 s and quick reseat: values back within 35 s. Port changed: yes / no | 1 chamber | ☐ | |
| F10 Hub power cycle: all green within 70 s | ALL ⚠ | ☐ | |
| F11 Board reset button: recovered within 70 s | 1 chamber | ☐ | |
| F12 Partial spectrum flagged, full retry | rig only | ☐ / n.a. | |
| F13 Wrapped window: OFF at T+3, ON at T+5. Scheduler restart sends nothing | 1 chamber ⚠ | ☐ | |
| F14 NTP off: gate, escalation, Verify clock No/Yes, step while running (1 cmd) and stopped (0) | ALL ⚠ | ☐ | |
| F15 Cold boot without network, then sync. Sync took ___ min | ALL ⚠ | ☐ | |
| F16 `kill -9` and restart: no change, all green, file valid | ALL | ☐ | |
| F17 Reboot and autostart, one process, second copy refused | ALL | ☐ | |
| F18 Damaged `settings.json`: `.bad-` copy kept, nothing sent | ALL ⚠ | ☐ | |
| F19 Read-only data folder: Apply refused, OFF still sent, recovers in 30 s | ALL ⚠ | ☐ | |
| F20 LED supply power cycle: light returned yes / no | 1 chamber | ☐ / n.a. | |
| F21 Status LEDs visible to plants: yes / no (cover them if yes) | none | ☐ | |

## G. Go / no-go

- [ ] **Supervised hardware testing:** B2, B3, C1, C4, D2 and D3 pass, operator present.
- [ ] **Live experiment, supervised:** every F test passes, F4 is 16/16 and dark, every tach works, no open alerts.
- [ ] **Unattended:** F15 synchronises automatically, F17 passes, the 72 h soak passes, and the residual risks are accepted in writing.

## Soak log (Part G2)

| Day | ON transition: time / meter | OFF transition: time / meter | Fans OK | Unexpected `CMD` | Alerts / errors | NTP `yes` | Initials |
|---|---|---|---|---|---|---|---|
| 1 | | | | | | | |
| 2 | | | | | | | |
| 3 | | | | | | | |

**Restart the soak after:**
- any unexplained command, a late or missed transition, or an out-of-tolerance reading;
- any alert;
- any crash;
- any change to code, mapping, cabling or configuration.

## Rollback (H8)

- [ ] Candidate closed. `pgrep` prints nothing.
- [ ] Candidate autostart moved into the backup folder. The old autostart is restored if there was one.
- [ ] Old app started from `~/SpecAC-HT`, and `git rev-parse HEAD` matches A3.
- [ ] Levels, windows, En, All Lights and fan re-entered from the A1 record. Meter check done. Next transition observed.
- [ ] `settings.json` and the OFF marker left in place for the next attempt.
