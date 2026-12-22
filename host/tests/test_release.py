"""Release criteria for supervised Pi commissioning. No live ports or settings."""
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import Mock, patch

from firmware_rig import Rig, chamber, gui, setall


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.r = Rig(self)
        self.b = self.r.board(1)
        self.a = self.r.app([self.b], {1: chamber({"RED": 40})})
        self.a.apply_all_settings()
        self.r.pump(self.a)
        self.r.wire.clear()

    def test_marker_cleanup_does_not_reject_committed_fan_or_release_import(self):
        a, r = self.a, self.r
        a.fan_speed_var.set("55")
        a.apply_fan_settings()
        r.pump(a)
        with patch.object(gui.os, "unlink", side_effect=PermissionError("marker")):
            a.toggle_all_lights()
            a.toggle_all_fans()
            r.pump(a)
            self.assertEqual(r.lines(), ["FAN_SET 55", setall(), "FAN_SET 0"])
            self.assertEqual(a.fan_document(), r.saved()["fan"])
            self.assertFalse(a.fans_on)
            a.clear_alerts()
            self.assertIn("cleanup failed", a.alert_var.get())
            a.background_operations["inventory"] = True
            with patch.object(gui, "save_settings_file") as write:
                a.reconcile_boards()
                a.toggle_all_lights()
                a._apply_imported_settings_to_ui({"format":1, "master_on":True,
                    "fan":{"enabled":True, "speed":75}}, "blocked")
                write.assert_not_called()
            self.assertFalse(a.master_on)
            self.assertFalse(r.saved()["master_on"])
            self.assertFalse(r.saved()["fan"]["enabled"])
        a.reconcile_boards()
        self.assertNotIn("cleanup failed", a.alert_var.get())
        a.toggle_all_lights()
        self.assertTrue(r.saved()["master_on"])

    def test_off_counts_only_current_ack_and_lists_exclusions(self):
        r = self.r
        a = r.app([self.b, r.board(2, present=False), r.board(17, chamber_number=1000)])
        a.toggle_all_lights()
        self.assertIn("0/2", a.alert_var.get())
        r.pump(a)
        a.clear_alerts()
        for msg in ("1/2", "Disconnected: 2", "sn17", "Verify darkness"):
            self.assertIn(msg, a.alert_var.get())
        self.assertEqual(r.lines(), [setall()])
        a.toggle_all_lights()
        self.assertNotIn("OFF requested", a.alert_var.get())

    def test_off_only_unmapped(self):
        a = self.r.app([self.r.board(17, chamber_number=1000)])
        a.toggle_all_lights()
        self.r.pump(a)
        self.assertIn("No mapped boards", a.alert_var.get())
        self.assertEqual(self.r.lines(), [])

    def test_clock_rejects_negative_missing_and_invalid_answers(self):
        for code, answer in [(0,"no"),(1,"yes"),(0,""),(0,"unknown")]:
            with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([],code,answer)):
                self.assertFalse(gui.clock_synchronised(), answer)

    def test_session_clock_cancel_overdue_and_racing_automatic_confirmation(self):
        a, r = self.a, self.r
        a.clock_ready = False
        a.chamber_settings[1]["schedule"]["RED"]["enabled"] = True
        a.clock_wait_start -= 121
        a._clock_result(False)
        a.clear_alerts()
        self.assertIn("chambers 1", a.alert_var.get())
        self.assertIn("verify manually", a.alert_var.get())
        r.answers.extend([False, True])
        a.verify_clock()
        self.assertFalse(a.clock_ready)
        a.verify_clock()
        a._clock_result(True)
        r.pump(a)
        self.assertEqual(r.lines(), [setall(RED=40)])
        self.assertIn("verified manually", (Path(r.tmp)/"app.log").read_text())

    def test_running_jump_once_and_no_flash_rewrites_during_hold(self):
        a, r = self.a, self.r
        a.chamber_settings[1] = chamber({"RED":40},{"RED":("08:00","20:00",True)})
        a.clock_ready = True
        a.start_scheduler()
        r.pump(a)
        r.wire.clear()
        for h in (19,18):
            r.clock[0] = gui.datetime(2026,12,17,h,0)
            a.wall_offset = 0
            a._watch_clock()
            r.pump(a)
        self.assertEqual(r.lines(), [setall(RED=40)])
        a.toggle_all_lights()
        r.pump(a)
        r.clock[0] = gui.datetime(2026,12,17,21,0)
        a._run_schedule_check()
        r.pump(a)
        self.assertEqual(r.lines(), [setall(RED=40),setall()])

    def test_partial_after_timeout_survives_recovery(self):
        r, a, b = self.r, self.a, self.b
        r.faults[b.port] = ["drop"]*3
        a.apply_board_settings(0)
        r.pump(a)
        self.assertIn("Not responding", a.panel_status(b)[0])
        f = r.fw(b)
        f.duties = [100]*6
        f.fail_at_channel = 3
        r.inventory(a)
        self.assertEqual(f.duties, [0,0,1638,100,100,100])
        f.fail_at_channel = None
        r.inventory(a)
        self.assertEqual(f.duties, [0,0,1638,0,0,0])
        self.assertIn("Spectrum may be partial", a.alert_var.get())
        self.assertEqual(a.panel_status(b)[1], gui.UI_COLORS["success"])

    def test_conflict_isolated_during_scan_inventory_and_reconnect(self):
        r = self.r
        b2 = r.board(2)
        a = r.app([self.b, b2], {1:chamber({"RED":40}),2:chamber({"BLUE":20})})
        a.chamber_mapping = {"sn1":1,"sn2":2}
        r.ports.append(("/dev/extra", "sn2"))
        self.assertEqual(sorted(a.detect_xiao_boards(), key=lambda x:x[2]),
                         [[self.b.port,"sn1",1],[None,"sn2",2]])
        self.assertIsNone(b2._resolve_port())
        a._check_inventory(a.boards)
        r.pump(a)
        a.toggle_all_lights()
        r.pump(a)
        self.assertIn("Duplicate USB", a.alert_var.get())
        self.assertEqual(r.writes(b2), [])
        self.assertEqual(r.writes(self.b), [setall()])
        r.ports.pop()
        a._check_inventory(a.boards)
        r.pump(a)
        self.assertEqual(r.writes(b2), [setall()])
        self.assertNotIn("Duplicate USB", a.alert_var.get())

    def test_gui_rejects_incomplete_mapping(self):
        p = Path(self.r.tmp)/"chambers"
        p.write_text("".join(f"{n}:SN{n}\n" for n in range(1,16)))
        with patch.object(gui, "SERIAL_MAPPING_FILE", str(p)):
            self.a.load_chamber_mapping()
        self.assertEqual(self.a.chamber_mapping,{})
        self.assertIn("Missing chamber",self.a.alert_var.get())

    def test_off_preempts_fan_retries_then_restores_fan(self):
        r, b, a = self.r, self.b, self.a
        r.faults[b.port] = ["drop"]
        r.on_write.append(lambda _: a.toggle_all_lights())
        a.fan_speed_var.set("55")
        a.apply_fan_settings()
        r.pump(a)
        self.assertEqual(r.lines(), ["FAN_SET 55",setall(),"FAN_SET 55"])
        self.assertIn("1/1",a.alert_var.get())

    def test_off_preempts_health_retry_without_spurious_fault(self):
        r, b, a = self.r, self.b, self.a
        r.faults[b.port] = ["drop"]
        r.on_write.append(lambda _: a.toggle_all_lights())
        r.inventory(a)
        self.assertEqual(r.lines(), ["FAN_STATUS",setall()])
        self.assertNotIn("probe",a.board_faults.get(b,{}))

    def test_missing_serial_visible_and_preflight_refuses_extra_board(self):
        import contextlib
        import io
        import preflight
        def port(n, sn):
            return Mock(vid=gui.XIAO_VID, pid=gui.XIAO_PID, device=f"/mock/{n}", serial_number=sn)
        mapping = gui.read_mapping(gui.SERIAL_MAPPING_FILE)
        good = [port(i, sn) for i, sn in mapping.items()]
        for missing in (None, "", " "):
            out = io.StringIO()
            with patch.dict(os.environ, {gui.SIM_PORTS_ENV:""}), \
                 patch.object(gui, "list_board_ports", self.r.enumerate_ports), \
                 patch.object(gui.list_ports, "comports", return_value=good+[port(17,missing)]), \
                 contextlib.redirect_stdout(out):
                self.assertEqual(preflight.main(["--data", self.r.tmp]), 1)
                self.assertEqual(len(self.a._operating_ports()), 16)
                self.r.pump(self.a)
                self.assertIn("/mock/17", self.a.alert_var.get())
                self.assertIn("/mock/17", out.getvalue())

    def test_backward_clock_preserves_newest_twenty(self):
        p = Path(self.r.tmp)/"invalid.json"
        for n in range(25):
            self.r.clock[0] = gui.datetime(2026,12,29-n,12,0)
            p.write_text(str(n))
            gui.keep_bad_copy(str(p))
        self.assertEqual(sorted(int(f.read_text()) for f in p.parent.glob("invalid.json.bad-*")),
                         list(range(5,25)))

    def test_export_preserves_all_recovery_paths(self):
        for suffix in ("", ".tmp", ".lights-off", ".bad-20261217-120000", ".bad-20261217-120000-seq2"):
            with patch.object(gui.filedialog, "asksaveasfilename", return_value=gui.SETTINGS_FILE+suffix), \
                 patch.object(gui.threading,"Thread") as thread:
                self.a.export_settings()
                thread.assert_not_called()
                self.assertEqual(self.r.dialogs[-1][0],"showerror")

    def test_post_rename_sync_failure_warns_without_splitting_state(self):
        r, a = self.r, self.a
        a.fan_speed_var.set("55")
        with patch.object(gui, "sync_directory", side_effect=OSError("sync")):
            a.apply_fan_settings()
            r.pump(a)
            a.clear_alerts()
            self.assertIn("Power-loss", a.alert_var.get())
            self.assertEqual(r.saved()["fan"],a.fan_document())
            self.assertEqual(r.lines(),["FAN_SET 55"])
            a.toggle_all_lights()
            a.toggle_all_lights()
            self.assertFalse(a.master_on)
            self.assertFalse(r.saved()["master_on"])
            self.assertTrue(Path(gui.off_marker(gui.SETTINGS_FILE)).exists())
        a.background_operations["inventory"] = True
        a.reconcile_boards()
        self.assertNotIn("Power-loss",a.alert_var.get())
        self.assertFalse(Path(gui.off_marker(gui.SETTINGS_FILE)).exists())

    def test_marker_precedes_dispatch_under_normal_storage(self):
        seen = []
        send = self.b.send_led_command
        def record(*args):
            seen.append(Path(gui.off_marker(gui.SETTINGS_FILE)).exists())
            send(*args)
        with patch.object(self.b, "send_led_command", record):
            self.a.toggle_all_lights()
        self.assertEqual(seen,[True])

    def test_blocked_storage_cannot_block_off_or_race_release(self):
        from threading import Event
        a, r = self.a, self.r
        gate = Event()
        with patch.object(gui,"record_dark_hold",side_effect=lambda _:gate.wait(3)):
            try:
                a.toggle_all_lights()
                r.pump(a)
                a.toggle_all_lights()
                self.assertEqual(r.lines(), [setall()])
                self.assertFalse(a.master_on)
                self.assertIn("save pending",a.alert_var.get())
            finally:
                gate.set()
                a.hold_writer.join(timeout=2)
        a._finish_off()
        self.assertFalse(r.saved()["master_on"])

    def test_unverified_scheduler_does_not_advance_window_cache(self):
        a = self.a
        a.chamber_settings[1]["schedule"]["RED"]["enabled"] = True
        a.clock_ready = False
        a.start_scheduler()
        self.assertEqual(a.last_schedule_state, {})
        self.assertEqual(self.r.lines(), [])

    def test_restart_refreshes_schedule_shading_inside_same_window(self):
        a = self.a
        a.chamber_settings[1]["schedule"]["RED"]["enabled"] = True
        a.start_scheduler()
        self.r.pump(a)
        a.toggle_scheduler()
        frame = a.channel_schedule_frames[0,"RED"]
        frame.config.assert_called_with(style="ScheduleBase.TFrame")
        a.start_scheduler()
        frame.config.assert_called_with(style="ActiveSchedule.TFrame")

    def test_probe_crossing_fan_change_does_not_count_old_stall(self):
        a, b, r = self.a, self.b, self.r
        b.set_fan_speed_command(55,0)
        r.pump(a)
        r.fw(b).tach_ok = False
        r.on_write.append(lambda _: b.set_fan_speed_command(75,0))
        r.inventory(a)
        self.assertEqual(b.stall_count, 0)
        r.inventory(a)
        self.assertIn("checking rotation", a.panel_status(b)[0])

    def test_pending_fan_change_hides_old_reading_during_led_fault(self):
        a, b, r = self.a, self.b, self.r
        b.set_fan_speed_command(55,0)
        r.pump(a)
        r.fw(b).i2c_ok = False
        a.apply_board_settings(0)
        r.inventory(a)
        b.set_fan_speed_command(75,0)
        self.assertIn("Fan check pending",a.panel_status(b)[0])

    def test_replacement_light_precedes_fan_restore_even_when_nonzero(self):
        # OFF also has a dedicated fan retry guard. A nonzero replacement
        # exercises the general LED ordering guarantee independently.
        r, a, b = self.r, self.a, self.b
        # Leave the fan pending in the same sync as the interrupted SETALL.
        # An already confirmed fan only needs restoring *after* reconnect.
        b.set_fan_speed_command(55,0)
        r.faults[b.port] = ["noreply"]
        r.on_sleep.append(lambda: b.send_led_command([300]*6,0))
        b.send_led_command([500]*6,0)
        r.pump(a)
        self.assertEqual(r.lines(), ["SETALL 500 500 500 500 500 500",
                                    "SETALL 300 300 300 300 300 300","FAN_SET 55"])

    def test_startup_logging_failure_still_launches_with_isolated_stubs(self):
        folder = Path(self.r.tmp)
        for binary, command in (("pgrep","exit 1"),("python3",'echo "launch $1"')):
            stub = folder/binary
            stub.write_text("#!/bin/sh\n"+command+"\n")
            stub.chmod(0o755)
        # A regular file at the expected directory path makes mkdir fail, even as root.
        (folder/"logs").write_text("blocked")
        run = subprocess.run(["sh","deploy/start_specac.sh"], cwd=Path(gui.PROJECT_ROOT),
            env=dict(os.environ,HOME=str(folder),SPECAC_DATA_DIR=str(folder),
                     PATH=str(folder)+os.pathsep+os.environ["PATH"]),
            capture_output=True, text=True, timeout=5)
        self.assertEqual(run.returncode,0)
        self.assertIn("Check storage",run.stderr)
        self.assertIn("launch host/led_control_gui.py",run.stdout)

    def test_unmapped_hotplug_visible_even_without_rescan(self):
        a, r = self.a, self.r
        r.ports.append(("/dev/extra", "UNKNOWN"))
        a._check_inventory(a.boards)
        r.pump(a)
        a.toggle_all_lights()
        r.pump(a)
        self.assertEqual(r.writes(), [setall()])
        self.assertIn("Unmapped UNKNOWN", a.alert_var.get())
        r.ports.pop()
        a._check_inventory(a.boards)
        r.pump(a)
        self.assertNotIn("UNKNOWN", a.alert_var.get())

    def test_restart_after_marker_permission_failure_uses_exact_applied_fan(self):
        a, r = self.a, self.r
        a.fan_speed_var.set("55")
        a.apply_fan_settings()
        r.pump(a)
        with patch.object(gui.os, "unlink", side_effect=PermissionError("blocked")):
            a.toggle_all_lights()
            a.toggle_all_fans()
            r.pump(a)
            self.assertEqual(r.lines(), ["FAN_SET 55",setall(),"FAN_SET 0"])
            self.assertFalse(a.fans_on)
            self.assertEqual(a.fan_document(),r.saved()["fan"])
        r.ports.clear()
        r.wire.clear()
        restarted = r.app([r.board(1)])
        self.assertIn("OFF marker", restarted.load_saved_settings() or "")
        restarted.resume_boards()
        r.pump(restarted)
        self.assertEqual(restarted.fan_document(),a.fan_document())
        self.assertEqual(r.lines(), [setall(),"FAN_SET 0"])

    def test_emergency_marker_survives_interruption_before_json_write(self):
        class SimulatedCrash(BaseException):
            pass
        with patch.object(gui,"save_settings_file",side_effect=SimulatedCrash):
            with self.assertRaises(SimulatedCrash):
                self.a.toggle_all_lights()
        self.assertTrue(self.r.saved()["master_on"])
        self.r.ports.clear()
        restored = self.r.app([self.r.board(1)])
        self.assertIn("OFF marker",restored.load_saved_settings() or "")
        restored.resume_boards()
        self.r.pump(restored)
        self.assertEqual(self.r.lines(), [setall()])
