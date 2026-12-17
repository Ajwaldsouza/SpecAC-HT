"""A test rig that runs the app's real serial code against a model of the firmware.

BoardConnection talks through a fake serial port to Firmware, which answers like
microcontroller/main.py (OK, ERR:<exception>, FAN:<pct>:<pps>). Every line written
to every port is recorded in order (Rig.wire), so a test can check the whole command
history, not only where the boards ended up. Faults per port: "noreply" (the board
carries the command out but the reply is lost) and "drop" (the command is lost).
Hooks run code while a command is on the wire or during a retry delay, to model a
newer request arriving mid-flight.

The GUI side (make_app) is a window-less LEDControlGUI with stand-in widgets, a fixed
clock and recorded dialogs. Nothing here opens a real port or touches ~/Documents.
"""
import json
import os
import queue
import sys
import tempfile
from unittest.mock import Mock, patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "tools"))
import led_control_gui as gui  # noqa: E402
from fake_board import fan_readback  # noqa: E402

CHANNELS = gui.LED_CHANNEL_NAMES  # UV FAR_RED RED WHITE GREEN BLUE


def ref_duty(percent):
    """PCA9685 duty for a percentage, written out here rather than taken from the app."""
    return int(percent / 100 * 4095)


def setall(**percent):
    return "SETALL " + " ".join(str(ref_duty(percent.get(c, 0))) for c in CHANNELS)


def chamber(intensity=None, schedule=None):
    """Chamber settings: intensity {channel: %}, schedule {channel: (on, off, enabled)}."""
    cfg = gui.default_chamber_settings()
    for c, v in (intensity or {}).items():
        cfg["intensity"][c] = v
    for c, (on, off, enabled) in (schedule or {}).items():
        cfg["schedule"][c] = {"on_time": on, "off_time": off, "enabled": enabled}
    return cfg


class Firmware:
    """microcontroller/main.py parse_command(), for one board."""
    def __init__(self):
        self.duties = [0] * 6
        self.fan = 0
        self.i2c_ok = True
        self.fail_at_channel = None
        self.fan_ok = True        # False: FAN_SET answers ERR (not possible with main.py today; kept for the inverse case)
        self.tach_ok = True
        self.status_reply = None  # bytes to answer FAN_STATUS with instead of the real reading

    def handle(self, line):
        parts = line.split()
        try:
            if parts and parts[0] == "SETALL" and len(parts) == 7:
                for i, value in enumerate(int(x) for x in parts[1:]):
                    if not self.i2c_ok or i == self.fail_at_channel:
                        raise OSError("[Errno 5] EIO")
                    self.duties[i] = value
                return b"OK"
            if parts and parts[0] == "FAN_SET" and len(parts) == 2:
                if not self.fan_ok:
                    raise ValueError("fan fault")
                self.fan = max(0, min(100, int(parts[1])))
                return b"OK"
            if parts and parts[0] == "FAN_STATUS":
                if self.status_reply is not None:
                    return self.status_reply
                pps = round(3800 * self.fan / 100 / 30) if self.tach_ok else 0
                return f"FAN:{fan_readback(self.fan)}:{pps}".encode()
            return b"ERR:INVALID_CMD"
        except Exception as e:
            return f"ERR:{e.args[0] if e.args else e}".encode()


