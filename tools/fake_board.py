#!/usr/bin/env python3
"""Simulated SpecAC-HT chamber boards, for testing the host app without hardware.

Each simulated board gets its own pseudo-serial port and answers the same text
protocol as microcontroller/main.py (SETALL, FAN_SET, FAN_ON, FAN_OFF,
FAN_STATUS; replies "OK", "ERR:..." or "FAN:<pct>:<pps>"). The current list of
serial numbers and ports is written to a JSON file. Start the host app with
SPECAC_SIM_PORTS set to that file and it will use the simulated boards instead
of USB.

Run it:
    python3 tools/fake_board.py
    SPECAC_SIM_PORTS=<ports file it prints> python3 host/led_control_gui.py

By default the GUI uses ~/Documents/SpecAC-HT-Simulator/ for this session.

Control commands, typed into the simulator (or written to the --control FIFO):
    status            every board's port, LED duties and fan setting
    unplug N          disconnect board N (numbered 1.. in start-up order)
    replug N          reconnect board N, always under a new port name
    reboot N          unplug and replug board N; it restores its saved state
    mute N            board N stops answering, as if hung
    unmute N          board N answers again
    stall N           board N's fan tach reads 0 rpm (stalled fan, or tach not wired)
    unstall N         board N's tach works again
    forget N          board N loses its saved values (a later reboot brings it back all off)
    i2cfail N [K]     fail on channel K (1-6, default 1), leaving earlier channels updated
    i2cok N           board N's LED driver answers again
    noreply N         board N carries out its next command but its reply is lost
    drop N            board N's next command is lost on the way (not carried out, no reply)
    quit

macOS and Linux only (uses pseudo-terminals).
"""
import argparse
import json
import os
import pty
import re
import select
import sys
import tempfile
import threading
import time
import tty

HERE = os.path.dirname(os.path.abspath(__file__))
MAPPING_FILE = os.path.join(os.path.dirname(HERE), "microcontroller", "microcontroller_serial.txt")
DEFAULT_PORTS_FILE = os.path.join(tempfile.gettempdir(), "specac_sim_ports.json")
UNMAPPED_SERIAL_PREFIX = "SIMUNMAPPED"
LINE_END = b"\r\n"  # MicroPython's print() ends lines with CR LF over USB
MAX_DUTY = 4095
NUM_CHANNELS = 6
FAN_PWM_TOP = 4999  # MicroPython 1.25 on the RP2040 at 125 MHz: 25 kHz PWM gives TOP = 4999


