# Deploying and Testing the New Version on the Pi

This guide moves the Raspberry Pi from the old version of SpecAC-HT (commit `ea6ef60` or earlier) to the new one, then tests it on the real chambers. Do it in order. Each step says:
- what to do;
- the command to run;
- what you should see if it works;
- what to do if it doesn't.

**The rule throughout:** no chamber may get light, darkness, a spectrum or an airflow that nobody chose. The procedure is built so that:
- a preflight check (C5) shows what the new app would send at its first start, before it starts;
- nothing is sent to a board until you have checked what will be sent;
- All Lights OFF and the scheduler, if the old app used them, are restored *before* any values are applied.

## What changed

| Change | What it means for you | Checked in |
|---|---|---|
| Settings kept apart from the screen | Typed values, times **and En ticks** only take effect when you press Apply or Apply All, which apply the whole panel at once. A panel with unapplied edits says "unapplied changes: press Apply" in its title. Blank is never read as 0 | G5, H1 |
| Apply All is all or nothing | If any panel is invalid, nothing is applied, saved or sent anywhere; every problem is listed | G5 |
| Chambers that were never set stay "not set" | Their boards keep running their own saved values; Apply All leaves them alone | F, G5 |
| Old exports only fill the screen | Importing an export from the old version sends nothing, changes no switch and ignores its fan entries | E1, G4 |
| One fan setting, never invented | Turn Fans ON uses the applied speed. 0 means off. Below 30% asks first. No hidden 50% default | G7, H6 |
| Resend until confirmed, on the current connection | A board that was replugged, or reset and came back under a new port name, gets its values again. A retry never resends a value a newer one has replaced | H2, H3, H4 |
| 30 s health check | Each board's fan duty and rpm are read every 30 s (read-only). A reset that changed the board's fan speed is found and its values are sent again (at most 3 times an hour per board, then an alert). A reset that leaves the fan speed as it was cannot be seen. A fan that does not turn raises an alert | H3, H5, H6 |
| Honest status | Green only when the board confirmed its values on this connection and a health check in the last 70 s agreed. LED light itself is never measured, and the panel says so | G5, H2 |
| LED and fan kept apart | A board whose LED driver fails (error reply) still gets its fan set and checked | H12 |
| Strict settings files | The same rules at start and on Import. A misspelt, repeated or newer-version entry is refused, never read as something else. If the app-wide switches are uncertain, nothing is loaded or sent. Every file not used as it is gets a timestamped copy | D1 |
| Alerts | Problems that need a person stay as a red line at the top of the window until clicked, once per problem | H6 |
| Autosave, resume, start at boot | Settings survive closing, crashing and rebooting | H7, H8 |

**Time needed:**
- about 2 hours with the chambers;
- a 24-hour soak afterwards (Part J).

**Where to type commands:** in a terminal window on the Pi's desktop. Most commands also work over SSH. Part D2, Part F and anything with the app window need the desktop.

Throughout this guide, `~/SpecAC-HT` stands for the repository folder on the Pi. If yours is elsewhere, use your path. To find it:

```bash
find ~ -maxdepth 4 -name led_control_gui.py
```

The folder is the one that contains `host/`.

---

## Part A: Before you change anything (the old app stays in charge)

Nothing in Part A touches the boards. The old app keeps running all the way to Part G.

### A1. Record what the old app shows

The old export does **not** record everything, so write these down:

- [ ] **All Lights:** the label on that button. It reads **"All Lights ON"** while the old app is *holding every chamber dark*, and "All Lights OFF" in normal running.
- [ ] **Scheduler:** the label on its button. "Stop Scheduler" means it is running.
- [ ] **Fans:** whether the fans are turning, and the number in the fan speed box. That number is only a hint: the old app showed 50 after a restart and kept any typed value, applied or not. The new app shows each board's real fan reading (G2).
- [ ] **Every chamber:** a phone photo of each page of the old app (Prev / Next). The photos are your record of what was on screen.

### A2. Export from the old app

- **Do:**
  1. In the old app, press **Export** and save as `~/Documents/pre-upgrade-settings.json`.
  2. Copy that file off the Pi (USB stick, or `scp` to your computer).
- **Works if:** a popup says "Settings exported to ...", and this command lists the file with a size of several KB:

  ```bash
  ls -l ~/Documents/pre-upgrade-settings.json
  ```

- **If not:** don't continue.

> **What an old export is and isn't:**
> - Its intensities are what the old app had **on screen**, including values typed but never applied.
> - If the old app had been restarted, they are **all 0**, whatever the chambers are really running.
> - Its schedules are what the old scheduler used.
> - Its per-chamber `fan` entries only record the last fan command of that session, so they are not reliable.
>
> Part E checks the export against reality before anything is sent.

### A3. Record the version you are on now

Needed to go back (Part K).

```bash
cd ~/SpecAC-HT
git log -1 --format='%h %ad %s' --date=short
```

