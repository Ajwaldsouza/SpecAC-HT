# Deploying and commissioning SpecAC-HT v3.0-rc1 on the Raspberry Pi

This guide installs release candidate **v3.0-rc1** of the host software next to the existing installation (v2.0). It then tests the candidate in software, migrates the configuration and commissions it on the 16 chambers.

**What this release is:**
- It has been verified in software against simulated boards. See `docs/RELEASE_CHANGELOG.md`.
- It is **not yet hardware-validated**. Part F is that validation.
- The board firmware and the chamber mapping are unchanged from v2.0. **Do not reflash any board.**

**Safety rules for the whole procedure:**

1. **Use empty chambers or a separate test rig for every test marked ⚠.** Those tests can change lighting, ventilation or schedule control in one chamber or across the whole installation. A dark period in one chamber does not isolate a test that affects all of them.
2. **Never run two controllers at once.** The old app stays in charge until E1. After that, only the candidate runs.
3. **Stop and investigate** any of these:
   - a save warning or a clock warning;
   - an unknown or duplicate USB identity;
   - an unexpected `CMD` line in the log;
   - a failed LED write;
   - a fan that does not turn.

   Record the chamber and the time, keep the logs, and check the real outputs before going on. Part H explains recovery.
4. A serial acknowledgement shows that a board accepted a value. **Only a meter or your eyes confirm light, darkness or airflow.**

**Time needed:**

| Activity | Duration |
|---|---|
| Preparation and software tests (A–D) | about 1.5 h, mostly waiting for tests on the Pi |
| Migration (E) | about 30 min, with an operator present |
| Hardware commissioning (F) | half a day on empty chambers |
| Soak (G) | 72 h |

**Where to type commands:** in a terminal on the Pi desktop. Most commands also work over SSH. D2, D5, Part E and anything involving the app window need the desktop.

**Paths used in this guide:**

| Path | What it is |
|---|---|
| `~/SpecAC-HT` | The existing (old) installation. If yours is elsewhere, find it with `find ~ -maxdepth 4 -name led_control_gui.py`. |
| `~/SpecAC-HT-candidate` | The new release, cloned separately |
| `~/Documents/SpecAC-HT/` | The data folder for settings and logs, shared by every version that writes one |

A printable checklist for working at the Pi is in `docs/COMMISSIONING_CHECKLIST.md`.

---

## Part A. Preparation and backup (the old app stays in charge)

Nothing in Part A touches the boards.

### A1. Record what the old app shows

Before you close anything, record:

- [ ] **All Lights button label.** "All Lights ON" means the old app is *holding every chamber dark*. "All Lights OFF" means normal running.
- [ ] **Scheduler button label.** "Stop Scheduler" means the scheduler is running.
- [ ] **Fans:** whether they are turning, and the number in the fan box. The box is only a hint: the old app showed 50 after a restart, and it kept typed values whether or not they were applied.
- [ ] **Every chamber:** a phone photo of each page of the old app (Prev / Next).
- [ ] **For each chamber, from the experiment protocol:** the six intensities, the On/Off times and En state of each channel, and the next transition. Store this with the photos. It is your rollback record.

### A2. Export the current configuration

1. In the old app, press **Export** and save as `~/Documents/pre-upgrade-settings.json`.
2. Copy that file off the Pi (USB stick or `scp`).

**Works if:** the app shows "Settings exported to …", and this lists a file of several KB:

```bash
ls -l ~/Documents/pre-upgrade-settings.json
```

> **What an old export does and does not contain:**
> - **Intensities:** what was *on screen*, including values typed but never applied. After a restart of the old app they are all 0, whatever the chambers really run.
> - **Schedules:** what the old scheduler used.
> - **Per-chamber `fan` entries:** only the last fan command of that session. They are not reliable.
>
> Part E2 checks the export against reality before anything is sent.

### A3. Record the old installation, back it up and back up the autostart

```bash
cd ~/SpecAC-HT
git status --short            # local edits, if any
git rev-parse HEAD            # write this down (expected for v2.0: ea6ef60...)
git describe --tags --always  # for example v2.0
backup=$(mktemp -d "$HOME/specac-before-XXXXXXXX")
cp -Rp "$HOME/SpecAC-HT" "$backup/"
cp -Rp "$HOME/.config/autostart" "$backup/autostart" 2>/dev/null
cp -Rp "$HOME/Documents/SpecAC-HT" "$backup/data" 2>/dev/null
crontab -l > "$backup/crontab.txt" 2>/dev/null
printf 'Backup folder: %s\n' "$backup"
ls -la "$backup"
```

**Works if:** the backup lists a `SpecAC-HT` folder that contains `host/` and `microcontroller/microcontroller_serial.txt`. Write the backup path on your checklist. For a non-Git install, skip the three Git commands and record how the old app is started instead.

### A4. Make sure only one controller can start

```bash
pgrep -af led_control_gui
ls ~/.config/autostart/ 2>/dev/null
crontab -l 2>/dev/null | grep -i led_control
grep -rs led_control ~/.config/lxsession ~/.config/labwc ~/.config/wayfire.ini /etc/xdg/autostart
```

**Results:**
- `pgrep` shows exactly the one old app that is running now.
- Note anything else that starts `led_control_gui`.
  - An existing `~/.config/autostart/specac-ht.desktop` will be **replaced** in F17. Your copy is in the A3 backup.
  - Any other autostart (cron, another desktop entry) must be disabled before F17. Keep its original file for rollback.

The candidate's launcher (`deploy/start_specac.sh`) refuses to start while any process with `host/led_control_gui.py` on its command line runs. That includes the old app if it was started the same way. The launcher does **not** guard a copy started from another path.

### A5. Choose the time window

Start Part E with an operator present and no scheduled transition due for at least 90 minutes. Recheck just before E1.

---

## Part B. Install the release from Git (alongside the old installation)

The release goes into its own folder, `~/SpecAC-HT-candidate`. Cloning creates only that folder: nothing in `~/SpecAC-HT` is changed, and the old app can keep running, because Part B touches no board. Deleting `~/SpecAC-HT-candidate` removes the new copy completely.

The two copies are separate programs, except for three things:

| Shared | What it means |
|---|---|
| The data folder `~/Documents/SpecAC-HT/` | The new app keeps its settings and logs there. The old app ignores the new `settings.json` and the OFF marker, so they do not affect it. Preflight (C4) reads this folder |
| The USB serial ports | Only one copy may control the boards. The old app stays in charge until E1. Never run both at once |
| The autostart entry | Do **not** run `deploy/install_autostart.sh` before F17. It replaces `~/.config/autostart/specac-ht.desktop`, so the Pi would boot into the new copy. Until then the Pi keeps booting into the old app |

### B1. Clone the tagged release into a new folder

Git is normally installed on Raspberry Pi OS. If `git --version` fails, run `sudo apt install git`.

```bash
cd "$HOME"
test ! -e SpecAC-HT-candidate || echo "STOP: SpecAC-HT-candidate already exists. Choose another name or move it aside."
git clone --branch v3.0-rc1 https://github.com/Ajwaldsouza/SpecAC-HT.git SpecAC-HT-candidate
```

