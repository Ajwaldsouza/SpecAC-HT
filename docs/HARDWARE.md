# SpecAC-HT hardware reference

What the deployed hardware is and the limits that software changes must respect. Sources: the code in this repo, the owner's description of the installation (December 2026), the SparkFun PicoBuck documentation, and the Delta EFC0812DB-F00 specification (sample rev 00, 27 Jun 2007).

## System at a glance

```
Raspberry Pi 3 (Debian 12 bookworm, Ethernet)
  └─ one powered USB hub
       └─ 16 × Seeed XIAO RP2040 (MicroPython), one per chamber
            ├─ I²C → PCA9685 (0x40) → PicoBuck LED drivers → 6 LED channels
            ├─ D1 → fan PWM (yellow wire)
            └─ D0 ← fan tachometer (blue wire)
```

## Host computer

| Item | Value |
|---|---|
| Board | Raspberry Pi 3: quad-core Cortex-A53, 1 GB RAM |
| OS | Debian GNU/Linux 12 (bookworm), which ships Python 3.11 |
| Network | Wired Ethernet |
| USB | All 16 controllers share one powered USB hub. On the Pi 3, the USB ports and Ethernet share one USB 2.0 link. That is ample for line-based serial traffic. |

Constraints for software:

- **No system-wide pip install.** Bookworm marks the system Python as externally managed (PEP 668), so `pip install pyserial` fails. Use `sudo apt install python3-serial python3-tk`, or a virtual environment.
- **Serial port access.** The user running the app must be in the `dialout` group to open `/dev/ttyACM*`.
- **Port names are not stable.** `/dev/ttyACM*` numbering can change between boots and replugs. Identify boards by USB serial number, as the code already does.
- **No real-time clock.** The Pi 3 gets its time from NTP over the network. If the network is down at boot, the clock and every schedule based on it will be wrong. Check `timedatectl` for `System clock synchronized: yes`.
- **Limited resources.** Memory and CPU are modest. A large Tk interface redraws slowly. A headless service with a lightweight web interface is feasible over the Ethernet link.

## Chamber controller

| Item | Value |
|---|---|
| Board | Seeed Studio XIAO RP2040: dual Cortex-M0+ at 133 MHz, 264 KB SRAM, 2 MB flash |
| Firmware | MicroPython 1.25.0-preview, Seeed XIAO RP2040 board build (mpy 4870 reported). The code relies on the board-specific names `Pin.board.D0/D1/LEDR/LEDG/LEDB`. |
| USB | Serial over USB (CDC), VID `0x2E8A`, PID `0x0005`. The baud rate setting has no effect. |
| Identity | USB serial number → chamber number via `microcontroller/microcontroller_serial.txt` (16 entries) |
| Reflashing | Possible when needed |
| Persistence | Last LED and fan values are saved to flash (`led_state.json`, `fan_state.json`) and restored at boot |
| Status LED | Onboard RGB, on when the pin is low: yellow at startup, green when ready or after a good command, blue while busy, red on error |

### Pin use

| XIAO pin | RP2040 GPIO | Use |
|---|---|---|
| D0 | GP26 | Fan tachometer input, internal pull-up, counts falling edges |
| D1 | GP27 | Fan PWM output, 25 kHz |
| D4 / D5 | GP6 / GP7 | I²C1 SDA / SCL → PCA9685 |
| D2, D3, D6–D10 | GP28, GP29, GP0, GP1, GP2, GP4, GP3 | Free. D2/D3 have ADCs, suitable for the planned thermistors. |

## LED dimming

| Item | Value |
|---|---|
| PWM controller | PCA9685, I²C address `0x40`, 12-bit (0–4095) |
| PWM frequency | Requested as 1000 Hz. The prescaler is 6, which gives about **872 Hz**. |
| Channels used | 0 UV, 1 FAR_RED, 2 RED, 3 WHITE, 4 GREEN, 5 BLUE. Channels 6–15 are unused. |
| LED drivers | SparkFun PicoBuck: 3 channels per board, 6–36 V input, 330 mA per channel (660 mA with the solder jumper bridged), Diodes Inc. AL8805 constant-current buck regulators |
| Downstream wiring | Described as "feeds MOSFETs". Not yet confirmed: whether a discrete MOSFET stage sits between the PCA9685 and the PicoBuck inputs, or whether this refers to the AL8805's own switch. |

### Decision: the dimming signal stays exactly as it is

The circuit between the PCA9685 and the LEDs is not fully known, but the current signal works in all 16 chambers. Software upgrades must therefore leave the electrical signal unchanged:

