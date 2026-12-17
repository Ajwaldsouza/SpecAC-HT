"""Tests of the whole command sequence each chamber receives, not only where it ends up.

Uses firmware_rig: the app's real serial code against a model of the firmware, with
every line written to every port recorded in order. Expected duties are written out
as int(percent / 100 * 4095), independently of the app.

Run from the repository root:
    python3 -m unittest discover host/tests
"""
from pathlib import Path
import unittest
from unittest.mock import patch

import json
import os

from firmware_rig import Rig, Var, chamber, fan_readback, gui, ref_duty, setall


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



class NoStaleRetransmission(unittest.TestCase):
    """A command whose reply is lost is retried, but never after a newer request for the
    same output has arrived: the newer value is sent instead. A command already on the
    wire when the newer request arrives cannot be taken back; the newer one follows."""
    def setUp(self):
        self.rig = Rig(self)
        self.board = self.rig.board(1)
        with self.board.lock:
            self.board._connect()  # already open, as in normal running

    def during_retry(self, *requests, faults=("noreply",)):
        rig, board = self.rig, self.board
        rig.faults[board.port] = list(faults)
        def later():
            for kind, value in requests:
                if kind == "leds": board.send_led_command(value, 0)
                elif kind == "fan": board.set_fan_speed_command(value, 0)
                else: board.clear_led_request()
        rig.on_sleep.append(later)
        return later

    def test_all_lights_off_during_a_retry_is_sent_instead_of_the_old_value(self):
        self.during_retry(("leds", [0] * 6))
        self.board.send_led_command([500] * 6, 0); self.rig.run(self.board)
        self.assertEqual(self.rig.lines(), ["SETALL 500 500 500 500 500 500", "SETALL 0 0 0 0 0 0"])
        self.assertEqual(self.rig.fw(self.board).duties, [0] * 6)
        self.assertEqual(self.board.confirmed_leds, (0,) * 6)

    def test_same_when_the_first_write_never_arrived(self):
        self.during_retry(("leds", [0] * 6), faults=("drop",))
        self.board.send_led_command([500] * 6, 0); self.rig.run(self.board)
        self.assertEqual(self.rig.lines(), ["SETALL 500 500 500 500 500 500", "SETALL 0 0 0 0 0 0"])

    def test_scheduled_off_to_on_is_not_delayed_by_resending_off(self):
        self.during_retry(("leds", [1638, 0, 0, 0, 0, 0]))
        self.board.send_led_command([0] * 6, 0); self.rig.run(self.board)
        self.assertEqual(self.rig.lines(), ["SETALL 0 0 0 0 0 0", "SETALL 1638 0 0 0 0 0"])

    def test_fan_change_and_fan_off_during_a_retry(self):
        self.during_retry(("fan", 80))
        self.board.set_fan_speed_command(60, 0); self.rig.run(self.board)
        self.assertEqual(self.rig.lines(), ["FAN_SET 60", "FAN_SET 80"])
        self.rig.wire.clear()
        self.during_retry(("fan", 0))
        self.board.set_fan_speed_command(60, 0); self.rig.run(self.board)
        self.assertEqual(self.rig.lines(), ["FAN_SET 60", "FAN_SET 0"])
        self.assertEqual(self.rig.fw(self.board).fan, 0)

    def test_withdrawn_request_is_not_resent(self):
        # All Lights released for a chamber with no settings while its OFF was being retried
        self.during_retry(("clear", None))
        self.board.send_led_command([0] * 6, 0); self.rig.run(self.board)
        self.assertEqual(self.rig.lines(), ["SETALL 0 0 0 0 0 0"])
        self.assertIsNone(self.board.desired_leds)
        self.assertIsNone(self.board.confirmed_leds)  # the first write may or may not have arrived

    def test_several_changes_during_retries_send_each_newest_value_once(self):
        rig, board = self.rig, self.board
        rig.faults[board.port] = ["noreply", "noreply"]
        # 0 arrives in the first retry delay; 300 in the delay after the 0 is written
        rig.on_sleep.append(lambda: (board.send_led_command([0] * 6, 0), rig.on_write.append(
            lambda line: rig.on_sleep.append(lambda: board.send_led_command([300] * 6, 0)))))
        board.send_led_command([500] * 6, 0); rig.run(board)
        self.assertEqual(rig.lines(), ["SETALL 500 500 500 500 500 500", "SETALL 0 0 0 0 0 0",
                                       "SETALL 300 300 300 300 300 300"])
        self.assertEqual(rig.fw(board).duties, [300] * 6)

    def test_request_arriving_while_a_command_is_answered_follows_it(self):
        rig, board = self.rig, self.board
        rig.on_write.append(lambda line: board.send_led_command([0] * 6, 0))
        board.send_led_command([500] * 6, 0); rig.run(board)
        self.assertEqual(rig.lines(), ["SETALL 500 500 500 500 500 500", "SETALL 0 0 0 0 0 0"])

    def test_a_superseded_command_is_not_reported_as_a_failure(self):
        app = self.rig.app([self.board], {1: chamber({"RED": 40})})
        self.during_retry(("leds", [0] * 6))
        self.board.send_led_command([500] * 6, 0); self.rig.pump(app)
        self.assertEqual(app.board_faults.get(self.board, {}), {})
        log = (Path(self.rig.tmp) / "app.log").read_text()
        self.assertIn("superseded", log)
        self.assertNotIn("result=FAILED", log)



