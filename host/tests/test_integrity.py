"""Tests of the whole command sequence each chamber receives, not only where it ends up.

Uses firmware_rig: the app's real serial code against a model of the firmware, with
every line written to every port recorded in order. Expected duties are written out
as int(percent / 100 * 4095), independently of the app.

Run from the repository root:
    python3 -m unittest discover host/tests
"""
import unittest

from firmware_rig import Rig, chamber, fan_readback, gui, ref_duty, setall


class RigSelfTest(unittest.TestCase):
    """The rig itself: a firmware model that answers like main.py, and a full wire log."""
    def test_commands_are_recorded_in_order_and_answered_like_the_firmware(self):
        rig = Rig(self)
        board = rig.board(1)
        board.send_led_command([ref_duty(40)] + [0] * 5, 0)
        board.set_fan_speed_command(50, 0)
        rig.run(board)
        self.assertEqual(rig.lines(), [setall(UV=40), "FAN_SET 50"])
        self.assertEqual(rig.fw(board).duties, [1638, 0, 0, 0, 0, 0])
        self.assertEqual((board.confirmed_leds, board.confirmed_fan), ((1638, 0, 0, 0, 0, 0), 50))

    def test_fan_readback_matches_the_firmware_arithmetic(self):
        # MicroPython 1.25: int(p/100*65535) -> PWM compare register (5000 steps) -> duty_u16()
        self.assertEqual([fan_readback(p) for p in (0, 1, 2, 3, 40, 50, 99, 100)], [0, 0, 2, 2, 40, 50, 99, 100])
        for p in range(101):
            self.assertIn(fan_readback(p), (p, max(p - 1, 0)))

    def test_lost_reply_is_a_timeout_and_the_command_is_sent_again(self):
        rig = Rig(self)
        board = rig.board(1)
        rig.faults[board.port] = ["noreply"]
        board.set_fan_speed_command(60, 0)
        rig.run(board)
        self.assertEqual(rig.lines(), ["FAN_SET 60", "FAN_SET 60"])
        self.assertEqual(board.confirmed_fan, 60)

    def test_i2c_fault_answers_err_to_setall(self):
        rig = Rig(self)
        board = rig.board(1)
        rig.fw(board).i2c_ok = False
        self.assertEqual(rig.fw(board).handle("SETALL 1 2 3 4 5 6"), b"ERR:[Errno 5] EIO")
        self.assertEqual(rig.fw(board).handle("FAN_SET 30"), b"OK")


class EnIsAnEditUntilApply(unittest.TestCase):
    """Ticking or unticking En changes nothing on the board. Apply and Apply All commit a
    whole panel, intensities, times and En together, and send one value worked out for now.
    (Before: En committed one channel at once, mixed with the applied values of the others.)"""
    def setUp(self):
        self.rig = Rig(self)  # 21:00

    def test_new_chamber_scheduled_outside_its_window_stays_dark_throughout(self):
        rig = self.rig; board = rig.board(1); app = rig.app([board])
        rig.type_panel(app, 0, {"RED": 40}, times={"RED": ("0800", "2000")})
        rig.click_en(app, 0, "RED")
        rig.pump(app)
        self.assertEqual(rig.lines(), [])
        self.assertTrue(app.channel_schedule_vars[0, "RED"].get())  # the tick stays, as an edit
        self.assertIsNone(rig.saved())
        self.assertNotIn(1, app.chamber_settings)
        self.assertIn("unapplied", app.panel_title(board, 0))
        self.assertIn("Apply", app.status_messages[-1])
        app.apply_board_settings(0); rig.pump(app)
        self.assertEqual(rig.lines(), [setall()])
        self.assertEqual(rig.saved()["chamber_1"]["schedule"]["RED"],
                         {"on_time": "08:00", "off_time": "20:00", "enabled": True})
        self.assertNotIn("unapplied", app.panel_title(board, 0))

    def test_overnight_schedule_on_two_channels_sends_one_dark_value(self):
        rig = self.rig; rig.clock[0] = gui.datetime(2026, 12, 17, 12, 0)
        board = rig.board(1); app = rig.app([board])
        rig.type_panel(app, 0, {"RED": 40, "BLUE": 20}, times={"RED": ("2000", "0800"), "BLUE": ("2000", "0800")})
        rig.click_en(app, 0, "RED"); rig.click_en(app, 0, "BLUE")
        app.apply_board_settings(0); rig.pump(app)
        self.assertEqual(rig.lines(), [setall()])

    def test_apply_all_commits_the_en_boxes_too(self):
        rig = self.rig; b1 = rig.board(1); b2 = rig.board(2)
        app = rig.app([b1, b2], {2: chamber({"GREEN": 10})})
        rig.type_panel(app, 0, {"RED": 40}, times={"RED": ("0800", "2000")})
        rig.click_en(app, 0, "RED")
        app.apply_all_settings(); rig.pump(app)
        self.assertEqual(rig.lines(b1), [setall()])

    def test_unticking_first_on_a_configured_chamber_does_not_light_it(self):
        # RED 40% 08-20, dark at 21:00. The operator wants RED off for good: unticks En,
        # then types 0 and applies. Before, the untick alone lit the chamber at 40%.
        rig = self.rig; board = rig.board(1)
        app = rig.app([board], {1: chamber({"RED": 40}, {"RED": ("08:00", "20:00", True)})})
        rig.click_en(app, 0, "RED"); rig.pump(app)
        self.assertEqual(rig.lines(), [])
        self.assertTrue(app.chamber_settings[1]["schedule"]["RED"]["enabled"])
        app.led_entries[0, "RED"].text = "0"
        app.apply_board_settings(0); rig.pump(app)
        self.assertEqual(rig.lines(), [setall()])

    def test_ticking_en_with_invalid_times_is_refused(self):
        rig = self.rig; board = rig.board(1); app = rig.app([board], {1: chamber({"RED": 40})})
        app.channel_time_entries[0, "RED", "on"].text = "25"
        rig.click_en(app, 0, "RED")
        self.assertFalse(app.channel_schedule_vars[0, "RED"].get())
        self.assertEqual(rig.dialogs[-1][0], "showerror")
        self.assertEqual(rig.lines(), [])

    def test_old_export_with_en_clicks_sends_nothing_until_apply(self):
        rig = self.rig; board = rig.board(1); app = rig.app([board])
        app.fill_panel(0, chamber({"RED": 40}, {"RED": ("08:00", "20:00", True)}))
        rig.click_en(app, 0, "RED"); rig.click_en(app, 0, "RED")
        rig.pump(app)
        self.assertEqual(rig.lines(), [])
        app.apply_board_settings(0); rig.pump(app)
        self.assertEqual(rig.lines(), [setall()])

    def test_old_export_on_a_configured_chamber_is_never_half_applied(self):
        rig = self.rig; board = rig.board(1); app = rig.app([board], {1: chamber({"RED": 20})})
        app.fill_panel(0, chamber({"RED": 40, "BLUE": 30},
                                  {"RED": ("08:00", "20:00", True), "BLUE": ("08:00", "20:00", True)}))
        rig.click_en(app, 0, "BLUE"); rig.click_en(app, 0, "BLUE"); rig.pump(app)
        self.assertEqual(rig.lines(), [])
        self.assertIsNone(rig.saved())
        self.assertEqual(app.chamber_settings[1], chamber({"RED": 20}))
        app.apply_board_settings(0); rig.pump(app)
        self.assertEqual(rig.lines(), [setall()])
        self.assertEqual(rig.saved()["chamber_1"]["intensity"]["BLUE"], 30)


if __name__ == "__main__":
    unittest.main()
