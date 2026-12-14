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

    def test_listing_failure_falls_back_to_last_port(self):
        self._set_env("/nonexistent/ports.json")
        board = self._board()
        self.assertEqual(board._resolve_port(), "/dev/old")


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

    def _start_command_processor(self):
        pass  # the test runs the queue itself

    def _send_receive_command(self, command_str):
        self.sent.append(command_str)
        if self.during_send:
            callback, self.during_send = self.during_send, None
            callback()
        ok = self.replies.pop(0) if self.replies else True
        return (True, "Success") if ok else (False, "Max retries exceeded: timeout")

    def drain(self):
        while not self.command_queue.empty():
            command_type, args, idx = self.command_queue.get()
            if command_type == self.CMD_SYNC: self._run_sync(idx)
            else: self._execute_command(command_type, args, idx)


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

    def test_led_failure_leaves_fan_pending_for_the_retry(self):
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


if __name__ == "__main__":
    unittest.main()