def fan_readback(percent):
    """What FAN_STATUS reports after FAN_SET percent, as the firmware computes it.
    set_fan_speed stores int(p/100*65535); MicroPython rounds that to the PWM
    compare register (TOP+1 steps) and duty_u16() recomputes it from the register;
    FAN_STATUS then truncates. The result is always p or p-1 (50 reads 50, 1 reads 0)."""
    duty = int((percent / 100.0) * 65535)
    cc = (duty * (FAN_PWM_TOP + 1) + 65535 // 2) // 65535
    duty_read = (cc * 65535 + (FAN_PWM_TOP + 1) // 2) // (FAN_PWM_TOP + 1)
    return int((duty_read / 65535) * 100)


def mapped_serials(chambers):
    """Serial numbers for the given chamber numbers, from the real mapping file."""
    mapping = {}
    with open(MAPPING_FILE) as f:
        for line in f:
            m = re.match(r"^(\d+):(.+)$", line.strip())
            if m:
                mapping[int(m.group(1))] = m.group(2).strip()
    return [mapping[c] for c in chambers]


class FakeBoard:
    def __init__(self, number, serial):
        self.number = number
        self.serial = serial
        self.master = None      # our end of the pseudo-terminal
        self.slave = None       # held open so the port stays alive between host connections
        self.device = None      # path the host opens
        self.duties = [0] * NUM_CHANNELS
        self.saved_duties = [0] * NUM_CHANNELS  # what the firmware keeps in flash
        self.fan = 0
        self.saved_fan = 0
        self.muted = False
        self.tach_broken = False  # FAN_STATUS reports 0 pulses (stalled fan or tach not wired)
        self.fail_at_channel = None
        self.faults = []          # per incoming command: "noreply" (done, reply lost) or "drop" (lost)
        self.buffer = b""
        self.commands = []      # (time, command line, reply or None)
        self.past_devices = set()  # every port name this board has had

    @property
    def connected(self):
        return self.master is not None


class Simulator:
    def __init__(self, serials, ports_file=DEFAULT_PORTS_FILE, log_path=None, echo=True):
        self.boards = [FakeBoard(i + 1, s) for i, s in enumerate(serials)]
        self.ports_file = ports_file
        self.log_path = log_path
        self.echo = echo
        self.lock = threading.RLock()
        self._stop = threading.Event()
        self._spares = []        # placeholder ptys so a replugged board gets a new name
        self._control_fds = {}   # fd -> partial line buffer
        self._thread = None

    # --- lifecycle ---
    def start(self):
        with self.lock:
            for b in self.boards:
                self._plug(b)
            self._write_ports_file()
        self._thread = threading.Thread(target=self._run, daemon=True, name="FakeBoards")
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        with self.lock:
            for b in self.boards:
                if b.connected:
                    self._close(b)
            for m, s in self._spares:
                for fd in (m, s):
                    try:
                        os.close(fd)
                    except OSError:
                        pass
            self._spares = []
            for fd in list(self._control_fds):
                try:
                    os.close(fd)
                except OSError:
                    pass
            self._control_fds = {}
            self._write_ports_file()

    def add_control_fifo(self, path):
        if not os.path.exists(path):
            os.mkfifo(path)
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        os.open(path, os.O_WRONLY | os.O_NONBLOCK)  # keep a writer open so reads never hit EOF
        with self.lock:
            self._control_fds[fd] = b""

    # --- control commands ---
    def board(self, n):
        return self.boards[int(n) - 1]

    def unplug(self, n):
        with self.lock:
            b = self.board(n)
            if b.connected:
                self._close(b)
                self._write_ports_file()
                self._log(b, "UNPLUGGED")

    def replug(self, n):
        with self.lock:
            b = self.board(n)
            if not b.connected:
                b.duties = list(b.saved_duties)  # boot restores the saved state
                b.fan = b.saved_fan
                self._plug(b)
                self._write_ports_file()

    def reboot(self, n):
        self.unplug(n)
        self.replug(n)

    def mute(self, n, muted=True):
        with self.lock:
            b = self.board(n)
            b.muted = muted
            self._log(b, "MUTED" if muted else "UNMUTED")

    def status(self):
        with self.lock:
            lines = []
            for b in self.boards:
                state = "muted" if b.muted else ("connected" if b.connected else "unplugged")
                lines.append(f"board {b.number}  {b.serial}  {b.device or '-'}  {state}  "
                             f"duties={b.duties}  fan={b.fan}%  commands={len(b.commands)}")
            return "\n".join(lines)

    def command(self, line):
        parts = line.strip().split()
        if not parts:
            return ""
        cmd, args = parts[0].lower(), parts[1:]
        try:
            if cmd == "status":
                return self.status()
            if cmd == "unplug":
                self.unplug(args[0]); return f"board {args[0]} unplugged"
            if cmd == "replug":
                self.replug(args[0]); return f"board {args[0]} now on {self.board(args[0]).device}"
            if cmd == "reboot":
                self.reboot(args[0]); return f"board {args[0]} rebooted, now on {self.board(args[0]).device}"
            if cmd == "mute":
                self.mute(args[0], True); return f"board {args[0]} muted"
            if cmd == "unmute":
                self.mute(args[0], False); return f"board {args[0]} unmuted"
            if cmd in ("stall", "unstall"):
                with self.lock:
                    self.board(args[0]).tach_broken = cmd == "stall"
                return f"board {args[0]} fan tach {'reads 0 rpm' if cmd == 'stall' else 'works'}"
            if cmd == "forget":
                with self.lock:
                    b = self.board(args[0])
                    b.saved_duties, b.saved_fan = [0] * NUM_CHANNELS, 0
                return f"board {args[0]} lost its saved values; 'reboot {args[0]}' brings it back with all off"
            if cmd in ("i2cfail", "i2cok"):
                channel = int(args[1]) if len(args) > 1 else 1
                if not 1 <= channel <= NUM_CHANNELS:
                    return "Channel must be 1-6"
                with self.lock:
                    self.board(args[0]).fail_at_channel = channel - 1 if cmd == "i2cfail" else None
                return f"board {args[0]} LED driver {'fails' if cmd == 'i2cfail' else 'answers again'}"
            if cmd in ("noreply", "drop"):
                with self.lock:
                    self.board(args[0]).faults.append(cmd)
                return f"board {args[0]}: next command {'loses its reply' if cmd == 'noreply' else 'is lost'}"
            if cmd == "quit":
                self._stop.set(); return "stopping"
        except (IndexError, ValueError):
            pass
        return ("commands: status | unplug N | replug N | reboot N | mute N | unmute N | "
                "stall N | unstall N | forget N | i2cfail N [K] | i2cok N | noreply N | drop N | quit")

    # --- internals ---
    def _plug(self, b):
        """Give the board a new pseudo-terminal. The OS may reuse a freed name, so
        names this board had before are held as spares and another is taken:
        a replugged board always comes back under a new port name."""
        for _ in range(100):
            master, slave = pty.openpty()
            if os.ttyname(slave) not in b.past_devices:
                break
            self._spares.append((master, slave))
        tty.setraw(slave)  # no echo or line editing, like a USB serial port
        b.master, b.slave, b.device, b.buffer = master, slave, os.ttyname(slave), b""
        b.past_devices.add(b.device)
        self._log(b, f"PLUGGED IN on {b.device}")

    def _close(self, b):
        for fd in (b.master, b.slave):
            try:
                os.close(fd)
            except OSError:
                pass
        b.master = b.slave = b.device = None
        b.buffer = b""

    def _write_ports_file(self):
        data = {"boards": [{"serial": b.serial, "device": b.device} for b in self.boards if b.connected]}
        tmp = self.ports_file + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, self.ports_file)

    def _log(self, b, message):
        text = f"{time.strftime('%H:%M:%S')} board {b.number} ({b.serial[-8:]}): {message}"
        if self.echo:
            print(text, flush=True)
        if self.log_path:
            with open(self.log_path, "a") as f:
                f.write(text + "\n")

    def _run(self):
        while not self._stop.is_set():
            with self.lock:
                boards_by_fd = {b.master: b for b in self.boards if b.connected}
                fds = list(boards_by_fd) + list(self._control_fds)
            try:
                readable, _, _ = select.select(fds, [], [], 0.05)
            except (OSError, ValueError):
                continue  # a port was closed while we waited
            for fd in readable:
                with self.lock:
                    if fd in self._control_fds:
                        self._read_control(fd)
                        continue
                    b = boards_by_fd.get(fd)
                    if b is None or b.master != fd:
                        continue  # unplugged meanwhile
                    try:
                        data = os.read(fd, 4096)
                    except OSError:
                        continue
                    b.buffer += data
                    while b"\n" in b.buffer:
                        raw, b.buffer = b.buffer.split(b"\n", 1)
                        self._handle(b, raw.decode("utf-8", errors="replace").strip())

    def _read_control(self, fd):
        try:
            data = os.read(fd, 4096)
        except OSError:
            return
        buf = self._control_fds[fd] + data
        while b"\n" in buf:
            raw, buf = buf.split(b"\n", 1)
            reply = self.command(raw.decode(errors="replace"))
            if reply and self.echo:
                print(reply, flush=True)
        self._control_fds[fd] = buf

    def _handle(self, b, line):
        if not line:
            return  # the firmware ignores empty lines without replying
        if b.muted:
            b.commands.append((time.time(), line, None))
            self._log(b, f"<- {line}   (muted, no reply)")
            return
        fault = b.faults.pop(0) if b.faults else None
        if fault == "drop":
            b.commands.append((time.time(), line, None))
            self._log(b, f"<- {line}   (lost on the way)")
            return
        reply = self._execute(b, line)
        if fault == "noreply":
            b.commands.append((time.time(), line, None))
            self._log(b, f"<- {line}   -> {reply} (reply lost)")
            return
        b.commands.append((time.time(), line, reply))
        try:
            os.write(b.master, reply.encode() + LINE_END)
        except OSError:
            pass
        self._log(b, f"<- {line}   -> {reply}")

    def _execute(self, b, line):
        """Same behaviour as parse_command() in microcontroller/main.py."""
        parts = line.split()
        try:
            if parts[0] == "SETALL" and len(parts) == 7:
                values = [int(x) for x in parts[1:7]]
                for i, v in enumerate(values):  # channels are written one by one; a bad value stops part-way
                    if i == b.fail_at_channel:
                        raise OSError("[Errno 5] EIO")  # what MicroPython's I2C raises
                    if not 0 <= v <= MAX_DUTY:
                        raise ValueError("Out of range")
                    b.duties[i] = v
                b.saved_duties = list(b.duties)
                return "OK"
            if parts[0] == "FAN_SET" and len(parts) == 2:
                b.fan = max(0, min(100, int(parts[1])))
                b.saved_fan = b.fan
                return "OK"
            if parts[0] == "FAN_ON":
                if b.fan == 0:
                    b.fan = b.saved_fan = 50
                return "OK"
            if parts[0] == "FAN_OFF":
                b.fan = b.saved_fan = 0
                return "OK"
            if parts[0] == "FAN_STATUS":
                percent = fan_readback(b.fan)
                pulses_per_second = 0 if b.tach_broken else round(3800 * b.fan / 100 / 30)  # 2 pulses per turn
                return f"FAN:{percent}:{pulses_per_second}"
            return "ERR:INVALID_CMD"
        except Exception as e:
            return f"ERR:{e.args[0] if isinstance(e, OSError) and e.args else e}"


def main():
    parser = argparse.ArgumentParser(description="Simulated SpecAC-HT chamber boards.")
    parser.add_argument("--chambers", default="1,2,3",
                        help="chamber numbers to simulate, using their serials from the mapping file (default 1,2,3)")
    parser.add_argument("--unmapped", type=int, default=1,
                        help="number of extra boards whose serials are not in the mapping file (default 1)")
    parser.add_argument("--ports-file", default=DEFAULT_PORTS_FILE, help="where to write the port list")
    parser.add_argument("--log", help="also append every command to this file")
    parser.add_argument("--control", help="also read control commands from this FIFO (created if missing)")
    args = parser.parse_args()

    chambers = [int(c) for c in args.chambers.split(",") if c.strip()]
    serials = mapped_serials(chambers) + [f"{UNMAPPED_SERIAL_PREFIX}{i + 1:06d}" for i in range(args.unmapped)]
    sim = Simulator(serials, args.ports_file, args.log)
    sim.start()
    if args.control:
        sim.add_control_fifo(args.control)
    print(f"\nSimulating {len(serials)} boards. Start the app with:\n"
          f"  SPECAC_SIM_PORTS={args.ports_file} python3 host/led_control_gui.py\n"
          f"Default simulator data folder: ~/Documents/SpecAC-HT-Simulator/\n"
          f"Type 'help' for control commands.\n", flush=True)
    try:
        if sys.stdin.isatty():
            for line in sys.stdin:
                reply = sim.command(line)
                if reply:
                    print(reply, flush=True)
                if sim._stop.is_set():
                    break
        else:
            while not sim._stop.is_set():
                time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    finally:
        sim.stop()


if __name__ == "__main__":
    main()