class LedAndFanAreIndependent(unittest.TestCase):
    """A board that answers keeps both outputs and its health check, even if one output
    fails (ERR reply, e.g. its LED driver's I2C). A board that does not answer is not
    tried again for the other output in the same pass: that only costs time."""
    def setUp(self):
        self.rig = Rig(self)
        self.board = self.rig.board(1)
        self.app = self.rig.app([self.board], {1: chamber({"RED": 40})})

    def test_led_driver_error_still_sets_the_fan_and_keeps_checking_it(self):
        rig, board = self.rig, self.board
        rig.fw(board).i2c_ok = False
        board.send_led_command([300] * 6, 0); board.set_fan_speed_command(60, 0)
        rig.pump(self.app)
        self.assertEqual(rig.lines(), ["SETALL 300 300 300 300 300 300", "FAN_SET 60"])
        self.assertEqual(rig.fw(board).fan, 60)
        self.assertEqual((board.confirmed_leds, board.confirmed_fan), (None, 60))
        rig.wire.clear()
        rig.inventory(self.app)
        self.assertEqual(rig.lines(), ["SETALL 300 300 300 300 300 300", "FAN_STATUS"])
        self.assertEqual(board.observed_fan, 60)

    def test_board_that_does_not_answer_is_not_tried_again_in_the_same_pass(self):
        rig, board = self.rig, self.board
        rig.faults[board.port] = ["drop"] * 3
        board.send_led_command([300] * 6, 0); board.set_fan_speed_command(60, 0)
        rig.pump(self.app)
        self.assertEqual(rig.lines(), ["SETALL 300 300 300 300 300 300"] * 3)
        rig.wire.clear(); rig.faults[board.port] = ["drop"] * 3
        rig.inventory(self.app)
        self.assertEqual(rig.lines(), ["SETALL 300 300 300 300 300 300"] * 3)  # no fan, no health check
        rig.wire.clear()
        rig.inventory(self.app)  # it answers again
        self.assertEqual(rig.lines(), ["SETALL 300 300 300 300 300 300", "FAN_SET 60", "FAN_STATUS"])

    def test_fan_error_does_not_hold_up_a_schedule_change_or_the_health_check(self):
        rig, board = self.rig, self.board
        rig.fw(board).fan_ok = False
        board.set_fan_speed_command(60, 0); rig.pump(self.app)
        rig.wire.clear()
        board.send_led_command([0] * 6, 0); rig.pump(self.app)       # a scheduled OFF
        rig.inventory(self.app)
        self.assertEqual(rig.lines(), ["SETALL 0 0 0 0 0 0", "FAN_SET 60", "FAN_SET 60", "FAN_STATUS"])
        self.assertEqual(rig.fw(board).duties, [0] * 6)