Git reports `You are in 'detached HEAD' state`. That is expected for a tag.

### B2. Verify that you have exactly the released commit

```bash
cd ~/SpecAC-HT-candidate
git describe --tags --exact-match           # must print: v3.0-rc1
git rev-parse HEAD                          # must print: 931abf74f9ffab1e69f97b775632521c33d82306
git ls-remote origin 'refs/tags/v3.0-rc1^{}' # must print the same hash
git status --short                          # must print nothing
```

**Works if:**
- `describe` prints `v3.0-rc1`;
- the two hashes are identical, and match the commit hash published with the release;
- `status` is empty.

**If not:** delete the folder and clone again. Do not use a plain `git pull` in the old folder: that could leave you on a different revision.

**Then confirm the old installation is untouched:**

```bash
git -C ~/SpecAC-HT status --short             # the same as recorded in A3
git -C ~/SpecAC-HT rev-parse HEAD             # the same as recorded in A3
git -C ~/SpecAC-HT describe --tags --always   # for example v2.0
```

**Alternative: verified archive.** If the Pi cannot reach GitHub:
1. Copy `SpecAC-HT-v3.0-rc1.tar.gz` and its `.sha256` file to `~`.
2. Run:

   ```bash
   cd ~ && sha256sum -c SpecAC-HT-v3.0-rc1.tar.gz.sha256 &&
     test ! -e SpecAC-HT-candidate &&
     tar -xzf SpecAC-HT-v3.0-rc1.tar.gz && ls SpecAC-HT-candidate
   ```

3. Continue only if the result says `OK`.

The archive contains every tracked file of the tagged commit, under the folder name `SpecAC-HT-candidate/`, but without `.git`. Skip the Git commands in B2.

### B3. Check the firmware and mapping without touching a board

The firmware files and the mapping in the release must be identical to those in the old installation. They were flashed onto the boards from there.

```bash
cd ~/SpecAC-HT-candidate
sha256sum microcontroller/main.py microcontroller/pca9685.py microcontroller/microcontroller_serial.txt
diff -s ~/SpecAC-HT/microcontroller/main.py microcontroller/main.py
diff -s ~/SpecAC-HT/microcontroller/pca9685.py microcontroller/pca9685.py
diff -s ~/SpecAC-HT/microcontroller/microcontroller_serial.txt microcontroller/microcontroller_serial.txt
```

**Expected SHA-256 values (unchanged since v2.0):**

```
e89f8eb06fc632deb9d606ff5d7ca5b1224cf2d61f446ec72c8a220e75acee92  microcontroller/main.py
5b4dfa9ad5ccf9e8871a422af0ee54c4e7ff008f0808a6639857ac7b80bdb5cb  microcontroller/pca9685.py
6531d1b5a283cc2b8c73256df67b0629b1dcb831e90ea2e4cb1618a8971081e6  microcontroller/microcontroller_serial.txt
```

**What the results mean:**
- **Works if:** each `diff -s` says the files are identical.
- **If the mapping differs:** your Pi's mapping holds local changes. Keep the **verified** Pi mapping. Copy it over the candidate's file only after checking each chamber's physical label. Never overwrite the Pi mapping with the repository copy without that check.

The running firmware is confirmed indirectly in D5 and E2, when each board answers `FAN_STATUS` with `FAN:<duty>:<pulses>`.

Do **not** connect `mpremote`, Thonny or a REPL to a live board. That stops its program. To read a board's files, use a spare board on the bench only.

### B4. Dependencies and serial-port permission

```bash
sudo apt update
sudo apt install python3-serial python3-tk
python3 -c "import serial, tkinter, sys; print('python', sys.version.split()[0], 'pyserial', serial.VERSION, 'tk', tkinter.TkVersion)"
id -nG | tr ' ' '\n' | grep -x dialout
```

**Works if:**
- it prints something like `python 3.11.2 pyserial 3.5 tk 8.6`;
- it then prints `dialout`.

**Common failures:**
- **`ModuleNotFoundError`:** the apt install failed. Read its error. Do not use `pip install`, which bookworm blocks.
- **No `dialout`:** run `sudo usermod -aG dialout $USER`, then log out and back in before Part D. Do not reboot while the old app is in charge.

---

## Part C. Preflight checks (the old app is still in charge)

### C1. Time, date, time zone and synchronisation

Schedules follow the Pi's local wall clock.

```bash
timedatectl
timedatectl show -p NTPSynchronized --value
```

**Works if:**
- `Local time` agrees with a clock you trust, to within a minute;
- `Time zone` is your zone;
- the second command prints exactly `yes`.

**If something is wrong:**
- **Wrong zone:** `sudo raspi-config nonint do_change_timezone America/Toronto` (use your zone). Then restart any running controller, because a running app keeps the zone it started with.
- **`no` with a working network:** run `timedatectl timesync-status` and check that `systemd-timesyncd` is active (`systemctl status systemd-timesyncd`). Unattended operation requires automatic synchronisation after every boot (G1).

### C2. How the candidate behaves without verified time

On the Pi (Linux), the candidate asks `timedatectl show -p NTPSynchronized --value` every 5 s until the answer is exactly `yes`.

**Until then:**
- **Withheld:** all six light values for every chamber with any schedule enabled. Those boards keep whatever they are running, which may be light past an OFF time.
- **Still working:** unscheduled chambers, fans, monitoring and **All Lights OFF**.
- **Alert:** `Clock unverified. Previous light may persist in chambers 3, 7, …`.
- **Panels:** `Waiting for clock sync · light output unknown`.
- **After 2 minutes:** the alert adds `Check time service or verify manually now`, and the log records `Clock unverified for two minutes. Operator verification required.`

**Manual verification (supervised use only):**
1. Compare the Pi's date, time and zone with an independent clock.
2. If they are correct, press **Verify clock** and answer **Yes** in "Verify clock for this session". Answer **No** if you are unsure.
3. The approval is refused if the clock moves during the dialog ("Clock moved during verification").
4. The approval lasts until the app closes. The log records `Clock verified manually for this session by uid=… at …`.

**What happens on verification:**
- Verification, automatic or manual, sends each scheduled chamber's current window value once, even with the scheduler stopped.
- After that, wall-clock corrections over 5 s re-evaluate schedules **only while the scheduler runs** (log: `Clock changed. Scheduler running=True`). With the scheduler stopped, the outputs stay as they are.
- Automatic evaluations do not resend values a board has already confirmed.

**Limitation:** a missed exposure is not recovered. An unattended Pi that boots without network keeps its scheduled chambers on their flash-restored outputs until someone verifies the clock. A Pi 3 has no battery-backed clock.

### C3. USB identities and the mapping

The candidate controls a board only if all of these hold:
- its USB serial number appears exactly once in the mapping;
- the serial number is unique on USB;
- its device path is unique.