- **Works if:** it prints one line, for example `ea6ef60 2025-... ...`. Write the 7-character code down.
- **If it says "not a git repository":** this folder isn't a git clone, so `git pull` can't work. Stop here.

### A4. Check the folder has no local edits and points at GitHub

```bash
git status --short
git remote -v
```

- **Works if:**
  - `git status --short` prints nothing (or only lines starting with `??`, which are untracked files and harmless);
  - `git remote -v` shows `https://github.com/Ajwaldsouza/SpecAC-HT.git`.
- **If `git status` lists files starting with `M`:** someone edited files on the Pi. Make a copy, then find out which files changed and why before pulling:

  ```bash
  cp -r ~/SpecAC-HT ~/SpecAC-HT-backup
  ```

  The mapping file `microcontroller/microcontroller_serial.txt` is the one most likely to have been edited.

### A5. Check nothing else starts the app at boot

Two copies would fight over the boards after a reboot.

```bash
ls ~/.config/autostart/ 2>/dev/null
crontab -l 2>/dev/null | grep -i led_control
grep -rs led_control ~/.config/lxsession ~/.config/labwc ~/.config/wayfire.ini /etc/xdg/autostart
```

- **Works if:** none of the commands print anything mentioning `led_control_gui`. An empty `autostart` folder is fine.
- **If something is listed:** note it. It must be removed before Part H8.

---

## Part B: Get the new code (the old app keeps running)

Pulling replaces files on disk only. The old app already has its code loaded and carries on unchanged.

### B1. Pull

```bash
cd ~/SpecAC-HT
git pull
```

- **Works if:** it ends with a list of changed files and `Fast-forward`.
- **If it says "Your local changes would be overwritten" or "CONFLICT":** stop. Don't try to fix it. The copy from A4 is your safety copy.

### B2. Confirm you are on the right version

```bash
git log -8 --format='%h %s'
ls tools docs host/tests host/tests/fixtures
```

- **Works if:**
  - the list includes "Preflight before the first start; ask before releasing All Lights OFF" and "Apply All checks every panel first and applies all of them or none";
  - `tools/` has `fake_board.py`, `regression.py`, `legacy_report.py` and `preflight.py`;
  - `host/tests/fixtures/` has three `legacy_export_*.json` files.

---

## Part C: System requirements

### C1. Python packages

```bash
sudo apt update
sudo apt install python3-serial python3-tk
python3 -c "import serial, tkinter, sys; print('python', sys.version.split()[0], 'pyserial', serial.VERSION, 'tk', tkinter.TkVersion)"
```

- **Works if:** the last command prints something like `python 3.11.2 pyserial 3.5 tk 8.6`.
- **If you get `ModuleNotFoundError`:** the apt install failed. Read its error. Don't use `pip install`; bookworm blocks it.

### C2. Serial-port permission (dialout group)

```bash
id -nG | tr ' ' '\n' | grep -x dialout
```

- **Works if:** it prints `dialout`.
- **If it prints nothing:** add yourself, then log out and back in before Part G. Do not reboot while the old app is in charge:

  ```bash
  sudo usermod -aG dialout $USER
  ```

### C3. Clock and time zone

Schedules follow the Pi's local clock.

```bash
timedatectl
```

- **Works if:**
  - `Local time` matches a clock you trust (to within a minute);
  - `Time zone` is your zone;
  - `System clock synchronized: yes`.
- **If the zone is wrong:** `sudo raspi-config nonint do_change_timezone <Zone>`, for example `America/Toronto`.

### C4. Chamber mapping file

```bash
grep -c ':' microcontroller/microcontroller_serial.txt
```

- **Works if:** it prints `16` (one `number:serial` line per chamber).
- **If it prints fewer:** a board with no line gets a temporary number of 1000 or more. It is not saved, gets no command that changes an output (it still gets the read-only health check), and its values in an old export are skipped. Add the missing lines first.

### C5. Preflight: what would the new app send at its first start? (mandatory)

The new app restores `~/Documents/SpecAC-HT/settings.json` at start and sends it to every chamber. On a first install that file must not exist; if an earlier test run or install left one behind, the new app would send its values the moment it starts. `preflight.py` opens no serial port and writes nothing, so it is safe while the old app runs.

```bash
cd ~/SpecAC-HT
python3 tools/preflight.py; echo "exit $?"
```

- **Works if:** it ends with `No settings file (...)`, `A first start loads nothing and sends nothing`, and `exit 0`.
- **If it ends with `exit 2`:** a settings file exists. It prints exactly what the app would send to each chamber at start. Unless every line is what the chambers should get now, move the file aside (keep it) and run the preflight again until it exits 0:

  ```bash
  mv ~/Documents/SpecAC-HT/settings.json ~/Documents/SpecAC-HT/settings.json.pre-migration-$(date +%Y%m%d)
  python3 tools/preflight.py; echo "exit $?"
  ```

- **It also lists:**
  - the mapped chambers whose boards are not on USB now, and boards on USB that are not in the mapping;
  - copies of bad settings files (`settings.json.bad-...`) and the `imports/` folder from earlier runs.

  Look at each before going on.

