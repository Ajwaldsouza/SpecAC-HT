# Deploying and Testing the New Version on the Pi

This guide moves the Raspberry Pi from the old version of SpecAC-HT (commit `ea6ef60` or earlier) to the new one, then tests it on the real chambers. Do it in order. Each step says:
- what to do;
- the command to run;
- what you should see if it works;
- what to do if it doesn't.

**The rule throughout:** no chamber may get light, darkness, a spectrum or an airflow that nobody chose. The procedure is built so that:
- nothing is sent to a board until you have checked what will be sent;
- All Lights OFF, if you use it, is restored *before* anything else is sent.

## What changed

| Change | What it means for you | Checked in |
|---|---|---|
| Settings kept apart from the screen | Typed values only take effect when you press Apply; blank is never read as 0 | G5, H1 |
| Chambers that were never set stay "not set" | Their boards keep running their own saved values; Apply All and En leave them alone | F2, G5 |
| Old exports only fill the screen | Importing an export from the old version sends nothing, changes no switch and ignores its fan entries | E1, G4 |
| One fan setting, never invented | Turn Fans ON uses the applied speed. 0 means off. Below 30% asks first. No hidden 50% default | G7, H6 |
| Resend until confirmed, on the current connection | A board that was replugged or reset gets its values again, even under a new port name | H2, H3, H4 |
| 30 s health check | Each board's fan duty and rpm are read every 30 s (read-only). A board that reset by itself is found and corrected; a fan that does not turn raises an alert | H3, H5, H6 |
| Strict settings files | A misspelt, repeated or newer-version entry is refused, never read as something else | D1 |
| Alerts | Problems that need a person stay as a red line at the top of the window until clicked | H6 |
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
- [ ] **Fans:** the number in the fan speed box, and whether the fans are turning.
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
  - the list includes "Load old exports onto the screen only, never straight onto the boards" and "Check every board every 30 s and show what it reports";
  - `tools/` has `fake_board.py`, `regression.py` and `legacy_report.py`;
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
- **If it prints fewer:** a board with no line gets a temporary number of 1000 or more. It is not saved, gets no fan commands, and its values in an old export are skipped. Add the missing lines first.

---

## Part D: Automatic tests (no real board is touched)

Both tests use simulated boards and a temporary folder. They never open the USB ports or your real `~/Documents/SpecAC-HT`.

### D1. Unit tests

```bash
cd ~/SpecAC-HT
python3 -m unittest discover host/tests
```

- **Works if:** the last lines are `Ran 84 tests in ...s` and `OK`. A few lines of log text above them are normal.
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

Start Part G **at least 60 minutes before** the earliest schedule change in the report, or after it. Someone must be present for all of Part G. The scheduler does not run between G1 and G6, about 30 minutes; the boards hold their current values during that time.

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
| Wait 30 s after the scan | Every panel title ends in "(not set)" with blank boxes. Panels read `Not set: board keeps its own values · fan 0% 0 rpm`. The fan line reads "Fans: not set by this app". |
| **Import** your `pre-upgrade-settings.json` | A "Load Old Export" question listing the chambers, any skipped entries and the fan note. Answer **Yes**: the panels fill in **blue**. In Terminal 1, `status` shows every board unchanged. |
| Press **All Lights OFF**, then **Apply All** | Every board gets `SETALL 0 0 0 0 0 0` and nothing else. Panels go green `OK HH:MM`. |
| Press **All Lights ON** | Each chamber gets its own values. Check two of them against the report with `status`. |
| Type `40` in the fan box, press **Apply Fans** | Every mapped board's fan goes to 40. Within 30 s the panels show `fan 40% ... rpm`. |
| Type `20`, **Apply Fans** | A question about 30%. Press **Cancel**: nothing changes. |
| `forget 2` then `reboot 2` in Terminal 1 | Board 2 comes back all off on a new port. Within about 30 s it gets its values back by itself. The log shows `now listed on ...: it was replugged or reset`. |
| `stall 3` in Terminal 1 | Within about a minute, panel 3 turns orange `Fan reads 0 rpm at 40%: check fan or tach`, and a red alert line appears at the top. `unstall 3` clears the panel. Click the alert to dismiss it. |
| `unplug 4` | Within 30 s panel 4 reads `Disconnected, checking every 30 s`. `replug 4` brings it back to green. |