| Property | Fixed value |
|---|---|
| Prescaler | **6**, about 872 Hz. Set it as an explicit value. Do not "correct" it to a true 1000 Hz. |
| Output stage | PCA9685 power-on default: totem-pole, not inverted. The code never writes MODE2. Do not change this. |
| Polarity | Duty 0 is dark and 4095 is full brightness, as today |
| Fully off | Use the PCA9685 full-off bit (`pwm(ch, 0, 4096)`), as the current driver does |
| Fully on | Use the full-on bit (`pwm(ch, 4096, 0)`) |
| Channel map | 0 UV, 1 FAR_RED, 2 RED, 3 WHITE, 4 GREEN, 5 BLUE |

Anything else is fair game: what duty is sent, when it is sent, where schedules run, how values are stored, the protocol and the UI. Dimming improvements happen in software, never by changing the signal. Examples are finer steps within 0–4095, per-channel calibration tables measured with a light meter, and gradual sunrise and sunset ramps.

Other constraints:

- **Drive current.** Maximum LED current is set by a hardware jumper and cannot be changed in software.
- **Low-duty behaviour.** Output at low duty cycles may be nonlinear. Correct it with calibration in software.
- **Dimming resolution.** The UI's 1% steps equal about 41 PCA9685 counts. Finer steps are available if needed.

## Fan: Delta EFC0812DB-F00

| Item | Value (datasheet) |
|---|---|
| Size | 80 × 80 × 15 mm, two ball bearings, 67 g |
| Voltage | 12.0 V rated, 7.0–12.6 V operating |
| Current / power | 0.33 A / 3.96 W typical, 0.50 A / 6.0 W maximum |
| Speed | 3800 RPM at 100% |
| Airflow / pressure | 48.8 CFM (1.38 m³/min) free air, 4.35 mmH₂O at zero flow |
| Noise | 41 dB(A) |
| Environment | −10 to +60 °C, 5–90 % RH. Rated life 70,000 h at 40 °C. |
| Wires | Black −, Red +12 V, **Blue tachometer**, **Yellow PWM** |
| Protection | Locked-rotor current shutdown with automatic restart. Survives reversed power polarity. |

### PWM input (yellow)

- Logic high ≥ 2.8 V (max 20 V); logic low ≤ 0.8 V. The RP2040's 3.3 V output is a valid high.
- Preferred frequency is 20 kHz. The firmware's 25 kHz works. The datasheet's "30–300 KHZ" range line conflicts with its own 20 kHz preferred point, so treat it as a misprint.
- Internally pulled up to 5 V ± 1.5 V through 100 kΩ (1 MΩ to ground), so an unconnected yellow wire sits at about 4.5 V.
- **An undriven wire means full speed.** Whenever the RP2040 is not driving the pin (unpowered, in the bootloader, during reflashing, before `main.py` runs, or after a crash), the fan runs at full speed. That is a safe failure mode.
- The pull-up leaks a few tens of µA into the RP2040 pin when the pin is high or undriven. That level is normally harmless.

| Duty | RPM (ref.) | Current (ref.) |
|---|---|---|
| 100 % | 3800 | 0.33 A |
| 75 % | 3100 | 0.21 A |
| 50 % | 2200 | 0.10 A |
| 25 % | 1100 | 0.04 A |
| 0 % | 0 (stops) | 0 |

- **Starting from a stop needs 30% duty.** The fan is only guaranteed to start from a dead stop at 30% duty or more (at 20 kHz). A setting below 30% may leave a stopped fan stalled. The firmware should briefly kick-start at 100% (or at least 30%), then drop to the target.

### Tachometer output (blue)

- Open collector, V_CE(sat) ≤ 0.5 V, I_C ≤ 5 mA, external pull-up voltage ≤ 12.6 V. The RP2040's internal pull-up to 3.3 V is within spec.
- **2 pulses per revolution** (4-pole motor), so **RPM = pulses per second × 30**. Full speed is about 127 Hz.
- With the rotor locked, the output stays at a constant level. A tach reading of zero while duty is above zero means a stall or a disconnected fan.
- Keep the tach wire away from the power leads. If readings are noisy, add an external pull-up (for example 10 kΩ to 3.3 V).
- The current firmware counts pulses over 1-second windows, which gives 30 RPM resolution. `FAN_STATUS` reports this count, but the host does not use it yet.

## Planned additions (not yet wired)

- **Thermistors** per chamber, likely on the free ADC pins D2/D3. Deferred.

## Open questions

- Is there a discrete MOSFET stage between the PCA9685 and the PicoBuck dimming inputs? This no longer blocks any work, because the dimming signal is frozen (see above).
- Which PicoBuck solder jumpers are bridged (330 or 660 mA per channel), and what is the LED supply voltage?
- Do any chambers use the extra PicoBucks (PCA9685 channels 6–11)?
- What supplies the fans' 12 V, and is it shared with the LED supply?
- Do all 16 boards run the same MicroPython build?