---

## Part D: Automatic tests (no real board is touched)

Both tests use simulated boards and a temporary folder. They never open the USB ports or your real `~/Documents/SpecAC-HT`.

### D1. Unit tests

```bash
cd ~/SpecAC-HT
python3 -m unittest discover host/tests
```

- **Works if:** the last lines are `Ran 140 tests in ...s` and `OK`. A few lines of log text above them are normal.
- **If it ends with `FAILED`:** keep the output and don't go on.

### D2. Full regression run

This runs the real app (window hidden) against 16 simulated boards plus one unmapped board. It:
- presses buttons;
- fakes the clock across schedule changes;
- mutes, unplugs, reboots and stalls boards;
- imports an export from the old version;
- kills the app with `kill -9` and restarts it.

It checks every command the boards receive. Run it on the Pi's desktop.

```bash
python3 tools/regression.py --long 2>&1 | tee ~/regression-result.txt | grep -E "PASS|FAIL|checks passed"
```

It takes about 7 minutes on a Mac and maybe 15–20 minutes on the Pi 3. The `--long` part (checks `15a`–`15c`) runs at the real 30 s interval:
- all 16 boards start unplugged and are plugged in together;
- then a board resets by itself.

- **Works if:** every line starts with `PASS` and the last line is `62/62 checks passed.`
- **If a line starts with `FAIL`:**
  1. Run it once more. The Pi 3 is much slower than the computer this was built on, so a check that waits for something can time out.
  2. If the same check fails again, keep `~/regression-result.txt` and don't go on.
- **If it says `no display name`:** you ran it over SSH. Use a terminal on the Pi's desktop.

---

## Part E: Check the old export on paper (the old app is still in charge)

### E1. Run the report

`legacy_report.py` reads the export with the same rules as the new app's Import. It opens no port and writes nothing, so it is safe while the old app runs.

```bash
cd ~/SpecAC-HT
python3 tools/legacy_report.py ~/Documents/pre-upgrade-settings.json | tee ~/Documents/pre-upgrade-report.txt
```

- **Works if:** it prints a block per chamber, then `Warnings:`, then `Earliest schedule change: ...`. Each block shows:
  - each channel's intensity;
  - its schedule window;
  - whether that channel should be on *now* (assuming All Lights is on);
  - the chamber's next schedule change.
- **If it says `... is not an old export: it is a current settings file`:** you exported from a newer version; that file needs no report.
- **If it says `Import would refuse this file: ...`:** the export is damaged or incomplete. Make a new export (A2). If that also fails, you will enter the values by hand in Part G4 from your photos (A1).

**Check every chamber** against three things:
1. the experiment protocol;
2. the A1 photos;
3. the chamber itself: lights on or off as the report says, plus a light-meter spot check on at least 3 chambers.

Write any correction on the printout.

**Resolve every warning on paper:**

| Warning | What to do |
|---|---|
| `every intensity is 0 with no schedule in chambers ...` | Most likely the old app was restarted and showed zeros. Find each chamber's real values (protocol, photos, meter) and write them down. You type them in G4. |
| `skipped chamber_1000...` | A board the old app could not map. Its values cannot be matched to a chamber. Find which chamber it was from the photos, and type its values in G4. |
| `skipped chamber_N: chamber N is not in the mapping file` | Fix the mapping file (C4) or type the values in G4. |
| `not in the export ...` | Those panels stay "not set" and their boards keep their own values. Decide whether that is what you want. |
| Fan note | Fans are never changed by the import. You set them in G7 from your A1 notes. |

### E2. Choose the time for Part G

Start Part G **at least 60 minutes before** the earliest schedule change in the report, or after it. Someone must be present for all of Part G. No schedule runs between G1 and G3, a few minutes; the boards hold their current values during that time. From G3 on, the scheduler runs, but only for chambers that have applied values.

---

## Part F: Rehearsal with simulated boards (recommended, about 15 minutes)

This rehearses Part G with your real export, against 16 simulated boards. Nothing real is touched.

> **Use exactly these commands.** `SPECAC_DATA_DIR=/tmp/specac-sim` keeps the rehearsal's settings away from `~/Documents/SpecAC-HT/`.

**Terminal 1** (the simulator; keep it open):

```bash
cd ~/SpecAC-HT
python3 tools/fake_board.py --chambers 1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16 --ports-file /tmp/specac_sim_ports.json
```

It prints `Simulating 17 boards`. You type its control commands in this window; `status` shows what every simulated board is running.

**Terminal 2** (the app, on simulated boards):

```bash
cd ~/SpecAC-HT
SPECAC_SIM_PORTS=/tmp/specac_sim_ports.json SPECAC_DATA_DIR=/tmp/specac-sim python3 host/led_control_gui.py
```

