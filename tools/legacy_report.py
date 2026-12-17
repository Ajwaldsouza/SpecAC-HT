#!/usr/bin/env python3
"""Read-only report on an export made by the previous version of the app (ea6ef60 and earlier).

Use it before upgrading, while the old app is still running: it opens no serial port and
writes nothing. It reads the export with the same rules the new app's Import uses and
prints, per chamber, the intensities, the enabled schedule windows, what each channel
should be doing at the given time, and the next schedule change. Check this against the
experiment protocol and the chambers themselves before importing.

    python3 tools/legacy_report.py EXPORT.json [--time HH:MM] [--mapping FILE]

--time     the clock time to evaluate (default: now)
--mapping  serial mapping file (default: microcontroller/microcontroller_serial.txt)
Exit status: 0 = report printed, 1 = the file would be refused by Import.
"""
import argparse
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "host"))
import led_control_gui as gui  # noqa: E402  (no side effects at import: no window, no port, no file)


def mapped_chambers(path):
    chambers = set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            match = gui.SERIAL_MAPPING_PATTERN.match(line.strip())
            if match and match.group(2).strip():
                chambers.add(int(match.group(1)))
    return chambers


def minutes(hhmm):
    h, m = map(int, hhmm.split(":"))
    return h * 60 + m


def next_change(cfg, now_hhmm):
    """(minutes from now, "HH:MM", description) of the next enabled schedule edge, or None."""
    now = minutes(now_hhmm)
    best = None
    for channel in gui.LED_CHANNEL_NAMES:
        sched = cfg["schedule"][channel]
        if not sched["enabled"] or sched["on_time"] == sched["off_time"]:
            continue
        for field, verb in (("on_time", "on"), ("off_time", "off")):
            wait = (minutes(sched[field]) - now) % (24 * 60) or 24 * 60
            if best is None or wait < best[0]:
                best = (wait, sched[field], f"{channel} {verb}")
    return best


def report(path, now_hhmm, mapped):
    with open(path, encoding="utf-8") as f:
        doc = gui.read_settings_text(f.read())
    settings = gui.parse_import_document(doc, mapped)  # refuses (ValueError) what Import would refuse
    if not settings["legacy"]:
        print(f"{path} is not an old export: it is a current settings file, and Import would accept it "
              f"(chambers {sorted(settings['chambers']) or 'none'}). Import shows its contents.")
        return 0
    print(f"Old export: {path}")
    print(f"Evaluated at {now_hhmm}, as if All Lights were ON (the old export does not record it).")
    print("Intensities are what the old app showed on screen, which may include edits that were never applied.\n")
    earliest = None
    for number in sorted(settings["chambers"]):
        cfg = settings["chambers"][number]
        duties = gui.compute_duties(cfg, now_hhmm, True)
        print(f"Chamber {number}")
        for channel in gui.LED_CHANNEL_NAMES:
            sched = cfg["schedule"][channel]
            window = f"schedule {sched['on_time']}-{sched['off_time']}" if sched["enabled"] else "no schedule"
            state = "ON " if duties[gui.LED_CHANNELS[channel]] else "off"
            print(f"  {channel:8} {cfg['intensity'][channel]:3}%  {window:24} now {state}")
        change = next_change(cfg, now_hhmm)
        if change:
            print(f"  next change: {change[2]} at {change[1]} (in {change[0] // 60} h {change[0] % 60:02d} min)")
            if earliest is None or change[0] < earliest[0]:
                earliest = (change[0], change[1], f"chamber {number} {change[2]}")
        print()
    print("Warnings:")
    warnings = []
    if settings["all_zero"]:
        warnings.append("every intensity is 0 with no schedule in chambers " + ", ".join(map(str, settings["all_zero"])) +
                        " (the old app showed 0 after a restart): find their real values before importing")
    warnings += ["skipped " + s for s in settings["skipped"]]
    missing = sorted(mapped - set(settings["chambers"]))
    if missing:
        warnings.append("not in the export (these panels stay 'not set'): chambers " + ", ".join(map(str, missing)))
    warnings.append(settings["fan_note"])
    for w in warnings:
        print("  - " + w)
    if earliest:
        print(f"\nEarliest schedule change: {earliest[2]} at {earliest[1]} "
              f"(in {earliest[0] // 60} h {earliest[0] % 60:02d} min). Upgrade well before or after it.")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("export")
    parser.add_argument("--time", default=datetime.now().strftime("%H:%M"))
    parser.add_argument("--mapping", default=gui.SERIAL_MAPPING_FILE)
    args = parser.parse_args()
    if not gui.valid_hhmm(args.time):
        parser.error("--time must be HH:MM")
    try:
        return report(args.export, args.time, mapped_chambers(args.mapping))
    except (OSError, ValueError) as e:
        print(f"Import would refuse this file: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