**Other cases:**
- **Unmapped boards** (temporary chamber number 1000 or more, "read-only") receive only the read-only `FAN_STATUS` check, never a command that changes an output. That includes All Lights OFF.
- **Duplicates or missing serials:** every device involved is excluded. The alert reads `USB devices excluded. Duplicate USB identity or port: …` or `Missing or invalid USB serial on …`. The other boards keep working.
- **An invalid or incomplete mapping file** makes **every** board read-only and raises an alert. Lines must be exactly `N:SERIAL` for chambers 1–16. Comments are allowed only on their own lines, starting with `#`. There must be no byte-order mark.

### C4. Run preflight

Preflight lists USB identities without opening any port. It reads the data folder without writing to it.

```bash
cd ~/SpecAC-HT-candidate
env | grep '^SPECAC_'          # must print nothing
python3 tools/preflight.py
echo "exit $?"
```

| Exit | Meaning | What to do |
|---|---|---|
| `0` | All 16 USB serials match the mapping, there is no extra or ambiguous device, and there is no `settings.json` and no OFF marker | Continue. Still check the chamber labels physically: two swapped labels pass every software check |
| `1` | The mapping or USB inventory is wrong: missing, extra, duplicate, serial-less or unmapped boards, or a bad mapping file. The output says which | Fix the cable, hub or mapping and run preflight again. Do not continue on exit 1 |
| `2` | Saved state exists: a `settings.json` (preflight prints what the app would send), or the OFF marker `settings.json.lights-off` | Read the output. For an OFF marker, follow H6. For an obsolete settings file from an earlier trial, preserve it as shown below |

**Preserving an obsolete settings file:** use this only if no new app is running and there is no OFF marker.

```bash
data="$HOME/Documents/SpecAC-HT"
keep=$(mktemp -d "$HOME/specac-settings-XXXXXXXX")
test ! -e "$data/settings.json.lights-off" &&
  cp -p "$data/settings.json" "$keep/copy.json" &&
  cmp "$data/settings.json" "$keep/copy.json" &&
  mv "$data/settings.json" "$keep/original.json" && echo "kept in $keep"
python3 tools/preflight.py; echo "exit $?"
```

A first migration requires exit 0. Routine restarts of a commissioned system use the saved state and do not need a clean folder.

---

## Part D. Software tests before touching live hardware

Every test in this part uses simulated boards and temporary folders. None of them opens a USB port or writes to `~/Documents/SpecAC-HT`. Expected results are for **exactly v3.0-rc1**.

### D1. Syntax and imports (seconds)

```bash
cd ~/SpecAC-HT-candidate
python3 -m py_compile host/led_control_gui.py tools/*.py host/tests/*.py && echo "compile OK"
sh -n deploy/start_specac.sh && sh -n deploy/install_autostart.sh && echo "shell OK"
ls -l deploy/*.sh    # both must show x permission (-rwxr-xr-x)
```

### D2. Unit and integration tests (under a minute)

```bash
python3 -B -m unittest discover -s host/tests 2>&1 | tail -4
```

**Works if:** the output ends with `Ran 187 tests in …s` and `OK`. A few log lines above that are normal.

**Establishes:** exact command histories against a model of the firmware, for:
- pending edits and Apply / Apply All;
- stale-command suppression and OFF priority;
- OFF persistence, the marker and crash recovery;
- clock gating and manual verification;
- USB isolation;
- settings validation and backups;
- the fan readback rule and stall detection;
- LED driver faults.

### D3. Full GUI regression (15–25 minutes on a Pi 3; desktop needed)

This runs the real app window (hidden) against 16 simulated boards plus one unmapped board. It covers:
- an unverified clock, then a verified one;
- Apply and Apply All;
- All Lights OFF;
- unplugging, rebooting and stalling boards;
- importing an old export;
- `kill -9` and a restart;
- 16 boards plugged in together, at the real 30 s interval.

```bash
python3 -B tools/regression.py --long 2>&1 | tee ~/regression-result.txt | grep -E "PASS|FAIL|checks passed"
```

**Results:**
- **Works if:** every line starts with `PASS` and the last line is `65/65 checks passed.`
- **If a line starts with `FAIL`:** run it once more, because a slow Pi can time out a waiting check. If the same check fails twice, keep `~/regression-result.txt` and stop.
- **`no display name`:** you are on SSH. Use the desktop terminal.

### D4. Fault-injection suite (20–40 minutes on a Pi 3)

```bash
python3 -B tools/mutation_check.py 2>&1 | tee ~/mutation-result.txt | tail -3
```

**What it does:** it reopens 51 protections one at a time, in a temporary copy. The checkout is never changed.

**Works if:** the output ends with `51/51 detected`. Every line starts with `CAUGHT`, followed by the names of the tests that failed for that fault.

**Establishes:** the D2 tests fail when any of these protections is removed. It does **not** establish complete coverage.

### D5. Legacy export check (seconds)

```bash
python3 tools/legacy_report.py host/tests/fixtures/legacy_export_with_unmapped.json --time 12:00 | tail -6
python3 tools/legacy_report.py ~/Documents/pre-upgrade-settings.json | tee ~/Documents/pre-upgrade-report.txt
echo "exit $?"
```

**The fixture:** it prints a `Warnings:` section that names `chamber_1000` and the fan note.

**Your export:** the output shows one block per chamber, then `Warnings:` and `Earliest schedule change: …`. The exit code is `0`.

| Message | Meaning |
|---|---|
| `Import would refuse this file: …` | Make a new export (A2). If that also fails, enter the values by hand in E5 |
| `… is not an old export: it is a current settings file` | The file needs no report. **Do not import a current-format file in E4.** It applies immediately |

### D6. Simulator rehearsal (recommended, 15 minutes; desktop)

**What it covers:** it rehearses Part E against 16 simulated boards with your real export. The simulator always uses a verified clock. D3 is what checks the clock gate.

**Terminal 1** (keep it open):

```bash
cd ~/SpecAC-HT-candidate
python3 tools/fake_board.py --chambers 1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16 --ports-file /tmp/specac_sim_ports.json
```

It prints `Simulating 17 boards`. Type `status` there to see what every simulated board is running.

**Terminal 2:**

```bash
cd ~/SpecAC-HT-candidate
simdir=$(mktemp -d) && SPECAC_SIM_PORTS=/tmp/specac_sim_ports.json SPECAC_DATA_DIR="$simdir" python3 host/led_control_gui.py
```

| Try | Expect |
|---|---|
| Wait 30 s | 16 panels "(not set)", plus one "read-only" panel. Each reads `Not set: board keeps its own values · fan 0% 0 rpm at HH:MM` |
| **All Lights OFF** | `SETALL 0 0 0 0 0 0` to the 16 mapped boards. The alert reads `OFF requested. 16/16 mapped boards acknowledged. Unmapped, excluded: … Verify darkness physically.` |
| **Import** your export | "Load Old Export" lists the chambers. Answer **Yes**: the panels fill in blue with "unapplied changes", and `status` shows nothing changed |
| Tick or untick an **En** | Only its colour changes. Nothing is sent |
| Make one On time incomplete, then **Apply All** | "Nothing applied", naming that chamber. No board changes |
| Fix it, then **Apply All** | One `SETALL 0 0 0 0 0 0` per chamber while OFF is held |
| **All Lights ON** | Each chamber gets its own values. Chambers with no values are listed first |
| Type `40`, then **Apply Fans** | Every mapped fan goes to 40. Panels show `fan 40% … rpm` |
| `stall 3` in Terminal 1 | Within about a minute, panel 3 shows `Fan reads 0 rpm at 40%: check fan or tach`, and an alert appears. `unstall 3` clears it |
| `i2cfail 5 4`, then **Apply** on chamber 5 | Panel 5 shows an LED error and `Spectrum unknown, check all channels`. The alert says `Spectrum may be partial`, and the fan stays controlled. `i2cok 5` gives a complete retry |
| `unplug 4`, then `replug 4` | `Disconnected, checking every 30 s`, then back to green |

