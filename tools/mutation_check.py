"""Reopen one protection at a time in disposable copies, never in the checkout.

M01 through M31 adapt the independent review's 38 cases to the current host.
Run with no arguments for all cases, or give exact IDs such as M12b M33.
Only an assertion failure counts as a detection. Review the failing test names.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
G = "host/led_control_gui.py"
M = [
 ("M01 En commits and sends", G,
  "            self.refresh_edit_colours(board_idx, channel_name)\n        except tk.TclError: log.warning(f\"Warn: Widget error updating schedule",
  "            self.refresh_edit_colours(board_idx, channel_name)\n            self.apply_board_settings(board_idx)\n        except tk.TclError: log.warning(f\"Warn: Widget error updating schedule"),
 ("M02 superseded check before write removed", G,
  'if still_wanted is not None and not still_wanted():\n                        return None, "superseded before dispatch"', 'if False:\n                        return None, "superseded before dispatch"'),
 ("M03 OFF priority over fan restore removed", G, 'if kind == "leds" and not self._is_newest(kind, generation):', "if False:"),
 ("M04 fan reading not tied to the connection", G, "current = seen is not None and board.observed_conn == board.conn_id", "current = seen is not None"),
 ("M05 fan readback tolerance +/-2", G, "return observed in (target - 1, target)", "return abs(observed - target) <= 2"),
 ("M06 resend budget unlimited", G, "MISMATCH_RESENDS_PER_HOUR = 3 ", "MISMATCH_RESENDS_PER_HOUR = 1000 "),
 ("M07 LED error stops the fan (no independence)", G, "failed.add(kind)", "return"),
 ("M08 duplicate global keys accepted", G, "if repeated.intersection(SETTINGS_GLOBAL_KEYS):", "if False:"),
 ("M09 Apply All applies valid panels despite errors", G,
  "        if problems:\n            log.warning(\"Apply All refused", "        if False:\n            log.warning(\"Apply All refused"),
 ("M10 Apply sends even when the save failed", G,
  "if not self.save_settings(chambers={**self.chamber_settings, chamber: cfg}):",
  "if not (self.save_settings(chambers={**self.chamber_settings, chamber: cfg}) or True):"),
 ("M10b Apply All sends even when the save failed", G, "if not self.save_settings(chambers=candidate):",
  "if not (self.save_settings(chambers=candidate) or True):"),
 ("M11 OFF marker ignored at startup", G, "if os.path.exists(off_marker(SETTINGS_FILE)):", "if False:"),
 ("M11b marker read but saved master_on wins", G, 'loaded["master_on"] = False', "pass"),
 ("M12 clock gate on sending removed", G,
  'if self.master_on and not getattr(self, "clock_ready", True) and self.has_schedule(cfg):', "if False:"),
 ("M12b clock gate in scheduler check removed", G,
  '        if not getattr(self, "clock_ready", True):\n            return\n        current_dt = datetime.now()',
  "        current_dt = datetime.now()"),
 ("M12c no recalculation after a clock step", G, "if abs(offset - self.wall_offset) > 5:", "if False:"),
 ("M13 unmapped guard in send/fan removed", G,
  "        if self.chamber_number is None or self.chamber_number >= TEMP_CHAMBER_START:\n            return\n",
  "", "all"),
 ("M13b every unmapped guard removed (OFF reaches unmapped)", G,
  "            if board.chamber_number >= TEMP_CHAMBER_START:\n                continue\n            if not self.master_on or board.chamber_number in self.chamber_settings:",
  "            if not self.master_on or board.chamber_number in self.chamber_settings:",
  None, [("        if self.chamber_number is None or self.chamber_number >= TEMP_CHAMBER_START:\n            return\n", ""),
         ("            if board.chamber_number >= TEMP_CHAMBER_START:\n                continue\n            if self.master_on and not getattr", "            if self.master_on and not getattr")]),
 ("M14 duplicate USB identity accepted", G,
  'elif serials[sn] > 1 or devices[device] > 1:', 'elif False:'),
 ("M15 partial-spectrum alert removed", G,
  'and (first or previous.no_answer):', 'and False:'),
 ("M15b 'Spectrum unknown' panel text removed", G, 'errors.append("Spectrum unknown, check all channels")', "pass"),
 ("M16 same-second backups reuse suffix 0", G,
  'sequence = max(sequence, serial)', 'sequence = 0'),
 ("M16b rotation keeps 21", G, "len(copies) + 1 - BAD_COPIES_KEPT", "len(copies) - BAD_COPIES_KEPT"),
 ("M17 OFF writes no marker", G,
  '            record_dark_hold(SETTINGS_FILE)\n', '            pass\n'),
 ("M18 OFF refused when the save fails", G,
  '            # Never refuse darkness because settings storage failed.', '            if not self.save_settings(master=False): return'),
 ("M19 release proceeds when the save fails", G, "if not self.save_settings(master=True):", "if not (self.save_settings(master=True) or True):"),
 ("M20 Apply does not record windows (scheduler resends)", G,
  'if row["enabled"] and getattr(self, "scheduler_running", False) and getattr(self, "clock_ready", True):', "if False:"),
 ("M21 stall not reset on a new fan target", G,
  "                self.stall_count = 0\n                self.readback_suspect = False\n                self._mismatch_seen = None",
  "                pass"),
 ("M22 probe judges readings against a stale target", G, "target_current = self.desired_fan == expected", "target_current = True"),
 ("M23 reconcile never retries the OFF save", G, 'if (getattr(self, "off_pending", False) and not self.master_on',
  'if (False and getattr(self, "off_pending", False) and not self.master_on'),
 ("M24 dismissing alerts hides the save warning", G,
  'self.alerts = [a for a in self.alerts if a == getattr(self, "save_warning", None)]', "self.alerts = []; self.save_warning = None"),
 ("M25 green while a fan change is unconfirmed", G, " and board.desired_fan == board.confirmed_fan and not board._force_fan", ""),
 ("M26 preflight ignores USB inventory", "tools/preflight.py", "inventory_ok = set(listed) == set(mapping.values())", "inventory_ok = True"),
 ("M27 GUI accepts an incomplete mapping", G, "self.reverse_chamber_mapping = read_mapping(SERIAL_MAPPING_FILE)",
  "self.reverse_chamber_mapping = read_mapping(SERIAL_MAPPING_FILE, complete=False)"),
 ("M28 export may overwrite live settings", G,
  'if destination == live or destination.startswith(live + "."):', 'if False:'),
 ("M29 confirmation survives a reconnect", G, "                self.conn_id += 1  # readings", "                pass  # readings"),
 ("M30 scheduler start keeps the old window cache", G,
  "            self.last_schedule_state.clear()\n            self.scheduler_button_var.set(\"Stop Scheduler\")\n            self.set_status",
  "            self.scheduler_button_var.set(\"Stop Scheduler\")\n            self.set_status"),
 ("M31 clock check trusts any timedatectl answer", G, 'return result.returncode == 0 and result.stdout.strip() == "yes"', "return True"),
 ('M32 hide failed marker cleanup', G,
  'self.marker_pending = True', 'self.marker_pending = False'),
 ('M33 partial write after timeout ignored', G,
  '(first or previous.no_answer)', 'first'),
 ('M34 stale OFF success', G,
  'if not board.present:\n                    missing.append', 'if False:\n                    missing.append'),
 ('M35 allow fan retries during OFF', G,
  'if kind != "leds" and self._force_leds', 'if kind == "probe" and self._force_leds'),
 ('M36 allow health retries during OFF', G,
  'if kind != "leds" and self._force_leds', 'if kind == "fan" and self._force_leds'),
 ('M37 discard unidentified USB devices', G,
  'if p.vid == XIAO_VID and p.pid == XIAO_PID]', 'if p.vid == XIAO_VID and p.pid == XIAO_PID and p.serial_number]'),
 ('M38 hide directory sync fault', G,
  'self.durability_warning = durable is False', 'self.durability_warning = False'),
 ('M39 clock step when stopped', G,
  'if self.scheduler_running:\n                    self._run_schedule_check()', 'if True:\n                    self._run_schedule_check()'),
 ('M40 disable automatic write suppression', G,
  '            if automatic:\n', '            if False:\n'),
 ('M41 treat all ports as absent on collision', G,
  '        return safe\n\n    def _set_usb_warning', '        return [] if problems else safe\n\n    def _set_usb_warning'),
 ('M42 ignore clock cancellation', G,
  'if approved and not self.clock_ready:', 'if not self.clock_ready:'),
 ('M43 sort backups by clock', G,
  'copies.append((serial if version else 0, stamp_old, serial, filename))', 'copies.append((0, stamp_old, serial, filename))'),
 ('M44 clear marker before durable state', G,
  'and not self.durability_warning:', ':'),
 ('M45 USB serials compared case-sensitively', G,
  '[(p.device, canonical_serial(p.serial_number)) for p', '[(p.device, p.serial_number) for p'),
 ('M46 mapping serials compared case-sensitively', G,
  'int(match[1]), canonical_serial(match[2])', 'int(match[1]), match[2]'),
]


def run_tests(root):
    env = dict(os.environ, HOME=str(root), SPECAC_DATA_DIR=str(root / "data"))
    env.pop("SPECAC_SIM_PORTS", None)
    return subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "host/tests"],
                          cwd=root, env=env, capture_output=True, text=True, timeout=60)


def main(ids):
    selected = [case for case in M if not ids or case[0].split()[0] in ids]
    if ids - {case[0].split()[0] for case in selected}:
        raise SystemExit("Unknown mutation ID")
    caught = 0
    with tempfile.TemporaryDirectory(prefix="specac-mutations-") as folder:
        root = Path(folder)
        for directory in ("host", "tools", "microcontroller", "deploy"):
            shutil.copytree(ROOT / directory, root / directory,
                            ignore=shutil.ignore_patterns("__pycache__", "*.log"))
        baseline = run_tests(root)
        if baseline.returncode:
            raise SystemExit(baseline.stderr)
        for name, path, old, new, *options in selected:
            target = root / path
            original = target.read_text()
            text = original
            if len(options) > 1:
                for before, after in options[1]:
                    if before not in text:
                        raise ValueError(name)
                    text = text.replace(before, after)
            if old not in text or (text.count(old) != 1 and options != ["all"]):
                raise ValueError("Update mutation for current source: " + name)
            target.write_text(text.replace(old, new))
            try:
                run = run_tests(root)
            finally:
                target.write_text(original)
            tests = re.findall(r"^FAIL: (\w+)", run.stderr, re.M)
            detected = run.returncode == 1 and bool(tests)
            caught += int(detected)
            print("CAUGHT" if detected else "CHECK", name, ", ".join(tests), flush=True)
            if not detected:
                print(run.stderr[-600:])
    print(f"{caught}/{len(selected)} detected")
    return int(caught != len(selected))


if __name__ == "__main__":
    sys.exit(main(set(sys.argv[1:])))