class StatusTellsTheTruth(unittest.TestCase):
    """Green means: on this connection the board confirmed every value it should have,
    a health check newer than the fan value read it back consistently within the last
    70 s, the fan turns, and no failure of any kind is open. LED output is never
    measured, and the text says so."""
    def setUp(self):
        self.rig = Rig(self)
        self.board = self.rig.board(1)
        self.app = self.rig.app([self.board], {1: chamber({"RED": 40})})
        self.board.send_led_command([0, 0, 1638, 0, 0, 0], 0); self.board.set_fan_speed_command(50, 0)
        self.rig.inventory(self.app)
        self.rig.wire.clear()

    def status(self):
        return self.app.panel_status(self.board)

    def assertGreen(self):
        text, colour = self.status()
        self.assertEqual(colour, gui.UI_COLORS["success"], text)
        return text

    def assertNotGreen(self):
        text, colour = self.status()
        self.assertNotEqual(colour, gui.UI_COLORS["success"], text)
        self.assertFalse(text.startswith("OK"), text)
        return text

    def test_green_text_says_what_was_measured(self):
        text = self.assertGreen()
        self.assertIn("LEDs sent", text); self.assertIn("not measured", text)
        self.assertIn("fan 50% ", text); self.assertIn(" rpm at ", text)

    def test_health_check_older_than_70_s_is_overdue(self):
        self.rig.time[0] += 71
        self.assertIn("overdue", self.assertNotGreen())
        self.rig.inventory(self.app)
        self.assertGreen()

    def test_one_late_check_does_not_flap(self):
        self.rig.time[0] += 65  # one missed 30 s pass and a slow one
        self.assertGreen()

    def test_reconnect_makes_the_old_readout_worthless(self):
        with self.board.lock:
            self.board._disconnect(); self.board._connect()
        self.assertNotGreen()
        self.rig.inventory(self.app)  # resends (the board may have reset), then checks
        self.assertEqual(self.rig.lines(), [setall(RED=40), "FAN_SET 50", "FAN_STATUS"])
        self.assertGreen()

    def test_reconnect_invalidates_the_readout_when_the_app_does_not_set_the_fan(self):
        rig = self.rig
        board = rig.board(2)
        app = rig.app([board], {2: chamber({"RED": 40})})
        board.send_led_command([0, 0, 1638, 0, 0, 0], 1)  # LEDs only: the fan is the board's own
        rig.inventory(app)
        self.assertEqual(app.panel_status(board)[1], gui.UI_COLORS["success"])
        with board.lock:
            board._disconnect(); board._connect()
        board.request_sync(1); rig.pump(app)  # LEDs resent on the new connection, no check yet
        text, colour = app.panel_status(board)
        self.assertNotEqual(colour, gui.UI_COLORS["success"], text)
        self.assertIn("pending", text)

    def test_readout_from_before_a_fan_change_is_not_shown(self):
        self.board.set_fan_speed_command(80, 0); self.rig.pump(self.app)
        text = self.assertNotGreen()
        self.assertIn("pending", text); self.assertNotIn("50%", text)
        self.rig.inventory(self.app)
        self.assertIn("fan 80% ", self.assertGreen())

    def test_failed_health_check_is_not_cleared_by_a_command(self):
        self.rig.faults[self.board.port] = ["drop"] * 3
        self.rig.inventory(self.app)
        self.assertIn("Not responding", self.assertNotGreen())
        self.board.send_led_command([0] * 6, 0); self.rig.pump(self.app)
        self.assertIn("Not responding", self.assertNotGreen())
        self.rig.inventory(self.app)
        self.assertGreen()

    def test_impossible_fan_replies_are_failed_checks(self):
        for reply in (b"FAN:-1:0", b"FAN:101:0", b"FAN:50:-1", b"FAN:50:999", b"FAN:250:3"):
            self.rig.wire.clear()
            self.rig.fw(self.board).status_reply = reply
            self.rig.inventory(self.app)
            self.assertEqual(self.rig.lines(), ["FAN_STATUS"], reply)  # answered, so not retried
            self.assertIn("Health check error", self.assertNotGreen())
            self.assertEqual(self.board.observed_fan, 50)
        self.rig.fw(self.board).status_reply = None
        self.rig.inventory(self.app)
        self.assertGreen()

    def test_readback_rule_is_the_firmware_arithmetic(self):
        def readback(p, top):
            cc = (int(p / 100 * 65535) * (top + 1) + 32767) // 65535
            return int((cc * 65535 + (top + 1) // 2) // (top + 1) / 65535 * 100)
        for top in (4999, 5999):
            for p in range(101):
                self.assertTrue(gui.fan_readback_consistent(p, readback(p, top)), (p, top))
        for p in range(2, 101):
            self.assertFalse(gui.fan_readback_consistent(p, 0), p)        # a reset to off is seen
            self.assertFalse(gui.fan_readback_consistent(p, p - 2), p)
        for p in range(0, 100):
            self.assertFalse(gui.fan_readback_consistent(p, p + 1), p)
        self.assertTrue(gui.fan_readback_consistent(1, 0))  # 1% cannot be told from off by duty

    def test_fan_driven_but_reading_0_percent_and_0_rpm_is_a_stall(self):
        self.board.set_fan_speed_command(1, 0); self.rig.pump(self.app)
        self.rig.fw(self.board).tach_ok = False  # 1% does not turn a Delta fan
        self.rig.inventory(self.app)
        self.assertEqual([a for a in self.app.alerts if "0 rpm" in a], [])  # may still be spinning up
        self.rig.inventory(self.app); self.rig.inventory(self.app)
        self.assertEqual(len([a for a in self.app.alerts if "0 rpm" in a]), 1)
        self.assertIn("check fan or tach", self.assertNotGreen())

    def test_readback_that_keeps_changing_is_resent_at_most_three_times_an_hour(self):
        fw = self.rig.fw(self.board)
        for i in range(8):
            fw.status_reply = b"FAN:0:0" if i % 2 == 0 else b"FAN:30:100"
            self.rig.inventory(self.app)
        self.assertEqual(self.rig.writes().count("FAN_SET 50"), 3)
        self.assertEqual(len([a for a in self.app.alerts if "keeps changing" in a]), 1)
        self.assertIn("resends stopped", self.assertNotGreen())
        self.rig.time[0] += 3700  # an hour later: still stopped until someone looks
        fw.status_reply = b"FAN:0:0"; self.rig.wire.clear()
        self.rig.inventory(self.app)
        self.assertEqual(self.rig.writes(), [])
        self.app.apply_board_settings(0); self.rig.pump(self.app)  # the operator applies: watched again
        self.rig.wire.clear()
        fw.status_reply = None
        self.rig.inventory(self.app)
        self.assertGreen()

    def test_an_alert_is_raised_once_per_episode(self):
        fw = self.rig.fw(self.board)
        fw.status_reply = b"FAN:10:100"
        for _ in range(2): self.rig.inventory(self.app)
        self.assertEqual(len([a for a in self.app.alerts if "not the 50% sent" in a]), 1)
        self.app.clear_alerts()
        for _ in range(3): self.rig.inventory(self.app)
        self.assertEqual(self.app.alerts, [])  # dismissed, same episode: not raised again
        fw.status_reply = None
        self.rig.inventory(self.app)
        self.assertGreen()
        self.assertIn("cleared at", (Path(self.rig.tmp) / "app.log").read_text())

    def test_led_driver_error_is_shown_while_the_fan_works(self):
        self.rig.fw(self.board).i2c_ok = False
        self.board.send_led_command([0] * 6, 0)
        self.rig.inventory(self.app)
        text, colour = self.status()
        self.assertIn("LED driver error", text); self.assertEqual(colour, gui.UI_COLORS["error"])
        self.rig.fw(self.board).i2c_ok = True
        self.rig.inventory(self.app)
        self.assertGreen()



class SavedSettingsAreReadOneWay(unittest.TestCase):
    """Startup and Import apply the same content rules. At startup, if the app-wide
    switches are missing or uncertain, nothing is loaded and nothing is sent. A file
    that is not loaded as it is gets a timestamped copy first; if no copy can be made,
    nothing is loaded and the app never saves over it."""
    def setUp(self):
        self.rig = Rig(self)
        self.path = gui.SETTINGS_FILE

    def doc(self, **changes):
        cfg = chamber({"RED": 40}, {"RED": ("08:00", "20:00", True)})
        d = {"format": 1, "master_on": False, "scheduler_running": True,
             "fan": {"enabled": True, "speed": 40}, "chamber_1": dict(cfg, fan={"enabled": True, "speed": 40})}
        for k, v in changes.items():
            if v is None: d.pop(k, None)
            else: d[k] = v
        return d

    def write(self, doc):
        with open(self.path, "w") as f:
            f.write(doc if isinstance(doc, str) else json.dumps(doc))

    def startup(self, doc):
        self.write(doc)
        return gui.load_settings_file(self.path)

    def backups(self):
        return sorted(f for f in os.listdir(self.rig.tmp) if f.startswith("settings.json.bad-"))

    def test_uncertain_app_wide_switches_load_nothing(self):
        for changes in ({"master_on": None}, {"scheduler_running": None}, {"master_on": "false"},
                        {"master_on ": False, "master_on": None}, {"master_onn": True, "master_on": None},
                        {"lights": True}):
            loaded, problem, writable = self.startup(self.doc(**changes))
            self.assertIsNone(loaded, changes)
            self.assertIn("Nothing was sent", problem, changes)

    def test_startup_sends_nothing_when_the_switches_are_uncertain(self):
        self.write(self.doc(master_on=None, **{"master_on ": False}))
        board = self.rig.board(1)
        app = self.rig.app([board])
        app.master_button_var = Var(); app.resume_scheduler = False
        problem = app.load_saved_settings()
        app.resume_boards(); self.rig.pump(app)
        self.assertEqual(self.rig.lines(), [])
        self.assertTrue(problem)

    def test_content_rules_are_the_same_at_startup_and_on_import(self):
        short = chamber({"RED": 40}); short["intensity"]["IR"] = 5
        late = chamber({"RED": 40}, {"RED": ("8:00", "20:00", True)})
        nested_other = dict(chamber({"RED": 40}), fan={"enabled": True, "speed": 70})
        for name, changes in (("8:00", {"chamber_1": late}), ("seventh channel", {"chamber_1": short}),
                              ("nested fan differs", {"chamber_1": nested_other})):
            doc = self.doc(**changes)
            with self.assertRaises(ValueError, msg=name):
                gui.parse_import_document(gui.read_settings_text(json.dumps(doc)), {1})
            loaded, problem, writable = self.startup(doc)
            self.assertTrue(problem, name)
            if name == "nested fan differs":
                self.assertIsNone(loaded["fan"])  # fans left as they are
            else:
                self.assertNotIn(1, loaded["chambers"], name)

    def test_nested_fan_without_a_global_one_is_not_adopted(self):
        doc = self.doc(fan=None)
        with self.assertRaises(ValueError):
            gui.parse_import_document(gui.read_settings_text(json.dumps(doc)), {1})
        loaded, problem, writable = self.startup(doc)
        self.assertIsNone(loaded["fan"]); self.assertIn("fan", problem)

    def test_every_bad_file_is_kept(self):
        self.startup("{broken one")
        self.rig.clock[0] = gui.datetime(2026, 12, 17, 21, 5)
        self.startup("{broken two")
        self.startup("{broken three")  # same second as the one before
        kept = [(Path(self.rig.tmp) / f).read_text() for f in self.backups()]
        self.assertEqual(sorted(kept), ["{broken one", "{broken three", "{broken two"])

    def test_only_the_newest_20_copies_are_kept(self):
        for i in range(23):
            self.rig.clock[0] = gui.datetime(2026, 12, 17, 10, i)
            self.startup("{broken %d" % i)
        kept = self.backups()
        self.assertEqual(len(kept), 20)
        self.assertEqual((Path(self.rig.tmp) / kept[0]).read_text(), "{broken 3")

    def test_partial_file_is_copied_before_it_can_be_saved_over(self):
        doc = self.doc(chamber_2={"intensity": {}})
        loaded, problem, writable = self.startup(doc)
        self.assertEqual(set(loaded["chambers"]), {1}); self.assertTrue(writable)
        (copy,) = self.backups()
        self.assertIn("chamber_2", json.loads((Path(self.rig.tmp) / copy).read_text()))
        self.assertIn(copy, problem)

    def test_no_copy_means_nothing_loaded_and_nothing_saved(self):
        doc = self.doc(chamber_2={"intensity": {}})
        self.write(doc)
        before = Path(self.path).read_bytes()
        board = self.rig.board(1)
        app = self.rig.app([board])
        app.master_button_var = Var()
        with patch.object(gui.shutil, "copyfileobj", side_effect=OSError("disk full")):
            problem = app.load_saved_settings()
        self.assertEqual(app.chamber_settings, {})
        self.assertIn("could not be made", problem)
        app.resume_boards(); self.rig.pump(app)
        self.assertEqual(self.rig.lines(), [])
        app.save_settings()
        self.assertEqual(Path(self.path).read_bytes(), before)
        self.assertTrue(any("not save" in a for a in app.alerts))

    def test_a_failed_save_raises_one_alert_until_saving_works_again(self):
        app = self.rig.app([self.rig.board(1)])
        with patch.object(gui, "save_settings_file", side_effect=OSError("read-only file system")):
            for _ in range(3): app.save_settings()
        self.assertEqual(len([a for a in app.alerts if "save" in a.lower()]), 1)
        app.clear_alerts()
        app.save_settings()
        self.assertIn("saving works again", (Path(self.rig.tmp) / "app.log").read_text())
        with patch.object(gui, "save_settings_file", side_effect=OSError("read-only file system")):
            app.save_settings()
        self.assertEqual(len([a for a in app.alerts if "save" in a.lower()]), 1)



class ApplyAllIsAllOrNothing(unittest.TestCase):
    """Apply All checks every panel first. One invalid panel: nothing is committed,
    saved or sent, and every problem is listed. A partly changed treatment is never
    what was meant."""
    def setUp(self):
        self.rig = Rig(self)
        self.boards = [self.rig.board(n) for n in (1, 2, 3)]
        self.app = self.rig.app(self.boards, {n: chamber({"RED": 10}) for n in (1, 2, 3)})

    def test_one_invalid_panel_changes_nothing_anywhere(self):
        app, rig = self.app, self.rig
        for i in range(3):
            app.led_entries[i, "RED"].text = "60"
        app.channel_time_entries[2, "RED", "on"].text = "2500"
        app.channel_time_entries[1, "BLUE", "off"].text = "x"
        app.apply_all_settings(); rig.pump(app)
        self.assertEqual(rig.lines(), [])
        self.assertIsNone(rig.saved())
        self.assertEqual([app.chamber_settings[n]["intensity"]["RED"] for n in (1, 2, 3)], [10, 10, 10])
        (kind, title, text), = [d for d in rig.dialogs if d[0] == "showerror"]
        self.assertIn("Chamber 2", text); self.assertIn("Chamber 3", text); self.assertIn("Nothing", text)
        self.assertIn("Nothing applied", app.status_messages[-1])

    def test_all_valid_panels_are_applied_and_saved_once(self):
        app, rig = self.app, self.rig
        for i in range(3):
            app.led_entries[i, "RED"].text = "60"
        with patch.object(app, "save_settings", wraps=app.save_settings) as save:
            app.apply_all_settings(); rig.pump(app)
        self.assertEqual(save.call_count, 1)
        for b in self.boards:
            self.assertEqual(rig.lines(b), [setall(RED=60)])
        self.assertEqual([rig.saved()[f"chamber_{n}"]["intensity"]["RED"] for n in (1, 2, 3)], [60, 60, 60])

    def test_a_blank_panel_on_a_chamber_not_set_is_still_left_alone(self):
        rig = self.rig
        b4 = rig.board(4)
        app = rig.app(self.boards + [b4], {n: chamber({"RED": 10}) for n in (1, 2, 3)})
        app.led_entries[0, "RED"].text = "60"
        app.apply_all_settings(); rig.pump(app)
        self.assertEqual(rig.lines(b4), [])
        self.assertNotIn(4, app.chamber_settings)
        self.assertEqual(rig.lines(self.boards[0]), [setall(RED=60)])



class Preflight(unittest.TestCase):
    """tools/preflight.py: read-only; says what the app would send at start."""
    def run_tool(self, data, *extra):
        import subprocess, sys, tempfile
        tool = os.path.join(gui.PROJECT_ROOT, "tools", "preflight.py")
        mapping = os.path.join(self.aux, "map.txt")
        with open(mapping, "w") as f:
            for i in range(1, 17):
                print(f"{i}:SN{i}", file=f)
        ports = os.path.join(self.aux, "ports.json")
        with open(ports, "w") as f: json.dump({"boards": [{"serial": f"SN{i}", "device": f"/dev/x{i}"} for i in range(1, 17)]}, f)
        env = dict(os.environ, SPECAC_SIM_PORTS=ports)
        done = subprocess.run([sys.executable, "-B", tool, "--data", data, "--mapping", mapping, *extra],
                              capture_output=True, text=True, env=env)
        return done.returncode, done.stdout

    def setUp(self):
        import tempfile, shutil
        self.data = tempfile.mkdtemp(prefix="specac-preflight-")
        self.aux = tempfile.mkdtemp(prefix="specac-preflight-aux-")
        self.addCleanup(shutil.rmtree, self.data, True)
        self.addCleanup(shutil.rmtree, self.aux, True)

    def listing(self):
        return sorted(os.listdir(self.data))

    def test_no_settings_file_means_a_first_start_sends_nothing(self):
        code, out = self.run_tool(self.data)
        self.assertEqual(code, 0, out)
        self.assertIn("sends nothing", out)

    def test_leftover_settings_file_is_reported_with_what_it_would_send(self):
        cfg = chamber({"WHITE": 70, "RED": 40}, {"RED": ("08:00", "20:00", True)})
        doc = gui.build_settings_document({1: cfg}, True, False, {"enabled": True, "speed": 35})
        with open(os.path.join(self.data, "settings.json"), "w") as f: json.dump(doc, f)
        before = self.listing()
        code, out = self.run_tool(self.data, "--time", "21:00")
        self.assertEqual(code, 2, out)
        self.assertIn("chamber  1: " + setall(WHITE=70) + "; FAN_SET 35", out)
        self.assertIn("chamber  2: FAN_SET 35", out)
        self.assertIn("mapped chambers present: [1, 2, 3", out)
        code, out = self.run_tool(self.data, "--time", "12:00")
        self.assertIn("chamber  1: " + setall(WHITE=70, RED=40), out)
        self.assertEqual(self.listing(), before)  # nothing written

    def test_lights_held_off_darkens_every_mapped_chamber(self):
        doc = gui.build_settings_document({1: chamber({"RED": 40})}, False, False, None)
        with open(os.path.join(self.data, "settings.json"), "w") as f: json.dump(doc, f)
        code, out = self.run_tool(self.data)
        for n in (1, 2, 3):
            self.assertIn(f"chamber  {n}: {setall()}", out)

    def test_unloadable_settings_file_is_reported_and_left_alone(self):
        with open(os.path.join(self.data, "settings.json"), "w") as f:
            f.write('{"format": 1, "master_on ": false, "scheduler_running": false}')
        before = self.listing()
        code, out = self.run_tool(self.data)
        self.assertEqual(code, 2, out)
        self.assertIn("would NOT load it", out)
        self.assertEqual(self.listing(), before)


class ReleasingAllLightsOff(unittest.TestCase):
    """All Lights ON after OFF: chambers that have no values stay dark. Ask first."""
    def setUp(self):
        self.rig = Rig(self)
        self.b1, self.b2 = self.rig.board(1), self.rig.board(2)
        self.app = self.rig.app([self.b1, self.b2], {1: chamber({"RED": 40})})
        self.app.master_on = False

    def test_no_keeps_the_lights_off(self):
        self.rig.answers = [False]
        self.app.toggle_all_lights(); self.rig.pump(self.app)
        self.assertFalse(self.app.master_on)
        self.assertEqual(self.rig.lines(), [])
        kind, title, text = self.rig.dialogs[-1]
        self.assertEqual(kind, "askyesno"); self.assertIn("2", text); self.assertIn("dark", text)

    def test_yes_releases_and_sends_only_to_chambers_with_values(self):
        self.rig.answers = [True]
        self.app.toggle_all_lights(); self.rig.pump(self.app)
        self.assertTrue(self.app.master_on)
        self.assertEqual(self.rig.lines(self.b1), [setall(RED=40)])
        self.assertEqual(self.rig.lines(self.b2), [])

    def test_no_question_when_every_chamber_has_values(self):
        app = self.rig.app([self.b1], {1: chamber({"RED": 40})}); app.master_on = False
        app.toggle_all_lights(); self.rig.pump(app)
        self.assertEqual([d for d in self.rig.dialogs if d[0] == "askyesno"], [])
        self.assertTrue(app.master_on)



class SmallerCorrections(unittest.TestCase):
    def test_turn_fans_on_leaves_a_typed_speed_in_the_box(self):
        rig = Rig(self); board = rig.board(1)
        app = rig.app([board], {1: chamber()})
        app.fan_targets = lambda: [(0, board)]
        app.set_fan_state("off", 60)
        app.fan_speed_var.set("45")
        app.toggle_all_fans(); rig.pump(app)
        self.assertEqual(rig.lines(), ["FAN_SET 60"])
        self.assertEqual(app.fan_speed_var.get(), "45")
        self.assertTrue(any("unapplied 45%" in m for m in app.status_messages), app.status_messages)

    def test_legacy_report_refuses_an_invalid_current_file(self):
        import subprocess, sys, tempfile
        tool = os.path.join(gui.PROJECT_ROOT, "tools", "legacy_report.py")
        bad = {"format": 1, "master_on": True, "scheduler_running": False,
               "chamber_1": {"intensity": {"RED": 500}, "schedule": {}}}
        good = gui.build_settings_document({1: chamber({"RED": 40})}, True, False, None)
        with tempfile.TemporaryDirectory() as d:
            mapping = os.path.join(d, "map.txt")
            with open(mapping, "w") as f: f.write("1:ABC\n")
            for doc, code in ((bad, 1), (good, 0)):
                path = os.path.join(d, "s.json")
                with open(path, "w") as f: json.dump(doc, f)
                done = subprocess.run([sys.executable, "-B", tool, path, "--mapping", mapping],
                                      capture_output=True, text=True)
                self.assertEqual(done.returncode, code, done.stdout + done.stderr)



class SchedulerRunningDuringApply(unittest.TestCase):
    """The migration starts the scheduler before Apply All. Apply sends each chamber one
    value; the next schedule check must not send it again, only real transitions."""
    def test_apply_then_schedule_check_sends_each_chamber_once(self):
        rig = Rig(self)  # 21:00
        board = rig.board(1)
        app = rig.app([board])
        app.scheduler_running = True
        app.calculate_adaptive_interval = lambda diff: 1000
        rig.type_panel(app, 0, {"RED": 40, "BLUE": 20}, times={"RED": ("2000", "0600"), "BLUE": ("0800", "2000")})
        rig.click_en(app, 0, "RED"); rig.click_en(app, 0, "BLUE")
        app.apply_all_settings(); rig.pump(app)
        app._run_schedule_check(); rig.pump(app)
        self.assertEqual(rig.lines(), [setall(RED=40)])
        rig.clock[0] = gui.datetime(2026, 12, 18, 6, 0)  # RED's window ends
        app._run_schedule_check(); rig.pump(app)
        self.assertEqual(rig.lines(), [setall(RED=40), setall()])


if __name__ == "__main__":
    unittest.main()