**To finish:**
1. Close the app.
2. Type `quit` in Terminal 1.

### What Part D does not establish

- Real USB enumeration and its timing.
- `timedatectl` behaviour on this Pi.
- The real firmware's replies.
- Physical light, spectrum and airflow.
- Tach wiring.
- The PCA9685 after a power loss.
- SD-card behaviour.
- Pi 3 performance over days.

Part F and the soak cover these.

---

## Part E. Configuration migration (operator present throughout)

Repeat C1 and C4 just before E1. Require a synchronised clock and preflight exit 0. Only read-only health checks may run before E3.

### E1. Close the old app

1. Close its window and confirm the quit question.
2. Run:

   ```bash
   pgrep -af led_control_gui    # must print nothing
   ```

The chambers keep their current outputs, because the boards hold them.

### E2. Start the candidate

```bash
cd ~/SpecAC-HT-candidate
python3 host/led_control_gui.py
```

Leave this terminal open, and use a second one for checks.

**Works if:**
- the status bar shows `Scan complete: Found 16 board(s).`;
- every panel title ends in "(not set)" with blank boxes;
- the fan line reads `Fans: not set by this app (each board keeps its own speed)`;
- no light or fan changes in any chamber.

**Confirm that nothing was sent:**

```bash
grep -c "CMD chamber" ~/Documents/SpecAC-HT/logs/specac.log
```

The count is 0 on a fresh install, or unchanged from before.

**Within about 30 s** each panel shows its board's own fan reading, for example `Not set: board keeps its own values · fan 59% 1770 rpm at 10:02`. This reply also confirms that the board runs the expected firmware protocol.

**Fan readback:** a board set to N % reads back N % or N−1 %. 1 % reads as 0 %.

**If any chamber number is 1000 or above, or a USB alert appears:** close the app and fix the mapping or cabling (C3, C4).

### E3. Restore the old app's switches before applying any values

This order makes a crash from here on restart with the old app's switches.

1. **If A1 recorded "All Lights ON"** (the old app was holding the chambers dark): press **All Lights OFF**.
   - **Expected:**
     - the alert `OFF requested. 16/16 mapped boards acknowledged. Verify darkness physically.`;
     - 16 `SETALL 0 0 0 0 0 0 … result=OK` lines in the log;
     - nothing changes visibly.
2. **If A1 recorded the scheduler running:** press **Start Scheduler**.
   - **Expected:** the button reads "Stop Scheduler", and no new `CMD` line appears.

### E4. Load the old export onto the screen

Press **Import** and choose `~/Documents/pre-upgrade-settings.json`.

**Expected:**
- "Load Old Export" lists the same chambers, skipped entries and fan note as D5. Answer **Yes**.
- The panels fill in **blue**, which means shown but not applied.
- The status bar says `Loaded … for checking: press Apply or Apply All to send it (nothing sent yet).`
- No new `CMD` line appears.
- A copy is kept in `~/Documents/SpecAC-HT/imports/`.

> **Legacy versus current settings:**
> - A v2.0 export only fills the screen. It never changes All Lights, the scheduler or the fans, and it ignores per-chamber fan entries.
> - A current-format file (with `"format": 1`) replaces the listed chambers and global switches **immediately** after you confirm.
> - Blank boxes are never 0. A chamber left blank stays "not set" and its board keeps its own values. Type 0 to switch a channel off.

### E5. Correct, review, then Apply All

1. Type the corrections from the D5 printout. Real values go in all-zero chambers, and skipped chambers go into their correct panels. **En** ticks are edits too.
2. Page through all chambers, comparing intensities, On/Off times and En with the protocol.
3. Press **Apply All**.

**Expected:**
- **Panels:** the filled panels turn black, and "(not set)" and "unapplied changes" disappear from their titles.
- **Log:** one `SETALL … result=OK` per applied chamber. While OFF is held, these are all `SETALL 0 0 0 0 0 0`. Otherwise they match the report's "now" column.
- **Health checks:** after the next health check, `OK · LEDs sent HH:MM (not measured) · fan N% R rpm at HH:MM`.
- **"Nothing applied":** nothing was applied, saved or sent anywhere. Fix every listed problem and press **Apply All** again.

### E6. Release All Lights OFF only if the protocol needs light now

Press **All Lights ON**.

**If chambers without values are listed:**
- Answer **No** to keep the chambers dark while you fix them.
- Answering **Yes** releases them: those chambers stay dark until values are applied.

**Expected:**
- one `SETALL` per chamber with values;
- the OFF alert disappears.

Check each chamber with a meter.

### E7. Fans

Type the **protocol** speed and press **Apply Fans**. Type 0 if the fans should be off.
- **Below 30 %:** the app asks first. **Yes** uses 30 %; **No** keeps your value (see F7).
- **Expected:**
  - `Fans: ON at N%`;
  - within 30 s every panel shows N % or N−1 %, with non-zero rpm.

### E8. Check the saved file and make a new backup

```bash
python3 -m json.tool ~/Documents/SpecAC-HT/settings.json | head -20
grep -c '"chamber_' ~/Documents/SpecAC-HT/settings.json
```

**Works if:**
- `"format": 1`;
- `"master_on"` and `"scheduler_running"` match the screen, and `"fan"` matches E7;
- the count equals the number of chambers you applied.

**Then:** press **Export** and save as `~/Documents/post-upgrade-settings.json`. Copy it off the Pi. A current-format export restores everything, including the global switches.

---

## Part F. Controlled hardware commissioning

**Before each test:**
- Record the outputs and schedules.
- Keep `tail -f ~/Documents/SpecAC-HT/logs/specac.log` open in a second terminal.

**After each test:** restore and check against the protocol.

**What the log lines look like:**
- A command line looks like `CMD chamber=N serial=… port=/dev/ttyACMx sent='SETALL …' result=OK time=0.05s`.
- `result=SUPERSEDED` means a newer request replaced the command before it was written, which is normal.
- `result=FAILED` needs attention.

**Scope labels:**
- **[1 chamber]** affects one chamber.
- **[ALL ⚠]** affects every chamber. It needs empty chambers or a test rig.
- **[rig only]** needs a spare board and LED driver.

### F1. Pending edits send nothing [no disturbance]

- **Purpose:** an edit changes nothing until Apply.
- **Start:** a configured chamber.
- **Do:**
  1. Type a different value in one box, and tick or untick one En. Do not press Apply.
  2. Run `grep -c "CMD chamber" ~/Documents/SpecAC-HT/logs/specac.log`, wait 1 minute, and run it again.
