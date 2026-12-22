"""Recovery and integration tests. All ports, clocks and settings are disposable."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import Mock, patch

from firmware_rig import Rig, chamber, gui, setall
import fake_board
import preflight


class HostRecovery(unittest.TestCase):
    def setUp(self):
        self.rig = Rig(self)
        self.board = self.rig.board(1)
        self.app = self.rig.app([self.board], {1: chamber({"RED": 40})})
        self.app.apply_all_settings()
        self.rig.pump(self.app)
        self.rig.wire.clear()

    def test_failed_writes_refuse_all_ordinary_changes(self):
        r, a = self.rig, self.app
        saved = r.saved()
        r.type_panel(a, 0, {"RED": 60})
        with patch.object(gui, "save_settings_file", side_effect=OSError("full")):
            a.apply_board_settings(0)
            a.apply_all_settings()
            a.fan_speed_var.set("60")
            a.apply_fan_settings()
            a.start_scheduler()
            a._apply_imported_settings_to_ui({"format": 1, "chamber_1": chamber({"BLUE": 30})}, "sample")
            a.clear_alerts()
        r.pump(a)
        self.assertIn("Could not save", a.alert_var.get())
        self.assertEqual(r.lines(), [])
        self.assertEqual(a.chamber_settings[1]["intensity"]["RED"], 40)
        self.assertEqual(a.led_entries[0, "RED"].get(), "60")
        self.assertIsNone(a.fan_mode)
        self.assertFalse(a.scheduler_running)
        self.assertEqual(saved, r.saved())
        a.apply_board_settings(0)
        r.pump(a)
        self.assertEqual(r.lines(), [setall(RED=60)])
        self.assertFalse(a.save_failing)

    def test_off_survives_failed_rewrite_and_restart(self):
        r, a = self.rig, self.app
        with patch.object(gui, "save_settings_file", side_effect=OSError("full")):
            a.toggle_all_lights()
            r.pump(a)
            self.assertTrue(r.saved()["master_on"])
            self.assertTrue(Path(gui.off_marker(gui.SETTINGS_FILE)).exists())
            r.ports.clear()  # restart replaces the previous connection, same physical board
            a = r.app([r.board(1)])
            self.assertIn("OFF marker", a.load_saved_settings() or "")
            a.resume_boards()
            r.pump(a)
            a.toggle_all_lights()  # release also requires persistence
            r.pump(a)
            self.assertFalse(a.master_on)
            self.assertEqual(r.lines(), [setall(), setall()])
        a.background_operations["inventory"] = True
        a.reconcile_boards()
        self.assertFalse(r.saved()["master_on"])
        self.assertFalse(Path(gui.off_marker(gui.SETTINGS_FILE)).exists())
        a.toggle_all_lights()
        r.pump(a)
        self.assertEqual(r.lines()[-1], setall(RED=40))

    def test_off_available_even_on_totally_unwritable_storage(self):
        with patch.object(gui, "record_dark_hold", side_effect=OSError("read only")), \
             patch.object(gui, "save_settings_file", side_effect=OSError("read only")):
            self.app.toggle_all_lights()
            self.app.clear_alerts()
        self.rig.pump(self.app)
        self.assertEqual(self.rig.lines(), [setall()])
        self.assertIn("Restart could restore light", self.app.alert_var.get())

    def test_import_starting_scheduler_dispatches_once(self):
        a, r = self.app, self.rig
        cfg = chamber({"RED": 40}, {"RED": ("08:00", "20:00", True)})
        a._apply_imported_settings_to_ui({"format": 1, "scheduler_running": True, "chamber_1": cfg}, "test")
        r.pump(a)
        a._run_schedule_check()
        r.pump(a)
        self.assertEqual(r.lines(), [setall()])
        self.assertTrue(r.saved()["scheduler_running"])

    def test_off_marker_without_settings_never_releases_by_itself(self):
        r = self.rig
        with patch.object(gui, "SETTINGS_FILE", str(Path(r.tmp)/"first.json")):
            gui.record_dark_hold(gui.SETTINGS_FILE)
            r.ports.clear()  # restart replaces the previous connection, same physical board
            a = r.app([r.board(1)])
            self.assertIn("OFF marker", a.load_saved_settings() or "")
            a.resume_boards()
            r.pump(a)
            self.assertEqual(r.lines(), [setall()])
            self.assertFalse(a.master_on)
            a.background_operations["inventory"] = True
            a.reconcile_boards()
            self.assertFalse(r.saved()["master_on"])

    def test_backup_suffix_retention_within_same_second(self):
        path = Path(self.rig.tmp) / "broken.json"
        for n in range(34):
            path.write_text(str(n))
            gui.keep_bad_copy(str(path))
        self.assertEqual(sorted(int(p.read_text()) for p in path.parent.glob("broken.json.bad-*")),
                         list(range(14, 34)))

    def test_release_import_lists_unset_chambers_and_can_be_cancelled(self):
        r = self.rig
        a = r.app([self.board, r.board(2)], self.app.chamber_settings)
        a.master_on = False
        r.answers.append(False)
        a._apply_imported_settings_to_ui({"format": 1, "master_on": True}, "file")
        r.pump(a)
        self.assertIn("Chambers 2", r.dialogs[-1][2])
        self.assertFalse(a.master_on)
        self.assertEqual(r.lines(), [])

    def test_pending_clock_defers_timed_board_only_and_restores_while_stopped(self):
        r = self.rig
        cfg = chamber({"RED": 40}, {"RED": ("08:00", "20:00", True)})
        a = r.app([self.board, r.board(2)], {1: cfg, 2: chamber({"BLUE": 20})})
        a.clock_ready = False
        r.clock[0] = gui.datetime(2026, 12, 17, 12, 0)
        a.set_fan_state("on", 50)
        a.resume_boards()
        r.pump(a)
        a.clear_alerts()
        self.assertIn("Clock unverified", a.alert_var.get())
        self.assertEqual(r.lines(self.board), ["FAN_SET 50"])
        self.assertEqual(r.lines(a.boards[1]), [setall(BLUE=20), "FAN_SET 50"])
        r.clock[0] = gui.datetime(2026, 12, 17, 21, 0)
        a._clock_result(True)
        r.pump(a)
        self.assertEqual(r.lines(self.board), ["FAN_SET 50", setall()])
        self.assertFalse(a.scheduler_running)
        self.assertNotIn("Clock unverified", a.alert_var.get())
        r.clock[0] = gui.datetime(2026, 12, 18, 12, 0)
        r.time[0] += 8 * 3600
        a._watch_clock()
        r.pump(a)
        self.assertEqual(r.lines(self.board), ["FAN_SET 50", setall()])
        a.start_scheduler()
        r.pump(a)
        self.assertEqual(r.lines(self.board)[-1], setall(RED=40))

    def test_off_overrides_clock_gate_and_stays_held_on_sync(self):
        a, r = self.app, self.rig
        a.clock_ready = False
        a.chamber_settings[1]["schedule"]["RED"]["enabled"] = True
        a.start_scheduler()
        a.toggle_all_lights()
        r.pump(a)
        a._clock_result(True)
        r.pump(a)
        self.assertEqual(r.lines(), [setall()])

    def test_clock_check_fails_closed(self):
        with patch.object(subprocess, "run", side_effect=FileNotFoundError):
            self.assertFalse(gui.clock_synchronised())
        with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "yes\n")):
            self.assertTrue(gui.clock_synchronised())

    def test_clock_and_scheduler_shading_without_duplicate_writes(self):
        a, r = self.app, self.rig
        a.start_scheduler()
        r.type_panel(a, 0, {"RED": 40}, {"RED": ("0800", "2000")})
        r.click_en(a, 0, "RED")
        a.apply_all_settings()
        r.pump(a)
        frame = a.channel_schedule_frames[0, "RED"]
        frame.config.assert_called_with(style="InactiveSchedule.TFrame")
        a._run_schedule_check()
        r.pump(a)
        self.assertEqual(r.lines(), [setall()])
        r.clock[0] = gui.datetime(2026, 12, 18, 8, 0)
        a._run_schedule_check()
        r.pump(a)
        frame.config.assert_called_with(style="ActiveSchedule.TFrame")
        r.click_en(a, 0, "RED")
        a.apply_board_settings(0)
        frame.config.assert_called_with(style="ScheduleBase.TFrame")

    def test_stall_overlaps_led_failure_and_invalid_reading(self):
        a, b, r = self.app, self.board, self.rig
        b.set_fan_speed_command(50, 0)
        fw = r.fw(b)
        fw.tach_ok = False
        r.inventory(a)
        self.assertNotEqual(a.panel_status(b)[1], gui.UI_COLORS["success"])
        fw.i2c_ok = False
        b.send_led_command([0]*6, 0)
        r.inventory(a)
        text, color = a.panel_status(b)
        self.assertEqual(color, gui.UI_COLORS["error"])
        self.assertIn("check fan or tach", text)
        self.assertIn("Spectrum unknown", text)
        fw.status_reply = b"FAN:130:10"
        r.inventory(a)
        text = a.panel_status(b)[0]
        self.assertIn("Health check error", text)
        self.assertNotIn("fan still set", text)

    def test_old_stall_never_attributed_to_new_target(self):
        a, b, r = self.app, self.board, self.rig
        b.set_fan_speed_command(50, 0)
        r.fw(b).tach_ok = False
        r.inventory(a)
        r.inventory(a)
        b.set_fan_speed_command(80, 0)
        r.pump(a)
        self.assertEqual(a.panel_status(b)[0], "Health check pending")
        r.inventory(a)
        self.assertIn("checking rotation", a.panel_status(b)[0])

    def test_off_during_buffer_flush_and_during_retry_with_fan_restore(self):
        a, b, r = self.app, self.board, self.rig
        b.serial_conn.in_waiting = 1
        def replace():
            b.serial_conn.in_waiting = 0
            b.send_led_command([0]*6, 0)
        b.serial_conn.reset_input_buffer = replace
        b.send_led_command([500]*6, 0)
        r.pump(a)
        self.assertEqual(r.lines(), [setall()])
        b.set_fan_speed_command(60, 0)
        r.pump(a)
        r.wire.clear()
        r.faults[b.port] = ["noreply"]
        r.on_sleep.append(lambda: b.send_led_command([0]*6, 0))
        b.send_led_command([500]*6, 0)
        r.pump(a)
        r.fw(b).fan = 0
        r.inventory(a)
        self.assertEqual(r.lines(), ["SETALL 500 500 500 500 500 500", setall(), "FAN_SET 60",
                                     "FAN_STATUS", setall(), "FAN_SET 60"])

    def test_partial_spectrum_warning_and_full_retry(self):
        a, b, r = self.app, self.board, self.rig
        fw = r.fw(b)
        fw.duties = [0, 0, 0, 0, 0, 1638]
        fw.fail_at_channel = 3
        a.apply_board_settings(0)
        r.pump(a)
        self.assertEqual(fw.duties, [0, 0, 1638, 0, 0, 1638])
        self.assertIn("Spectrum may be partial", a.alert_var.get())
        fw.fail_at_channel = None
        r.inventory(a)
        self.assertEqual(fw.duties, [0, 0, 1638, 0, 0, 0])
        self.assertEqual(r.lines(), [setall(RED=40), setall(RED=40), "FAN_STATUS"])
        self.assertIn("Verify all six", a.alert_var.get())

    def test_simulator_mid_write_failure_preserves_previous_flash(self):
        sim = fake_board.Simulator(["SN"])
        board = sim.board(1)
        board.duties = board.saved_duties.copy()
        sim.command("i2cfail 1 4")
        self.assertTrue(sim._execute(board, setall(RED=40)).startswith("ERR:"))
        self.assertEqual(board.duties[2], 1638)
        self.assertEqual(board.saved_duties[2], 0)
        sim.command("i2cok 1")
        self.assertEqual(sim._execute(board, setall()).strip(), "OK")


class Installation(unittest.TestCase):
    def setUp(self):
        self.rig = Rig(self)
        self.mapping = Path(self.rig.tmp) / "map.txt"
        self.lines = [f"{i}:sn{i}" for i in range(1, 17)]

    def run_preflight(self, lines):
        self.mapping.write_text("\n".join(lines))
        report = io.StringIO()
        with contextlib.redirect_stdout(report):
            code = preflight.main(["--data", self.rig.tmp, "--mapping", str(self.mapping)])
        return code, report.getvalue()

    def test_production_preflight_refuses_bad_mapping_and_bad_usb_identity(self):
        self.rig.ports = [(f"/dev/port{i}", f"sn{i}") for i in range(1, 17)]
        self.assertEqual(self.run_preflight(self.lines)[0], 0)
        for bad in ("1:OTHER", "2:sn1", "2:", "0:XXX", "2:sn2:bad", "bad", "17:A"):
            lines = self.lines.copy()
            lines[1] = bad
            self.assertEqual(self.run_preflight(lines)[0], 1, bad)
            with self.assertRaises(ValueError):
                gui.read_mapping(self.mapping)
        self.assertEqual(self.run_preflight(self.lines[:-1])[0], 1)
        # The other 16 identities all remain present. A dict would hide an extra copy.
        self.rig.ports.append(("/dev/extra", "sn1"))
        self.assertEqual(self.run_preflight(self.lines)[0], 1)
        self.rig.ports[-1] = ("/dev/port1", "sn17")
        with self.assertRaises(ValueError):
            gui.unique_ports(self.rig.ports)
        self.rig.ports.pop()
        self.rig.ports.pop()
        self.assertEqual(self.run_preflight(self.lines)[0], 1)
        self.rig.ports.append(("/dev/other", "sn1"))
        self.assertEqual(self.run_preflight(self.lines)[0], 1)
        self.rig.ports[-1] = ("/dev/other", "OTHER")
        self.assertEqual(self.run_preflight(self.lines)[0], 1)
        self.rig.ports[-1] = ("/dev/other", "sn16")
        gui.record_dark_hold(gui.SETTINGS_FILE)
        code, text = self.run_preflight(self.lines)
        self.assertEqual(code, 2)
        self.assertIn("OFF marker", text)

    def test_unmapped_read_only_even_during_master_off(self):
        r = self.rig
        board = r.board(17, chamber_number=1000)
        a = r.app([board])
        a.toggle_all_lights()
        r.pump(a)
        a.toggle_all_lights()
        r.type_panel(a, 0, {"RED": 60})
        a.apply_all_settings()
        a.apply_board_settings(0)
        board.send_led_command([50]*6, 0)
        board.set_fan_speed_command(50, 0)
        r.inventory(a)
        self.assertEqual(r.lines(), ["FAN_STATUS"])
        self.assertEqual(a.chamber_settings, {})
        self.assertIn("Read-only", a.panel_status(board)[0])

    def windows_ports(self, mapping):
        """The real mapped boards as Windows lists them: COM names, uppercase serials."""
        return [Mock(vid=gui.XIAO_VID, pid=gui.XIAO_PID, device=f"COM{n + 2}", serial_number=sn.upper())
                for n, sn in mapping.items()]

    def test_one_mapping_file_identifies_boards_on_linux_and_windows(self):
        shipped = Path(gui.SERIAL_MAPPING_FILE).read_text()
        mapping = gui.read_mapping(gui.SERIAL_MAPPING_FILE)
        windows = self.windows_ports(mapping)
        linux = [Mock(vid=p.vid, pid=p.pid, device=f"/dev/ttyACM{i}", serial_number=p.serial_number.lower())
                 for i, p in enumerate(windows)]
        self.assertNotEqual([p.serial_number for p in windows], [p.serial_number for p in linux])
        for ports in (windows, linux):
            for text in (shipped, shipped.upper()):
                with patch.dict(gui.os.environ, {gui.SIM_PORTS_ENV: ""}), \
                     patch.object(gui, "list_board_ports", self.rig.enumerate_ports), \
                     patch.object(gui.list_ports, "comports", return_value=ports):
                    self.assertEqual(self.run_preflight(text.splitlines())[0], 0)
                    found = {sn: device for device, sn in gui.list_board_ports()}
                    self.assertEqual({n: found[sn] for n, sn in gui.read_mapping(self.mapping).items()},
                                     {n: p.device for n, p in zip(mapping, ports)})

    def test_serials_differing_only_in_case_are_duplicates(self):
        lines = self.lines.copy()
        lines[1] = "2:SN1"
        self.mapping.write_text("\n".join(lines))
        with self.assertRaises(ValueError):
            gui.read_mapping(self.mapping)
        ports = [Mock(vid=gui.XIAO_VID, pid=gui.XIAO_PID, device=f"COM{i}", serial_number=sn)
                 for i, sn in enumerate(("ab1", "AB1", "ab2"))]
        with patch.dict(gui.os.environ, {gui.SIM_PORTS_ENV: ""}), \
             patch.object(gui.list_ports, "comports", return_value=ports):
            safe, problems = gui.partition_ports(self.rig.enumerate_ports())
        self.assertEqual(safe, [("COM2", "ab2")])
        self.assertEqual(len(problems), 2)

    def test_migration_all_16_through_restart(self):
        r = self.rig
        boards = [r.board(i) for i in range(1, 17)]
        self.assertEqual(self.run_preflight(self.lines)[0], 0)
        a = r.app(boards)
        a.load_saved_settings()
        a.resume_boards()
        r.pump(a)
        self.assertEqual(r.lines(), [])
        a.toggle_all_lights()
        r.pump(a)
        a.start_scheduler()
        old = {f"chamber_{i}": chamber({"RED": 20+i}, {"RED": ("08:00", "20:00", True)})
               for i in range(1, 17)}
        path = Path(r.tmp) / "legacy.json"
        path.write_text(json.dumps(old))
        a._apply_imported_settings_to_ui(old, str(path))
        r.click_en(a, 0, "RED")
        r.click_en(a, 0, "RED")
        baseline = r.saved()
        a.channel_time_entries[7, "RED", "on"].text = "08"
        a.apply_all_settings()
        r.pump(a)
        self.assertEqual(r.saved(), baseline)
        self.assertEqual(r.lines(), [setall()] * 16)
        a.channel_time_entries[7, "RED", "on"].text = "0800"
        a.apply_all_settings()
        r.pump(a)
        a.fan_speed_var.set("55")
        a.apply_fan_settings()
        r.pump(a)
        a._run_schedule_check()
        r.pump(a)
        for b in boards:
            self.assertEqual(r.lines(b), [setall(), setall(), "FAN_SET 55"])
        self.assertTrue(r.saved()["scheduler_running"])
        self.assertFalse(r.saved()["master_on"])
        self.assertEqual(len(list((Path(r.tmp)/"imports").iterdir())), 1)
        # Recreate the app and its connections without calling the close handler.
        r.ports.clear()
        r.clock[0] = gui.datetime(2026, 12, 18, 12, 0)
        restarted = r.app([r.board(i) for i in range(1, 17)])
        self.assertIsNone(restarted.load_saved_settings())
        restarted.resume_boards()
        r.pump(restarted)
        self.assertTrue(restarted.scheduler_running)
        restarted.toggle_all_lights()
        r.pump(restarted)
        r.inventory(restarted)
        for i, b in enumerate(restarted.boards, start=1):
            self.assertEqual(r.lines(b), [setall(), setall(), "FAN_SET 55", setall(), "FAN_SET 55",
                                          setall(RED=20+i), "FAN_STATUS"])

    def test_sixteen_transitions_three_faults_with_independent_fans(self):
        r = self.rig
        boards = [r.board(i) for i in range(1, 17)]
        a = r.app(boards, {i: chamber({"RED": i}, {"RED": ("08:00", "20:00", True)})
                           for i in range(1, 17)})
        a.start_scheduler()
        r.pump(a)
        for i in (1, 6, 10):
            r.fw(boards[i-1]).i2c_ok = False
        r.clock[0] = gui.datetime(2026, 12, 18, 8, 0)
        a._run_schedule_check()
        a.fan_speed_var.set("60")
        a.apply_fan_settings()
        r.inventory(a)
        for i, b in enumerate(boards, start=1):
            self.assertEqual(r.lines(b), [setall(), setall(RED=i), "FAN_SET 60", "FAN_STATUS"])
            self.assertEqual(r.fw(b).fan, 60)
            if i in (1, 6, 10):
                self.assertIn("LED driver error", a.panel_status(b)[0])
                self.assertIsNone(b.confirmed_leds)
            else:
                self.assertEqual(r.fw(b).duties[2], int(i/100*4095))
                self.assertEqual(a.panel_status(b)[1], gui.UI_COLORS["success"])
