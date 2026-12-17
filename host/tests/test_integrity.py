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


if __name__ == "__main__":
    unittest.main()