- **Expect:**
  - **Screen:** the value is blue and the title says "unapplied changes".
  - **Log and chamber:** no `CMD` line, and no change in the chamber.
- **Pass:** the count is unchanged and the meter reading is unchanged.
- **Fail:** stop. Record the log lines.
- **Restore:** type the original value back. It turns black.

### F2. All six LED channels and intensity, per chamber [1 chamber at a time, empty chamber]

- **Purpose:** each channel reaches the correct physical LEDs at the commanded level.
- **Start:** the scheduler is stopped or the chamber has no En ticks, the PAR or spectral meter is at a fixed position, and All Lights is released.
- **Do:** for each channel in turn (UV, FAR_RED, RED, WHITE, GREEN, BLUE):
  1. set that channel to 50 and the others to 0;
  2. press **Apply**;
  3. measure.

  Then set all six to the protocol values and press **Apply**.
- **Expect:**
  - **Log:** one `SETALL` per Apply, with only that channel non-zero. 50 % is 2047.
  - **Chamber:** only that LED colour is lit.
  - **Panel:** green after the next check.
- **Pass:**
  - The correct colour lights each time and the others are dark.
  - The final reading matches the protocol within your meter tolerance.
- **Fail:** wrong colour means wiring or channel order (see `docs/HARDWARE.md`). Stop for that chamber.
- **Restore:** apply the protocol values.
- **Repeat:** for all 16 chambers. A shortened check (RED only, plus all six at the protocol level) is acceptable for chambers already proven by an earlier trial.

### F3. Individual versus global controls [ALL ⚠ for the Apply All part]

- **Purpose:** Apply affects one chamber. Apply All is all or nothing.
- **Do:**
  1. Change one value in chamber A and press **Apply**. Chamber B must not change.
  2. Change values in two chambers, make one On time incomplete in a third, and press **Apply All**.
  3. Fix the time and press **Apply All** again.
- **Expect:**
  - **Step 1:** one `SETALL` for A.
  - **Step 2:** "Nothing applied" naming the third chamber, with no `CMD` and no saved change.
  - **Step 3:** one `SETALL` for each changed chamber.
- **Pass:** exactly those log lines, and meters unchanged in untouched chambers.
- **Restore:** the protocol values.

### F4. Emergency All Lights OFF and its report [ALL ⚠]

- **Purpose:** OFF reaches every mapped board, is reported honestly, and survives a restart.
- **Start:** all 16 chambers lit at known levels.
- **Do:**
  1. Press **All Lights OFF**.
  2. Walk every chamber with a meter.
  3. Close the app, start it again with `python3 host/led_control_gui.py`, and wait for the scan.
  4. Press **All Lights ON**.
- **Expect:**
  - **Step 1:**
    - alert `OFF requested. 16/16 mapped boards acknowledged. Verify darkness physically.`;
    - 16 `SETALL 0 0 0 0 0 0 … result=OK`;
    - `settings.json` shows `"master_on": false`;
    - no `settings.json.lights-off` remains.
  - **Step 3:**
    - the button still reads "All Lights ON";
    - 16 `SETALL 0 0 0 0 0 0`;
    - every chamber is dark.
  - **Step 4:** each chamber returns to its values. Chambers without values are listed first.
- **Pass:**
  - every chamber is dark by meter within 5 s of the press;
  - the summary shows 16/16;
  - the restart stays dark.
- **Fail:** any chamber lit, or fewer than 16 acknowledgements. Record which. Check that chamber's cable, then repeat.
- **Restore:** All Lights ON, then check the meters.

### F5. OFF with a disconnected board [ALL ⚠]

- **Purpose:** the report lists missing boards, and a board that returns is darkened.
- **Do:**
  1. Unplug chamber X's USB cable.
  2. Wait 40 s.
  3. Press **All Lights OFF**.
  4. Replug X and wait 40 s.
- **Expect:**
  - **Step 3:** `OFF requested. 15/16 mapped boards acknowledged. Disconnected: X.` Panel X reads `Disconnected, checking every 30 s`. **Chamber X stays lit**, because it is powered by its own supply.
  - **Step 4:** within 35 s, the log shows `USB board detected`, then `SETALL 0 0 0 0 0 0 … result=OK` for X. The summary reaches 16/16.
- **Pass:** the counts are as stated, and X is dark by meter after it returns.
- **Restore:** All Lights ON.

### F6. Unmapped and ambiguous devices [no output change on mapped chambers]

- **Purpose:** an unknown board is reported and never commanded.
- **Equipment:** a spare XIAO board running the same firmware, whose serial number is **not** in the mapping.
- **Do:**
  1. Plug the spare board into the hub.
  2. Wait 40 s.
  3. Press **All Lights OFF**, then **All Lights ON**.
  4. Unplug the spare board.
- **Expect:**
  - an alert `USB devices excluded. Unmapped <serial> on /dev/ttyACMx, scan to display`;
  - **during OFF**, the summary lists `Unmapped, excluded: <serial>`;
  - no `CMD` line for that serial;
  - after the board is unplugged, the alert clears within 30 s.
- **Pass:** no command to the spare board, and the mapped chambers behave as in F4.
- **Never test duplicate serial numbers** by cloning firmware IDs. The software isolation of duplicates is covered by D2.

### F7. Fan speed, tachometer and stall detection [ALL ⚠ airflow]

- **Purpose:** every fan follows its command, and every tach works.
- **Do:**
  1. With **Apply Fans**, set in turn 100, 50 and the protocol speed. Wait 60 s at each and read each panel.
  2. Press **Turn Fans OFF**, wait 30 s, then **Turn Fans ON**.
  3. Only if the protocol uses less than 30 %: apply that speed, answer **No** to keep it, then stop and restart the fans as in step 2. Watch each fan for 60 s.
- **Expect:**
  - Each panel reads N % or N−1 % with rpm above 0.
  - OFF reads 0 % and 0 rpm, and the fan stops.
  - A fan driven above 0 that reads 0 rpm twice gives the orange `Fan reads 0 rpm at N%: check fan or tach` and an alert.
- **Pass:**
  - every fan turns at every commanded speed except 0;
  - every panel shows non-zero rpm;
  - no stall alert.
- **Fail:**
  - **A fan that turns but reads 0 rpm:** its tach is not wired. Record the chamber, because stall detection cannot work there. This blocks unattended operation until fixed.
  - **A fan that does not restart below 30 %:** raise the speed.
- **Restore:** the protocol speed.

### F8. Fan operation during an LED driver failure [rig only]

- **Purpose:** an LED driver fault does not stop fan control.
- **Do:** on the spare rig, configure values and a fan speed, then remove the LED driver's power or I²C connection. Then:
  1. press **Apply**;
  2. change the fan speed;
  3. wait 60 s.
- **Expect:**
  - `LED driver error`, with the fan shown separately;
  - `FAN_SET … result=OK`;
  - health checks continue;
  - the fan follows the new speed.
- **Pass:** the fan follows the commands while the LED error is shown.
- **Never** unplug a live I²C cable on an experimental chamber.