To finish:
1. Close the app.
2. Type `quit` in Terminal 1.
3. Remove the rehearsal folder: `rm -rf /tmp/specac-sim`

---

## Part G: The switch-over

Nothing is sent to any board until step G3 or G5. Read each step before doing it.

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
- **Within about 30 s** each panel adds what its board reports, for example `Not set: board keeps its own values · fan 59% 1770 rpm`.
  - Check the fan figures against your A1 notes. The board reports one percent below the set speed for most speeds; 50% reads as 49%.
  - A chamber showing `0 rpm` while its fan should turn: note it, and check it in H6.
- **If fewer than 16 boards are found:** check the hub's power and cables, run `ls /dev/ttyACM*` (expect 16 entries), and restart the app.
- **If any chamber number is 1000 or above:** its serial number isn't in the mapping file (C4). Close the app, fix the file, start again.

### G3. If the old app was holding All Lights OFF: restore it first

Only if A1 says the button read "All Lights ON":

- **Do:** press **All Lights OFF** (the button then reads "All Lights ON"). Leave the scheduler stopped.
- **Works if:**
  - nothing visibly changes, because the chambers were already dark;
  - the log shows 16 `SETALL 0 0 0 0 0 0` lines, each `result=OK`:

    ```bash
    grep "CMD chamber" ~/Documents/SpecAC-HT/logs/specac.log | tail -16
    ```

### G4. Load the export onto the screen

- **Do:** press **Import** and choose `~/Documents/pre-upgrade-settings.json`.
- **Works if:**
  - a "Load Old Export" question lists the chambers it will fill, anything skipped, the all-zero chambers and the fan note, the same as the E1 report. Answer **Yes**;
  - the panels fill with the export's values in **blue** (shown, not applied);
  - the status bar says `Loaded ... for checking: press Apply or Apply All to send it (nothing sent yet).`;
  - **no new `CMD` line** appears in the log, and no chamber changes;
  - a copy is kept: `ls ~/Documents/SpecAC-HT/imports/`.
- **Then:** type in the corrections from your E1 printout. For an all-zero chamber, type its real values; for a skipped one, type its values into the right chamber's panel. A chamber you leave blank stays "not set".

### G5. Check every panel, then Apply All

- **Do:**
  1. Page through all chambers. Compare each panel with your E1 printout: intensities, On/Off times, **En** ticks.
  2. Press **Apply All**.
- **Works if:**
  - every filled panel turns from blue to black;
  - its title loses "(not set)";
  - its status goes green `OK HH:MM`;
  - blank panels stay "(not set)" and the status bar names them. Their chambers are untouched, except while All Lights OFF is held, which sends zeros to every chamber;
  - if G3 was done, every chamber stays dark: the log shows only `SETALL 0 0 0 0 0 0`;
  - otherwise each chamber's lights match what the report said for *now*. Apply follows the schedule windows even with the scheduler stopped, as the old app did.
- **Check the log:**

  ```bash
  grep "CMD chamber" ~/Documents/SpecAC-HT/logs/specac.log | tail -20
  ```

  There is one `SETALL ... result=OK` per applied chamber.
- **If a panel shows a popup or red text:**
  - "invalid ... no value for ...": a box in that panel is blank. Type the value (0 for off).
  - Red status text: that board didn't answer. The app keeps retrying every 30 s.

### G6. Scheduler

Only if A1 says the scheduler was running:

- **Do:** press **Start Scheduler**.
- **Works if:** the button reads "Stop Scheduler". Each channel with **En** ticked is shaded light green inside its window and light red outside it. No chamber changes unless the schedule says it should be in a different state now.

### G7. Fans

- **Do:** type the speed from your A1 notes and press **Apply Fans**. Type 0 if the fans were off.
  - Below 30% the app asks first: **Yes** uses 30%, **No** keeps your value.
  - Only keep a value below 30% if the protocol requires it, and see H6.
- **Works if:**
  - the fan line reads `Fans: ON at N%` (or `Fans: OFF`);
  - within 30 s each panel shows about N−1% and a non-zero rpm. The rpm should not change if the speed matches what the boards were already running.

### G8. The saved settings

```bash
python3 -m json.tool ~/Documents/SpecAC-HT/settings.json | head -30
grep -c '"chamber_' ~/Documents/SpecAC-HT/settings.json
```