class Rig:
    """Install with Rig(testcase); everything is undone by the test's cleanups."""
    def __init__(self, test, now=(21, 0)):
        self.test = test
        self.wire = []        # (port, line), in the order written
        self.firmware = {}    # port -> Firmware
        self.faults = {}      # port -> ["noreply" | "drop", ...] for the next writes
        self.on_write = []    # callables(line), run once each after the next write
        self.on_sleep = []    # callables(), run once each at the next sleep (retry delay, reconnect wait)
        self.ports = []       # what list_board_ports() reports
        self.dialogs = []     # (kind, title, text)
        self.answers = []     # answers for askyesno / askyesnocancel, in order (default True)
        self.clock = [gui.datetime(2026, 12, 17, *now)]
        self.time = [1_000_000.0]
        self.tmp = tempfile.mkdtemp(prefix="specac-test-")
        rig = self

        class Serial:
            def __init__(self, port=None, **kwargs):
                if port not in rig.firmware:
                    raise gui.serial.SerialException(f"could not open port {port}")
                self.port, self.in_waiting, self.pending = port, 0, b""

            def write(self, data):
                line = data.decode().strip()
                rig.wire.append((self.port, line))
                fault = rig.faults[self.port].pop(0) if rig.faults.get(self.port) else None
                reply = b"" if fault == "drop" else rig.firmware[self.port].handle(line)
                self.pending = b"" if fault else reply + b"\r\n"
                while rig.on_write:
                    rig.on_write.pop(0)(line)

            def flush(self): pass
            def readline(self):
                reply, self.pending = self.pending, b""
                return reply
            def reset_input_buffer(self): pass
            def close(self): pass

        class FixedDatetime(gui.datetime):
            @classmethod
            def now(cls, tz=None): return rig.clock[0]

        def sleep(seconds):
            while rig.on_sleep:
                rig.on_sleep.pop(0)()

        def answer(kind):
            def ask(title="", text="", **kwargs):
                rig.dialogs.append((kind, title, text))
                return rig.answers.pop(0) if rig.answers else True
            return ask

        def note(kind):
            return lambda title="", text="", **kwargs: rig.dialogs.append((kind, title, text))

        self.enumerate_ports = gui.list_board_ports
        patches = [patch.object(gui.serial, "Serial", Serial),
                   patch.object(gui.time, "sleep", sleep),
                   patch.object(gui.time, "time", lambda: rig.time[0]),
                   patch.object(gui, "datetime", FixedDatetime),
                   patch.object(gui, "list_board_ports", lambda: list(rig.ports)),
                   patch.object(gui, "SETTINGS_FILE", os.path.join(self.tmp, "settings.json")),
                   patch.object(gui, "DATA_DIR", self.tmp)]
        patches += [patch.object(gui.messagebox, k, answer(k)) for k in ("askyesno", "askyesnocancel")]
        patches += [patch.object(gui.messagebox, k, note(k)) for k in ("showwarning", "showerror", "showinfo")]
        for p in patches:
            p.start()
            test.addCleanup(p.stop)
        gui.setup_logging(log_file=os.path.join(self.tmp, "app.log"))
        for handler in list(gui.log.handlers):
            if not hasattr(handler, "baseFilename"):
                gui.log.removeHandler(handler)

    # --- boards ---
    def board(self, n, chamber_number=None, present=True):
        port = f"/dev/ttyACM{n}"
        self.firmware[port] = Firmware()
        if present:
            self.ports.append((port, f"SN{n}"))
        b = gui.BoardConnection(port, f"SN{n}", queue.Queue(), n if chamber_number is None else chamber_number)
        b._stop_command_processor()  # the test runs each queue itself
        self.test.addCleanup(b.cleanup)
        b.present = present
        return b

    def fw(self, board):
        return self.firmware[board.port]

    def unplug(self, board):
        self.ports = [(p, sn) for p, sn in self.ports if sn != board.serial_number]

    def plug(self, board):
        if all(sn != board.serial_number for _, sn in self.ports):
            self.ports.append((board.port, board.serial_number))

    def lines(self, board=None):
        return [line for port, line in self.wire if board is None or port == board.port]

    def writes(self, board=None):
        """Lines that change an output (everything but the read-only FAN_STATUS)."""
        return [line for line in self.lines(board) if line != "FAN_STATUS"]

    @staticmethod
    def run(board):
        while not board.command_queue.empty():
            kind, args, idx = board.command_queue.get()
            if kind == board.CMD_SYNC: board._run_sync(idx)
            elif kind == board.CMD_PROBE: board._run_probe(idx)
            elif kind is not None: board._execute_command(kind, args, idx)

    # --- GUI ---
    def app(self, boards, chamber_settings=None):
        app = gui.LEDControlGUI.__new__(gui.LEDControlGUI)
        app.boards = boards
        app.root = Mock()
        app.gui_queue = queue.Queue()
        for b in boards:
            b.gui_queue = app.gui_queue
        app.chamber_settings = {k: json.loads(json.dumps(v)) for k, v in (chamber_settings or {}).items()}
        app.master_on, app.scheduler_running, app.resume_scheduler = True, False, False
        app.cached_colors = gui.UI_COLORS
        app.board_frames = []
        app.board_status_labels = {i: Mock() for i in range(len(boards))}
        app.background_operations = {}
        app._init_status_state()
        app.alerts = []
        app.alert_var = Var()
        app.status_messages = []
        app.set_status = lambda message, is_error=False: app.status_messages.append(message)
        app.master_button_var, app.scheduler_button_var = Var(), Var()
        app.fan_mode, app.fan_on_speed = None, None
        app.fan_speed_var, app.fan_button_var, app.fan_state_var = Var(), Var(), Var()
        app.led_entries, app.channel_time_entries, app.channel_schedule_vars = {}, {}, {}
        app.channel_schedule_frames, app.channel_en_buttons = {}, {}
        app.last_schedule_state, app.chamber_to_board_idx = {}, {}
        app.adaptive_check_timer, app.scheduler_check_interval = None, 1000
        app.cmd_messages = gui.CMD_MESSAGES
        app.save_failing = False
        for i, b in enumerate(boards):
            app.chamber_to_board_idx[b.chamber_number] = i
            cfg = app.chamber_settings.get(b.chamber_number)
            for c in CHANNELS:
                app.led_entries[i, c] = Entry(str(cfg["intensity"][c]) if cfg else "")
                sched = cfg["schedule"][c] if cfg else {"on_time": "08:00", "off_time": "00:00", "enabled": False}
                app.channel_time_entries[i, c, "on"] = Entry(sched["on_time"].replace(":", ""))
                app.channel_time_entries[i, c, "off"] = Entry(sched["off_time"].replace(":", ""))
                app.channel_schedule_vars[i, c] = Var(sched["enabled"])
                app.channel_schedule_frames[i, c] = Mock()
                app.channel_en_buttons[i, c] = Mock()
        return app

    def pump(self, app):
        """Run every board's queue and hand results to the GUI, until nothing is left."""
        for _ in range(50):
            for b in app.boards:
                self.run(b)
            busy = False
            while not app.gui_queue.empty():
                busy = True
                action = app.gui_queue.get()
                if isinstance(action, gui.CommandComplete): app._handle_command_result(action)
                elif isinstance(action, gui.ProbeResult): app._handle_probe_result(action)
                elif isinstance(action, gui.RunOnMain): action.callback()
            if not busy and all(b.command_queue.empty() for b in app.boards):
                return

    def inventory(self, app):
        """One 30 s inventory pass, as reconcile_boards runs it."""
        app._reconcile_inventory(app.boards, {sn: port for port, sn in self.ports})
        self.pump(app)

    def type_panel(self, app, idx, intensity, times=None):
        for c in CHANNELS:
            app.led_entries[idx, c].text = str(intensity.get(c, 0))
        for c, (on, off) in (times or {}).items():
            app.channel_time_entries[idx, c, "on"].text = on
            app.channel_time_entries[idx, c, "off"].text = off

    @staticmethod
    def click_en(app, idx, channel):
        """The operator clicks an En box: Tk flips the variable, then runs its command."""
        var = app.channel_schedule_vars[idx, channel]
        var.set(not var.get())
        app.update_channel_schedule(idx, channel)

    def saved(self):
        try:
            with open(gui.SETTINGS_FILE) as f: return json.load(f)
        except FileNotFoundError:
            return None


class Var:
    def __init__(self, value=""): self.value = value
    def get(self): return self.value
    def set(self, value): self.value = value


class Entry:
    def __init__(self, text=""): self.text = text
    def get(self): return self.text
    def delete(self, start, end=None): self.text = ""
    def insert(self, index, text): self.text += text
    def config(self, **kwargs): self.options = kwargs
    configure = config
    def winfo_exists(self): return True