### F9. USB disconnection, reconnection and quick reseat [1 chamber, about 1 minute]

- **Purpose:** a board that is replugged or reset gets its values back without Scan.
- **Do:**
  1. Unplug a board for 40 s, then replug it.
  2. Pull and reinsert its cable within 5 s.
- **Expect:**
  - **Step 1:**
    - `Disconnected, checking every 30 s` within 30 s, with no popup;
    - then `USB board detected`, `has not confirmed its settings; resending`, `SETALL` and `FAN_SET` with `result=OK`.
  - **Step 2:** `now listed on /dev/ttyACMx: it was replugged or reset…` or `reconnected: its values will be sent again`, followed by the resend.
- **Pass:**
  - the values are restored within 35 s and confirmed by meter;
  - the panel is green afterwards.
  - Record whether the port name changed.
- **Fail:** no resend within 2 minutes. Keep the log.

### F10. Hub power cycle [ALL ⚠]

- **Do:** switch the USB hub off for 10 s, then back on.
- **Expect:** every panel shows `Disconnected`, then green within 70 s of power returning.
- **Pass:**
  - all 16 are green within 70 s;
  - meters on at least 3 chambers match;
  - every fan shows rpm.
- **Restore:** nothing to restore, unless a chamber failed.

### F11. Board reset and recovery [1 chamber]

- **Do:** press the reset button of one XIAO board.
- **Expect:**
  - the board restores its flash values at boot;
  - within 35 s the app logs a reconnect or a new port, and resends.
- **Pass:**
  - the panel is green within 70 s;
  - the meter matches the applied values.
- **Note:** a reset that brings back the same values on the same port can be invisible to the app. That case is harmless.

### F12. Partial-spectrum failure and recovery [rig only]

- **Purpose:** a failed write is flagged as a possibly partial spectrum and fully retried.
- **Do:** on the spare rig:
  1. interrupt the LED driver's power during an **Apply** that changes all six channels;
  2. restore power;
  3. wait 60 s.
- **Expect:**
  - **Alert:** `Chamber N: LED update failed. Spectrum may be partial. Verify all six channels after recovery.`
  - **Panel:** `Spectrum unknown, check all channels`.
  - **After recovery:** a complete `SETALL` with all six values.
- **Pass:**
  - all six channels are at their values by meter after the retry;
  - the alert stays visible until it is dismissed.
- **Note:** a PCA9685 that lost power may stay asleep until the board is reset (F18).

### F13. Scheduled transitions and overnight windows [1 chamber, empty]

- **Purpose:** transitions happen on the minute and wrapped windows work.
- **Do:** at time T, on one channel of an empty chamber:
  1. set On = T+5 min and Off = T+3 min. This is an overnight-style window that wraps past midnight.
  2. tick **En** and press **Apply**;
  3. press **Start Scheduler**.
- **Expect:**
  - **Step 2:** the channel is lit at once, because T is inside the wrapped window.
  - **At T+3:** a `SETALL` with that channel at 0, stamped within that minute.
  - **At T+5:** a `SETALL` with it lit again.
  - **Shading:** light green inside the window, light red outside it.
- **Pass:**
  - both transitions happen within the minute;
  - the meter agrees;
  - there is no other `CMD` line.
- **Then:** press **Stop Scheduler**, then **Start Scheduler**, inside the lit period. No `SETALL` is sent and the meter is unchanged.
- **Restore:** the protocol schedule, then **Apply**.

### F14. Delayed synchronisation, manual verification and clock steps [ALL ⚠, empty chambers]

- **Purpose:** the clock gate and the clock-step rules on the real Pi.
- **Do:**
  1. Close the app.
  2. Run `sudo timedatectl set-ntp false`.
  3. Start the app with one scheduled chamber whose window is open now.
     - **Expect:** `Clock unverified. Previous light may persist in chambers N.`, and `Waiting for clock sync` on that panel. Unscheduled chambers and fans work.
  4. Wait 2 minutes.
     - **Expect:** the alert escalates.
  5. Press **Verify clock**.
     - First answer **No**: nothing is sent.
     - Then answer **Yes**: one `SETALL` for the scheduled chamber, and `Clock verified manually for this session` in the log.
  6. With the scheduler **running**, run `sudo date -s "+2 minutes"` across a transition.
     - **Expect:** `Clock changed. Scheduler running=True`, and exactly one `SETALL` for the affected chamber.
  7. With the scheduler **stopped**, step the clock again.
     - **Expect:** `Clock changed. Scheduler running=False`, and no `SETALL`.
  8. Run `sudo timedatectl set-ntp true`, then restart the app.
     - **Expect:** `Clock synchronised. Evaluating scheduled chambers.` with no manual step. The approval did not survive the restart.
- **Pass:** every expectation above holds.
- **Restore:**
  - check `timedatectl` (synchronised: yes);
  - check the scheduled chambers by meter;
  - re-apply if needed.

### F15. Cold boot without network [ALL ⚠, empty chambers]

- **Do:**
  1. Unplug the network.
  2. Power-cycle the Pi with autostart installed (after F17).
  3. Observe for 5 minutes.
  4. Reconnect the network.
- **Expect:**
  - **Without network:** the clock alert and its escalation; no scheduled light command; boards keep their outputs; fans and OFF available.
  - **Afterwards:** within a few minutes of the network returning, `Clock synchronised`, then one restore per scheduled chamber.
- **Pass:** as stated, with the retained light recorded by meter.
- **Record** how long synchronisation takes. If it never synchronises, unattended operation is **NO-GO** (G1).

### F16. Application crash and restart [ALL, schedule control paused briefly]

- **Do:**

  ```bash
  pid=$(pgrep -f "^python3 host/led_control_gui[.]py$")
  test "$(printf '%s\n' "$pid" | wc -l)" -eq 1 && test -n "$pid" && kill -9 "$pid"
  sh ~/SpecAC-HT-candidate/deploy/start_specac.sh &
  ```

- **Expect:**
  - no chamber changes;
  - `Loaded saved settings`, `Sending saved settings to chambers […]`, and `Resuming the scheduler` if it was running;
  - all panels green within 70 s.
- **Pass:**
  - `python3 -m json.tool ~/Documents/SpecAC-HT/settings.json > /dev/null && echo OK` prints OK;
  - meters are unchanged.

### F17. Pi reboot, autostart and the single-instance guard [ALL]

- **Do:**
  1. Close the app.
  2. Run:

     ```bash
     cd ~/SpecAC-HT-candidate && sh deploy/install_autostart.sh
     ```

     **Expect:** `Installed …/specac-ht.desktop (starts …/SpecAC-HT-candidate/deploy/start_specac.sh)` and `Setup looks complete.`

  3. Enable desktop auto-login: `sudo raspi-config` → System Options → Boot / Auto Login → Desktop Autologin.
  4. Run `sudo reboot` and wait 3 minutes.
  5. Run `sh ~/SpecAC-HT-candidate/deploy/start_specac.sh`.
