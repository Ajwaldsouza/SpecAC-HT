"""Unit tests for host logic that needs no hardware and no window.

Run from the repository root:
    python3 -m unittest discover host/tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import led_control_gui as gui  # noqa: E402


def between(now, start, end):
    # is_time_between does not use the instance, so no window is needed
    return gui.LEDControlGUI.is_time_between(None, now, start, end)


class IsTimeBetween(unittest.TestCase):
    def test_daytime_window_includes_on_minute_excludes_off_minute(self):
        self.assertFalse(between("07:59", "08:00", "20:00"))
        self.assertTrue(between("08:00", "08:00", "20:00"))
        self.assertTrue(between("19:59", "08:00", "20:00"))
        self.assertFalse(between("20:00", "08:00", "20:00"))

    def test_overnight_window_wraps_past_midnight(self):
        self.assertTrue(between("20:00", "20:00", "08:00"))
        self.assertTrue(between("23:59", "20:00", "08:00"))
        self.assertTrue(between("00:00", "20:00", "08:00"))
        self.assertTrue(between("07:59", "20:00", "08:00"))
        self.assertFalse(between("08:00", "20:00", "08:00"))
        self.assertFalse(between("12:00", "20:00", "08:00"))

    def test_equal_times_mean_on_all_day(self):
        for now in ("00:00", "08:00", "12:34", "23:59"):
            self.assertTrue(between(now, "08:00", "08:00"))

    def test_midnight_boundaries(self):
        self.assertTrue(between("00:00", "00:00", "06:00"))
        self.assertFalse(between("06:00", "00:00", "06:00"))
        self.assertTrue(between("23:59", "18:00", "00:00"))
        self.assertFalse(between("00:00", "18:00", "00:00"))

    def test_bad_input_counts_as_off(self):
        self.assertFalse(between("bad", "08:00", "20:00"))
        self.assertFalse(between("12:00", "", "20:00"))


class DutyConversion(unittest.TestCase):
    def test_percent_to_duty_endpoints(self):
        self.assertEqual(gui.DUTY_CYCLE_LOOKUP[0], 0)
        self.assertEqual(gui.DUTY_CYCLE_LOOKUP[100], 4095)
        self.assertEqual(gui.DUTY_CYCLE_LOOKUP[50], 2047)


class ListBoardPorts(unittest.TestCase):
    def test_reads_simulator_ports_file(self):
        import json
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"boards": [{"serial": "ABC", "device": "/dev/ttys001"},
                                  {"serial": "DEF", "device": None}]}, f)
        old = os.environ.get(gui.SIM_PORTS_ENV)
        os.environ[gui.SIM_PORTS_ENV] = f.name
        try:
            self.assertEqual(gui.list_board_ports(), [("/dev/ttys001", "ABC")])
        finally:
            if old is None:
                del os.environ[gui.SIM_PORTS_ENV]
            else:
                os.environ[gui.SIM_PORTS_ENV] = old
            os.remove(f.name)


class SimulatorIsolation(unittest.TestCase):
    def test_default_simulator_data_never_reads_or_replaces_real_settings(self):
        import subprocess
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as home:
            docs = Path(home) / "Documents"
            real = docs / "SpecAC-HT"
            real.mkdir(parents=True)
            original = real / "settings.json"
            original.write_text('{"master_on": false}')
            env = dict(os.environ, HOME=home, SPECAC_SIM_PORTS="fake.json")
            env.pop("SPECAC_DATA_DIR", None)
            subprocess.run([sys.executable, "-B", "-c", """