| Try | What you should see |
|---|---|
| Wait 30 s after the scan | Every panel title ends in "(not set)" with blank boxes. Panels read `Not set: board keeps its own values · fan 0% 0 rpm at HH:MM`. The fan line reads "Fans: not set by this app". |
| Press **All Lights OFF**, then **Start Scheduler** | Every board gets `SETALL 0 0 0 0 0 0` (OFF holds every chamber dark). Starting the scheduler sends nothing more. |
| **Import** your `pre-upgrade-settings.json` | A "Load Old Export" question listing the chambers, any skipped entries and the fan note. Answer **Yes**: the panels fill in **blue** and their titles say "unapplied changes: press Apply". In Terminal 1, `status` shows every board unchanged. |
| Tick and untick an **En** box | Only its colour changes; `status` shows nothing sent. |
| Type `2500` in one On time, press **Apply All** | "Nothing applied", listing that chamber. `status`: no board changed. Put the time back. |
| Press **Apply All** | Each chamber gets one `SETALL 0 0 0 0 0 0` (lights are held OFF). Panels go green `OK · LEDs sent HH:MM (not measured) · ...` after their next health check. |
| Press **All Lights ON** | Each chamber gets its own values. If some chambers have no values, a question lists them first. Check two chambers against the report with `status`. |
| Type `40` in the fan box, press **Apply Fans** | Every mapped board's fan goes to 40. Within 30 s the panels show `fan 40% ... rpm`. |
| Type `20`, **Apply Fans** | A question about 30%. Press **Cancel**: nothing changes. |
| `forget 2` then `reboot 2` in Terminal 1 | Board 2 comes back all off on a new port. Within about 30 s it gets its values back by itself. The log shows `now listed on ...: it was replugged or reset`. |
| `stall 3` in Terminal 1 | Within about a minute, panel 3 turns orange `Fan reads 0 rpm at 40%: check fan or tach`, and a red alert line appears at the top. `unstall 3` clears the panel. Click the alert to dismiss it. |
| `i2cfail 5` in Terminal 1, then **Apply** on chamber 5 | Panel 5 turns red `LED driver error since HH:MM: [Errno 5] EIO (fan still set and checked)`. `i2cok 5` and the next 30 s pass bring it back to green. |
| `unplug 4` | Within 30 s panel 4 reads `Disconnected, checking every 30 s`. `replug 4` brings it back to green. |

To finish:
1. Close the app.
2. Type `quit` in Terminal 1.
3. Remove the rehearsal folder: `rm -rf /tmp/specac-sim`

---

## Part G: The switch-over

Nothing is sent to any board until step G3 or G5. Read each step before doing it. You ran the preflight (C5) and it exited 0.

### G1. Close the old app

- **Do:** close the old app's window. Answer **OK** to "Quit application?".
- **Works if:** the chambers keep their current lights, and this prints nothing:

  ```bash
  pgrep -af led_control_gui
  ```

### G2. Start the new app

```bash
cd ~/SpecAC-HT
python3 host/led_control_gui.py
```

Leave this terminal open. Use a second terminal for the commands below.

- **Works if:**
  - the scan finishes with `Scan complete: Found 16 board(s).`;
  - every panel title ends in **"(not set)"** and its boxes are blank;
  - the fan line reads `Fans: not set by this app (each board keeps its own speed)`;
  - **no chamber's lights or fan change.**
- **Nothing was sent:**

  ```bash
  grep -c "CMD chamber" ~/Documents/SpecAC-HT/logs/specac.log
  ```

  It prints `0` (on a fresh Pi), or the same number as before you started. The 30 s health checks read the fans but are not `CMD` lines and write nothing.