- **Expect:**
  - **After the reboot:**
    - the window opens by itself;
    - exactly one process (`pgrep -af led_control_gui`);
    - `Clock synchronised` and the resume lines in `specac.log`;
    - outputs unchanged throughout.
  - **Step 5:** no second window. The last `~/Documents/SpecAC-HT/logs/startup.log` line reads `SpecAC-HT is already running; not starting another copy.`
- **Pass:** as stated.
- **Restore:** nothing to restore.

### F18. Saved-settings recovery [ALL ⚠, empty chambers]

- **Purpose:** a damaged settings file is preserved and never half-applied.
- **Do:**
  1. Close the app.
  2. Run:

     ```bash
     cp -p ~/Documents/SpecAC-HT/settings.json ~/settings-good.json
     printf '{"format": 1, "master_on": tru' > ~/Documents/SpecAC-HT/settings.json
     ```

  3. Start the app.
  4. Close it.
  5. Run `cp -p ~/settings-good.json ~/Documents/SpecAC-HT/settings.json`, then start the app.
- **Expect:**
  - **Step 3:**
    - an alert about the unreadable settings;
    - a copy `settings.json.bad-YYYYmmdd-HHMMSS-seqN`;
    - nothing loaded, and no `CMD` line;
    - panels "(not set)".
  - **Step 5:** normal resume.
- **Pass:**
  - no command was sent from the damaged file;
  - the backup exists;
  - after the restore, everything is as before.

### F19. Storage failure and OFF marker recovery [ALL ⚠, empty chambers]

- **Purpose:** ordinary changes are refused when they cannot be saved, while OFF is never refused.
- **Do:** with the app running:
  1. Run `chmod a-w ~/Documents/SpecAC-HT`.
  2. Change a value and press **Apply**.
  3. Press **All Lights OFF**.
  4. Run `chmod u+w ~/Documents/SpecAC-HT` and wait 40 s.
  5. Press **All Lights ON**.
- **Expect:**
  - **Step 2:** `Could not save. Change refused…`. The value stays blue and no `CMD` line appears.
  - **Step 3:**
    - 16 `SETALL 0 0 0 0 0 0`;
    - the alert `OFF requested. Could not save… No OFF marker! Restart could restore light.`;
    - **do not restart now**.
  - **Step 4:** within 30 s the OFF state is saved (`"master_on": false`) and the warning clears.
  - **Step 5:** normal release.
- **Pass:** as stated.
- **Restore:** confirm `ls -ld ~/Documents/SpecAC-HT` shows write permission for you.

### F20. LED supply power cycle [1 chamber, only if the LED drivers have their own supply]

- **Do:** switch the LED supply off for 10 s, then on.
- **Record:** whether the light returns.
  - The PCA9685 can restart asleep. The app cannot detect or correct this.
  - If the light does not return, press the board's reset button. The board then restores itself and the app resends.
- **Consider** a UPS for the LED supply.

### F21. Status lights [no disturbance]

Check in the dark whether the XIAO status LEDs, and the blue blink every 30 s during health checks, can reach the plants. Cover them if they can.

---

## Part G. Acceptance criteria and soak test

### G1. Go / no-go

**Initial supervised hardware testing (Part F on empty chambers)** requires **all** of the following:

- [ ] B2 shows the exact release.
- [ ] B3: firmware and mapping identical, labels checked.
- [ ] C1: the clock is synchronised, or a supervised manual verification has been done.
- [ ] C4 exit 0.
- [ ] D2 187/187 and D3 65/65 on the Pi.
- [ ] D5: your export's report is reviewed.
- [ ] An operator is present.

**Live experimental operation (plants in the chambers, supervised)** requires **all** of the above, plus:

- [ ] Every Part F test passed. F8 and F12 apply only if a rig exists; otherwise record them as not done.
- [ ] No chamber changed state during E1–E4 (eye on all 16, meter on at least 3).
- [ ] F4 shows 16/16 with physical darkness.
- [ ] Every fan has verified rotation and a working tach (F7).
- [ ] F9 recovers within 35 s, and F10 within 70 s.
- [ ] F2 meter readings match the protocol in every chamber.
- [ ] No unresolved alert.

**Unattended operation** requires **all** of the above, plus:

- [ ] F15: automatic time synchronisation after a cold boot, without manual approval, within a recorded time.
- [ ] F17: reboot and autostart work, and a second copy is refused.
- [ ] The 72-hour soak (G2) passes.
- [ ] The residual risks in `docs/RELEASE_CHANGELOG.md` §6 are accepted in writing by the person responsible for the experiment.

### G2. 72-hour soak

**Start:** after Part F, with every warning resolved and the protocol treatment applied.

**Before you start:**
- Write the expected transitions per chamber (time, the six target levels, the fan) independently of the app.
- Pick 3 reference chambers and a fixed meter position.

**Each day:**

| Observation | How | Accept |
|---|---|---|
| Lights at one ON and one OFF transition | Meter in the 3 reference chambers within 2 minutes of the transition, plus eyes on all 16 | Levels match the protocol within meter tolerance. No chamber lit outside its window |
| Fans and airflow | Panels plus a hand or anemometer at 3 chambers | Every panel shows N or N−1 % with rpm above 0. No stall alert |
| Unexpected commands | `grep "CMD chamber" …` (below), counted per minute | `CMD` lines only at scheduled transition minutes, or explained by a logged reconnect |
| Errors and alerts | `grep -E "ALERT\|ERROR\|FAILED\|Clock changed\|Clock verified manually"` | None unexplained. No "keeps changing by itself" |
| Communication | Count of reconnect and resend lines | 0, or a few with a known cause. Repeats on one chamber mean cable or hub trouble |
| Time | `timedatectl show -p NTPSynchronized --value` | `yes` |
| Host health | `top`, `ls -lh logs/` | Low CPU. `specac.log` grows well under 5 MB a day. No tracebacks in `startup.log` |

```bash
L=~/Documents/SpecAC-HT/logs
grep -E "ALERT|ERROR|FAILED|Clock changed|Clock verified manually" $L/specac.log* | tail -40
grep "CMD chamber" $L/specac.log | grep "$(date +%Y-%m-%d)" | awk '{print $2}' | cut -c1-5 | sort | uniq -c
grep -E "reconnected|now listed on|has not confirmed|was confirmed" $L/specac.log | grep -c "$(date +%Y-%m-%d)"
grep -iE "Traceback|main thread is not in main loop" $L/startup.log | tail
timedatectl show -p NTPSynchronized --value
ls -lh $L; top -b -n 1 | grep -i python
```

**Restart the 72 h** after any of the following:
- an unexplained command or transition;
- a missed or late transition;
- a meter reading outside tolerance;
- a stall, partial-spectrum, storage, clock or USB-identity alert;
- a crash;
- a change to code, mapping, cabling or configuration other than routine checks.

---

## Part H. Troubleshooting and rollback

### H1. The app does not start

```bash
tail -20 ~/Documents/SpecAC-HT/logs/startup.log
cd ~/SpecAC-HT-candidate && python3 host/led_control_gui.py
```

