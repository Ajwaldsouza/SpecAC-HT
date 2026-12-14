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


if __name__ == "__main__":
    unittest.main()