- **Until the first health check** each panel reads `Health check pending`. **Within about 30 s** it adds what its board reports, for example `Not set: board keeps its own values · fan 59% 1770 rpm at 10:02`.
  - Check the fan figures against the **protocol** speed and your A1 notes. A board set to N% reports N% or N−1% (the firmware's arithmetic); 1% reads as 0%. The A1 fan box is only a hint: it may have held a value that was never applied.
  - A chamber showing `0 rpm` while its fan should turn: note it, and check it in H6.
- **If fewer than 16 boards are found:** check the hub's power and cables, run `ls /dev/ttyACM*` (expect 16 entries), and restart the app.
- **If any chamber number is 1000 or above:** its serial number isn't in the mapping file (C4). Close the app, fix the file, start again.

### G3. Restore the old app's switches first: All Lights OFF, then the scheduler

Do this before any values are applied, so that a crash or power cut from here on restarts with the same switches the old app had.

1. **Only if A1 says the button read "All Lights ON"** (the old app was holding every chamber dark):
   - **Do:** press **All Lights OFF** (the button then reads "All Lights ON").
   - **Works if:**
     - nothing visibly changes, because the chambers were already dark;
     - the log shows 16 `SETALL 0 0 0 0 0 0` lines, each `result=OK`:

       ```bash
       grep "CMD chamber" ~/Documents/SpecAC-HT/logs/specac.log | tail -16
       ```

2. **Only if A1 says the scheduler was running:**
   - **Do:** press **Start Scheduler**.
   - **Works if:** the button reads "Stop Scheduler", and **no new `CMD` line** appears: the scheduler only acts on chambers that have applied values, and none has yet.

### G4. Load the export onto the screen

- **Do:** press **Import** and choose `~/Documents/pre-upgrade-settings.json`.
- **Works if:**
  - a "Load Old Export" question lists the chambers it will fill, anything skipped, the all-zero chambers and the fan note, the same as the E1 report. Answer **Yes**;
  - the panels fill with the export's values in **blue** (shown, not applied);
  - the status bar says `Loaded ... for checking: press Apply or Apply All to send it (nothing sent yet).`;
  - **no new `CMD` line** appears in the log, and no chamber changes;
  - a copy is kept: `ls ~/Documents/SpecAC-HT/imports/`.
- **Then:** type in the corrections from your E1 printout. For an all-zero chamber, type its real values; for a skipped one, type its values into the right chamber's panel. A chamber you leave blank stays "not set".
- **En ticks are edits too.** Ticking or unticking En changes nothing until Apply: the box shows in blue and the panel title says "unapplied changes: press Apply". Nothing is sent when you click it.

### G5. Check every panel, then Apply All

- **Do:**
  1. Page through all chambers. Compare each panel with your E1 printout: intensities, On/Off times, **En** ticks.
  2. Press **Apply All**.
- **Works if:**
  - every filled panel turns from blue to black;
  - its title loses "(not set)" and "unapplied changes";
  - its status reads `Sending...`, then `Health check pending`, then, within about 30 s, green `OK · LEDs sent HH:MM (not measured) · fan N% R rpm at HH:MM`. "Not measured" is literal: the app knows the board accepted the values, not what light the chamber gives. Check that by eye and meter;
  - blank panels stay "(not set)" and the status bar names them. Their chambers are untouched, except while All Lights OFF is held, which sends zeros to every chamber;
  - if All Lights OFF is held (G3), every chamber stays dark: the log shows only `SETALL 0 0 0 0 0 0`;
  - otherwise each chamber's lights match what the report said for *now*. Apply follows the schedule windows, as the old app did. The scheduler (if running) does not send them again.
- **Check the log:**

  ```bash
  grep "CMD chamber" ~/Documents/SpecAC-HT/logs/specac.log | tail -20
  ```

  There is one `SETALL ... result=OK` per applied chamber.
- **If a "Nothing applied" popup appears:** nothing was applied, saved or sent to **any** chamber. It lists every problem, for example "invalid ... no value for ..." (a box is blank: type the value, 0 for off) or a time that is not four digits. Fix them all and press **Apply All** again.
- **Red status text:** `Not responding since ...` means that board did not answer; the app keeps retrying every 30 s. `LED driver error ...` means the board answered with an error from its LED driver; check its I2C cable and the LED supply.

### G6. All Lights: release OFF only if the protocol needs light now

If G3 held All Lights OFF only to mirror the old app, and the protocol says the chambers should be lit now:

- **Do:** press **All Lights ON**.
- If some chambers have no values in the app, a question lists them: they stay dark until you apply values. Answer **No** to keep All Lights OFF while you fix that.
- **Works if:** each chamber with values gets them (one `SETALL` each in the log); the listed chambers stay dark.

With the scheduler running, each channel with **En** ticked is shaded light green inside its window and light red outside it.

### G7. Fans

- **Do:** type the speed from the **experiment protocol** (checked against the G2 readouts: what the boards report is what they run) and press **Apply Fans**. Type 0 if the fans should be off.
  - Below 30% the app asks first: **Yes** uses 30%, **No** keeps your value.
  - Only keep a value below 30% if the protocol requires it, and see H6.
- **Works if:**
  - the fan line reads `Fans: ON at N%` (or `Fans: OFF`);
  - within 30 s each panel shows N% or N−1% and a non-zero rpm. The rpm should not change if the speed matches what the boards were already running.

### G8. The saved settings

```bash
python3 -m json.tool ~/Documents/SpecAC-HT/settings.json | head -30
grep -c '"chamber_' ~/Documents/SpecAC-HT/settings.json
```

- **Works if:**
  - `"format": 1`;
  - `"master_on"` is `false` if G3 was done, else `true`;
  - `"scheduler_running"` matches G3;
  - `"fan"` matches G7;
  - the count equals the number of chambers you applied (16 if all).

### G9. Make a new-format backup

- **Do:** press **Export** and save as `~/Documents/post-upgrade-settings.json`. Copy it off the Pi.

This file is the new version's own format. Importing it later restores everything, including All Lights, the scheduler and the fans.

---

## Part H: Tests on the real hardware

Each test says how much it disturbs a chamber. Use a chamber where that is acceptable: an empty one, or one in its lights-off period.

Helpful while testing (in the second terminal):

```bash
tail -f ~/Documents/SpecAC-HT/logs/specac.log
```

### H1. Typed values only take effect when applied (no disturbance)

- **Do:**
  1. In any chamber, type a different number in one box. **Don't** press Apply.
  2. Run `grep -c "CMD chamber" ~/Documents/SpecAC-HT/logs/specac.log`, wait 1 minute, run it again.
- **Works if:** the number is blue, the light doesn't change, and the count is the same both times.
- **Then:** type the original number back; it turns black.

### H2. Unplug and replug a board (lights off for a minute in one chamber)

- **Do:**
  1. Unplug one chamber's board from the hub.
  2. Wait 40 s.
  3. Plug it back in.
  4. Wait up to 40 s.
- **Works if:**
  - the panel reads red `Disconnected, checking every 30 s` within 30 s, with **no popup**;
  - within about 35 s of plugging back in, it gets its values, and after the next health check turns green `OK · ...`, without pressing Scan;
  - the lights and fan return to their settings.
- **Check the log:**

  ```bash
  grep -E "Chamber N |chamber=N " ~/Documents/SpecAC-HT/logs/specac.log | tail -10
  ```

  (Use the chamber's number for N.) You should see `USB board disconnected`, `USB board detected`, `has not confirmed its settings; resending`, then `SETALL` and `FAN_SET` lines with `result=OK`.
- **Repeat with All Lights OFF held:** press **All Lights OFF**, unplug and replug the same board, and check with a meter that it stays dark after it returns. Then press **All Lights ON**.

### H3. Quick reseat, under 5 seconds (one chamber, a few seconds)

This is the case the old version missed: a board that resets and comes back before the app notices it was gone.

- **Do:** pull a board's USB cable and push it straight back in, within 5 seconds.
- **Works if:**
  - within about 35 s the log shows one of `now listed on /dev/ttyACM..: it was replugged or reset; its values will be sent again` or `reconnected: its values will be sent again`;
  - this is followed by `SETALL` and `FAN_SET` lines for that chamber with `result=OK`;
  - the panel ends green.
- **Record** whether Linux gave the board a new `/dev/ttyACM` name. The `now listed on` line shows it.
- **If no resend appears within 2 minutes:** this is a failure. Keep the log.

### H4. Hub power cycle (all chambers, about a minute)

- **Do:** switch the USB hub off for 10 s, then on.
- **Works if:**
  - every panel goes red `Disconnected, checking every 30 s`, then green within 70 s of power returning;
  - every chamber's lights match their settings, checked by eye and with a meter on 3 chambers;
  - every panel shows a fan figure with non-zero rpm (or the known tach exceptions from G2).

### H5. The health check is quiet (no disturbance, 10 minutes)

The 30 s check must never write to the boards' flash while nothing changes.

- **Do:** note the count, wait 10 minutes without touching anything, count again:

  ```bash
  grep -c "CMD chamber" ~/Documents/SpecAC-HT/logs/specac.log
  ```

- **Works if:**
  - the count is the same, unless a schedule change fell in those 10 minutes;
  - the `at HH:MM` time of the fan reading in each green panel moves on every 30 s or so;
  - the XIAO's blue status light blinks briefly every 30 s on each board. That blink is the check.
- **If `CMD` lines keep appearing for one chamber:** look for `fan reads ...% but ...% was confirmed` in the log. The same reading again after one resend is reported, not resent; and a board gets at most 3 such resends an hour, then the alert "fan readback keeps changing by itself" and no more until you press Apply for it. Check its cable and power.

### H6. Fans (all chambers' airflow, a few minutes)

1. **From a stop at the protocol speed:**
   - **Do:** press **Turn Fans OFF**, wait 30 s, then press **Turn Fans ON**.
   - **Works if:** within about 60 s every panel shows the speed and a non-zero rpm.
2. **Tach wiring:** a panel that stays orange `Fan reads 0 rpm at N%: check fan or tach`, with an alert at the top, means:
   - the fan did not start; or
   - its tach wire is not connected.

   Look at the fan. If it turns, the tach is not wired: note the chamber, because stall detection cannot work there.
3. **Below 30%** (only if the protocol uses a speed below 30%):
   - **Do:**
     1. Apply that speed and answer **No** to keep it.
     2. **Turn Fans OFF**, wait 30 s, **Turn Fans ON**.
     3. Watch each fan for 60 s.
     4. Then unplug and replug one board at that speed.
   - **Record** which fans do not start. A fan that does not start from a stop at that speed gives no airflow. Raise the speed, or plan the firmware kick-start (see "Limits" below).
4. **Restore** the protocol speed with **Apply Fans**.

### H7. Pi reboot and autostart

1. **Install the autostart entry.** Close the app first (answer **OK** to "Quit application?"). Then, as your normal user (**not** with `sudo`):

   ```bash
   cd ~/SpecAC-HT
   sh deploy/install_autostart.sh
   ```

   - **Works if:** it prints `Installed ...specac-ht.desktop ...`, a `Time zone:` line, and `Setup looks complete. Reboot to test ...`.
   - **If it prints `MISSING:` lines:** fix each as it says (they match C1, C2 and C4), then run it again.

2. **Desktop auto-login:** `sudo raspi-config` → **System Options → Boot / Auto Login → Desktop Autologin** → **Finish**. Check with `sudo raspi-config nonint get_autologin` (prints `0`).

3. **Reboot:** `sudo reboot`, then wait 3 minutes.
   - **Works if:**
     - the desktop comes up without a login prompt;
     - the SpecAC-HT window opens by itself;
     - every panel goes green;
     - the scheduler is in its saved state;
     - lights and fans stay on their values throughout, because the boards keep them while the Pi reboots.
   - Check:

     ```bash
     tail -5 ~/Documents/SpecAC-HT/logs/startup.log
     pgrep -af led_control_gui
     grep -E "Loaded saved settings|Sending saved settings|Resuming the scheduler" ~/Documents/SpecAC-HT/logs/specac.log | tail -3
     ```

     You should see `Clock synchronised after Ns` (or a warning if there is no network), exactly one process, and the resume lines with the reboot's time.

4. **A second copy is refused:** `sh ~/SpecAC-HT/deploy/start_specac.sh`. No second window opens, the last `startup.log` line is `SpecAC-HT is already running; not starting another copy.`, and `pgrep` still lists one process.

### H8. Resume after a crash (no disturbance)

- **Do:**

  ```bash
  pkill -9 -f host/led_control_gui.py
  sh ~/SpecAC-HT/deploy/start_specac.sh &
  ```

- **Works if:**
  - no chamber changes;
  - after the scan every panel shows its values and goes green;
  - this prints `settings file OK`:

    ```bash
    python3 -m json.tool ~/Documents/SpecAC-HT/settings.json > /dev/null && echo "settings file OK"
    ```

### H9. A scheduled change on time, checked with a meter

- **Do:** a minute after the next scheduled On or Off time, check the chamber with a PAR meter and run:

  ```bash
  grep "CMD chamber" ~/Documents/SpecAC-HT/logs/specac.log | tail -20
  ```

- **Works if:** `SETALL ... result=OK` lines for that chamber are stamped at that minute, and the meter agrees.
- **Also:** stop and start the scheduler *inside* a light period. Starting it recalculates every channel; the meter reading must not change.

### H10. LED supply power cycle (only if the LED drivers have their own supply)

The PCA9685 may lose its settings when its power drops while the XIAO keeps running. It then starts in sleep mode with its oscillator stopped. **The app cannot detect this:** the firmware has no way to read the LED outputs back. **Nor can the app correct it:** Apply writes the LED values again, but the firmware only wakes the PCA9685 when the board itself starts.

- **Do:** in a chamber where it is acceptable, switch the LED supply off for 10 s and on again.
- **Record** whether the lights come back as they were. If not, press the board's reset button, or unplug and replug its USB cable: the board restarts, wakes the PCA9685 and restores its saved values, and the app then sends its own. Note it as a known limit, and consider a UPS for the LED supply.

### H11. Status light and an unmapped board (no disturbance)

- Check whether the XIAO boards' green status light and the blue blink every 30 s can reach the plants. Cover them if so.
- An unmapped replacement board appears with a number of 1000 or more after a **Scan**. It gets no command that changes an output, only the read-only health check (its blue light blinks every 30 s), and its old chamber's panel says `Disconnected`. Add its serial to the mapping file and restart the app.

### H12. LED driver failure on one board (one chamber's lights; spare or empty chamber only)

- **Do:** with the app running, unplug the I2C cable between the XIAO and the PCA9685 on one board, then press that chamber's **Apply**.
- **Works if:**
  - the panel turns red `LED driver error since HH:MM: ... (fan still set and checked)` and the log has `result=FAILED (Board Error: ...)` for its `SETALL`;
  - its fan keeps its speed, and its panel's fan reading keeps updating;
  - every other chamber is unaffected.
- **Then:** plug the cable back in and press the board's reset button (the PCA9685 may need waking, as in H10). Within about 30 s the panel turns green.

---

## Part I: Go / no-go

Deploy for unattended running only if **all** of these hold:

- [ ] D1 and D2 pass on the Pi (the `--long` run included).
- [ ] Every warning in the E1 report is resolved.
- [ ] No chamber changed state during G1–G4, checked by eye on all 16 and with a meter on at least 3.
- [ ] All 16 panels show the expected fan duty with rpm above 0, or a tach fault is noted for that chamber (H6).
- [ ] H2 and H3 recover within 35 s; H4 recovers within 70 s.
- [ ] All 16 panels are green within 70 s of the app starting (H7, H8).
- [ ] H5 shows no `CMD` lines while nothing changes.
- [ ] H7 reboot resumes the right outputs and the scheduler.
- [ ] The 24-hour soak (Part J) passes. 72 hours is recommended before leaving it alone for long.

---

## Part J: Soak (24 hours, 72 recommended)

At the end of each day:

```bash
grep -E "ALERT|ERROR|FAILED" ~/Documents/SpecAC-HT/logs/specac.log | tail -20
grep "CMD chamber" ~/Documents/SpecAC-HT/logs/specac.log | grep "$(date +%Y-%m-%d)" | awk '{print $2}' | cut -c1-5 | sort | uniq -c | head -40
grep -E "reconnected|now listed on|was confirmed" ~/Documents/SpecAC-HT/logs/specac.log | grep "$(date +%Y-%m-%d)" | wc -l
grep -iE "Traceback|main thread is not in main loop" ~/Documents/SpecAC-HT/logs/startup.log | tail
ls -lh ~/Documents/SpecAC-HT/logs/
top -b -n 1 | grep -i python
```

- **Works if:**
  - no `ALERT`, `ERROR` or `FAILED` lines, other than those from your tests in Part H. In particular no "keeps changing by itself" alert;
  - `CMD` lines appear only at the scheduled change times. The second command counts them per minute; check the minutes against your schedules;
  - the third command prints `0`, or only a few from your own tests. Each reconnect or detected reset resends that board's values, which is a write to its flash. Lines that keep coming for one chamber point to a loose cable or a failing board;
  - no tracebacks;
  - `specac.log` grows by well under 5 MB a day (it rotates at 5 MB, keeping 5 old files);
  - the app uses little CPU in `top`.
- **If one chamber keeps showing `FAILED` or `Not responding`:** check its cable and the hub port.

---

## Part K: Going back to the old version (only if needed)

The old version ignores `settings.json` and the other new files. The boards keep their values throughout.

1. Close the app and remove the autostart entry:

   ```bash
   pkill -f host/led_control_gui.py
   rm ~/.config/autostart/specac-ht.desktop
   ```

2. Switch to the old code, using the code from A3:

   ```bash
   cd ~/SpecAC-HT
   git switch --detach <code from A3>
   ```

3. Start the old version as you used to. The boards still hold their values. Use the old app's Import only if needed, and check its screen before applying anything.

Before trying the new version again, run the preflight (C5): the new version's `settings.json` from this attempt is still there, and it would be sent at the next start.

To come back to the new version later:

```bash
git switch master
sh deploy/install_autostart.sh
```

---

## Limits that remain after this upgrade

**What the app guarantees** (checked by the automatic tests, D1 and D2):
- a chamber's outputs only ever come from a complete applied panel, never from a single En click or a half-applied Apply All;
- once a newer value is requested, an older one is not written again by a retry;
- a confirmation counts only on the connection it was given on;
- at start, uncertain app-wide switches load nothing and send nothing; a settings file is never overwritten before a copy is kept.

**What it cannot guarantee:**
- a command already on the wire when a newer request arrives still arrives first (the newer one follows straight after);
- the 16 boards are sent their values one after another, within about a second, not at the same instant.

**Found and corrected:** a board that was unplugged or replugged, or came back under a new port name; a reset that changed the board's fan speed (its values are sent again, at most 3 times an hour); a board that stopped answering (resent every 30 s once it answers); an LED driver error reply (reported; the fan keeps working).

**Found, not corrected (needs a person):**
- a fan that does not turn (only if its tach is wired, H6);
- a fan reading that stays wrong after one resend, or keeps changing;
- an LED driver error (H12).

**Not found at all with this firmware:**
- the LED light itself. The firmware cannot read the outputs back. A PCA9685 that lost power (H10), a failed driver or LED, or a wrong light level is only found with a meter;
- a board reset that restored older LED values while its fan speed stayed the same and its port name was reused;
- a fan at 1% reset to off (both read 0%; only rpm differs);
- flash save errors on a board, until that board resets.

**Hardware facts still to confirm on the bench:** fan readback is N% or N−1% (worked out from the MicroPython source, not measured); what the fan does while a board boots, before its program sets the fan (not measured: the earlier statement that it runs at full speed is withdrawn); whether Linux gives a quickly reseated board a new port name (H3); tach wiring on all 16 (H6).

**Other limits:**
- **Fan start below 30%:** a fan that stopped may not start again. The app detects that (if the tach works) but cannot prevent it. A firmware kick-start would; it needs its own bench test and a reflash of all 16 boards.
- **Board identity:** the app trusts the serial number Linux reports for each port. The protocol has no board ID.
- **An old export** cannot say what the boards were really running; the E1 check and your notes are what makes the switch-over correct.

---

## Where things are on the Pi

| What | Where |
|---|---|
| Saved settings (written on every change) | `~/Documents/SpecAC-HT/settings.json` |
| Copies of settings files the app did not use as they were (newest 20 kept) | `~/Documents/SpecAC-HT/settings.json.bad-YYYYmmdd-HHMMSS` |
| Copies of every accepted import | `~/Documents/SpecAC-HT/imports/` |
| App log, one line per command | `~/Documents/SpecAC-HT/logs/specac.log` (+ `.1` to `.5`) |
| Start-up log (clock wait, launch errors) | `~/Documents/SpecAC-HT/logs/startup.log` |
| Autostart entry | `~/.config/autostart/specac-ht.desktop` |
| Pre-upgrade export, report and new backup | `~/Documents/pre-upgrade-settings.json`, `pre-upgrade-report.txt`, `post-upgrade-settings.json` |