| Symptom | Cause and fix |
|---|---|
| `ModuleNotFoundError` | Missing packages. Redo B4 |
| `no display name` | The app was started over SSH. Use the desktop |
| `Permission denied: /dev/ttyACM…` | Not in `dialout`. See B4 |
| `Cannot open …/startup.log. Check storage before commissioning.` | The launcher could not write its log, but it still starts the app. Fix the storage (H5) |
| `SpecAC-HT is already running; not starting another copy.` | Another controller is running. Check with `pgrep -af led_control_gui` |

### H2. Clock synchronisation fails

- **Look:** run `timedatectl`, `timedatectl timesync-status` and `systemctl status systemd-timesyncd`. Check the network, DNS and the firewall (UDP 123).
- **While you fix it:** scheduled chambers keep their last output. Use **Verify clock** only with an operator present and after checking against an independent clock.
- **Unattended operation** is not acceptable until F15 passes.

### H3. Invalid mapping, missing, duplicate or unmapped boards

- **`Mapping invalid … read-only`:** fix `microcontroller/microcontroller_serial.txt`. It needs exactly `N:SERIAL` for chambers 1–16, unique serials, no byte-order mark and no inline comments. Restart the app and rerun preflight.
- **`USB devices excluded. …`:** each excluded device is named.
  - A missing serial, or a duplicate, means faulty hardware or firmware: replace the board.
  - An unmapped board is a new or replaced board: check its label, update the mapping, rerun preflight and restart.
- **`Disconnected, checking every 30 s`:** check the cable and the hub port, and that `ls /dev/ttyACM*` lists 16 entries.

### H4. Corrupted settings

The app copies the file to `settings.json.bad-…-seqN` and loads nothing it cannot trust. The alert explains what happened.
1. Keep the copy.
2. Compare it with your last export.
3. Close the app.
4. Restore a known-good file, or start with no file and import your last current-format export.
5. Rerun preflight. Exit 2 is expected if a file is present: read what it would send.

### H5. Failed settings writes

| Alert | Meaning and action |
|---|---|
| `Could not save. Change refused…` | Nothing was applied or sent, and the edit stays pending. Free space (`df -h ~`), fix permissions or the SD card, then press Apply again |
| `Settings replaced. Power-loss recovery uncertain. Check storage and save again.` | The file was replaced but the folder sync failed. Keep the Pi powered, repair the storage, then make any saved change (for example re-apply one chamber). The alert clears after a fully durable save |
| `OFF save pending. Restart could restore light. Do not restart.` | Storage is slow or blocked. Darkness has been requested anyway. Every other change is refused until the save completes |

### H6. A persistent OFF marker

`~/Documents/SpecAC-HT/settings.json.lights-off` means an All Lights OFF whose save was not confirmed. At startup the app reports `Recovered All Lights OFF marker. Requesting OFF on mapped boards.` and holds every mapped chamber dark.

- **Never delete the marker to pass preflight.**
- With the app running and the storage writable, the app saves the OFF state and removes the marker within 30 s.
- If the alert reads `Settings saved. OFF marker cleanup failed. Release blocked until cleared.`, fix the folder's permissions. The app retries every 30 s.
- Release with **All Lights ON** only after the meter checks and the protocol allow it.

### H7. Unresponsive boards, partial LED output and fan stalls

| Panel | Action |
|---|---|
| `Not responding since …, retrying` | Check the USB cable and the hub. The app retries every 30 s |
| `LED driver error` / `Spectrum unknown, check all channels` | Check the LED supply and the I²C wiring on that board. After recovery, measure all six channels. Treat the spectrum as unknown during the fault interval and record it |
| `Fan reads 0 rpm at N%: check fan or tach` | Look at the fan. If it turns, the tach is not wired. If it does not, it has stalled: raise the speed or replace the fan |
| `Fan readback keeps changing: automatic resends stopped` | The board keeps changing by itself: check its power and cable. Press **Apply** for that chamber to re-arm resends |

### H8. Commissioning failed: return to the previous application

1. Record the current outputs, the master switch, the fans, the scheduler and the next transitions. Keep the logs and both exports.
2. Close the candidate. Confirm that `pgrep -af led_control_gui` prints nothing.
3. Disable the candidate's autostart, keeping the file:

   ```bash
   mv ~/.config/autostart/specac-ht.desktop "$backup/specac-ht.desktop.candidate" 2>/dev/null
   ```

   Use the backup folder recorded in A3. If the old installation had its own autostart, restore it from `"$backup/autostart/"`.
4. Start the old app from `~/SpecAC-HT` with its original command. Confirm with `git -C ~/SpecAC-HT rev-parse HEAD` that it is the revision recorded in A3.
5. **The old app does not restart the experiment.** It starts with the scheduler stopped. The boards keep their outputs until something sends a command.
   - Re-enter the six levels, windows, En, All Lights and fan from your A1 record.
   - Old schedule controls can send immediately, so rehearse on an empty system first.
6. Check the lights and fans by meter, and observe the next transition.
7. The old app ignores `settings.json` and the OFF marker. **Leave them in place for a later attempt.** Preflight will report them (exit 2), and you then preserve them as in C4.

Only one autostart entry may be active at a time.

---

## Remaining limits of this release

- The host never measures light, spectrum or darkness. "OK" means the board acknowledged the values.
- The 16 boards update at slightly different times. A command already being written cannot be recalled.
- Unmapped, conflicting and serial-less devices are never commanded, including by All Lights OFF.
- Without automatic time after a boot, scheduled chambers keep their last output until someone verifies the clock.
- If storage accepts neither the OFF marker nor the settings, a restart can restore earlier light. The app warns you.
- These events cannot be detected with the current firmware:
  - a reset that restores older LED values with the same fan duty and the same port;
  - a PCA9685-only reset;
  - hidden flash-save errors.
- A fan at 1 % reads 0 %. A stopped fan may not restart below 30 %.
- Restart the app after a time-zone change.

**Hardware facts to confirm during Part F:**
- fan readback N or N−1 (worked out from the MicroPython source);
- the fan level while a board boots (not measured);
- whether a quick reseat gives a new port name;
- tach wiring on all 16 fans.

---

## Where things are on the Pi

| What | Where |
|---|---|
| Candidate release | `~/SpecAC-HT-candidate` (tag `v3.0-rc1`) |
| Previous installation | `~/SpecAC-HT`, plus the A3 backup folder |
| Saved settings | `~/Documents/SpecAC-HT/settings.json` |
| Protective OFF marker (temporary) | `~/Documents/SpecAC-HT/settings.json.lights-off` |
| Copies of rejected settings files (newest 20) | `~/Documents/SpecAC-HT/settings.json.bad-YYYYmmdd-HHMMSS-seqN` |
| Copies of accepted imports | `~/Documents/SpecAC-HT/imports/` |
| App log (one line per command; rotates at 5 MB, keeps 5) | `~/Documents/SpecAC-HT/logs/specac.log` |
| Launcher log | `~/Documents/SpecAC-HT/logs/startup.log` |
| Autostart entry | `~/.config/autostart/specac-ht.desktop` |
| Exports and report | `~/Documents/pre-upgrade-settings.json`, `pre-upgrade-report.txt`, `post-upgrade-settings.json` |
