#!/usr/bin/env python3
"""Read-only check before starting the new app on the Pi: what would it send at start?

The app restores its saved settings at start and sends them to every chamber. On a
first install there must be no settings file, or the app sends whatever an earlier
run left behind. This tool opens no serial port and writes nothing. It reads the data
folder the app would use and prints:
  - whether settings.json exists and whether the app would load it;
  - the app-wide switches, the fan setting and the chambers in it;
  - the intended outputs at this time after clock approval, per mapped chamber
    (worked out here from the file, independently of the app's own code);
  - earlier copies of bad settings files and the imports folder;
  - the chamber mapping file against the boards listed on USB now.

    python3 tools/preflight.py [--data DIR] [--time HH:MM] [--mapping FILE]

--data     data folder (default: the app's, ~/Documents/SpecAC-HT)
--time     the clock time to evaluate (default: now)
--mapping  serial mapping file (default: microcontroller/microcontroller_serial.txt)
Exit status: 0 = all 16 USB identities match and there is no saved state,
             2 = a settings file exists: read what it would send, then move it aside
                 or accept it,
             1 = invalid mapping, USB inventory or other error.
"""
import argparse
import os
import re
import sys
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "host"))
import led_control_gui as gui  # noqa: E402  (no side effects at import: no window, no port, no file)

CHANNEL_ORDER = ("UV", "FAR_RED", "RED", "WHITE", "GREEN", "BLUE")  # order of the values in SETALL


def minutes(hhmm):
    return int(hhmm[:2]) * 60 + int(hhmm[3:])


def lit(schedule, now):
    """Is a channel on at time now under this schedule? Written out here, not the app's."""
    if not schedule["enabled"]:
        return True
    start, end, t = minutes(schedule["on_time"]), minutes(schedule["off_time"]), minutes(now)
    if start == end:
        return True
    return start <= t < end if start < end else (t >= start or t < end)


def setall(cfg, now, master_on):
    if cfg is None or not master_on:
        values = [0] * 6
    else:
        values = [int(cfg["intensity"][c] / 100 * 4095) if lit(cfg["schedule"][c], now) else 0
                  for c in CHANNEL_ORDER]
    return "SETALL " + " ".join(str(v) for v in values)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", default=gui.DATA_DIR)
    parser.add_argument("--time", default=datetime.now().strftime("%H:%M"))
    parser.add_argument("--mapping", default=gui.SERIAL_MAPPING_FILE)
    args = parser.parse_args(argv)
    if not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", args.time):
        print(f"--time must be HH:MM, not {args.time!r}"); return 1
    try:
        mapping = gui.read_mapping(args.mapping)
    except (OSError, ValueError) as e:
        print(f"Cannot read the mapping file {args.mapping}: {e}"); return 1
    now = args.time
    path = os.path.join(args.data, "settings.json")
    print(f"Data folder: {args.data}")
    print(f"Mapping file: {args.mapping} ({len(mapping)} chambers)")

    try:
        listed = {sn: device for device, sn in gui.unique_ports(gui.list_board_ports())}
    except Exception as e:
        listed = {}
        print(f"USB boards: could not list them ({e})")
    if not listed:
        print("No chamber boards detected.")
    if listed:
        here = sorted(n for n, sn in mapping.items() if sn in listed)
        missing = sorted(n for n, sn in mapping.items() if sn not in listed)
        unknown = sorted(sn for sn in listed if sn not in mapping.values())
        print(f"USB boards: {len(listed)} listed; mapped chambers present: {here or 'none'}")
        if missing: print(f"  mapped but not listed now: chambers {missing}")
        if unknown: print(f"  listed but not in the mapping (they get temporary IDs, read-only): {unknown}")

    inventory_ok = set(listed) == set(mapping.values())
    if not inventory_ok:
        print("STOP: USB identities do not match the mapping. Resolve before migration.")
    held = os.path.exists(gui.off_marker(path))
    if held:
        print("OFF marker found. Startup will hold ALL MAPPED LIGHTS OFF, even without a settings file.")
        print("Resolve the interrupted OFF save before proceeding. Do not discard the marker.")
    folder = args.data
    if os.path.isdir(folder):
        copies = sorted(f for f in os.listdir(folder) if f.startswith("settings.json.bad"))
        if copies: print(f"Copies of bad settings files: {', '.join(copies)}")
        imports = os.path.join(folder, "imports")
        if os.path.isdir(imports):
            print(f"Imports folder: {len(os.listdir(imports))} files in {imports}")

    print()
    if not os.path.exists(path):
        print(f"No settings file ({path}).")
        if held:
            return 2 if inventory_ok else 1
        print("A first start loads nothing and sends nothing that changes an output.")
        return 0 if inventory_ok else 1

    try:
        with open(path, encoding="utf-8") as f:
            parsed = gui.parse_settings_document(gui.read_settings_text(f.read()), startup=True)
    except (OSError, ValueError) as e:
        print(f"A settings file exists but the app would NOT load it: {e}")
        print("At start the app will try to preserve a timestamped copy and skip this document.")
        print("Move it aside before the first start so the alert does not hide anything else.")
        return 2 if inventory_ok else 1

    if held:
        parsed["master_on"] = False
    print(f"A settings file exists and the app WOULD load it: {path}")
    print(f"  All Lights: {'ON' if parsed['master_on'] else 'OFF (every chamber held dark)'}")
    print(f"  Scheduler: {'running' if parsed['scheduler_running'] else 'stopped'}")
    fan = parsed["fan"]
    print(f"  Fans: {'not set by the app (no fan commands)' if fan is None else ('on at %d%%' % fan['speed'] if fan['enabled'] else 'off')}")
    print(f"  Chambers with settings: {sorted(parsed['chambers']) or 'none'}")
    for problem in parsed["problems"]:
        print(f"  skipped at start: {problem}")

    print(f"\nExpected output commands after clock sync, at {now} (to each mapped chamber that is plugged in):")
    sent_any = False
    for number in sorted(mapping):
        cfg = parsed["chambers"].get(number)
        lines = []
        if cfg is not None or not parsed["master_on"]:
            lines.append(setall(cfg, now, parsed["master_on"]))
        if fan is not None:
            lines.append(f"FAN_SET {fan['speed'] if fan['enabled'] else 0}")
        if lines:
            sent_any = True
            print(f"  chamber {number:2}: " + "; ".join(lines))
        else:
            print(f"  chamber {number:2}: nothing (not set: its board keeps its own values)")
    if not sent_any:
        print("  (nothing to any chamber)")
    print("\nIf this is a first install, these values are left over from an earlier run: move the file")
    print("aside (keep it) and run this again until it reports no settings file.")
    return 2 if inventory_ok else 1


if __name__ == "__main__":
    sys.exit(main())