- **Works if:**
  - `"format": 1`;
  - `"master_on"` is `false` if G3 was done, else `true`;
  - `"scheduler_running"` matches G6;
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
  - within about 35 s of plugging back in, it gets its values and turns green `OK HH:MM`, without pressing Scan;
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
  - every panel goes red `Disconnected, checking every 30 s`, then green within 60 s of power returning;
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
  - the time in each green `OK HH:MM` panel moves on every 30 s or so;
  - the XIAO's blue status light blinks briefly every 30 s on each board. That blink is the check.
- **If `CMD` lines keep appearing for one chamber:** look for `fan reads ...% but ...% was confirmed` in the log. After one resend the app stops and raises an alert instead.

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

The PCA9685 may lose its settings when its power drops while the XIAO keeps running. **The app cannot detect this:** the firmware has no way to read the LED outputs back.

- **Do:** in a chamber where it is acceptable, switch the LED supply off for 10 s and on again.
- **Record** whether the lights come back as they were. If not, pressing that chamber's **Apply** sends its values again. Note it as a known limit, and consider a UPS for the LED supply.

### H11. Status light and an unmapped board (no disturbance)

- Check whether the XIAO boards' green status light and the blue blink every 30 s can reach the plants. Cover them if so.
- An unmapped replacement board appears with a number of 1000 or more after a **Scan**. It gets no fan commands, and its old chamber's panel says `Disconnected`. Add its serial to the mapping file and restart the app.

---

## Part I: Go / no-go

Deploy for unattended running only if **all** of these hold:

- [ ] D1 and D2 pass on the Pi (the `--long` run included).
- [ ] Every warning in the E1 report is resolved.
- [ ] No chamber changed state during G1–G4, checked by eye on all 16 and with a meter on at least 3.
- [ ] All 16 panels show the expected fan duty with rpm above 0, or a tach fault is noted for that chamber (H6).
- [ ] H2 and H3 recover within 35 s; H4 recovers within 60 s.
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
  - no `ALERT`, `ERROR` or `FAILED` lines, other than those from your tests in Part H;
  - `CMD` lines appear only at the scheduled change times. The second command counts them per minute; check the minutes against your schedules;
  - the third command prints `0`, or only a few from your own tests. Each reconnect or detected reset resends that board's values, which is a write to its flash. Lines that keep coming for one chamber point to a loose cable or a failing board;
  - no tracebacks;
  - `specac.log` grows by well under 5 MB a day (it rotates at 5 MB, keeping 5 old files);
  - the app uses little CPU in `top`.
- **If one chamber keeps showing `FAILED` or `No response`:** check its cable and the hub port.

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

To come back to the new version later:

```bash
git switch master
sh deploy/install_autostart.sh
```

---

## Limits that remain after this upgrade

- **LED outputs cannot be verified by the app.** The firmware cannot read them back. A PCA9685 that lost its settings, a failed driver or LED, or a wrong light level is only found with a meter.
- **Fan rotation** is only as good as each chamber's tach wiring (H6). Below 30%, a fan that stopped may not start again. The app detects that (if the tach works) but cannot prevent it. A firmware kick-start (100% for about 2 s when starting from a stop, and at boot) would; it needs its own bench test and a reflash of all 16 boards.
- **Board identity:** the app trusts the serial number Linux reports for each port. The protocol has no board ID.
- **Flash save errors** on a board are hidden by the firmware until that board resets. The app then corrects it (H3).
- **An old export** cannot say what the boards were really running; the E1 check and your notes are what makes the switch-over correct.

---

## Where things are on the Pi

| What | Where |
|---|---|
| Saved settings (written on every change) | `~/Documents/SpecAC-HT/settings.json` |
| Unreadable settings file, kept for inspection | `~/Documents/SpecAC-HT/settings.json.bad` |
| Copies of every accepted import | `~/Documents/SpecAC-HT/imports/` |
| App log, one line per command | `~/Documents/SpecAC-HT/logs/specac.log` (+ `.1` to `.5`) |
| Start-up log (clock wait, launch errors) | `~/Documents/SpecAC-HT/logs/startup.log` |
| Autostart entry | `~/.config/autostart/specac-ht.desktop` |
| Pre-upgrade export, report and new backup | `~/Documents/pre-upgrade-settings.json`, `pre-upgrade-report.txt`, `post-upgrade-settings.json` |
