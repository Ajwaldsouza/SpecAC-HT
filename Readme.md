# Readme

# **SpecAC-HT Control System**

## **Overview**

SpecAC-HT controls six LED channels and a fan in each plant growth chamber. The Tkinter desktop app maps USB serial numbers to chamber numbers and runs the lighting schedules using the host computer’s local clock.

When you apply a setting, the app converts each channel’s percentage to a duty value from 0 to 4095. It queues one `SETALL` command with all six values on that chamber’s serial connection. The RP2040 firmware writes those values to the PCA9685 over I²C. A separate `FAN_SET` command controls the fan PWM output on the RP2040.

The firmware saves the most recent LED and fan outputs on the board and restores them on boot. Closing the desktop app stops schedule changes and leaves the last outputs in effect.

The app saves every setting you apply and picks up where it left off after a restart, a crash or a power cut: it shows the saved values, sends each chamber its settings and restarts the scheduler if it was running. A board that misses a command (unplugged, not answering) is retried every 30 seconds until it confirms. Every command and its result is logged. See [Where files are kept](#where-files-are-kept).

### Features

- **Multi-Channel LED Control**: Independent control of 6 LED channels (UV, Far Red, Red, White, Green, Blue)
- **Multiple Chamber Support**: Control up to 16 individual growth chambers
- **Scheduling Capability**: Set automatic ON/OFF cycles for each chamber
- **Fan Control**: Manage airflow with adjustable fan speed settings
- **Settings Management**: Export and import configuration settings
- **Chamber Mapping**: Persistent mapping between hardware and chamber numbers

## **Hardware Requirements**

- **Microcontroller**: Seeed Studio XIAO RP2040 boards
- **PWM Controller**: PCA9685 16-channel PWM controller modules
- **LEDs**: Multi-channel LED arrays (UV, Far Red, Red, White, Green, Blue)
- **Fans**: DC cooling fans with PWM speed control and tachometer feedback
- **Power Supply**: 5V for microcontroller and suitable power for LED arrays

## **Software Requirements**

- **Microcontroller**: MicroPython (>=1.19)
- **Host Computer**: Raspberry Pi 3 with Raspberry Pi OS (Debian 12 bookworm) and its desktop. Any computer with Python 3.10 or newer, Tkinter and pySerial also works (bookworm has Python 3.11).

## **Installation**

### Microcontroller Setup

1. Flash MicroPython onto XIAO RP2040 boards
2. Upload the microcontroller code files using `rshell`:

    ```r
    main.py
    pca9685.py
    ```

3. Connect the PCA9685 to the RP2040's I2C pins (SDA and SCL)
4. Connect LEDs to the corresponding PCA9685 channels
5. Connect fan PWM and tachometer pins

### Host Software Setup (Raspberry Pi)

1. Clone the repository

    ```sh
    git clone https://github.com/Ajwaldsouza/SpecAC-HT.git
    cd SpecAC-HT
    ```

2. Install the Python packages from Raspberry Pi OS. On bookworm, `pip install` into the system Python is blocked (PEP 668), so use `apt`:

    ```sh
    sudo apt install python3-serial python3-tk
    ```

3. Give your user access to the boards' serial ports, then log out and back in (or reboot):

    ```sh
    sudo usermod -aG dialout $USER
    ```

4. Update the chamber-to-serial mapping (if needed):
    - Edit `microcontroller/microcontroller_serial.txt` to match your chamber numbering
5. Set the time zone (schedules follow the Pi's local clock): `sudo raspi-config` → Localisation Options → Timezone. Check with `timedatectl`.
6. Launch the control software:

    ```sh
    python3 host/led_control_gui.py
    ```

### Start Automatically at Boot

1. Turn on desktop auto-login, so the desktop (and the app) starts without anyone logging in: `sudo raspi-config` → System Options → Boot / Auto Login → Desktop Autologin.
2. Install the autostart entry, as the user who logs in to the desktop (not with `sudo`):

    ```sh
    sh deploy/install_autostart.sh
    ```

    It writes `~/.config/autostart/specac-ht.desktop` and checks the steps above (packages, `dialout`, mapping file, auto-login). It changes nothing else.
3. Reboot. The app should open by itself and resume.

At boot, `deploy/start_specac.sh` waits up to 2 minutes for the clock to be synchronised over the network, then starts the app (and never starts a second copy). To stop starting at boot: `rm ~/.config/autostart/specac-ht.desktop`.


## **Usage Guide**

### Initial Setup

1. Start the LED Control GUI application
2. The app scans at startup. Click "Scan" to repeat discovery
3. The interface shows each mapped chamber, including a disconnected panel for any missing board. Every 30 seconds the app checks for returning boards by serial number. A board that missed startup receives its latest applied settings, including any All Lights OFF override, without a manual scan.
4. A chamber the app has no values for shows blank boxes and "(not set)" in its title: its board keeps running what it saved itself, and the app sends it nothing (except while All Lights OFF holds every chamber dark).

### Controlling LEDs

1. For each chamber, adjust the intensity (0-100%) for each LED channel. A blank box is not 0: to switch a channel off, type 0. A chamber that is not set needs all six values before it can be applied
2. Click "Apply" to send the settings to that chamber
3. Use "Apply All" to update all chambers at once. It checks every panel first: if any panel is invalid, nothing is applied, saved or sent anywhere, and every problem is listed. Chambers that are not set and still blank are left alone, and the status bar names them
4. Click "All Lights OFF" to hold every LED channel at zero, including during scheduled changes, rescans and restarts. Click "All Lights ON" to restore the applied settings and schedule windows. If some chambers have no values, the app lists them first: they stay dark until values are applied
5. A value, time or En tick you have changed but not applied shows in blue, and the panel title says "unapplied changes: press Apply". Nothing is sent until you click "Apply" or "Apply All", which apply the whole panel at once; the scheduler and "All Lights ON" always use the applied values
6. Each chamber panel shows how its board is doing:

   | Panel text | Meaning |
   |---|---|
   | `OK · LEDs sent 14:03 (not measured) · fan 50% 1890 rpm at 14:05` (green) | On the current connection the board confirmed every value, and a health check in the last 70 s, taken after the fan value was confirmed, read the fan back consistently (N% reads back as N% or N−1%) with the fan turning. The LED light itself is never measured |
   | `Sending...` | Values on their way |
   | `Health check pending` / `Health check overdue (last at 14:01)` | No fan reading yet on this connection or for this fan value, or none in the last 70 s |
   | `Not responding since 14:05, retrying` (red) | The board does not answer; the app resends every 30 seconds |
   | `LED driver error since 14:05: ... (fan still set and checked)` (red) | The board answered with an error from its LED driver (e.g. I2C). Its fan is still set and checked. Also `Fan error`, `Health check error` (an impossible reading) |
   | `Disconnected, checking every 30 s` (red) | The board is on no USB port |
   | `Fan reads 0 rpm at 50%: check fan or tach` (orange) | The fan is driven but its tachometer reports nothing on two checks in a row: stalled, or the tach wire is not connected. Also raises an alert |
   | `Fan reads 10%, not the 50% sent: check board` (orange) | The reading stayed wrong after one resend. Also `Fan readback keeps changing: automatic resends stopped` after 3 resends in an hour |
   | `Not set: board keeps its own values` | The app has no values for this chamber |

7. Every 30 seconds each present board gets a read-only check (`FAN_STATUS`, nothing written to flash), after any values it still needs. Unmapped boards get this check too, but no command that changes an output. If its fan reading differs from what it confirmed, or it reappears under a new port name, it has reset or been replugged, so its values are sent again. The same wrong reading after one resend raises an alert instead; and a board gets at most 3 such resends an hour, then an alert and no more until you press Apply for it. A reset that leaves the fan speed as it was cannot be seen this way
8. Problems that need a person (unreadable saved settings, a stalled fan, a failed save) show as a red line at the top of the window until clicked, and are logged as `ALERT:`. Each is raised once per occurrence

### Scheduling

1. Enter the ON and OFF times for a channel as four digits (for example, `2000` and `0800` for an overnight window)
2. Check "En" to use that channel’s times, then click "Apply". Ticking or unticking En is an edit like any other: nothing is sent until "Apply" or "Apply All". Times must be four digits; En refuses an invalid time, and "Apply" refuses an incomplete time and says which one
3. Click "Start Scheduler" and leave the app running for automatic transitions. Each start immediately recalculates enabled channels using the current time and applied values. All Lights OFF still takes precedence. The ON minute is included and the OFF minute is excluded. Equal times select the full day.

### Fan Control

One fan setting covers every mapped chamber. Boards without a mapping entry get no fan commands (only the read-only check). Until a fan speed is applied, the app sends no fan commands and each board keeps its own saved speed. The line next to the buttons shows the current setting.

1. Type a speed (0-100%) and click "Apply Fans". This is the only button that reads the speed box; a typed but unapplied speed shows in blue
2. 0 turns the fans off and keeps the last speed for "Turn Fans ON"
3. Below 30% a stopped Delta fan may not start (datasheet), so the app asks whether to use 30% or keep the lower value. Values below 30% from saved settings or imports are kept and shown with a warning, never changed silently
4. "Turn Fans OFF" sends 0 and keeps the speed; "Turn Fans ON" uses the applied speed (never an unapplied edit, and never an invented default). A typed but unapplied speed stays in the box, in blue

### Saving/Loading Settings

1. Settings are saved automatically every time you apply something; there is nothing to do before closing or rescanning
2. Use "Export" to save the applied settings for mapped chambers and the current global controls. Temporary IDs and pending edits are excluded.
3. Use "Import" to select an export or `settings.json`. Review the listed chambers and global controls. "Yes" applies and saves them. "No" leaves the editor and the running settings unchanged.
4. An import replaces only the listed chambers' LED settings. Master lights and scheduler changes affect the whole installation. A fan setting applies to every mapped fan. An omitted global control keeps its current value.
5. Each imported chamber must contain intensities and schedules for exactly the six channels, with times written HH:MM. The app rejects the entire import if it finds invalid data, a repeated key, an unmapped chamber, a chamber fan that differs from the app-wide fan (or has none to match) or a file from a newer version. The saved `settings.json` is read with the same rules at startup.
6. **Exports from the previous version** (no `"format"` line) are handled differently, because they record what was on screen (including unapplied edits, and zeros if the old app had been restarted), and their fan entries only record the last fan command of that session. Such a file only fills the chamber panels, in blue, for you to check: nothing is applied, saved or sent until you press "Apply" or "Apply All", and All Lights, the scheduler and the fans are not changed. Fan entries, temporary IDs (1000+) and chambers not in the mapping are skipped and listed. `python3 tools/legacy_report.py <export>` prints the same information without opening any port (see `docs/DEPLOY_AND_TEST.md`).
7. A copy of every accepted import is kept in `imports/`.

## **Where files are kept**

Everything the app writes is in `~/Documents/SpecAC-HT/`:

| File | What it is |
|---|---|
| `settings.json` | Applied settings, saved on every change and loaded at startup. Same layout as an export. |
| `settings.json.bad-YYYYmmdd-HHMMSS` | A copy of a settings file the app did not use as it was, made before anything in it is dropped (the newest 20 are kept). A file that cannot be read, or whose All Lights or scheduler switch is missing or uncertain, loads nothing: the app sends nothing and shows an alert. A file with one bad chamber loads the others; that chamber stays not set. If no copy can be made, nothing is loaded and the app does not save over the file. |
| `imports/` | A time-stamped copy of every accepted import. |
| `logs/specac.log` | The app's log: every command sent, its result and timing, errors and retries. Rotates at 5 MB, keeping 5 old files. |
| `logs/startup.log` | Boot messages from `deploy/start_specac.sh`: clock synchronisation, and any error before the app's own log starts. |

On the very first start there is no `settings.json` (check with `python3 tools/preflight.py`, which reads the folder and prints what the app would send at start, without opening any port): every panel shows "(not set)" with blank boxes while the chambers keep running what they saved themselves. Import your last export, or enter values and click "Apply". Unmapped boards (temporary IDs 1000+) are not saved, because their numbers can change between scans. The upgrade from the previous version is described step by step in `docs/DEPLOY_AND_TEST.md`.

## **Clock, Time Zone and Daylight Saving**

Schedules follow the Pi's local clock. The Raspberry Pi 3 has no battery-backed clock: at boot it starts from the time it last saved and is corrected over the network. The start script waits for that; without a network it starts after 2 minutes with a warning in `logs/startup.log`, and schedules correct themselves when the clock does.

On daylight-saving change days, windows stay on wall-clock time: `0800`–`2000` still switches at 08:00 and 20:00 local time, so that day's light period is one hour shorter or longer in real time. A window crossing 02:00–03:00 is affected the same way.

## **Project Structure**

```r
specac-ht/
├── microcontroller/
│   ├── main.py                # MicroPython code for XIAO RP2040
│   ├── pca9685.py             # PCA9685 PWM driver
│   └── microcontroller_serial.txt  # Chamber to serial number mapping
├── host/
│   ├── led_control_gui.py     # GUI application for controlling the system
│   └── tests/test_logic.py    # Unit tests (no hardware needed)
├── deploy/
│   ├── start_specac.sh        # Waits for the clock, then starts the app
│   ├── specac-ht.desktop      # Autostart entry template
│   └── install_autostart.sh   # Installs the autostart entry and checks the setup
├── tools/
│   ├── fake_board.py          # Board simulator (pseudo serial ports)
│   ├── regression.py          # End-to-end checks of the app against the simulator
│   └── legacy_report.py       # Read-only report on an export from the previous version
├── docs/
│   ├── HARDWARE.md            # Hardware reference and fixed signal settings
│   └── DEPLOY_AND_TEST.md     # Upgrade procedure and tests on the real hardware
└── README.md
```

## **Testing**

No hardware is needed. From the repository root:

```sh
python3 -m unittest discover host/tests
python3 tools/regression.py            # add --long for checks at the real 30 s interval
```

The regression script runs the real app against simulated boards (macOS or Linux) and prints one line per check. It briefly opens the app's window a few times.
To try the app by hand against simulated boards, run `python3 tools/fake_board.py` in one terminal and follow the command it prints for starting the app. The window title includes “Simulator”. With `SPECAC_SIM_PORTS` set, the app keeps settings and logs in `~/Documents/SpecAC-HT-Simulator/` by default. A separate `SPECAC_DATA_DIR` can be used for a disposable test run.

## **Chamber Mapping**

The system maps serial numbers to chamber numbers using the `microcontroller_serial.txt` file with the format:

```r
chamber_number:serial_number
```

For example:

```r
1:4150323038323713000a8f9b56034378
2:4150323038323710003e0d9b56034378
```

When boards are detected without a mapping entry, they will be assigned a temporary ID (1000+) and a warning will be displayed.

## **Scheduling**

The system supports independent scheduling for each LED channel:

- **Time Format**: Enter times in HHMM format (e.g., 0800 for 8:00 AM)
- **Per-Channel Control**: Each LED channel can have its own ON/OFF schedule
- **Visual Indicators**: Active channels are highlighted in green, inactive in red
- **Enable/Disable**: Use the checkbox to activate scheduling for each channel

## **Troubleshooting**

- **No Boards Detected**: Ensure the XIAO RP2040 boards are connected via USB and have the correct firmware
- **Permission denied on /dev/ttyACM...**: Your user is not in the `dialout` group (see Host Software Setup, step 3)
- **"Not responding since ..., retrying"** or **"Disconnected, checking every 30 s"**: The chamber's board is not answering or is on no USB port. Nothing is lost: the app retries every 30 seconds and the panel shows "OK" once the board confirms. A board that is replugged is found again by its serial number, even under a new port name, and gets its values again. Details are in `logs/specac.log`
- **"Fan reads 0 rpm"**: the fan is driven but its tachometer reports 0. Check the fan, and whether its tach wire is connected. A fan below 30% may not start from a stop
- **"Turn Fans ON" says no fan speed has been applied**: type a speed and click "Apply Fans" once
- **Settings did not come back after a restart**: Look for `settings.json.bad-*` copies and the alert or log message about them
- **App did not start at boot**: Check `logs/startup.log`, desktop auto-login, and that `~/.config/autostart/specac-ht.desktop` exists
- **Communication Errors**: Check USB connections and verify the microcontroller is running properly
- **LED Not Responding**: Verify the wiring between the PCA9685 and LED channels
- **Fan Not Responding**: Check PWM and tachometer connections. The panel shows the fan duty and rpm the board reports
- **Invalid Time Format**: Ensure times are entered in HHMM format (e.g., 0800, 1730)
- **Settings Not Applying**: Use the "Apply" button for individual chambers or "Apply All" for all chambers

---

### Code by Jamie Lawson and Ajwal Dsouza

Developed using Github Co-pilot in Visual Studio Code