import led_control_gui as gui
assert gui.load_settings_file(gui.SETTINGS_FILE) == (None, None, True)
gui.setup_logging()
gui.save_settings_file(gui.SETTINGS_FILE, {"master_on": True})
"""], env=env, cwd=gui.SCRIPT_DIR, check=True)
            self.assertEqual(original.read_text(), '{"master_on": false}')
            self.assertEqual(list(real.iterdir()), [original])
            simulated = docs / "SpecAC-HT-Simulator"
            self.assertTrue((simulated / "settings.json").exists())
            self.assertTrue((simulated / "logs/specac.log").exists())

    def test_explicit_test_directory_and_production_default(self):
        from unittest.mock import patch
        real = os.path.join(gui.DEFAULT_DOCUMENTS_PATH, "SpecAC-HT")
        with patch.dict(os.environ, SPECAC_SIM_PORTS="", SPECAC_DATA_DIR=""):
            self.assertEqual(gui.data_directory(), real)
            os.environ[gui.SIM_PORTS_ENV] = "fake.json"
            os.environ["SPECAC_DATA_DIR"] = os.path.join(real, ".")
            self.assertEqual(gui.data_directory(), real + "-Simulator")
            os.environ["SPECAC_DATA_DIR"] = "/tmp/independent-test"
            self.assertEqual(gui.data_directory(), "/tmp/independent-test")

    def test_simulator_directory_cannot_link_to_production(self):
        import tempfile
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as docs, patch.object(gui, "DEFAULT_DOCUMENTS_PATH", docs), \
                patch.dict(os.environ, SPECAC_SIM_PORTS="fake.json", SPECAC_DATA_DIR=""):
            real = os.path.join(docs, "SpecAC-HT")
            os.mkdir(real)
            os.symlink(real, real + "-Simulator")
            with self.assertRaises(ValueError):
                gui.data_directory()


class LogRotation(unittest.TestCase):
    def test_log_file_rotates_when_full(self):
        import tempfile
        log_file = os.path.join(tempfile.mkdtemp(), "logs", "specac.log")
        gui.setup_logging(log_file, max_bytes=2000, backup_count=2)
        gui.log.removeHandler(gui._log_handlers[0])  # keep the test's 200 lines off the console
        try:
            for i in range(200):
                gui.log.info(f"line {i} " + "x" * 50)
            self.assertTrue(os.path.exists(log_file))
            self.assertTrue(os.path.exists(log_file + ".1"))
            self.assertFalse(os.path.exists(log_file + ".3"))  # only backup_count old files are kept
            self.assertLessEqual(os.path.getsize(log_file), 2000)
        finally:
            gui.setup_logging(os.path.join(tempfile.mkdtemp(), "specac.log"))  # release the file


class ResolvePort(unittest.TestCase):
    def _board(self, port="/dev/old"):
        import queue
        board = gui.BoardConnection(port, "SERIAL1", queue.Queue(), 7)
        self.addCleanup(board.cleanup)
        return board

    def _with_ports_file(self, boards):
        import json
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"boards": boards}, f)
        self.addCleanup(os.remove, f.name)
        return f.name

    def _set_env(self, value):
        old = os.environ.get(gui.SIM_PORTS_ENV)
        os.environ[gui.SIM_PORTS_ENV] = value
        self.addCleanup(lambda: os.environ.__setitem__(gui.SIM_PORTS_ENV, old) if old is not None
                        else os.environ.pop(gui.SIM_PORTS_ENV, None))

    def test_follows_serial_number_to_new_port(self):
        self._set_env(self._with_ports_file([{"serial": "OTHER", "device": "/dev/old"},
                                             {"serial": "SERIAL1", "device": "/dev/new"}]))
        board = self._board()
        self.assertEqual(board._resolve_port(), "/dev/new")
        self.assertEqual(board.port, "/dev/new")

    def test_missing_board_gives_none_and_keeps_last_port(self):
        self._set_env(self._with_ports_file([{"serial": "OTHER", "device": "/dev/x"}]))
        board = self._board()
        self.assertIsNone(board._resolve_port())
        self.assertEqual(board.port, "/dev/old")

    def test_listing_failure_means_not_connected(self):
        # Not the last port: Linux may have given that name to another chamber's board.
        self._set_env("/nonexistent/ports.json")
        board = self._board()
        self.assertIsNone(board._resolve_port())
        self.assertFalse(board._connect())
        self.assertIn("Could not list USB ports", board.last_error)


class HealthCheck(unittest.TestCase):
    """The 30 s FAN_STATUS check: read-only, finds resets, never resends in a loop."""
    def setUp(self):
        gui.setup_logging(log_file=os.devnull)
        gui.log.removeHandler(gui._log_handlers[0])
        self.board = OfflineBoard()
        self.app = bare_app([self.board], {7: gui.default_chamber_settings()})
        self.board.send_led_command([5] * 6, 0); self.board.set_fan_speed_command(50, 0)
        self.board.drain(); self.board.sent.clear()

    def inventory(self, device="/dev/test"):
        self.board.is_connected = True
        self.app._reconcile_inventory(self.app.boards, {"SERIAL1": device})
        self.board.drain()
        while not self.board.gui_queue.empty():
            action = self.board.gui_queue.get()
            if isinstance(action, gui.ProbeResult): self.app._handle_probe_result(action)

    def test_matching_readback_writes_nothing(self):
        for _ in range(3): self.inventory()
        self.assertEqual(self.board.sent, ["FAN_STATUS"] * 3)  # 50% reads back as 49%: a match
        self.assertEqual((self.board.observed_fan, self.board.observed_rpm), (49, 1890))
        text, colour = self.app.panel_status(self.board)
        self.assertTrue(text.startswith("OK ") and "fan 49% 1890 rpm" in text, text)
        self.assertEqual(colour, gui.UI_COLORS["success"])

    def test_reset_is_found_and_values_resent_once(self):
        self.board.fan_on_board = 0  # the board reset and restored an older fan value from flash
        self.inventory()
        self.assertEqual(self.board.sent, ["FAN_STATUS", "SETALL 5 5 5 5 5 5", "FAN_SET 50"])
        self.board.sent.clear()
        self.inventory()
        self.assertEqual(self.board.sent, ["FAN_STATUS"])

    def test_readback_that_stays_off_is_reported_not_resent_forever(self):
        self.board.fan_reading = (10, 50)
        for _ in range(5): self.inventory()
        self.assertEqual(self.board.sent.count("FAN_SET 50"), 1)  # one resend, then no more flash writes
        self.assertTrue(self.board.readback_suspect)
        self.assertTrue(any("not resent again" in a for a in self.app.alerts))

    def test_stalled_fan_is_alerted_once_after_two_checks(self):
        self.board.fan_reading = (49, 0)
        self.inventory()
        self.assertEqual(self.app.alerts, [])  # one reading of 0 rpm may be a fan still spinning up
        for _ in range(3): self.inventory()
        self.assertEqual(len([a for a in self.app.alerts if "0 rpm" in a]), 1)
        self.assertIn("check fan or tach", self.app.panel_status(self.board)[0])
        self.assertNotIn("FAN_SET 50", self.board.sent)

    def test_new_port_means_replugged_and_resends(self):
        self.inventory(device="/dev/ttyACM9")
        self.assertTrue(self.board._reopen)
        self.assertEqual(self.board.sent, ["SETALL 5 5 5 5 5 5", "FAN_SET 50", "FAN_STATUS"])  # then the health check

    def test_superseded_inventory_changes_nothing(self):
        old_boards = list(self.app.boards)
        self.app.boards = [OfflineBoard()]  # a manual scan replaced the boards meanwhile
        self.app._reconcile_inventory(old_boards, {})
        self.assertTrue(self.board.present)
        self.board.drain()
        self.assertEqual(self.board.sent, [])

    def test_board_on_no_port_shows_disconnected(self):
        self.app._reconcile_inventory(self.app.boards, {})
        self.assertEqual(self.app.panel_status(self.board)[0], "Disconnected, checking every 30 s")


class FakeSerial:
    """A serial port for one connection. replies: list of bytes or exceptions, one per write."""
    script = []      # shared: one entry per command written, across reconnects
    opened = []      # every FakeSerial created
    def __init__(self, **kwargs):
        self.port = kwargs.get("port"); self.written = []; self.in_waiting = 0; self.pending = b""
        FakeSerial.opened.append(self)
    def write(self, data):
        self.written.append(data.decode().strip())
        reply = FakeSerial.script.pop(0) if FakeSerial.script else b"OK\r\n"
        if isinstance(reply, Exception): raise reply
        self.pending = reply
    def flush(self): pass
    def readline(self):
        reply, self.pending = self.pending, b""
        return reply
    def reset_input_buffer(self): pass
    def close(self): pass


class Confirmations(unittest.TestCase):
    """A confirmation holds only for the connection it was given on; replies are matched exactly."""
    def setUp(self):
        import queue
        from unittest.mock import patch
        gui.setup_logging(log_file=os.devnull)
        gui.log.removeHandler(gui._log_handlers[0])
        FakeSerial.script, FakeSerial.opened = [], []
        for target, value in ((gui.serial, "Serial"), (gui.time, "sleep")):
            patcher = patch.object(target, value, FakeSerial if value == "Serial" else (lambda s: None))
            patcher.start(); self.addCleanup(patcher.stop)
        patcher = patch.object(gui, "list_board_ports", lambda: [("/dev/ttyACM0", "SERIAL1")])
        patcher.start(); self.addCleanup(patcher.stop)
        self.board = gui.BoardConnection("/dev/ttyACM0", "SERIAL1", queue.Queue(), 4)
        self.board._stop_command_processor()  # the test runs the queue itself
        self.addCleanup(self.board.cleanup)

    def run_queue(self):
        while not self.board.command_queue.empty():
            kind, args, idx = self.board.command_queue.get()
            if kind == self.board.CMD_SYNC: self.board._run_sync(idx)

    def written(self):
        return [c for port in FakeSerial.opened for c in port.written]

    def test_reconnect_clears_both_confirmations_and_resends_both(self):
        b = self.board
        b.send_led_command([1, 2, 3, 4, 5, 6], 0); b.set_fan_speed_command(50, 0)
        self.run_queue()
        self.assertEqual((b.confirmed_leds, b.confirmed_fan), ((1, 2, 3, 4, 5, 6), 50))
        # The board was unplugged and came back: the next command fails once, then the app reconnects.
        FakeSerial.script = [gui.serial.SerialException("device reports readiness but returned no data")]
        b.send_led_command([1, 2, 3, 4, 5, 6], 0)
        self.run_queue()
        self.assertEqual(len(FakeSerial.opened), 2)
        self.assertEqual(self.written()[2:], ["SETALL 1 2 3 4 5 6", "SETALL 1 2 3 4 5 6", "FAN_SET 50"])
        self.assertEqual((b.confirmed_leds, b.confirmed_fan), ((1, 2, 3, 4, 5, 6), 50))

    def test_reconnect_while_sending_the_fan_resends_the_lights(self):
        b = self.board
        b.send_led_command([7] * 6, 0); b.set_fan_speed_command(40, 0)
        FakeSerial.script = [b"OK\r\n", gui.serial.SerialException("gone")]
        self.run_queue()
        self.assertEqual(self.written(), ["SETALL 7 7 7 7 7 7", "FAN_SET 40", "FAN_SET 40", "SETALL 7 7 7 7 7 7"])
        self.assertEqual((b.confirmed_leds, b.confirmed_fan), ((7,) * 6, 40))
        self.assertFalse(b.needs_sync())

    def test_only_an_exact_ok_confirms(self):
        b = self.board
        FakeSerial.script = [b"NOT OK\r\n"] * 3
        b.send_led_command([1] * 6, 0)
        self.run_queue()
        self.assertIsNone(b.confirmed_leds)
        FakeSerial.script = [b"OK\r\n"]
        b.send_led_command([1] * 6, 0)
        self.run_queue()
        self.assertEqual(b.confirmed_leds, (1,) * 6)

    def test_fan_status_reply_is_parsed(self):
        FakeSerial.script = [b"FAN:39:52\r\n"]
        self.assertEqual(self.board._send_receive_command("FAN_STATUS", self.board._parse_fan_status),
                         (True, (39, 52)))
        FakeSerial.script = [b"OK\r\n"] * 3
        ok, _ = self.board._send_receive_command("FAN_STATUS", self.board._parse_fan_status)
        self.assertFalse(ok)


class ComputeDuties(unittest.TestCase):
    """What gets sent to a chamber, from its applied settings alone."""
    def settings(self, **intensity):
        s = gui.default_chamber_settings()
        s["intensity"].update(intensity)
        return s

    def schedule(self, s, channel, on, off, enabled=True):
        s["schedule"][channel] = {"on_time": on, "off_time": off, "enabled": enabled}
        return s

    def test_percent_maps_to_duty_per_channel_in_order(self):
        s = self.settings(UV=0, FAR_RED=100, RED=50, WHITE=1, GREEN=0, BLUE=10)
        self.assertEqual(gui.compute_duties(s, "12:00", True), (0, 4095, 2047, 40, 0, 409))

    def test_master_off_or_no_settings_sends_all_zero(self):
        s = self.settings(RED=100)
        self.assertEqual(gui.compute_duties(s, "12:00", False), (0,) * 6)
        self.assertEqual(gui.compute_duties(None, "12:00", True), (0,) * 6)
        self.assertEqual(gui.compute_duties({}, "12:00", True), (0,) * 6)

    def test_enabled_daytime_schedule(self):
        s = self.schedule(self.settings(RED=100), "RED", "08:00", "20:00")
        self.assertEqual(gui.compute_duties(s, "07:59", True)[2], 0)
        self.assertEqual(gui.compute_duties(s, "08:00", True)[2], 4095)
        self.assertEqual(gui.compute_duties(s, "20:00", True)[2], 0)

    def test_enabled_overnight_schedule(self):
        s = self.schedule(self.settings(BLUE=100), "BLUE", "20:00", "08:00")
        self.assertEqual(gui.compute_duties(s, "23:00", True)[5], 4095)
        self.assertEqual(gui.compute_duties(s, "07:59", True)[5], 4095)
        self.assertEqual(gui.compute_duties(s, "12:00", True)[5], 0)

    def test_disabled_schedule_is_ignored(self):
        s = self.schedule(self.settings(RED=100), "RED", "08:00", "09:00", enabled=False)
        self.assertEqual(gui.compute_duties(s, "12:00", True)[2], 4095)

    def test_schedule_only_affects_its_own_channel(self):
        s = self.schedule(self.settings(RED=100, BLUE=100), "RED", "08:00", "09:00")
        self.assertEqual(gui.compute_duties(s, "12:00", True), (0, 0, 0, 0, 0, 4095))

    def test_enabled_schedule_with_invalid_times_leaves_channel_on(self):
        s = self.schedule(self.settings(RED=100), "RED", "8am", "20:00")
        self.assertEqual(gui.compute_duties(s, "03:00", True)[2], 4095)


class SettingsDefaults(unittest.TestCase):
    def test_defaults_are_off_and_unscheduled(self):
        s = gui.default_chamber_settings()
        self.assertEqual(set(s["intensity"]), set(gui.LED_CHANNEL_NAMES))
        self.assertTrue(all(v == 0 for v in s["intensity"].values()))
        self.assertTrue(all(not v["enabled"] for v in s["schedule"].values()))

    def test_defaults_are_independent_copies(self):
        a, b = gui.default_chamber_settings(), gui.default_chamber_settings()
        a["intensity"]["RED"] = 50
        a["schedule"]["RED"]["enabled"] = True
        self.assertEqual(b["intensity"]["RED"], 0)
        self.assertFalse(b["schedule"]["RED"]["enabled"])


class OfflineBoard(gui.BoardConnection):
    """A BoardConnection with no thread and no serial port. Queued work runs only when
    the test calls drain(); 'replies' decides whether each command succeeds."""
    def __init__(self):
        import queue
        super().__init__("/dev/test", "SERIAL1", queue.Queue(), 7)
        self.sent = []
        self.replies = []  # True / False per command; default True
        self.during_send = None  # optional callback run while a command is "on the wire"
        self.fan_reading = None  # FAN_STATUS reply (percent, pulses); default: as the firmware reads back
        self.fan_on_board = 0

    def _start_command_processor(self):
        pass  # the test runs the queue itself

    def _send_receive_command(self, command_str, parse=None, still_wanted=None):
        if still_wanted is not None and not still_wanted():
            return None, "superseded by a newer request before it was sent"
        self.sent.append(command_str)
        if self.during_send:
            callback, self.during_send = self.during_send, None
            callback()
        ok = self.replies.pop(0) if self.replies else True
        if not ok: return False, "Max retries exceeded: timeout"
        if command_str.startswith("FAN_SET"): self.fan_on_board = int(command_str.split()[1])
        if command_str == "FAN_STATUS":
            reading = self.fan_reading or (int(int(self.fan_on_board / 100 * 65535) / 65535 * 100),
                                           round(3800 * self.fan_on_board / 100 / 30))
            return True, reading
        return True, "Success"

    def drain(self):
        while not self.command_queue.empty():
            command_type, args, idx = self.command_queue.get()
            if command_type == self.CMD_SYNC: self._run_sync(idx)
            elif command_type == self.CMD_PROBE: self._run_probe(idx)
            else: self._execute_command(command_type, args, idx)


def bare_app(boards, chamber_settings=None):
    """An LEDControlGUI with no window, enough for inventory and panel status logic."""
    from unittest.mock import Mock
    app = gui.LEDControlGUI.__new__(gui.LEDControlGUI)
    app.boards = boards
    app.board_status_labels = {i: Mock() for i in range(len(boards))}
    app.background_operations = {}
    app.cached_colors = gui.UI_COLORS
    app.chamber_settings = chamber_settings or {}
    app._init_status_state()
    app.alerts = []; app.alert_var = Mock()
    return app


class DesiredState(unittest.TestCase):
    """Each board is sent what it should have until it confirms it, and no more."""
    def setUp(self):
        gui.setup_logging(log_file=os.devnull)
        gui.log.removeHandler(gui._log_handlers[0])  # keep the console quiet
        self.board = OfflineBoard()

    def test_no_instruction_means_board_is_left_alone(self):
        self.assertFalse(self.board.needs_sync())
        self.board.request_sync()
        self.board.drain()
        self.assertEqual(self.board.sent, [])

    def test_late_board_gets_latest_settings_without_manual_scan(self):
        app = bare_app([self.board])
        self.board.present = False
        self.board.send_led_command([3] * 6, 0)
        self.board.set_fan_speed_command(60, 0)
        self.board.send_led_command([8] * 6, 0)
        self.board.drain()
        self.assertEqual(self.board.sent, [])
        app._reconcile_inventory(app.boards, {"SERIAL1": "/dev/test"})
        self.board.drain()
        self.assertEqual(self.board.sent, ["SETALL 8 8 8 8 8 8", "FAN_SET 60", "FAN_STATUS"])  # then the health check
        app._reconcile_inventory(app.boards, {})
        self.board.drain()
        self.assertFalse(self.board.present)
        app._reconcile_inventory(app.boards, {"SERIAL1": "/dev/test"})
        self.board.drain()
        self.assertEqual(self.board.sent, ["SETALL 8 8 8 8 8 8", "FAN_SET 60", "FAN_STATUS"] * 2)

    def test_off_released_before_first_connection_leaves_unconfigured_board_alone(self):
        app = gui.LEDControlGUI.__new__(gui.LEDControlGUI)
        app.boards = [self.board]
        app.chamber_settings = {}
        self.board.present = False
        app.master_on = False
        app.restore_light_outputs()
        app.master_on = True
        app.restore_light_outputs()
        self.board.present = True
        self.assertFalse(self.board.needs_sync())

    def test_requests_waiting_in_the_queue_collapse_to_the_newest(self):
        for v in (1, 2, 3):
            self.board.send_led_command([v] * 6, 0)
        self.assertEqual(self.board.command_queue.qsize(), 1)
        self.board.drain()
        self.assertEqual(self.board.sent, ["SETALL 3 3 3 3 3 3"])
        self.assertEqual(self.board.confirmed_leds, (3,) * 6)
        self.assertFalse(self.board.needs_sync())

    def test_failed_send_is_retried_until_confirmed(self):
        self.board.replies = [False]
        self.board.send_led_command([5] * 6, 0)
        self.board.drain()
        self.assertIsNone(self.board.confirmed_leds)
        self.assertTrue(self.board.needs_sync())
        self.board.request_sync()  # what the reconcile timer does
        self.board.drain()
        self.assertEqual(self.board.sent, ["SETALL 5 5 5 5 5 5"] * 2)
        self.assertFalse(self.board.needs_sync())

    def test_confirmed_board_gets_nothing_on_reconcile(self):
        self.board.send_led_command([5] * 6, 0)
        self.board.drain()
        self.board.request_sync()
        self.board.drain()
        self.assertEqual(len(self.board.sent), 1)

    def test_explicit_send_of_same_values_still_goes_out(self):
        self.board.send_led_command([5] * 6, 0); self.board.drain()
        self.board.send_led_command([5] * 6, 0); self.board.drain()
        self.assertEqual(len(self.board.sent), 2)

    def test_request_made_while_sending_gets_its_own_send(self):
        self.board.during_send = lambda: self.board.send_led_command([9] * 6, 0)
        self.board.send_led_command([1] * 6, 0)
        self.board.drain()
        self.assertEqual(self.board.sent, ["SETALL 1 1 1 1 1 1", "SETALL 9 9 9 9 9 9"])
        self.assertEqual(self.board.confirmed_leds, (9,) * 6)

    def test_no_answer_to_the_leds_leaves_the_fan_for_the_next_pass(self):
        # "Max retries exceeded": the board did not answer at all, so the fan is not tried
        # against it in the same pass. An ERR reply is different: see test_integrity.
        self.board.send_led_command([5] * 6, 0)
        self.board.set_fan_speed_command(40, 0)
        self.board.replies = [False]
        self.board.drain()
        self.assertEqual(self.board.sent, ["SETALL 5 5 5 5 5 5"])  # fan not tried against a dead board
        self.assertTrue(self.board.needs_sync())
        self.board.request_sync(); self.board.drain()
        self.assertEqual(self.board.sent[1:], ["SETALL 5 5 5 5 5 5", "FAN_SET 40"])
        self.assertEqual((self.board.confirmed_fan, self.board.fan_speed), (40, 40))
        self.assertFalse(self.board.needs_sync())


class FakeVar:
    """Stands in for a tk.StringVar in tests that need no window."""
    def __init__(self, value=""): self.value = value
    def get(self): return self.value
    def set(self, value): self.value = value


class FanState(unittest.TestCase):
    """One fan setting for all mapped chambers. ON never means 0%; nothing is invented."""
    def setUp(self):
        from unittest.mock import Mock
        gui.setup_logging(log_file=os.devnull)
        gui.log.removeHandler(gui._log_handlers[0])
        self.board = OfflineBoard()                  # chamber 7, mapped
        self.unmapped = OfflineBoard(); self.unmapped.chamber_number = 1000
        app = gui.LEDControlGUI.__new__(gui.LEDControlGUI)
        app.boards = [self.board, self.unmapped]
        app.fan_speed_var, app.fan_button_var, app.fan_state_var = FakeVar(), FakeVar(), FakeVar()
        app.cached_colors = gui.UI_COLORS
        app.save_settings = Mock(); app.set_status = Mock()
        app.set_fan_state(None, None)
        self.app = app

    def fan_commands(self, board=None):
        board = board or self.board
        board.drain()
        return [c for c in board.sent if c.startswith("FAN")]

    def apply(self, text):
        self.app.fan_speed_var.set(text); self.app.apply_fan_settings(); self.drain()

    def toggle(self):
        self.app.toggle_all_fans(); self.drain()

    def drain(self):  # one action at a time: queued requests would collapse into the newest value
        self.board.drain(); self.unmapped.drain()

    def test_zero_then_on_restores_the_remembered_speed(self):
        self.apply("60"); self.apply("0")
        self.assertEqual(self.app.fan_on_speed, 60)
        self.assertEqual(self.app.fan_speed_var.get(), "60")
        self.toggle()
        self.assertEqual(self.fan_commands(), ["FAN_SET 60", "FAN_SET 0", "FAN_SET 60"])
        self.assertEqual(self.app.fan_document(), {"enabled": True, "speed": 60})
        self.assertEqual(self.app.fan_button_var.get(), "Turn Fans OFF")

    def test_on_without_an_applied_speed_sends_nothing(self):
        from unittest.mock import patch
        self.app.fan_speed_var.set("80")  # typed, never applied
        with patch.object(gui.messagebox, "showwarning") as warn:
            self.app.toggle_all_fans()
        warn.assert_called_once()
        self.assertEqual(self.fan_commands(), [])
        self.assertIsNone(self.app.fan_mode)
        self.assertIsNone(self.app.fan_document())

    def test_on_ignores_an_unapplied_speed_edit(self):
        self.apply("60"); self.toggle()                   # off
        self.app.fan_speed_var.set("80")
        self.toggle()                                     # on
        self.assertEqual(self.fan_commands(), ["FAN_SET 60", "FAN_SET 0", "FAN_SET 60"])
        self.assertIn("80", self.app.set_status.call_args[0][0])

    def test_low_speed_asks_first(self):
        from unittest.mock import patch
        for answer, expected in ((True, ["FAN_SET 30"]), (False, ["FAN_SET 20"]), (None, [])):
            self.board.sent.clear()
            with patch.object(gui.messagebox, "askyesnocancel", return_value=answer):
                self.apply("20")
            self.assertEqual(self.fan_commands(), expected, answer)

    def test_invalid_box_sends_nothing(self):
        from unittest.mock import patch
        for text in ("", "abc", "101", "-5"):
            with patch.object(gui.messagebox, "showerror"):
                self.apply(text)
        self.assertEqual(self.fan_commands(), [])

    def test_unmapped_boards_get_no_fan_commands(self):
        self.apply("50"); self.toggle(); self.app.restore_fan_outputs(); self.drain()
        self.assertEqual(self.fan_commands(self.unmapped), [])
        self.assertEqual(self.fan_commands(), ["FAN_SET 50", "FAN_SET 0", "FAN_SET 0"])

    def test_fan_not_set_sends_nothing_on_restore(self):
        self.app.restore_fan_outputs()
        self.assertEqual(self.fan_commands(), [])

    def test_saved_fan_documents(self):
        app = self.app
        app.adopt_fan_document({"enabled": False, "speed": 0})
        self.assertEqual((app.fan_mode, app.fan_on_speed), ("off", None))
        self.assertEqual(app.fan_document(), {"enabled": False, "speed": 0})
        app.adopt_fan_document({"enabled": True, "speed": 45})
        self.assertEqual((app.fan_mode, app.fan_on_speed), ("on", 45))
        app.adopt_fan_document({"enabled": False, "speed": 0})   # off: keeps 45 for Turn Fans ON
        self.assertEqual(app.fan_document(), {"enabled": False, "speed": 45})
        with self.assertRaises(ValueError):
            app.set_fan_state("on", 0)


class FakeEntry:
    def __init__(self, text=""): self.text = text
    def get(self): return self.text
    def config(self, **kwargs): pass
    def winfo_exists(self): return True


class UnconfiguredChambers(unittest.TestCase):
    """A chamber the app has no values for shows blank boxes and is never sent 0% by accident."""
    def setUp(self):
        from unittest.mock import Mock
        gui.setup_logging(log_file=os.devnull)
        gui.log.removeHandler(gui._log_handlers[0])
        self.set_board = OfflineBoard()                         # chamber 7: has settings
        self.new_board = OfflineBoard(); self.new_board.chamber_number = 8   # never set
        app = gui.LEDControlGUI.__new__(gui.LEDControlGUI)
        app.boards = [self.set_board, self.new_board]
        app.chamber_settings = {7: gui.default_chamber_settings()}
        app.master_on = True; app.last_schedule_state = {}
        app.cached_colors = gui.UI_COLORS
        app.board_frames = []
        app.save_settings = Mock(); app.set_status = Mock()
        app.led_entries, app.channel_time_entries, app.channel_schedule_vars = {}, {}, {}
        for i, chamber in enumerate((7, 8)):
            for c in gui.LED_CHANNEL_NAMES:
                app.led_entries[i, c] = FakeEntry("0" if chamber == 7 else "")
                app.channel_time_entries[i, c, "on"] = FakeEntry("0800")
                app.channel_time_entries[i, c, "off"] = FakeEntry("0000")
                app.channel_schedule_vars[i, c] = FakeVar(False)
        self.app = app

    def sent(self, board):
        board.drain(); return list(board.sent)

    def test_blank_panel_of_a_chamber_not_set_stays_not_set(self):
        outcome, _ = self.app.commit_screen_to_settings(1)
        self.assertEqual(outcome, "not set")
        self.assertNotIn(8, self.app.chamber_settings)

    def test_partly_filled_panel_is_an_error(self):
        self.app.led_entries[1, "RED"].text = "40"
        outcome, message = self.app.commit_screen_to_settings(1)
        self.assertEqual(outcome, "error"); self.assertIn("no value", message)
        self.assertNotIn(8, self.app.chamber_settings)

    def test_blank_is_never_read_as_zero(self):
        self.app.led_entries[0, "RED"].text = ""
        outcome, _ = self.app.commit_screen_to_settings(0)
        self.assertEqual(outcome, "error")

    def test_complete_panel_configures_the_chamber(self):
        for c in gui.LED_CHANNEL_NAMES: self.app.led_entries[1, c].text = "0"
        self.app.led_entries[1, "RED"].text = "40"
        self.assertEqual(self.app.commit_screen_to_settings(1)[0], "ok")
        self.assertEqual(self.app.chamber_settings[8]["intensity"]["RED"], 40)

    def test_apply_all_leaves_a_chamber_not_set_alone(self):
        self.app.apply_all_settings()
        self.assertEqual(self.sent(self.new_board), [])
        self.assertEqual(self.sent(self.set_board), ["SETALL 0 0 0 0 0 0"])
        self.assertEqual(set(self.app.chamber_settings), {7})

    def test_apply_all_with_lights_off_still_holds_every_chamber_dark(self):
        self.app.master_on = False
        self.app.apply_all_settings()
        self.assertEqual(self.sent(self.new_board), ["SETALL 0 0 0 0 0 0"])
        self.assertNotIn(8, self.app.chamber_settings)

    def test_en_on_a_chamber_not_set_is_an_edit_that_sends_nothing(self):
        self.app.channel_schedule_vars[1, "RED"].set(True)
        from unittest.mock import patch
        with patch.object(gui.messagebox, "showerror") as error:
            self.app.update_channel_schedule(1, "RED")
            error.assert_not_called()
        self.assertTrue(self.app.channel_schedule_vars[1, "RED"].get())  # kept as an edit for Apply
        self.assertEqual(self.sent(self.new_board), [])
        self.assertNotIn(8, self.app.chamber_settings)


class SchedulerRestart(unittest.TestCase):
    def test_restart_recalculates_even_when_window_matches_pre_stop_cache(self):
        from datetime import datetime
        from unittest.mock import Mock, patch
        app = gui.LEDControlGUI.__new__(gui.LEDControlGUI)
        board = OfflineBoard()
        app.boards = [board]
        settings = gui.default_chamber_settings()
        settings["intensity"]["RED"] = 50
        settings["schedule"]["RED"].update(enabled=True, on_time="08:00", off_time="20:00")
        app.chamber_settings = {7: settings}
        app.master_on = True
        app.last_schedule_state = {}
        app.scheduler_running = False
        app.adaptive_check_timer = None
        app.root = Mock()
        app.scheduler_button_var = Mock()
        app.gui_queue = board.gui_queue
        app.cmd_messages = gui.CMD_MESSAGES
        app.save_settings = Mock()
        app.set_status = Mock()
        with patch.object(gui, "datetime") as clock:
            clock.now.return_value = datetime(2026, 1, 1, 12)
            app.start_scheduler()
            board.drain()
            app.toggle_scheduler()
            clock.now.return_value = datetime(2026, 1, 1, 21)
            app.apply_settings_to_multiple_boards([0])
            board.drain()
            self.assertEqual(board.confirmed_leds, (0,) * 6)
            clock.now.return_value = datetime(2026, 1, 2, 12)
            app.start_scheduler()
            board.drain()
            self.assertEqual(board.confirmed_leds, (0, 0, 2047, 0, 0, 0))
            app.schedule_check()
            board.drain()
            self.assertEqual(len(board.sent), 3)


class SettingsValidation(unittest.TestCase):
    """Startup and Import read settings with the same rules."""
    def setUp(self):
        import tempfile
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "settings.json")
        self.addCleanup(__import__("shutil").rmtree, self.dir, True)

    def chamber(self, red):
        c = gui.default_chamber_settings(); c["intensity"]["RED"] = red
        return c

    def startup(self, text):
        with open(self.path, "w", encoding="utf-8") as f: f.write(text)
        return gui.load_settings_file(self.path)

    def doc(self, **extra):
        import json
        d = {"format": 1, "master_on": True, "scheduler_running": False, "chamber_1": self.chamber(10)}
        d.update(extra)
        return json.dumps(d)

    def test_format_must_be_this_version(self):
        for value in (99, 2, True, "1", 0, -1, 1.0, None):
            loaded, problem, _ = self.startup(self.doc(format=value))
            self.assertIsNone(loaded, value)
            self.assertIn("Nothing was sent", problem)
            with self.assertRaises(ValueError):
                gui.parse_import_document(gui.read_settings_text(self.doc(format=value)), {1})

    def test_startup_refuses_a_file_without_format(self):
        import json
        self.assertIsNone(self.startup(json.dumps({"master_on": True, "chamber_1": self.chamber(10)}))[0])
        loaded, problem, _ = self.startup(json.dumps({"chamber_1": self.chamber(10)}))  # an old export
        self.assertIsNone(loaded)
        self.assertIn("use Import", problem)

    def test_misspelt_chamber_keys_are_never_read_as_chamber_1(self):
        import json
        for key in ("chamber_1backup", "chamber_01", "chamber_1 ", "Chamber_1"):
            text = json.dumps({"format": 1, "master_on": True, "scheduler_running": False,
                               "chamber_1": self.chamber(10), key: self.chamber(99)})
            loaded, problem, _ = self.startup(text)
            if key == "Chamber_1":  # not even a chamber entry: the whole file is uncertain
                self.assertIsNone(loaded); self.assertIn(key, problem)
                continue
            self.assertEqual(loaded["chambers"][1]["intensity"]["RED"], 10, key)
            self.assertEqual(set(loaded["chambers"]), {1}, key)
            self.assertIn(key, problem)
            with self.assertRaises(ValueError):
                gui.parse_import_document(gui.read_settings_text(text), {1})

    def test_repeated_chamber_key_skips_that_chamber(self):
        import json
        text = ('{"format": 1, "master_on": true, "scheduler_running": false, "chamber_2": %s, "chamber_1": %s, "chamber_1": %s}'
                % (json.dumps(self.chamber(20)), json.dumps(self.chamber(10)), json.dumps(self.chamber(61))))
        loaded, problem, _ = self.startup(text)
        self.assertEqual(set(loaded["chambers"]), {2})
        self.assertIn("chamber_1", problem)
        with self.assertRaises(ValueError):
            gui.parse_import_document(gui.read_settings_text(text), {1, 2})

    def test_repeated_value_inside_a_chamber_skips_that_chamber(self):
        import json
        inner = json.dumps(self.chamber(10)).replace('"RED": 10', '"RED": 10, "RED": 90')
        loaded, problem, _ = self.startup('{"format": 1, "master_on": true, "scheduler_running": false, "chamber_1": %s, "chamber_2": %s}' % (inner, json.dumps(self.chamber(20))))
        self.assertEqual(set(loaded["chambers"]), {2})

    def test_repeated_app_wide_key_refuses_the_file(self):
        # Include every required field so no other validation rule can mask the duplicate.
        text = '{"format": 1, "master_on": false, "master_on": true, "scheduler_running": false}'
        loaded, problem, _ = self.startup(text)
        self.assertIsNone(loaded)
        self.assertIn("more than once", problem)
        with self.assertRaises(ValueError):
            gui.parse_import_document(gui.read_settings_text(text), {1})

    def test_fan_on_at_zero_is_invalid(self):
        loaded, problem, _ = self.startup(self.doc(fan={"enabled": True, "speed": 0}))
        self.assertIsNone(loaded["fan"])           # fans are left as they are
        self.assertEqual(set(loaded["chambers"]), {1})
        self.assertIn("fan", problem)
        with self.assertRaises(ValueError):
            gui.parse_import_document(gui.read_settings_text(self.doc(fan={"enabled": True, "speed": 0})), {1})

    def test_fan_off_values_are_valid(self):
        for fan in ({"enabled": False, "speed": 0}, {"enabled": False, "speed": 60}, {"enabled": True, "speed": 1}):
            loaded, problem, _ = self.startup(self.doc(fan=fan))
            self.assertEqual(loaded["fan"], fan); self.assertIsNone(problem)

    def test_one_corrupt_chamber_leaves_the_others(self):
        loaded, problem, _ = self.startup(self.doc(chamber_2={"intensity": {}}))
        self.assertEqual(set(loaded["chambers"]), {1})
        self.assertIn("chamber_2", problem)


class ImportSettings(unittest.TestCase):
    def test_legacy_export_changes_no_switch_and_ignores_fans(self):
        cfg = gui.default_chamber_settings()
        cfg["fan"] = {"enabled": False, "speed": 65}
        loaded = gui.parse_import_document({"chamber_1": cfg}, {1, 2})
        self.assertTrue(loaded["legacy"])
        self.assertIsNone(loaded["fan"])
        self.assertIsNone(loaded["master_on"])
        self.assertIsNone(loaded["scheduler_running"])
        self.assertEqual(set(loaded["chambers"]), {1})
        self.assertEqual(loaded["all_zero"], [1])
        self.assertIn("ignored", loaded["fan_note"])

    def test_genuine_old_exports(self):
        fixtures = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
        def load(name, mapped=range(1, 17)):
            with open(os.path.join(fixtures, name), encoding="utf-8") as f:
                return gui.parse_import_document(gui.read_settings_text(f.read()), set(mapped))
        for name in ("legacy_export_no_fan_action.json", "legacy_export_mixed_fans.json"):
            loaded = load(name)
            self.assertTrue(loaded["legacy"]); self.assertIsNone(loaded["fan"])
            self.assertEqual(set(loaded["chambers"]), set(range(1, 17)), name)
        with_temp = load("legacy_export_with_unmapped.json")
        self.assertEqual(set(with_temp["chambers"]), set(range(1, 17)))
        self.assertEqual(len(with_temp["skipped"]), 1); self.assertIn("chamber_1000", with_temp["skipped"][0])
        partial = load("legacy_export_no_fan_action.json", mapped=(1, 2))
        self.assertEqual(set(partial["chambers"]), {1, 2}); self.assertEqual(len(partial["skipped"]), 14)

    def test_old_export_content_is_still_checked_strictly(self):
        good = gui.default_chamber_settings()
        bad = gui.default_chamber_settings(); bad["intensity"]["RED"] = 101
        with self.assertRaises(ValueError):
            gui.parse_import_document({"chamber_1": good, "chamber_2": bad}, {1, 2})
        late = gui.default_chamber_settings(); late["schedule"]["RED"]["on_time"] = "8:00"
        with self.assertRaises(ValueError):
            gui.parse_import_document({"chamber_1": late}, {1})
        with self.assertRaises(ValueError):  # nothing usable
            gui.parse_import_document({"chamber_9": good}, {1})
        with self.assertRaises(ValueError):  # repeated key
            gui.parse_import_document(gui.read_settings_text(
                '{"chamber_1": %s, "chamber_1": %s}' % (gui.json.dumps(good), gui.json.dumps(good))), {1})

    def test_old_export_fans_all_on_at_one_speed_are_reported_not_used(self):
        cfg = gui.default_chamber_settings(); cfg["fan"] = {"enabled": True, "speed": 70}
        loaded = gui.parse_import_document({"chamber_1": cfg, "chamber_2": cfg}, {1, 2})
        self.assertIsNone(loaded["fan"]); self.assertIn("70%", loaded["fan_note"])

    def test_inconsistent_or_invalid_fan_settings_are_rejected(self):
        cfg = gui.default_chamber_settings()
        cfg["fan"] = {"enabled": True, "speed": 65}
        for other in ({"enabled": False, "speed": 65}, {"enabled": True, "speed": 101},
                      {"enabled": 1, "speed": 65}, None):
            with self.assertRaises(ValueError):
                gui.parse_import_document({"format": 1, "chamber_1": cfg, "fan": other}, {1})

    def test_invalid_chambers_cannot_be_silently_remapped_or_skipped(self):
        cfg = gui.default_chamber_settings()
        for key in ("chamber_2", "chamber_1backup", "chamber_01", "chamber_1000"):
            with self.assertRaises(ValueError):
                gui.parse_import_document({"format": 1, "chamber_1": cfg, key: cfg}, {1, 1000})
        cfg["schedule"]["RED"]["on_time"] = "8:00"
        with self.assertRaises(ValueError):
            gui.parse_import_document({"format": 1, "chamber_1": cfg}, {1})

    def test_global_only_snapshot_is_valid(self):
        doc = gui.build_settings_document({}, False, True, {"enabled": False, "speed": 60})
        settings = gui.parse_import_document(doc, {1})
        self.assertEqual(settings["chambers"], {})
        self.assertFalse(settings["master_on"])
        self.assertTrue(settings["scheduler_running"])
        self.assertEqual(settings["fan"], doc["fan"])


class LegacyReport(unittest.TestCase):
    def test_report_shows_current_state_and_next_change(self):
        import json, subprocess, tempfile
        cfg = gui.default_chamber_settings()
        cfg["intensity"]["RED"] = 40
        cfg["schedule"]["RED"] = {"on_time": "06:00", "off_time": "20:00", "enabled": True}
        tool = os.path.join(gui.PROJECT_ROOT, "tools", "legacy_report.py")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "old.json")
            with open(path, "w") as f: json.dump({"chamber_1": cfg, "chamber_1000": cfg}, f)
            mapping = os.path.join(d, "map.txt")
            with open(mapping, "w") as f: f.write("1:ABC\n2:DEF\n")
            out = subprocess.run([sys.executable, "-B", tool, path, "--time", "19:30", "--mapping", mapping],
                                 capture_output=True, text=True, check=True).stdout
        self.assertIn("RED       40%  schedule 06:00-20:00     now ON", out)
        self.assertIn("next change: RED off at 20:00 (in 0 h 30 min)", out)
        self.assertIn("skipped chamber_1000", out)
        self.assertIn("not in the export (these panels stay 'not set'): chambers 2", out)


class SettingsFile(unittest.TestCase):
    """The saved settings file: what is written, what is read back, what is refused."""
    def setUp(self):
        import tempfile
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "settings.json")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)

    def chambers(self):
        a = gui.default_chamber_settings(); a["intensity"]["RED"] = 40
        a["schedule"]["RED"] = {"on_time": "20:00", "off_time": "06:30", "enabled": True}
        return {3: a, 5: gui.default_chamber_settings(), 1000: gui.default_chamber_settings()}

    def write(self, text):
        with open(self.path, "w", encoding="utf-8") as f: f.write(text)

    def test_round_trip_keeps_everything_but_temporary_ids(self):
        fan = {"enabled": True, "speed": 45}
        gui.save_settings_file(self.path, gui.build_settings_document(self.chambers(), False, True, fan))
        loaded, problem, _ = gui.load_settings_file(self.path)
        self.assertIsNone(problem)
        self.assertEqual(loaded["chambers"], {3: self.chambers()[3], 5: self.chambers()[5]})
        self.assertEqual((loaded["master_on"], loaded["scheduler_running"], loaded["fan"]), (False, True, fan))
        self.assertEqual(os.listdir(self.dir), ["settings.json"])  # no temporary file left

    def test_saved_file_uses_the_export_layout(self):
        doc = gui.build_settings_document(self.chambers(), True, False, None)
        self.assertEqual(set(doc["chamber_3"]), {"intensity", "schedule"})
        self.assertNotIn("fan", doc)
        self.assertNotIn("chamber_1000", doc)

    def test_missing_file_is_a_normal_first_start(self):
        self.assertEqual(gui.load_settings_file(self.path), (None, None, True))

    def test_corrupt_file_loads_nothing_and_is_kept_as_bad(self):
        self.write('{"chamber_1": {"intens')
        loaded, problem, _ = gui.load_settings_file(self.path)
        self.assertIsNone(loaded)
        self.assertIn("could not be read", problem)
        (copy,) = [f for f in os.listdir(self.dir) if f.startswith("settings.json.bad-")]
        with open(os.path.join(self.dir, copy), encoding="utf-8") as f:
            self.assertEqual(f.read(), '{"chamber_1": {"intens')

    def test_wrong_types_at_the_top_are_refused(self):
        for text in ('[1, 2]', '{"master_on": "yes"}', '{"fan": {"enabled": true, "speed": 150}}'):
            self.write(text)
            self.assertIsNone(gui.load_settings_file(self.path)[0], text)

    def test_one_bad_chamber_is_skipped_and_the_rest_load(self):
        import json
        doc = gui.build_settings_document(self.chambers(), True, False, None)
        doc["chamber_5"]["intensity"]["RED"] = 101
        doc["chamber_7"] = {"intensity": {}, "schedule": {}}
        self.write(json.dumps(doc))
        loaded, problem, _ = gui.load_settings_file(self.path)
        self.assertEqual(list(loaded["chambers"]), [3])
        self.assertIn("chamber_5", problem); self.assertIn("chamber_7", problem)
        self.assertTrue(any(f.startswith("settings.json.bad-") for f in os.listdir(self.dir)))

    def test_values_are_checked_strictly(self):
        good = gui.build_settings_document(self.chambers(), True, False, None)["chamber_3"]
        for change in (lambda c: c["intensity"].__setitem__("RED", True),
                       lambda c: c["intensity"].__setitem__("RED", "40"),
                       lambda c: c["intensity"].pop("UV"),
                       lambda c: c["schedule"]["RED"].__setitem__("on_time", "25:00"),
                       lambda c: c["schedule"]["RED"].__setitem__("enabled", 1)):
            import copy
            bad = copy.deepcopy(good); change(bad)
            with self.assertRaises(ValueError):
                gui.parse_chamber_settings(bad)

    def test_save_replaces_the_old_file(self):
        gui.save_settings_file(self.path, {"format": 1, "master_on": True, "scheduler_running": False})
        gui.save_settings_file(self.path, {"format": 1, "master_on": False, "scheduler_running": False})
        self.assertFalse(gui.load_settings_file(self.path)[0]["master_on"])


if __name__ == "__main__":
    unittest.main()
