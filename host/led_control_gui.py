#!/usr/bin/env python
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import serial # type: ignore # Ignore type checking for pyserial if stubs aren't present
import threading
import time
import json
import queue
import os
import re
import logging
import logging.handlers
import shutil
import subprocess
import sys
from collections import Counter, namedtuple
from serial.tools import list_ports # type: ignore
from datetime import datetime # No need for timedelta here
# Removed ThreadPoolExecutor from BoardConnection, using direct threads for simplicity now
# from concurrent.futures import ThreadPoolExecutor # Keep if needed for connect/disconnect futures

# Constants
MAX_BOARDS = 16
LED_CHANNELS = { # Use tuple for faster iteration if needed, but dict is fine for lookups
    'UV': 0, 'FAR_RED': 1, 'RED': 2, 'WHITE': 3, 'GREEN': 4, 'BLUE': 5
}
LED_CHANNEL_NAMES = list(LED_CHANNELS.keys()) # Cache list of names
NUM_LED_CHANNELS = len(LED_CHANNEL_NAMES) # Cache count
LED_COLORS = {
    'UV': "#9400D3", 'FAR_RED': "#8B0000", 'RED': "#FF0000",
    'WHITE': "#E0E0E0", 'GREEN': "#00FF00", 'BLUE': "#0000FF"
}

# --- UI Constants ---
UI_COLORS = {
    'error': '#FF0000', 'success': '#008000', 'warning': '#FFA500',
    'info': '#0000FF', 'normal': '#000000', 'header_bg': '#E0E0E0',
    'active_bg': '#D0FFD0', 'inactive_bg': '#FFD0D0', 'button_bg': '#F0F0F0',
    'entry_bg': '#FFFFFF', 'disabled_bg': '#E0E0E0', 'schedule_frame_bg': '#F5F5F5',
    'pending': '#1F5FBF'  # text of an edit that has not been applied yet
}
WIDGET_SIZES = {
    'entry_width': 5, 'time_entry_width': 6, 'button_width': 15, # Adjusted time entry width for HHMM
    'small_button_width': 10, 'label_width': 12, 'schedule_label_width': 8
}
BOARD_LAYOUT = {
    'boards_per_page': 8, 'rows_per_page': 2, 'cols_per_page': 4,
    'padding': 5, 'frame_padding': 10
}
TIMINGS = {
    'status_update_batch': 150,   # ms between status updates (slightly longer batch)
    'scheduler_default': 1000,    # default scheduler check interval (ms)
    'scheduler_urgent': 100,      # urgent scheduler check interval (ms)
    'scheduler_normal': 1000,     # normal scheduler check interval (ms)
    'scheduler_relaxed': 5000,    # relaxed scheduler check interval (ms)
    'serial_timeout': 1.0,        # Serial read/write timeout
    'serial_retry_delay': 0.5,    # Base delay between serial retries
    'queue_check_interval': 100,  # ms between checking the GUI queue
    'reconcile': 30000,           # ms between resends to boards that have not confirmed their values
}
# Delta EFC0812DB-F00: only guaranteed to start from a stop at 30% duty or more (docs/HARDWARE.md).
FAN_START_MIN = 30
# A health check counts for the panel only while it is at most this old: two 30 s
# inventory passes plus 10 s, so one late or missed check does not make the panel flap.
HEALTH_FRESH_SECONDS = 2 * 30 + 10
MISMATCH_RESENDS_PER_HOUR = 3  # automatic resends for a fan readback that differs, per board


def fan_readback_consistent(target, observed):
    """Does a FAN_STATUS duty agree with the fan speed the board confirmed? The firmware
    stores int(p/100*65535); MicroPython rounds that to the PWM compare register and
    recomputes duty_u16() from it; FAN_STATUS truncates. Worked out for every p from 0
    to 100 at TOP 4999 and 5999: p reads back as p or p-1, never anything else. So 1%
    cannot be told from off by its duty (only by its rpm)."""
    if target <= 0:
        return observed == 0
    return observed in (target - 1, target)
CMD_MESSAGES = {
    'scan_start': "Scanning for boards...", 'scan_complete': "Board scan complete",
    'apply_start': "Applying settings...", 'apply_complete': "Settings applied",
    'scheduler_start': "Scheduler started", 'scheduler_stop': "Scheduler stopped",
    'fan_on': "Turning fans ON", 'fan_off': "Turning fans OFF",
    'lights_on': "Turning lights ON", 'lights_off': "Turning lights OFF",
    'import_start': "Importing settings...", 'import_success': "Settings imported successfully",
    'export_start': "Exporting settings...", 'export_success': "Settings exported successfully",
    'error_prefix': "Error: "
}
# --- End Constants ---


# --- File Paths ---
try:
    SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
    PROJECT_ROOT = os.path.dirname(SCRIPT_DIR)
except NameError: # Handle case where __file__ is not defined (e.g., interactive)
    SCRIPT_DIR = os.getcwd()
    PROJECT_ROOT = os.path.dirname(SCRIPT_DIR) # May need adjustment depending on structure
SERIAL_MAPPING_FILE = os.path.join(PROJECT_ROOT, "microcontroller", "microcontroller_serial.txt")
DEFAULT_DOCUMENTS_PATH = os.path.join(os.path.expanduser("~"), "Documents")
SIM_PORTS_ENV = "SPECAC_SIM_PORTS"

def needs_clock_check():
    return sys.platform.startswith("linux") and not os.environ.get(SIM_PORTS_ENV)


def clock_synchronised():
    """Require verified time on the live Linux host. Never block the Tk thread."""
    try:
        result = subprocess.run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
                                capture_output=True, text=True, timeout=3)
        return result.returncode == 0 and result.stdout.strip() == "yes"
    except (OSError, subprocess.TimeoutExpired):
        return False


def data_directory():
    """Keep simulator autosaves and logs separate, even with an inherited production path."""
    production = os.path.join(DEFAULT_DOCUMENTS_PATH, "SpecAC-HT")
    requested = os.environ.get("SPECAC_DATA_DIR") or production
    if os.environ.get(SIM_PORTS_ENV):
        def is_production(path):
            try:
                return os.path.samefile(path, production)
            except FileNotFoundError:
                return os.path.realpath(path) == os.path.realpath(production)

        if is_production(requested):
            requested = os.path.join(DEFAULT_DOCUMENTS_PATH, "SpecAC-HT-Simulator")
            if is_production(requested):
                raise ValueError("Simulator folder points to the live settings folder")
    return requested

DATA_DIR = data_directory()
LOG_DIR = os.path.join(DATA_DIR, "logs")
LOG_FILE = os.path.join(LOG_DIR, "specac.log")
# --- End File Paths ---


# --- Logging ---
log = logging.getLogger("specac")
_log_handlers = []

def setup_logging(log_file=None, max_bytes=5 * 1024 * 1024, backup_count=5):
    """Log to a rotating file (5 files of 5 MB by default) and to the console.
    Safe to call again: it replaces the handlers it added before."""
    log_file = log_file or LOG_FILE
    for handler in _log_handlers:
        log.removeHandler(handler)
        handler.close()
    _log_handlers.clear()
    log.setLevel(logging.INFO)
    log.propagate = False
    formatter = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s")
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    _log_handlers.append(console)
    try:
        os.makedirs(os.path.dirname(log_file), exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            log_file, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8")
        file_handler.setFormatter(formatter)
        _log_handlers.append(file_handler)
    except OSError as e:
        file_handler = None
        console_only_reason = e
    for handler in _log_handlers:
        log.addHandler(handler)
    if file_handler is None:
        log.error(f"Cannot write log file {log_file} ({console_only_reason}); logging to the console only.")
# --- End Logging ---


# --- Cached Regex and Lookups ---
# ** MODIFIED: Updated regex to match HHMM format **
TIME_PATTERN = re.compile(r'^([0-1][0-9]|2[0-3])([0-5][0-9])$') # HHMM format
SERIAL_MAPPING_PATTERN = re.compile(r'^(\d+):(.+)$')
CHAMBER_KEY_PATTERN = re.compile(r'chamber_([1-9][0-9]*)')  # use fullmatch: 'chamber_01' and 'chamber_1x' are not chamber 1
LEGACY_BOARD_KEY_PATTERN = re.compile(r'board_[0-9]+')       # old exports used this for a board without a chamber number
DUTY_CYCLE_LOOKUP = {i: int((i / 100.0) * 4095) for i in range(101)}
ZERO_DUTY_CYCLES = tuple([0] * NUM_LED_CHANNELS) # Use tuple for immutable zero array
# --- End Cached Regex and Lookups ---


# --- Board Discovery ---
XIAO_VID = 0x2E8A  # MicroPython on RP2040
XIAO_PID = 0x0005

def canonical_serial(sn):
    """One spelling per board on every OS: Linux reports the board's own lowercase
    serial, Windows reports the same serial in uppercase. None stays None."""
    return sn.lower() if isinstance(sn, str) else sn


def read_mapping(path, *, complete=True):
    """Read one unambiguous chamber -> USB serial mapping, or reject the file."""
    mapping = {}
    with open(path, encoding="utf-8") as f:
        for line_no, raw in enumerate(f, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            match = re.fullmatch(r"([1-9][0-9]*):\s*([^\s:]+)", line)
            if not match:
                raise ValueError(f"Invalid mapping line {line_no} in {path}")
            chamber, serial_number = int(match[1]), canonical_serial(match[2])
            if chamber > MAX_BOARDS or chamber in mapping:
                raise ValueError(f"Invalid or repeated chamber {chamber} on line {line_no}")
            if serial_number in mapping.values():
                raise ValueError(f"Repeated serial {serial_number} on line {line_no}")
            mapping[chamber] = serial_number
    missing = sorted(set(range(1, MAX_BOARDS + 1)) - mapping.keys())
    if complete and missing:
        raise ValueError(f"Missing chamber numbers in {path}: {missing}")
    return mapping


def partition_ports(ports):
    """Quarantine every participant in a collision, including the first one."""
    serials = Counter(sn for device, sn in ports)
    devices = Counter(device for device, sn in ports)
    safe, problems = [], []
    for device, sn in ports:
        if not isinstance(sn, str) or not sn.strip() or sn != sn.strip():
            problems.append(f"Missing or invalid USB serial on {device}")
        elif not device:
            problems.append(f"Missing device path for {sn}")
        elif serials[sn] > 1 or devices[device] > 1:
            problems.append(f"Duplicate USB identity or port: {sn} on {device}")
        else:
            safe.append((device, sn))
    return safe, problems


def unique_ports(ports):
    """Preflight requires a completely unambiguous inventory."""
    safe, problems = partition_ports(ports)
    if problems:
        raise ValueError("; ".join(problems))
    return safe


def list_board_ports():
    """Return raw (device, serial_number) pairs, including missing and duplicate IDs.

    Normally this lists USB serial ports with the XIAO RP2040 VID/PID. If the
    SPECAC_SIM_PORTS environment variable names a simulator ports file, the
    simulated boards in that file are returned instead.
    """
    sim_file = os.environ.get(SIM_PORTS_ENV)
    if sim_file:
        with open(sim_file, 'r') as f:
            data = json.load(f)
        return [(b["device"], canonical_serial(b.get("serial"))) for b in data.get("boards", []) if b.get("device")]
    return [(p.device, canonical_serial(p.serial_number)) for p in list_ports.comports()
            if p.vid == XIAO_VID and p.pid == XIAO_PID]
# --- End Board Discovery ---


# --- Chamber Settings Model ---
# What each chamber should be running, keyed by chamber number:
#   {"intensity": {channel: percent 0-100},
#    "schedule":  {channel: {"on_time": "HH:MM", "off_time": "HH:MM", "enabled": bool}}}
# The screen is only an editor for it: Apply or Apply All copies the screen into it,
# and everything sent to the boards, plus Export, is computed from it.
DEFAULT_ON_TIME = "08:00"
DEFAULT_OFF_TIME = "00:00"

def default_chamber_settings():
    return {"intensity": {c: 0 for c in LED_CHANNEL_NAMES},
            "schedule": {c: {"on_time": DEFAULT_ON_TIME, "off_time": DEFAULT_OFF_TIME, "enabled": False}
                         for c in LED_CHANNEL_NAMES}}

def valid_hhmm(value):
    """True for a valid time written exactly "HH:MM" (two digits each: "8:00" is not)."""
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{2}:[0-9]{2}", value): return False
    h, m = int(value[:2]), int(value[3:])
    return 0 <= h <= 23 and 0 <= m <= 59

def time_in_window(check_hhmm, start_hhmm, end_hhmm):
    """True if check is in [start, end) ("HH:MM"). Windows may wrap past midnight;
    equal start and end mean all day. Invalid input counts as outside."""
    try:
        ch, cm = map(int, check_hhmm.split(':')); check_m = ch * 60 + cm
        sh, sm = map(int, start_hhmm.split(':')); start_m = sh * 60 + sm
        eh, em = map(int, end_hhmm.split(':')); end_m = eh * 60 + em
    except (ValueError, AttributeError):
        return False
    if start_m == end_m: return True
    if start_m < end_m: return start_m <= check_m < end_m
    return check_m >= start_m or check_m < end_m

def compute_duties(chamber_settings, now_hhmm, master_on):
    """PCA9685 duty values (0-4095) for one chamber at the given time.
    All zero when the master switch is off or there are no settings. A channel with
    an enabled schedule is 0 outside its window; an enabled schedule with invalid
    times is ignored (the channel stays on)."""
    duties = [0] * NUM_LED_CHANNELS
    if not master_on or not chamber_settings:
        return tuple(duties)
    for channel, position in LED_CHANNELS.items():
        schedule = chamber_settings.get("schedule", {}).get(channel, {})
        if schedule.get("enabled"):
            start, end = schedule.get("on_time"), schedule.get("off_time")
            if valid_hhmm(start) and valid_hhmm(end) and not time_in_window(now_hhmm, start, end):
                continue
        try: percent = int(chamber_settings.get("intensity", {}).get(channel, 0))
        except (ValueError, TypeError): percent = 0
        duties[position] = DUTY_CYCLE_LOOKUP.get(percent, 0)
    return tuple(duties)


# --- Saved Settings File ---
# Every applied change is written to SETTINGS_FILE, so the app can carry on after a
# restart, a crash or a power cut. Same per-chamber layout as Export ("chamber_N"),
# so Import can read it too, plus the app-wide switches below.
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
SETTINGS_FORMAT = 1
TEMP_CHAMBER_START = 1000  # unmapped boards get IDs from here; not stable between scans
SETTINGS_GLOBAL_KEYS = ("format", "saved_at", "master_on", "scheduler_running", "fan")

def _check_percent(value, what):
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
        raise ValueError(f"{what} must be a whole number 0-100, not {value!r}")
    return value

def parse_chamber_settings(cfg):
    """A validated copy of one chamber's saved settings. Raises ValueError."""
    if not isinstance(cfg, dict): raise ValueError("not an object")
    intensity, schedule = cfg.get("intensity"), cfg.get("schedule")
    if not isinstance(intensity, dict) or not isinstance(schedule, dict):
        raise ValueError("needs 'intensity' and 'schedule'")
    for group, values in (("intensity", intensity), ("schedule", schedule)):
        if set(values) != set(LED_CHANNEL_NAMES):
            raise ValueError(f"needs {group} for exactly the six LED channels, not {sorted(values)}")
    out = {"intensity": {}, "schedule": {}}
    for channel in LED_CHANNEL_NAMES:
        out["intensity"][channel] = _check_percent(intensity.get(channel), f"{channel} intensity")
        sched = schedule.get(channel)
        if not isinstance(sched, dict): raise ValueError(f"{channel} schedule missing")
        on_t, off_t, enabled = sched.get("on_time"), sched.get("off_time"), sched.get("enabled")
        if not (valid_hhmm(on_t) and valid_hhmm(off_t)) or not isinstance(enabled, bool):
            raise ValueError(f"{channel} schedule invalid: {sched!r}")
        out["schedule"][channel] = {"on_time": on_t, "off_time": off_t, "enabled": enabled}
    return out

def parse_fan_settings(fan):
    """A validated fan setting. "On at 0%" is refused: fans that are on need a speed."""
    if not isinstance(fan, dict) or not isinstance(fan.get("enabled"), bool):
        raise ValueError(f"fan settings invalid: {fan!r}")
    speed = _check_percent(fan.get("speed"), "fan speed")
    if fan["enabled"] and speed == 0:
        raise ValueError("fan settings say on at 0%")
    return {"enabled": fan["enabled"], "speed": speed}

def parse_chamber_key(key):
    """The chamber number for a key written exactly as 'chamber_N', else None."""
    match = CHAMBER_KEY_PATTERN.fullmatch(key) if isinstance(key, str) else None
    return int(match.group(1)) if match else None

class _JsonObject(dict):
    """A JSON object that remembers keys it saw more than once (json keeps the last)."""
    duplicates = ()

def _pairs_hook(pairs):
    obj = _JsonObject()
    duplicates = []
    for key, value in pairs:
        if key in obj: duplicates.append(key)
        obj[key] = value
    obj.duplicates = tuple(duplicates)
    return obj

def read_settings_text(text):
    """Parse settings JSON. Objects keep a .duplicates list of repeated keys."""
    return json.loads(text, object_pairs_hook=_pairs_hook)

def has_duplicate_keys(value):
    if isinstance(value, dict):
        return bool(getattr(value, "duplicates", ())) or any(has_duplicate_keys(v) for v in value.values())
    if isinstance(value, list):
        return any(has_duplicate_keys(v) for v in value)
    return False

LEGACY_EXPORT_KEYS = ("master_on", "scheduler_running", "fan", "saved_at")

def document_kind(doc):
    """'current' for a file this version writes, 'legacy' for an export from the version
    before saved settings (no 'format', only chamber entries). Raises ValueError for a
    file from a newer version or anything else."""
    if not isinstance(doc, dict):
        raise ValueError("the file does not hold a JSON object")
    if "format" in doc:
        fmt = doc["format"]
        if isinstance(fmt, bool) or not isinstance(fmt, int) or fmt < 1:
            raise ValueError(f"'format' must be a whole number, not {fmt!r}")
        if fmt > SETTINGS_FORMAT:
            raise ValueError(f"it was written by a newer version of the app (format {fmt}); "
                             f"this version reads format {SETTINGS_FORMAT}")
        return "current"
    if any(key in doc for key in LEGACY_EXPORT_KEYS):
        raise ValueError("it has app-wide settings but no 'format' number")
    if doc and all(parse_chamber_key(key) is not None or
                   (isinstance(key, str) and LEGACY_BOARD_KEY_PATTERN.fullmatch(key)) for key in doc):
        return "legacy"
    raise ValueError("it is not a SpecAC-HT settings file")

def parse_settings_document(doc, startup=False):
    """Read a settings document in the current format; the content rules are the same
    for the saved file and for Import. Raises ValueError if it is unusable as a whole
    (wrong format, invalid app-wide switches). Chambers with invalid data, repeated or
    misspelt chamber keys, and fan problems are left out and listed in 'problems' (the
    fan then counts as not set: fans are left as they are).
    startup=True (the file the app saved itself): master_on and scheduler_running must
    be there, and any top-level key that is not an app-wide setting or a chamber_ entry
    (e.g. a misspelt "master_on ") makes the whole file uncertain: nothing is used."""
    if document_kind(doc) != "current":
        raise ValueError("it is an export from the previous version; use Import to load it")
    repeated = set(getattr(doc, "duplicates", ()))
    if repeated.intersection(SETTINGS_GLOBAL_KEYS):
        raise ValueError(f"app-wide settings appear more than once: {sorted(repeated.intersection(SETTINGS_GLOBAL_KEYS))}")
    if startup:
        missing = [k for k in ("master_on", "scheduler_running") if k not in doc]
        if missing:
            raise ValueError(f"the app-wide setting {', '.join(missing)} is missing")
        unknown = [k for k in doc if k not in SETTINGS_GLOBAL_KEYS and not str(k).startswith("chamber_")]
        if unknown:
            raise ValueError(f"unknown app-wide entries {unknown!r}")
    master_on = doc.get("master_on", True)
    scheduler_running = doc.get("scheduler_running", False)
    if not isinstance(master_on, bool) or not isinstance(scheduler_running, bool):
        raise ValueError("master_on and scheduler_running must be true or false")
    chambers, problems, fan = {}, [], None
    if doc.get("fan") is not None:
        try:
            if has_duplicate_keys(doc["fan"]): raise ValueError("fan settings repeat a key")
            fan = parse_fan_settings(doc["fan"])
        except ValueError as e:
            problems.append(f"fan: {e}; fans are left as they are")
    fan_problem = None
    for key, cfg in doc.items():
        if isinstance(cfg, dict) and "fan" in cfg and parse_chamber_key(key) is not None:
            try: local = parse_fan_settings(cfg["fan"])
            except ValueError as e: fan_problem = f"{key} fan: {e}"; break
            if "fan" not in doc: fan_problem = f"{key} has a fan setting but there is no app-wide one"; break
            if fan is not None and local != fan:
                fan_problem = f"{key} fan {local} differs from the app-wide fan {fan}"; break
    if fan_problem:
        fan = None
        problems.append(f"fan: {fan_problem}; fans are left as they are")
    for key, cfg in doc.items():
        if key in SETTINGS_GLOBAL_KEYS: continue
        number = parse_chamber_key(key)
        if number is None:
            problems.append(f"{key}: not a chamber"); continue
        if key in repeated or has_duplicate_keys(cfg):
            problems.append(f"{key}: appears more than once or repeats a value; which one is meant is unknown"); continue
        if number >= TEMP_CHAMBER_START:
            problems.append(f"{key}: temporary ID, ignored"); continue
        try: chambers[number] = parse_chamber_settings(cfg)
        except ValueError as e: problems.append(f"{key}: {e}")
    return {"chambers": chambers, "master_on": master_on, "scheduler_running": scheduler_running,
            "fan": fan, "problems": problems}

def parse_legacy_export(doc, mapped_chambers):
    """An export from the version before saved settings (ea6ef60 and earlier).
    What it can and cannot tell:
      - intensities were read from the screen, so they may include values that were
        never applied, and are all 0 if the old app had been restarted;
      - schedules are what the old scheduler used;
      - each chamber's 'fan' is only the last fan command that succeeded in that
        session ({off, 0} if none was sent), so fan entries are ignored;
      - All Lights OFF and the scheduler state were not exported.
    Chamber values are checked as strictly as any import: one malformed chamber
    refuses the file. Entries whose chamber is unknown (temporary IDs of unmapped
    boards, numbers not in the mapping, board_N) are skipped and listed.
    The result is only put on screen for checking; it is never applied by itself."""
    chambers, skipped, fans = {}, [], []
    for key, cfg in doc.items():
        if not isinstance(cfg, dict):
            raise ValueError(f"{key} must be a settings object")
        for group in ("intensity", "schedule"):
            values = cfg.get(group)
            if not isinstance(values, dict) or set(values) != set(LED_CHANNEL_NAMES):
                raise ValueError(f"{key} needs {group} for exactly the six LED channels")
        try:
            parsed = parse_chamber_settings(cfg)
        except ValueError as e:
            raise ValueError(f"{key}: {e}")
        for channel, sched in parsed["schedule"].items():
            for field in ("on_time", "off_time"):
                if not re.fullmatch(r"[0-9]{2}:[0-9]{2}", sched[field]):
                    raise ValueError(f"{key} {channel} {field} must be HH:MM")
        number = parse_chamber_key(key)
        if number is None:
            skipped.append(f"{key}: no chamber number"); continue
        if number >= TEMP_CHAMBER_START:
            skipped.append(f"{key}: temporary number the old app gave an unmapped board; which board it was is unknown")
            continue
        if number not in mapped_chambers:
            skipped.append(f"{key}: chamber {number} is not in the mapping file"); continue
        chambers[number] = parsed
        try: fans.append(parse_fan_settings(cfg["fan"]) if "fan" in cfg else None)
        except ValueError: fans.append(None)
    if not chambers:
        raise ValueError("No chamber in this file matches a mapped chamber" +
                         (":\n" + "\n".join(skipped) if skipped else ""))
    speeds = {f["speed"] for f in fans if f and f["enabled"]}
    if len(speeds) == 1 and all(f and f["enabled"] for f in fans):
        fan_note = (f"The old export lists every fan at {speeds.pop()}%. Fans are not changed by this; "
                    "set them with Apply Fans if needed.")
    else:
        fan_note = ("Fan entries in old exports only record the last fan command of that session, "
                    "so they are ignored. Fans are not changed.")
    unlit = sorted(n for n, cfg in chambers.items()
                   if not any(cfg["intensity"].values()) and not any(s["enabled"] for s in cfg["schedule"].values()))
    return {"legacy": True, "chambers": chambers, "skipped": skipped, "fan_note": fan_note,
            "all_zero": unlit, "master_on": None, "scheduler_running": None, "fan": None}

def parse_import_document(doc, mapped_chambers):
    """Imports are all-or-nothing. Unlike startup, never silently skip a bad chamber."""
    kind = document_kind(doc)
    if has_duplicate_keys(doc):
        raise ValueError("The file repeats a key, so which value is meant is unknown")
    if kind == "legacy":
        return parse_legacy_export(doc, mapped_chambers)
    fan = parse_fan_settings(doc["fan"]) if "fan" in doc else None
    for key, cfg in doc.items():
        if key in SETTINGS_GLOBAL_KEYS:
            continue
        number = parse_chamber_key(key)
        if number is None or number not in mapped_chambers:
            raise ValueError(f"Unknown or unmapped chamber: {key}")
        if not isinstance(cfg, dict):
            raise ValueError(f"{key} must be a settings object")
        for group in ("intensity", "schedule"):
            values = cfg.get(group)
            if not isinstance(values, dict) or set(values) != set(LED_CHANNEL_NAMES):
                raise ValueError(f"{key} needs {group} for exactly the six LED channels")
    parsed = parse_settings_document(doc)
    if parsed["problems"]:
        raise ValueError("\n".join(parsed["problems"]))
    for number, cfg in parsed["chambers"].items():
        for channel, sched in cfg["schedule"].items():
            for field in ("on_time", "off_time"):
                if not re.fullmatch(r"[0-9]{2}:[0-9]{2}", sched[field]):
                    raise ValueError(f"Chamber {number} {channel} {field} must be HH:MM")
    if not parsed["chambers"] and fan is None and not {"master_on", "scheduler_running"}.intersection(doc):
        raise ValueError("No settings found")
    parsed["fan"] = fan
    parsed["legacy"] = False
    # A file with no global switches must preserve the current ones.
    for key in ("master_on", "scheduler_running"):
        if key not in doc:
            parsed[key] = None
    return parsed

def build_settings_document(chamber_settings, master_on, scheduler_running, fan):
    """The document saved to SETTINGS_FILE. Unmapped boards (temporary IDs) are left
    out: their numbers can change between scans. fan is None until fans are set."""
    doc = {"format": SETTINGS_FORMAT, "saved_at": datetime.now().isoformat(timespec="seconds"),
           "master_on": bool(master_on), "scheduler_running": bool(scheduler_running)}
    if fan is not None: doc["fan"] = dict(fan)
    for number in sorted(c for c in chamber_settings if isinstance(c, int) and c < TEMP_CHAMBER_START):
        cfg = chamber_settings[number]
        entry = {"intensity": dict(cfg["intensity"]),
                 "schedule": {cn: dict(cfg["schedule"][cn]) for cn in LED_CHANNEL_NAMES}}
        if fan is not None: entry["fan"] = dict(fan)
        doc[f"chamber_{number}"] = entry
    return doc

def sync_directory(folder):
    """On POSIX an atomic rename alone does not guarantee power-loss durability."""
    if os.name == "posix":
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def save_settings_file(path, doc):
    """Write doc to path so that a crash or power cut leaves either the old file or
    the new one, never a half-written one: write a temporary file, flush it to
    disk, then rename it over the old one. False means replaced but directory sync failed."""
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2, sort_keys=True)
        f.flush(); os.fsync(f.fileno())
    os.replace(tmp, path)
    try:
        sync_directory(folder)
    except OSError as error:
        # The visible file is already committed. Reverting the GUI now would
        # cause a different treatment to take effect on a subsequent restart.
        log.error(f"Settings replaced. Directory sync failed: {error}")
        return False
    return True


def off_marker(path):
    return path + ".lights-off"


def record_dark_hold(path):
    """A zero-byte latch can survive a failed settings rewrite (e.g. no space for JSON)."""
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    with open(off_marker(path), "ab") as marker:
        os.fsync(marker.fileno())
    sync_directory(folder)


BAD_COPIES_KEPT = 20

def keep_bad_copy(path):
    """Copy a settings file the app will not use as it is to <path>.bad-YYYYmmdd-HHMMSS-seqN
    (never over an earlier copy), keeping the newest BAD_COPIES_KEPT. Returns the copy's
    path; raises OSError if no copy could be made."""
    folder, name = os.path.split(path)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    # Older releases had only wall time and an optional same-second suffix.
    # New copies carry a sequence across timestamps, including backward clock steps.
    pattern = re.compile(re.escape(name) + r"\.bad-(\d{8}-\d{6})(?:-(seq)?(\d+))?")
    copies = []
    sequence = 0
    for filename in os.listdir(folder or "."):
        match = pattern.fullmatch(filename)
        if match:
            stamp_old, version, suffix = match.groups()
            serial = int(suffix or 0)
            if version:
                sequence = max(sequence, serial)
            copies.append((serial if version else 0, stamp_old, serial, filename))
    target = f"{path}.bad-{stamp}-seq{sequence + 1}"
    with open(path, "rb") as src, open(target, "xb") as dst:
        try:
            shutil.copyfileobj(src, dst)
            dst.flush()
            os.fsync(dst.fileno())
        except OSError:
            try:
                os.remove(target)
            except OSError:
                log.exception("Could not remove incomplete backup")
            raise
    sync_directory(folder or ".")
    try:
        for *_, old in sorted(copies)[:max(0, len(copies) + 1 - BAD_COPIES_KEPT)]:
            os.remove(os.path.join(folder, old))
    except OSError as e:
        log.warning(f"Could not remove old copies of bad settings: {e}")
    return target

def load_settings_file(path):
    """Returns (settings or None, problem text or None, writable). A missing file is
    normal on first start. A file that cannot be used as a whole (unreadable, wrong
    format, uncertain app-wide switches, an export from the previous version) loads
    nothing: the app sends nothing and every board keeps running its own saved values.
    Before anything in it is dropped (the whole file, or some chambers), a timestamped
    copy is made. If no copy can be made, nothing is loaded and writable is False: the
    app must not save over the only copy."""
    if not os.path.exists(path): return None, None, True
    try:
        with open(path, encoding="utf-8") as f:
            loaded = parse_settings_document(read_settings_text(f.read()), startup=True)
        what = None
    except (ValueError, OSError) as e:  # json.JSONDecodeError is a ValueError
        loaded, what = None, f"Saved settings could not be read ({e})"
    if loaded is not None and not loaded["problems"]:
        return loaded, None, True
    if what is None:
        what = ("Some saved settings are unusable (their boards are left as they are): " +
                "; ".join(loaded["problems"]))
    try:
        copy = keep_bad_copy(path)
    except OSError as e:
        return None, (f"{what}, and a copy could not be made ({e}). Nothing was loaded or sent, "
                      f"and the app will not save over {path}: copy or move it aside, then restart."), False
    if loaded is None:
        return None, (f"{what}. Nothing was sent; boards keep their own values and schedules are "
                      f"not running. A copy is in {copy}"), True
    return loaded, f"{what}. A copy is in {copy}", True
# --- End Saved Settings File ---
# --- End Chamber Settings Model ---


# --- GUI Action Classes (No changes needed) ---
class GUIAction: pass
class StatusUpdate(GUIAction):
    def __init__(self, message, is_error=False):
        self.message = message
        self.is_error = is_error
class BoardsDetected(GUIAction):
    def __init__(self, boards, error=None):
        self.boards = boards
        self.error = error
Fault = namedtuple("Fault", "since message no_answer text")  # an open failure of one kind, for a panel


def clock_text(seconds):
    return time.strftime("%H:%M", time.localtime(seconds))


class CommandComplete(GUIAction):
    def __init__(self, board, command_type, success, message, extra_info=None):
        self.board = board  # the BoardConnection, so a result can't land on the wrong panel after a rescan
        self.command_type = command_type
        self.success = success
        self.message = message
        self.extra_info = extra_info
class FileOperationComplete(GUIAction):
    def __init__(self, operation_type, success, message, data=None):
        self.operation_type = operation_type
        self.success = success
        self.message = message
        self.data = data
class ProbeResult(GUIAction):
    """A FAN_STATUS health check finished (success or not)."""
    def __init__(self, board, success, message=""):
        self.board = board
        self.success = success
        self.message = message
class RunOnMain(GUIAction):
    """Ask the main (Tk) thread to run a callback. Background threads must use
    this instead of calling Tk (including root.after) themselves."""
    def __init__(self, callback):
        self.callback = callback
# --- End GUI Action Classes ---


class BoardConnection:
    """
    Manages serial connection and command queue for a board. Optimized for RPi.
    """
    CMD_SETALL = "SETALL"
    CMD_FAN_SET = "FAN_SET"
    CMD_SYNC = "SYNC"  # queue item: send whatever is desired and not yet confirmed
    CMD_PROBE = "PROBE"  # queue item: read-only FAN_STATUS health check
    RPM_PER_PULSE_PER_SECOND = 30  # Delta fan: 2 tach pulses per turn
    RESP_OK = b"OK" # Use bytes for direct comparison
    RESP_ERR_PREFIX = b"ERR:" # Use bytes
    MAX_RETRIES = 2 # Slightly fewer retries for faster failure
    READ_TIMEOUT = TIMINGS['serial_timeout']
    WRITE_TIMEOUT = TIMINGS['serial_timeout']
    RETRY_DELAY = TIMINGS['serial_retry_delay']

    def __init__(self, port, serial_number, gui_queue, chamber_number=None):
        self.port = port
        self.present = port is not None  # last USB inventory, independent of an open serial connection
        self.serial_number = serial_number
        self.chamber_number = chamber_number
        self.gui_queue = gui_queue
        self.serial_conn = None
        self.is_connected = False
        self.last_error = ""
        self._port_problem = None
        self.fan_speed = 0
        self.fan_enabled = False
        self.lock = threading.RLock() # Held for the whole of serial I/O (connect, send, retries)
        # Desired vs confirmed values. The GUI sets what each board should have; the
        # board's thread sends it and records what the board confirmed with OK.
        # None means no instruction yet: the board is left alone (it keeps running
        # the values it saved itself). Guarded by state_lock, which is never held
        # during serial I/O, so the GUI thread never waits on a slow board.
        self.state_lock = threading.Lock()
        self.desired_leds = None; self.confirmed_leds = None; self._force_leds = False
        self.desired_fan = None; self.confirmed_fan = None; self._force_fan = False
        # Every new request for an output gets a new generation. A command is written only
        # while its generation is still the newest, so a retry never resends a value that
        # a newer request (e.g. All Lights OFF) has replaced.
        self._gen_leds = 0; self._gen_fan = 0
        self._ack_led_gen = None
        self._sync_queued = False   # a SYNC item is waiting in the queue
        self._sync_running = False  # a SYNC is being sent now
        self._reopen = False        # the inventory saw the board on a new port: reopen before the next command
        self._unreachable = False   # the last command got no answer at all: skip this pass's health check
        # Health check (FAN_STATUS, read-only, nothing written to flash):
        self._probe_queued = False
        # A reading counts only on the connection it was taken on (conn_id) and only for the
        # fan value acknowledged when it was taken (_fan_ack_seq changes with every fan OK).
        self.conn_id = 0
        self._fan_ack_seq = 0
        self.leds_acked_at = None      # time of the last SETALL OK (LED output itself is never measured)
        self.observed_fan = None; self.observed_rpm = None; self.observed_at = None
        self.observed_conn = None; self.observed_seq = None
        self.stall_count = 0           # valid checks in a row with the fan driven but 0 rpm
        self.readback_suspect = False  # the same readback after one resend: not resent again
        self._mismatch_seen = None     # (confirmed, observed) already resent once
        self._mismatch_resends = []    # times of automatic resends for a differing readback
        self.resends_stopped = False   # more than MISMATCH_RESENDS_PER_HOUR: stop until Apply or a new connection
        self.command_queue = queue.Queue()
        self.command_processor_thread = None
        self.stop_event = threading.Event()
        self._start_command_processor() # Start processor on init

    @property
    def label(self):
        """How this board is named in the log, e.g. 'Chamber 3 /dev/ttyACM2'."""
        return f"Chamber {self.chamber_number} {self.port}"

    def _resolve_port(self):
        """Find this board's current port from its serial number. After a replug or a
        USB hub reset the OS may give it a new name (e.g. ttyACM3 -> ttyACM7).
        Returns None if the board is not connected at all."""
        self._port_problem = None
        try:
            ports, _ = partition_ports(list_board_ports())
        except Exception as e:
            # Not the last known port: after a replug the OS may have given that name to
            # another chamber's board, and the protocol cannot tell boards apart.
            self._port_problem = f"Could not list USB ports ({e})"
            return None
        for device, serial_number in ports:
            if serial_number == self.serial_number:
                if device != self.port:
                    log.info(f"[{self.label}] port changed to {device}")
                    self.port = device
                return device
        return None

    def _connect(self):
        """Synchronous connect attempt (called within locked context)."""
        if self.is_connected: return True
        if self._resolve_port() is None:
            self.last_error = self._port_problem or "Board not connected (its serial number is not on any USB port)"
            self.is_connected = False
            self.serial_conn = None
            log.warning(f"[{self.label}] {self.last_error}")
            return False
        try:
            if self.serial_conn: # Close previous if exists
                try: self.serial_conn.close()
                except Exception: pass
            # Reduced timeout slightly
            self.serial_conn = serial.Serial(port=self.port, baudrate=115200,
                                             timeout=self.READ_TIMEOUT,
                                             write_timeout=self.WRITE_TIMEOUT)
            time.sleep(1.8) # Slightly shorter wait after connect
            if self.serial_conn.in_waiting > 0:
                self.serial_conn.reset_input_buffer()
            self.is_connected = True
            self.last_error = ""
            # A confirmation holds only for the connection it was given on: across a
            # reconnect the board may have reset and restored older values from flash.
            with self.state_lock:
                had = self.confirmed_leds is not None or self.confirmed_fan is not None
                self.confirmed_leds = None; self.confirmed_fan = None
                self.stall_count = 0
                self.conn_id += 1  # readings and confirmations from before are no longer valid
                self._reset_readback_watch_locked()
            if had:
                log.info(f"[{self.label}] reconnected: its values will be sent again")
            return True
        except serial.SerialException as e:
            self.last_error = f"Serial Error: {str(e)}"
            self.is_connected = False
            self.serial_conn = None
            log.warning(f"[{self.label}] Connection failed: {self.last_error}")
            return False
        except Exception as e:
            self.last_error = f"Unexpected Connect Error: {str(e)}"
            self.is_connected = False
            self.serial_conn = None
            log.error(f"[{self.label}] Connection failed unexpectedly: {self.last_error}")
            return False

    def _disconnect(self):
        """Synchronous disconnect attempt (called within locked context)."""
        if self.serial_conn:
            # print(f"[{self.port}] Closing serial connection...") # Less verbose
            try: self.serial_conn.close()
            except Exception as e: log.warning(f"[{self.label}] Error closing serial port: {e}")
        self.is_connected = False
        self.serial_conn = None
        # print(f"[{self.port}] Disconnected.") # Less verbose

    def _expect_ok(self, line):
        """Reply parser for SETALL and FAN_SET: exactly OK."""
        if line == self.RESP_OK: return True, "Success"
        raise IOError(f"Unexpected response: {line!r}")

    MAX_PULSES_PER_SECOND = 250  # 7500 rpm: about twice the fan's top speed

    def _parse_fan_status(self, line):
        """Reply parser for FAN_STATUS: 'FAN:<percent>:<pulses per second>'. A reply out of
        range (duty outside 0-100, pulses outside 0-250) is a failed check: the board
        answered, so it is not retried."""
        parts = line.split(b":")
        if len(parts) == 3 and parts[0] == b"FAN":
            try: percent, pulses = int(parts[1]), int(parts[2])
            except ValueError: pass
            else:
                if 0 <= percent <= 100 and 0 <= pulses <= self.MAX_PULSES_PER_SECOND:
                    return True, (percent, pulses)
                return False, f"Board Error: impossible reply {line.decode(errors='replace')}"
        raise IOError(f"Unexpected response: {line!r}")

    def _send_receive_command(self, command_str, parse=None, still_wanted=None):
        """Send one command and read one reply line, with retries and reconnects.
        Returns (True, parsed reply), (False, error text), or (None, text) when
        still_wanted() says a newer request replaced this one before a (re)send:
        that command is then not written again."""
        parse = parse or self._expect_ok
        with self.lock:
            with self.state_lock:
                reopen, self._reopen = self._reopen, False
            if reopen:
                self._disconnect()
            if not self.is_connected:
                if not self._connect():
                    return False, self.last_error # Return connection error

            command_bytes = (command_str + '\n').encode('utf-8')
            retries = 0
            while retries <= self.MAX_RETRIES:
                if retries and still_wanted is not None and not still_wanted():
                    return None, "superseded before reconnect"
                if not self.is_connected: # Check connection at start of each retry loop
                    if not self._connect():
                         return False, f"Reconnect failed: {self.last_error}"
                try:
                    # Clear input buffer before sending
                    if self.serial_conn.in_waiting > 0:
                        self.serial_conn.reset_input_buffer()

                    # Check after serial buffer operations, immediately before dispatch.
                    if not self.present or self._reopen:
                        return False, "USB identity changed before dispatch"
                    if still_wanted is not None and not still_wanted():
                        return None, "superseded before dispatch" + (" on retry" if retries else "")
                    self.serial_conn.write(command_bytes)
                    self.serial_conn.flush()
                    response_bytes = self.serial_conn.readline()
                    if not response_bytes: # Timeout occurred (readline returned empty)
                        raise TimeoutError("Timeout waiting for response")
                    line = response_bytes.strip()
                    if line.startswith(self.RESP_ERR_PREFIX):
                        error_msg = line[len(self.RESP_ERR_PREFIX):].decode('utf-8', errors='ignore')
                        return False, f"Board Error: {error_msg}"
                    return parse(line)

                except (serial.SerialTimeoutException, TimeoutError, IOError, serial.SerialException, ConnectionError) as e:
                    retries += 1
                    self.last_error = f"Comm Error (attempt {retries} of {self.MAX_RETRIES + 1}): {e}"
                    log.warning(f"[{self.label}] {self.last_error}")
                    self._disconnect() # Disconnect on any communication error
                    if retries > self.MAX_RETRIES:
                        return False, f"Max retries exceeded: {self.last_error}"
                    if still_wanted is not None and not still_wanted():
                        return None, "superseded before retry delay"
                    time.sleep(self.RETRY_DELAY * retries)

                except Exception as e: # Catch unexpected errors
                    self.last_error = f"Unexpected Send/Receive Error: {e}"
                    log.error(f"[{self.label}] {self.last_error}. Disconnecting.")
                    self._disconnect()
                    return False, self.last_error

            return False, f"Send/Receive failed after {self.MAX_RETRIES} retries"


    def _execute_command(self, command_type, args, board_idx, still_wanted=None, generation=None):
        """Send one command. Returns True (OK), False (failed) or None (a newer request
        replaced it before it was written, or before a retry: not sent again)."""
        success = False
        message = "Command execution failed"
        command_str = f"{command_type} {args}"
        started = time.monotonic()
        try:
            if command_type == self.CMD_SETALL:
                command_str = f"{self.CMD_SETALL} {' '.join(map(str, args))}"
                success, message = self._send_receive_command(command_str, still_wanted=still_wanted)
            elif command_type == self.CMD_FAN_SET:
                command_str = f"{self.CMD_FAN_SET} {args}"
                success, message = self._send_receive_command(command_str, still_wanted=still_wanted)
                if success: # Update internal state only on success
                    with self.state_lock:
                        self.fan_speed = args
                        self.fan_enabled = args > 0
        except Exception as e:
             log.error(f"[{self.label}] Error executing command {command_type}: {e}")
             success = False; message = f"Execution Error: {e}"

        # Audit trail: one line per command with its outcome
        elapsed = time.monotonic() - started
        # Publish confirmation before notifying Tk, so OFF counts cannot lag a reply.
        if generation is not None:
            with self.state_lock:
                if command_type == self.CMD_SETALL:
                    self.confirmed_leds = args if success else None
                    if success:
                        self.leds_acked_at = time.time()
                        self._ack_led_gen = generation
                else:
                    self.confirmed_fan = args if success else None
                    if success:
                        self._fan_ack_seq += 1
        if success is None:
            self._unreachable = False
            log.info(f"CMD chamber={self.chamber_number} serial={self.serial_number} port={self.port} "
                     f"command='{command_str}' result=SUPERSEDED ({message}) time={elapsed:.2f}s")
            return None
        if success:
            log.info(f"CMD chamber={self.chamber_number} serial={self.serial_number} port={self.port} "
                     f"sent='{command_str}' result=OK time={elapsed:.2f}s")
        else:
            log.error(f"CMD chamber={self.chamber_number} serial={self.serial_number} port={self.port} "
                      f"sent='{command_str}' result=FAILED ({message}) time={elapsed:.2f}s")

        # The board answered with an error (e.g. ERR:[Errno 5] EIO from its LED driver's I2C):
        # it is reachable, so its other output is still sent. Any other failure means no answer.
        self._unreachable = not success and not message.startswith("Board Error")
        # Report result via GUI Queue
        self.gui_queue.put(CommandComplete(self, command_type, success, message))
        return success

    def _take_pending(self, kind):
        """(state_lock held) (value, generation) of 'leds' or 'fan' to send now, or None.
        Sends when asked explicitly (forced) or when the board has not confirmed it."""
        desired = getattr(self, f"desired_{kind}")
        if desired is None: return None
        if getattr(self, f"_force_{kind}") or desired != getattr(self, f"confirmed_{kind}"):
            setattr(self, f"_force_{kind}", False)
            return desired, getattr(self, f"_gen_{kind}")
        return None

    def _is_newest(self, kind, generation):
        with self.state_lock:
            return getattr(self, f"_gen_{kind}") == generation

    def _may_continue(self, kind="probe", generation=None):
        with self.state_lock:
            if kind != "leds" and self._force_leds and self.desired_leds == ZERO_DUTY_CYCLES:
                return False
            return generation is None or getattr(self, f"_gen_{kind}") == generation

    def _run_sync(self, board_idx):
        """Send the latest desired LED and fan values that are not confirmed. Requests
        made while this one waited in the queue collapse into it, so only the newest
        values go out. On failure the value is marked unconfirmed for a later retry."""
        with self.state_lock:
            self._sync_queued = False; self._sync_running = True
        try:
            # Pass again while something is pending: a reconnect while sending one value
            # clears the confirmation of the value sent before it, and a newer request may
            # have replaced a value during its retries. The inventory picks up any rest.
            failed = set()  # outputs the board refused in this sync: retried by the next inventory pass
            for _ in range(5):
                sent = False
                for kind, command in (("leds", self.CMD_SETALL), ("fan", self.CMD_FAN_SET)):
                    if kind in failed: continue
                    with self.state_lock:
                        taken = self._take_pending(kind)
                    if taken is None: continue
                    value, generation = taken
                    sent = True
                    ok = self._execute_command(command, value, board_idx,
                                               lambda k=kind, g=generation: self._may_continue(k, g),
                                               generation)
                    # A replacement lighting command, especially OFF, takes priority
                    # over fan restoration after a lost acknowledgement.
                    if kind == "leds" and not self._is_newest(kind, generation):
                        break
                    if ok is False:
                        if self._unreachable:
                            return  # no answer: the other output waits for the next pass
                        failed.add(kind)
                if not sent: return
        finally:
            with self.state_lock: self._sync_running = False


    def _run_probe(self, board_idx):
        """Health check: read the fan duty and speed (FAN_STATUS writes nothing to flash).
        A duty that does not agree with the confirmed fan speed means the board reset (and
        restored older values) or was changed by something else: both values are sent
        again. The same difference again after that is reported, not resent; and a board
        gets at most MISMATCH_RESENDS_PER_HOUR such resends, then a person must look (its
        flash is written on every command). Apply or a new connection watch it again."""
        with self.state_lock:
            self._probe_queued = False
        if self._unreachable:
            self._unreachable = False
            return  # the command just before got no answer; the next inventory pass tries again
        pending_before = self.needs_sync()  # e.g. an output the board refused: retried next pass, not now
        ok, reply = self._send_receive_command("FAN_STATUS", self._parse_fan_status, self._may_continue)
        if ok is None:
            return  # Yielded to pending darkness, no failed health reading.
        if not ok:
            self.gui_queue.put(ProbeResult(self, False, reply))
            return
        percent, pulses = reply
        now = time.time()
        resend = stopped_now = False
        with self.state_lock:
            expected = self.confirmed_fan
            driven = expected if expected is not None else percent
            self.observed_fan, self.observed_rpm = percent, pulses * self.RPM_PER_PULSE_PER_SECOND
            self.observed_at, self.observed_conn, self.observed_seq = now, self.conn_id, self._fan_ack_seq
            target_current = self.desired_fan == expected
            self.stall_count = self.stall_count + 1 if target_current and driven > 0 and pulses == 0 else 0
            if not target_current or expected is None or fan_readback_consistent(expected, percent):
                self._mismatch_seen = None; self.readback_suspect = False
            elif self._mismatch_seen == (expected, percent):
                self.readback_suspect = True
            elif not self.resends_stopped:
                self._mismatch_resends = [t for t in self._mismatch_resends if now - t < 3600]
                if len(self._mismatch_resends) >= MISMATCH_RESENDS_PER_HOUR:
                    self.resends_stopped = stopped_now = True
                else:
                    self._mismatch_resends.append(now)
                    self._mismatch_seen = (expected, percent)
                    self.confirmed_leds = self.confirmed_fan = None
                    resend = True
        if resend:
            log.warning(f"[{self.label}] fan reads {percent}% but {expected}% was confirmed: "
                        "the board reset or was changed; sending its values again")
        elif stopped_now:
            log.error(f"[{self.label}] fan readback keeps changing ({percent}% against {expected}%): "
                      f"{MISMATCH_RESENDS_PER_HOUR} resends in an hour, no more until Apply or a new connection")
        if not pending_before and self.needs_sync():  # this check found a reset, or reconnected
            self.request_sync(board_idx)
        self.gui_queue.put(ProbeResult(self, True))

    def _reset_readback_watch_locked(self):
        self._mismatch_seen = None; self.readback_suspect = False
        self._mismatch_resends = []; self.resends_stopped = False

    def reset_readback_watch(self):
        """(GUI thread) An operator applied values to this board: resend on a differing
        readback again."""
        with self.state_lock:
            self._reset_readback_watch_locked()

    def request_probe(self, board_idx=None):
        """Queue one health check, unless one is waiting. It runs after any values being
        sent, so a board with one output in error is still checked."""
        with self.state_lock:
            if not self.present or self._probe_queued: return
            self._probe_queued = True
        self.queue_command(self.CMD_PROBE, None, board_idx)

    def note_port_change(self, device):
        """(GUI thread) The inventory lists this board on another port than the one the app
        has open: it was replugged or reset. Reopen it and send its values again."""
        with self.state_lock:
            self._reopen = True
            self.confirmed_leds = self.confirmed_fan = None
        log.warning(f"[{self.label}] now listed on {device}: it was replugged or reset; "
                    "its values will be sent again")

    def _start_command_processor(self):
        """Starts the background command processor thread."""
        if self.command_processor_thread and self.command_processor_thread.is_alive(): return
        self.stop_event.clear()
        self.command_processor_thread = threading.Thread(target=self._process_command_queue, daemon=True, name=f"CmdProc-{self.port}")
        self.command_processor_thread.start()
        # print(f"[{self.port}] Command processor started.") # Less verbose

    def _stop_command_processor(self):
        """Stops the background command processor thread gracefully."""
        if self.command_processor_thread and self.command_processor_thread.is_alive():
            # print(f"[{self.port}] Stopping command processor...") # Less verbose
            self.stop_event.set()
            self.command_queue.put((None, None, None)) # Sentinel
            self.command_processor_thread.join(timeout=1.5) # Shorter join timeout
            if self.command_processor_thread.is_alive(): log.warning(f"[{self.label}] Warning: Cmd processor thread join timed out.")
            self.command_processor_thread = None
            # print(f"[{self.port}] Command processor stopped.") # Less verbose

    def _process_command_queue(self):
        """Target function for the command processor thread."""
        while not self.stop_event.is_set():
            try:
                command_type, args, board_idx = self.command_queue.get(timeout=0.2)
                if command_type is None: break
                if command_type == self.CMD_SYNC: self._run_sync(board_idx)
                elif command_type == self.CMD_PROBE: self._run_probe(board_idx)
                else: self._execute_command(command_type, args, board_idx)
                self.command_queue.task_done()
            except queue.Empty: continue
            except Exception as e:
                log.error(f"[{self.label}] Error in command processor loop: {e}")
                self.gui_queue.put(StatusUpdate(f"Cmd Proc Error ({self.port}): {e}", is_error=True))
                time.sleep(0.5)
        # print(f"[{self.port}] Command processor thread exiting.") # Less verbose

    def queue_command(self, command_type, args, board_idx):
        """Adds a command to the processing queue."""
        self.command_queue.put((command_type, args, board_idx))

    # --- Public methods (GUI thread): set what the board should have ---
    def send_led_command(self, duty_values, board_idx):
        """Make these the board's desired LED values and send them (always sent once,
        even if the board already confirmed the same values)."""
        if self.chamber_number is None or self.chamber_number >= TEMP_CHAMBER_START:
            return
        with self.state_lock:
            self.desired_leds = tuple(int(v) for v in duty_values); self._force_leds = True
            self._gen_leds += 1
        self.request_sync(board_idx)

    def set_fan_speed_command(self, percentage, board_idx):
        if self.chamber_number is None or self.chamber_number >= TEMP_CHAMBER_START:
            return
        with self.state_lock:
            if self.desired_fan != int(percentage):
                self.stall_count = 0
                self.readback_suspect = False
                self._mismatch_seen = None
            self.desired_fan = int(percentage); self._force_fan = True
            self._gen_fan += 1
        self.request_sync(board_idx)

    def clear_led_request(self):
        """Release an OFF override when there is no setting to restore on reconnect."""
        with self.state_lock:
            self.desired_leds = None
            self._force_leds = False
            self._gen_leds += 1  # a command being retried for the old request is not sent again

    def request_sync(self, board_idx=None):
        """Queue one SYNC unless one is already waiting (it will send the newest values)."""
        with self.state_lock:
            if not self.present or self._sync_queued: return
            self._sync_queued = True
        self.queue_command(self.CMD_SYNC, None, board_idx)

    def needs_sync(self):
        """True if the board has values it has not confirmed and nothing is on its way."""
        with self.state_lock:
            if self._sync_queued or self._sync_running: return False
            return any(getattr(self, f"desired_{k}") is not None and
                       (getattr(self, f"_force_{k}") or getattr(self, f"desired_{k}") != getattr(self, f"confirmed_{k}"))
                       for k in ("leds", "fan"))

    def cleanup(self):
        """Clean up resources: stop processor, close port."""
        # print(f"[{self.port}] Initiating cleanup...") # Less verbose
        self._stop_command_processor()
        with self.lock: self._disconnect()
        # print(f"[{self.port}] Cleanup complete.") # Less verbose


class LEDControlGUI:
    """Main GUI application - Optimized for performance."""

    def __init__(self, root):
        setup_logging()
        log.info(f"SpecAC-HT starting. Log file: {LOG_FILE}")
        self.root = root
        self.root.title("SpecAC-HT Control System")
        if os.environ.get(SIM_PORTS_ENV):
            self.root.title("SpecAC-HT Control System (Simulator)")
        self.root.geometry("1400x900")

        self.gui_queue = queue.Queue()
        self.queue_check_interval = TIMINGS['queue_check_interval']

        self.background_operations = {}

        self.status_var = tk.StringVar(value="Initializing...")
        self.alert_var = tk.StringVar(value="")  # problems that need a person; stays until clicked
        self.alerts = []

        # --- Initialize Core Data Structures ---
        self.boards = []
        self.board_frames = []
        self.led_entries = {}
        self.board_status_labels = {}   # board index -> status line inside the chamber panel
        self._init_status_state()
        self.chamber_to_board_idx = {}
        self.serial_to_board_idx = {}
        self.master_on = True
        # Fan state (one setting for all mapped chambers):
        #   fan_mode     None = this app has not set the fans, so it sends no fan commands
        #                (each board keeps its own saved speed); "on" or "off".
        #   fan_on_speed the speed used when fans are on: None or 1-100, never 0.
        # The speed box only edits; Apply Fans is the only action that reads it.
        self.fan_mode = None
        self.fan_on_speed = None
        self.fan_speed_var = tk.StringVar(value="")
        self.fan_button_var = tk.StringVar(value="Turn Fans ON")
        self.fan_state_var = tk.StringVar(value="")
        self.clock_ready = not needs_clock_check()
        self.wall_offset = time.time() - time.monotonic()
        self.resume_scheduler = False  # start the scheduler after the first scan (it was running when saved)
        self.chamber_settings = {}  # chamber number -> applied settings (see Chamber Settings Model)
        self.channel_time_entries = {}
        self.channel_schedule_vars = {}
        self.channel_schedule_frames = {}
        self.channel_en_buttons = {}
        self.scheduler_running = False
        self.adaptive_check_timer = None
        self.reconcile_timer = None
        self.last_schedule_state = {}
        self.scheduler_check_interval = TIMINGS['scheduler_default']
        self.status_update_batch = []
        self.status_update_timer = None
        self.chamber_mapping = {}
        self.reverse_chamber_mapping = {}
        self.current_page = 0
        # self.boards_per_page is now accessed via self.board_layout
        # --- End Core Data Structures ---

        # --- Caching and Setup ---
        self.cmd_messages = CMD_MESSAGES
        self.widget_sizes = WIDGET_SIZES
        self.board_layout = BOARD_LAYOUT
        self.boards_per_page = self.board_layout['boards_per_page'] # Assign derived value
        self.create_font_cache()
        self.create_color_cache() # Call before setup_styles
        self.setup_styles()
        self.load_chamber_mapping()
        self.setup_validation_commands()
        # --- End Caching and Setup ---

        # --- Initialize GUI ---
        self.create_gui()
        load_problem = self.load_saved_settings()
        if not os.environ.get(SIM_PORTS_ENV):
            self.initialize_port_cache()
        self.process_gui_queue() # Start queue processing
        self.reconcile_timer = self.root.after(TIMINGS['reconcile'], self.reconcile_boards)
        self.scan_boards() # Start initial scan
        self.set_status("Ready.")
        if load_problem: self.raise_alert(load_problem)
        if not self.clock_ready:
            self._show_alerts()
            self._watch_clock()

    def setup_styles(self):
        """Setup and cache TTK styles"""
        self.style = ttk.Style()
        try: self.style.theme_use('clam')
        except tk.TclError: log.warning("Warning: 'clam' theme not available, using default.")

        # Configure styles using cached fonts and colors
        # Check if attributes exist before using them
        if hasattr(self, 'cached_fonts'):
            self.style.configure('Header.TLabel', font=self.cached_fonts['header'])
            self.style.configure('Subheader.TLabel', font=self.cached_fonts['subheader'])
        else:
            log.error("Error: cached_fonts missing during setup_styles")
            self.style.configure('Header.TLabel', font=('Helvetica', 16, 'bold'))
            self.style.configure('Subheader.TLabel', font=('Helvetica', 12, 'bold'))

        if hasattr(self, 'cached_colors'):
            self.style.configure('Success.TLabel', foreground=self.cached_colors['success'])
            self.style.configure('Error.TLabel', foreground=self.cached_colors['error'])
            self.style.configure('Warning.TLabel', foreground=self.cached_colors['warning'])
            self.style.configure('ScheduleBase.TFrame', background=self.cached_colors['schedule_frame_bg'], borderwidth=1, relief="groove")
            self.style.configure('ActiveSchedule.TFrame', background=self.cached_colors['active_bg'])
            self.style.configure('InactiveSchedule.TFrame', background=self.cached_colors['inactive_bg'])
            self.style.configure('Pending.TCheckbutton', foreground=self.cached_colors['pending'])
        else:
            log.error("Error: cached_colors missing during setup_styles")

    def create_font_cache(self):
        """Create cached font configurations"""
        base_font = "Helvetica"
        self.cached_fonts = {
            'header': (base_font, 16, 'bold'), 'subheader': (base_font, 12, 'bold'),
            'subheader_small': (base_font, 10, 'bold'), 'normal': (base_font, 10, 'normal'),
            'small': (base_font, 8, 'normal'), 'monospace': ('Courier', 10, 'normal'),
            'button': (base_font, 10, 'normal'), 'status': (base_font, 9, 'normal'),
            'schedule_label': (base_font, 8, 'normal'), 'schedule_entry': (base_font, 8, 'normal')
        }

    def create_color_cache(self):
        """Cache colors for better performance"""
        self.cached_colors = UI_COLORS

    def setup_validation_commands(self):
        """Set up and cache validation commands"""
        vcmd_percentage = (self.root.register(self.validate_percentage), '%P')
        vcmd_time_hhmm = (self.root.register(self.validate_time_hhmm_format), '%P')
        self.validation_commands = {
            'percentage': vcmd_percentage,
            'time_hhmm': vcmd_time_hhmm
        }

    def initialize_port_cache(self):
        """Initialize the serial port cache"""
        global CACHED_PORT_INFO, BOARD_SERIAL_CACHE
        CACHED_PORT_INFO = {}
        BOARD_SERIAL_CACHE = {}
        try:
            for port_info in list_ports.comports():
                if port_info.vid == 0x2E8A and port_info.pid == 0x0005 and port_info.serial_number:
                    CACHED_PORT_INFO[port_info.device] = {
                        'serial_number': port_info.serial_number, 'description': port_info.description,
                        'hwid': port_info.hwid, 'device': port_info.device
                    }
                    BOARD_SERIAL_CACHE[port_info.serial_number] = port_info.device
        except Exception as e:
            self.set_status(f"Error initializing port cache: {e}", is_error=True)
            log.error(f"Error initializing port cache: {e}")

    def load_chamber_mapping(self):
        try:
            self.reverse_chamber_mapping = read_mapping(SERIAL_MAPPING_FILE)
        except (ValueError, OSError) as exc:
            self.reverse_chamber_mapping = {}
            self.raise_alert(f"Mapping invalid. All boards are read-only. Fix the mapping and restart. {exc}")
        self.chamber_mapping = {sn: n for n, sn in self.reverse_chamber_mapping.items()}

    def create_gui(self):
        """Create the main GUI layout"""
        main_frame = ttk.Frame(self.root, padding="10")
        main_frame.grid(column=0, row=0, sticky="nsew")
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)

        # --- Top Control Frame ---
        top_control_frame = ttk.Frame(main_frame)
        top_control_frame.grid(column=0, row=0, sticky="ew", pady=(0, 10))
        top_control_frame.columnconfigure(1, weight=1)
        # Left
        left_controls = ttk.Frame(top_control_frame)
        left_controls.grid(column=0, row=0, sticky="w")
        ttk.Label(left_controls, text="LED Control", font=self.cached_fonts['header']).pack(side=tk.LEFT, padx=(0, 20)) # Shorter title
        self.master_button_var = tk.StringVar(value="All Lights OFF")
        ttk.Button(left_controls,textvariable=self.master_button_var, command=self.toggle_all_lights, width=self.widget_sizes['button_width']).pack(side=tk.LEFT)
        # Middle
        middle_controls = ttk.Frame(top_control_frame)
        middle_controls.grid(column=1, row=0, sticky="ew")
        self.scheduler_button_var = tk.StringVar(value="Start Scheduler")
        ttk.Button(middle_controls, textvariable=self.scheduler_button_var, command=self.toggle_scheduler, width=self.widget_sizes['button_width']).pack(anchor=tk.CENTER)
        # Right
        right_controls = ttk.Frame(top_control_frame)
        right_controls.grid(column=2, row=0, sticky="e")
        ttk.Button(right_controls, text="Scan", command=self.scan_boards, width=8).pack(side=tk.LEFT, padx=5) # Shorter text
        ttk.Button(right_controls, text="Apply All", command=self.apply_all_settings, width=10).pack(side=tk.LEFT, padx=5) # Shorter text
        if not self.clock_ready:
            self.clock_button = ttk.Button(right_controls, text="Verify clock", command=self.verify_clock)
            self.clock_button.pack(side=tk.LEFT, padx=5)
        # Alerts: problems someone must look at. Unlike the status bar, they stay until clicked.
        self.alert_label = tk.Label(top_control_frame, textvariable=self.alert_var, fg=self.cached_colors['error'],
                                    font=self.cached_fonts['subheader_small'], anchor=tk.W, justify=tk.LEFT,
                                    wraplength=1300, cursor="hand2")
        self.alert_label.grid(column=0, row=1, columnspan=3, sticky="ew", pady=(4, 0))
        self.alert_label.bind("<Button-1>", lambda _e: self.clear_alerts())

        # --- Boards Display Area ---
        boards_area_frame = ttk.Frame(main_frame)
        boards_area_frame.grid(column=0, row=1, sticky="nsew")
        main_frame.rowconfigure(1, weight=1)
        main_frame.columnconfigure(0, weight=1)
        # Navigation
        nav_frame = ttk.Frame(boards_area_frame)
        nav_frame.pack(fill=tk.X, pady=5)
        nav_frame.columnconfigure(1, weight=1)
        self.prev_button = ttk.Button(nav_frame, text="◀ Prev", command=self.prev_page, width=10, state=tk.DISABLED)
        self.prev_button.grid(column=0, row=0, padx=10)
        self.page_label = ttk.Label(nav_frame, text="Chambers -", font=self.cached_fonts['subheader'], anchor=tk.CENTER)
        self.page_label.grid(column=1, row=0, sticky="ew")
        self.next_button = ttk.Button(nav_frame, text="Next ▶", command=self.next_page, width=10, state=tk.DISABLED)
        self.next_button.grid(column=2, row=0, padx=10)
        # Page Container
        self.page_container = ttk.Frame(boards_area_frame)
        self.page_container.pack(expand=True, fill=tk.BOTH, padx=5, pady=5)
        self.page_frames = {}

        # --- Fan Control Frame ---
        fan_frame = ttk.LabelFrame(main_frame, text="Fan Controls")
        fan_frame.grid(column=0, row=2, sticky="ew", pady=5, padx=10)
        # **FIXED: Use self.fan_button_var which is now initialized in __init__**
        ttk.Button(fan_frame, textvariable=self.fan_button_var, command=self.toggle_all_fans, width=self.widget_sizes['button_width']).grid(column=0, row=0, padx=10, pady=2)
        ttk.Label(fan_frame, text="Fan Speed:").grid(column=1, row=0, padx=(20, 5), pady=2)
        self.fan_speed_entry = ttk.Entry(fan_frame, width=self.widget_sizes['entry_width'], textvariable=self.fan_speed_var, validate='key', validatecommand=self.validation_commands['percentage'])
        self.fan_speed_entry.grid(column=2, row=0, padx=5, pady=2)
        self.fan_speed_var.trace_add("write", lambda *_: self.refresh_fan_entry_colour())
        ttk.Label(fan_frame, text="%").grid(column=3, row=0, padx=(0, 5), pady=2)
        ttk.Button(fan_frame, text="Apply Fans", command=self.apply_fan_settings, width=12).grid(column=4, row=0, padx=10, pady=2) # Shorter text
        ttk.Label(fan_frame, textvariable=self.fan_state_var).grid(column=5, row=0, padx=10, pady=2, sticky=tk.W)
        self.set_fan_state(None, None)

        # --- Bottom Frame (Import/Export) ---
        bottom_frame = ttk.Frame(main_frame)
        bottom_frame.grid(column=0, row=3, sticky="ew", pady=5, padx=10)
        bottom_frame.columnconfigure(0, weight=1)
        bottom_frame.columnconfigure(1, weight=1)
        ttk.Button(bottom_frame, text="Export", command=self.export_settings, width=10).grid(column=0, row=0, sticky="w", padx=5) # Shorter text
        ttk.Button(bottom_frame, text="Import", command=self.import_settings, width=10).grid(column=1, row=0, sticky="e", padx=5) # Shorter text

        # --- Status Bar ---
        self.status_bar_widget = ttk.Label(main_frame, textvariable=self.status_var, relief=tk.SUNKEN, anchor=tk.W, font=self.cached_fonts['status'])
        self.status_bar_widget.grid(column=0, row=4, sticky="ew")

        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)

    def on_closing(self):
        """Clean up resources and close the application"""
        # print("Closing application...") # Less verbose
        if messagebox.askokcancel("Quit", "Quit application? This stops schedules and device control."):
            # Cancel timers
            if self.adaptive_check_timer: self.root.after_cancel(self.adaptive_check_timer)
            if self.status_update_timer: self.root.after_cancel(self.status_update_timer)
            if self.reconcile_timer: self.root.after_cancel(self.reconcile_timer)
            self.adaptive_check_timer = None; self.status_update_timer = None; self.reconcile_timer = None
            self.scheduler_running = False
            # print("Timers cancelled, scheduler stopped.") # Less verbose

            # **MODIFIED: Remove commands that turn off devices**
            # print("Turning off all lights and fans...") # Removed
            # boards_to_turn_off = list(self.boards)
            # if boards_to_turn_off:
            #     for i, board in enumerate(boards_to_turn_off):
            #         board.queue_command(BoardConnection.CMD_SETALL, ZERO_DUTY_CYCLES, i) # Removed
            #         board.queue_command(BoardConnection.CMD_FAN_SET, 0, i) # Removed
            #     print("Waiting briefly for OFF commands...") # Removed
            #     time.sleep(0.8) # Reduced wait # Removed
            # else: print("No boards connected.") # Less verbose

            # Cleanup connections (This will stop command processors and close ports)
            boards_to_cleanup = list(self.boards) # Copy list
            log.info(f"Cleaning up {len(boards_to_cleanup)} board connections...")
            cleanup_threads = []
            for i, board in enumerate(boards_to_cleanup):
                thread = threading.Thread(target=board.cleanup, name=f"Cleanup-{board.port}")
                cleanup_threads.append(thread); thread.start()
            for thread in cleanup_threads:
                thread.join(timeout=2.5) # Reduced timeout
                if thread.is_alive(): log.warning(f"Warn: Cleanup thread {thread.name} timed out.")
            log.info("Board cleanup finished.")

            # print("Destroying root window...") # Less verbose
            self.root.destroy()
            log.info("Application closed.")
        # else: print("Quit cancelled.") # Less verbose

    def next_page(self):
        """Navigate to the next page of chambers"""
        num_boards_total = len(self.boards)
        if num_boards_total == 0: return
        num_pages = (num_boards_total + self.boards_per_page - 1) // self.boards_per_page
        if self.current_page < num_pages - 1:
            self.current_page += 1
            self.update_page_display()

    def prev_page(self):
        """Navigate to the previous page of chambers"""
        if self.current_page > 0:
            self.current_page -= 1
            self.update_page_display()

    def update_page_display(self):
        """Update the display to show the correct page of chambers"""
        num_boards_total = len(self.boards)
        num_pages = 0
        if num_boards_total > 0:
            num_pages = (num_boards_total + self.boards_per_page - 1) // self.boards_per_page

        if num_boards_total == 0 or num_pages == 0:
             self.page_label.config(text="No Boards Found")
             self.prev_button.config(state=tk.DISABLED)
             self.next_button.config(state=tk.DISABLED)
             if 0 in self.page_frames: self.page_frames[0].tkraise()
             return

        if not (0 <= self.current_page < num_pages): self.current_page = 0
        current_page_idx = self.current_page

        if current_page_idx in self.page_frames: self.page_frames[current_page_idx].tkraise()
        else: log.error(f"Error: Page frame {current_page_idx} not found.")

        start_board_idx = current_page_idx * self.boards_per_page
        end_board_idx = min(start_board_idx + self.boards_per_page, num_boards_total)
        try:
            if 0 <= start_board_idx < num_boards_total and 0 <= end_board_idx -1 < num_boards_total:
                 start_num = self.boards[start_board_idx].chamber_number or (start_board_idx + 1)
                 end_num = self.boards[end_board_idx - 1].chamber_number or end_board_idx
                 self.page_label.config(text=f"Chambers {start_num}-{end_num} (Page {current_page_idx + 1}/{num_pages})")
            else: self.page_label.config(text=f"Page {current_page_idx + 1}/{num_pages}")
        except IndexError: self.page_label.config(text=f"Page {current_page_idx + 1}/{num_pages}")

        self.prev_button.config(state=tk.NORMAL if current_page_idx > 0 else tk.DISABLED)
        self.next_button.config(state=tk.NORMAL if current_page_idx < num_pages - 1 else tk.DISABLED)

    def create_board_frames(self):
        """Create frames for each detected board, optimized."""
        # --- Clear existing elements ---
        for frame in self.board_frames:
            try: frame.destroy()
            except tk.TclError: pass
        self.board_frames = []
        self.led_entries.clear(); self.channel_time_entries.clear()
        self.board_status_labels.clear(); self.board_faults.clear()
        self.channel_schedule_vars.clear(); self.channel_schedule_frames.clear(); self.channel_en_buttons.clear()
        self.chamber_to_board_idx.clear(); self.serial_to_board_idx.clear()
        self.last_schedule_state.clear()  # chamber_settings is kept: it is keyed by chamber number

        if not self.boards:
            self.update_page_display(); return

        self.boards.sort(key=lambda b: b.chamber_number if b.chamber_number is not None else float('inf'))

        # --- Pre-cache values used in the loop ---
        if not hasattr(self, 'widget_sizes') or not hasattr(self, 'board_layout'):
             log.error("Error: widget_sizes or board_layout not initialized in create_board_frames!")
             self.widget_sizes = WIDGET_SIZES # Attempt fallback
             self.board_layout = BOARD_LAYOUT # Attempt fallback

        validate_percent_cmd = self.validation_commands['percentage']
        validate_time_cmd = self.validation_commands['time_hhmm']
        font_normal = self.cached_fonts['normal']
        font_small = self.cached_fonts['small']
        font_sched_label = self.cached_fonts['schedule_label']
        font_sched_entry = self.cached_fonts['schedule_entry']
        entry_width = self.widget_sizes['entry_width']
        time_entry_width = self.widget_sizes['time_entry_width']
        frame_pad = self.board_layout['frame_padding']
        pad = self.board_layout['padding']
        cols_per_page = self.board_layout['cols_per_page']
        boards_per_page = self.boards_per_page

        # --- Create Frames ---
        for i, board in enumerate(self.boards):
            chamber_num = board.chamber_number
            serial_num = board.serial_number
            if chamber_num is not None and chamber_num < TEMP_CHAMBER_START: self.chamber_to_board_idx[chamber_num] = i
            if serial_num is not None: self.serial_to_board_idx[serial_num] = i
            configured = chamber_num in self.chamber_settings
            shown = self.chamber_settings.get(chamber_num) or default_chamber_settings()  # what the screen starts with

            page_id = i // boards_per_page
            # Extra unmapped devices must not displace a missing chamber's panel.
            if page_id not in self.page_frames:
                page = ttk.Frame(self.page_container)
                page.place(x=0, y=0, relwidth=1, relheight=1)
                for c in range(cols_per_page): page.columnconfigure(c, weight=1, minsize=180)
                for r in range(self.board_layout['rows_per_page']): page.rowconfigure(r, weight=1, minsize=250)
                self.page_frames[page_id] = page

            page_frame = self.page_frames[page_id]
            row_in_page = (i % boards_per_page) // cols_per_page
            col_in_page = (i % boards_per_page) % cols_per_page

            board_frame = ttk.LabelFrame(page_frame, text=self.panel_title(board, i), padding=frame_pad)
            board_frame.grid(row=row_in_page, column=col_in_page, padx=pad, pady=pad, sticky="nsew")
            self.board_frames.append(board_frame)
            board_frame.columnconfigure(0, weight=1)

            # --- Create LED Controls ---
            for led_row, channel_name in enumerate(LED_CHANNEL_NAMES):
                channel_frame = ttk.Frame(board_frame, padding=(5, 1))
                channel_frame.grid(row=led_row, column=0, sticky="ew", pady=0)
                channel_frame.columnconfigure(4, weight=1) # Spacer

                # Widgets (using cached values)
                color_bg = LED_COLORS.get(channel_name, "#CCCCCC")
                tk.Frame(channel_frame, width=15, height=15, relief=tk.SUNKEN, borderwidth=1, bg=color_bg).grid(column=0, row=0, padx=(0, 5), sticky=tk.W)
                ttk.Label(channel_frame, text=f"{channel_name}:", width=8, anchor=tk.W).grid(column=1, row=0, sticky=tk.W)
                # Blank, not 0, for a chamber this app has no values for: its board keeps its own.
                value_var = tk.StringVar(value=str(shown["intensity"][channel_name]) if configured else "")
                entry = ttk.Entry(channel_frame, width=entry_width, textvariable=value_var, validate='key', validatecommand=validate_percent_cmd, font=font_normal)
                entry.grid(column=2, row=0, sticky=tk.W, padx=2)
                self.led_entries[(i, channel_name)] = entry
                value_var.trace_add("write", lambda *_, b=i, c=channel_name, v=value_var: self.refresh_edit_colours(b, c))  # v= keeps the variable alive
                ttk.Label(channel_frame, text="%", font=font_small).grid(column=3, row=0, sticky=tk.W, padx=(0, 10))

                # Schedule Section Widgets
                schedule_frame = ttk.Frame(channel_frame, style='ScheduleBase.TFrame')
                schedule_frame.grid(column=5, row=0, sticky=tk.E, padx=(5,0))
                self.channel_schedule_frames[(i, channel_name)] = schedule_frame

                ttk.Label(schedule_frame, text="On:", font=font_sched_label).grid(column=0, row=0, padx=(5, 2), pady=1, sticky=tk.W)
                on_time_var = tk.StringVar(value=shown["schedule"][channel_name]["on_time"].replace(":", ""))
                on_time_entry = ttk.Entry(schedule_frame, width=time_entry_width, textvariable=on_time_var, font=font_sched_entry, validate='key', validatecommand=validate_time_cmd)
                on_time_entry.grid(column=1, row=0, padx=(0, 5), pady=0)
                self.channel_time_entries[(i, channel_name, "on")] = on_time_entry
                on_time_var.trace_add("write", lambda *_, b=i, c=channel_name, v=on_time_var: self.refresh_edit_colours(b, c))

                ttk.Label(schedule_frame, text="Off:", font=font_sched_label).grid(column=0, row=1, padx=(5, 2), pady=1, sticky=tk.W)
                off_time_var = tk.StringVar(value=shown["schedule"][channel_name]["off_time"].replace(":", ""))
                off_time_entry = ttk.Entry(schedule_frame, width=time_entry_width, textvariable=off_time_var, font=font_sched_entry, validate='key', validatecommand=validate_time_cmd)
                off_time_entry.grid(column=1, row=1, padx=(0, 5), pady=0)
                self.channel_time_entries[(i, channel_name, "off")] = off_time_entry
                off_time_var.trace_add("write", lambda *_, b=i, c=channel_name, v=off_time_var: self.refresh_edit_colours(b, c))

                schedule_var = tk.BooleanVar(value=shown["schedule"][channel_name]["enabled"])
                schedule_check = ttk.Checkbutton(schedule_frame, text="En", variable=schedule_var, command=lambda b=i, c=channel_name: self.update_channel_schedule(b, c))
                schedule_check.grid(column=2, row=0, rowspan=2, padx=(0, 5), pady=0, sticky=tk.W)
                self.channel_en_buttons[(i, channel_name)] = schedule_check
                self.channel_schedule_vars[(i, channel_name)] = schedule_var
                schedule_var.trace_add("write", lambda *_, b=i, c=channel_name, v=schedule_var: self.refresh_edit_colours(b, c))

            # Apply Button
            apply_button = ttk.Button(board_frame, text="Apply", command=lambda b=i: self.apply_board_settings(b))
            apply_button.grid(row=NUM_LED_CHANNELS, column=0, pady=(8, 4), sticky="ew")

            if chamber_num >= TEMP_CHAMBER_START:
                apply_button.state(["disabled"])
                for channel in LED_CHANNEL_NAMES:
                    for control in (self.led_entries[i, channel], self.channel_en_buttons[i, channel],
                                    self.channel_time_entries[i, channel, "on"], self.channel_time_entries[i, channel, "off"]):
                        control.state(["disabled"])

            # Communication status line (updated as commands complete)
            status_label = ttk.Label(board_frame, text="", font=font_small, anchor=tk.W, wraplength=300)
            status_label.grid(row=NUM_LED_CHANNELS + 1, column=0, sticky="ew")
            self.board_status_labels[i] = status_label
            self.refresh_panel_status(i)

        # --- Finalize ---
        self.current_page = 0
        self.update_page_display()

    def panel_title(self, board, idx):
        if board.chamber_number is not None and board.chamber_number >= TEMP_CHAMBER_START:
            return f"Unmapped {board.chamber_number} · read-only"
        name = f"Chamber {board.chamber_number}" if board.chamber_number else f"Board {idx + 1}"
        if board.chamber_number not in self.chamber_settings: name += " (not set)"
        if self.panel_has_edits(idx): name += " · unapplied changes: press Apply"
        return name

    def refresh_panel_title(self, idx):
        try: self.board_frames[idx].config(text=self.panel_title(self.boards[idx], idx))
        except (IndexError, tk.TclError): pass

    def _record_off(self):
        try:
            record_dark_hold(SETTINGS_FILE)
        except OSError as error:
            log.error(f"Could not record the independent OFF marker: {error}")

    def _finish_off(self):
        if not getattr(self, "off_pending", False):
            return
        if self.hold_writer.is_alive():
            self.root.after(250, self._finish_off)
        elif self.save_settings():
            self.set_status(self.off_summary())

    def toggle_all_lights(self):
        """Toggle all lights on or off on all boards using master control."""
        if not self.boards: messagebox.showwarning("No Boards", "No boards available."); return
        if self.master_on:
            # Never refuse darkness because settings storage failed.
            self.master_on = False
            self.master_button_var.set("All Lights ON")
            # Revoke outstanding light requests before waiting on storage.
            for board in self.boards:
                if board.chamber_number < TEMP_CHAMBER_START:
                    board.clear_led_request()
            self.off_pending = True
            self.retry_hold = True
            # Usually the marker is durable before dispatch. Bound the wait so a
            # blocked filesystem cannot hold up sending zero duty to the boards.
            self.hold_writer = threading.Thread(target=self._record_off, daemon=True, name="OffMarker")
            try:
                self.hold_writer.start()
                self.hold_writer.join(timeout=0.1)
            except RuntimeError as error:
                log.error(f"Cannot start marker writer: {error}")
            self.restore_light_outputs()
            self._finish_off()
            return
        warning = self.release_warning(self.chamber_settings)
        if warning and not messagebox.askyesno("Release All Lights OFF?", warning):
            self.set_status("All Lights OFF kept.")
            return
        if not self.save_settings(master=True):
            return
        self.master_on = True
        self.master_button_var.set("All Lights OFF")
        self.restore_light_outputs()
        self.set_status("Released All Lights OFF for mapped chambers.")

    def release_warning(self, chambers):
        unset = [str(b.chamber_number) for b in self.boards
                 if b.chamber_number < TEMP_CHAMBER_START and b.chamber_number not in chambers]
        if not unset:
            return ""
        return (f"Chambers {', '.join(unset)} have no applied values. Those that received OFF "
                "will stay dark until you apply values. Offline boards may still have their own values. "
                "Release All Lights OFF now?")

    def restore_light_outputs(self):
        targets = []
        for i, board in enumerate(self.boards):
            if board.chamber_number >= TEMP_CHAMBER_START:
                continue
            if not self.master_on or board.chamber_number in self.chamber_settings:
                targets.append(i)
            else:
                board.clear_led_request()
        if targets:
            log.info(f"Sending saved settings to chambers {[self.boards[i].chamber_number for i in targets]}")
            self.apply_settings_to_multiple_boards(targets)
        if hasattr(self, "alert_var"):
            self._show_alerts()

    def off_summary(self):
        """An acknowledgement covers only the current request on a live connection."""
        total = acknowledged = 0
        missing, pending, excluded = [], [], []
        for board in self.boards:
            n = board.chamber_number
            if n is None or n >= TEMP_CHAMBER_START:
                excluded.append(str(board.serial_number))
                continue
            total += 1
            with board.state_lock:
                if not board.present:
                    missing.append(str(n))
                elif (board.is_connected and board.confirmed_leds == ZERO_DUTY_CYCLES
                      and board._ack_led_gen == board._gen_leds):
                    acknowledged += 1
                else:
                    pending.append(str(n))
        parts = [f"OFF requested. {acknowledged}/{total} mapped boards acknowledged."
                 if total else "OFF requested. No mapped boards available."]
        for label, values in (("Disconnected", missing), ("Unconfirmed", pending),
                              ("Unmapped, excluded", excluded)):
            if values:
                parts.append(label + ": " + ", ".join(values) + ".")
        return " ".join(parts + ["Verify darkness physically."])

    def _watch_clock(self):
        if self.clock_ready:
            offset = time.time() - time.monotonic()
            if abs(offset - self.wall_offset) > 5:
                log.warning("Clock changed. Scheduler running=%s", self.scheduler_running)
                if self.scheduler_running:
                    self._run_schedule_check()
            self.wall_offset = offset
            self.root.after(2000, self._watch_clock)
            return

        def check():
            ready = clock_synchronised()
            self.gui_queue.put(RunOnMain(lambda: self._clock_result(ready)))
        threading.Thread(target=check, name="ClockCheck", daemon=True).start()

    def verify_clock(self):
        """Manual approval lasts only for this application session."""
        if self.clock_ready:
            return
        offset = time.time() - time.monotonic()
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S") + time.strftime(" %Z %z")
        approved = messagebox.askyesno("Verify clock for this session",
            f"Pi local date and time: {stamp}\n\nCompare the date, time and zone with a trusted "
            "clock. Confirming applies pending scheduled lighting now, even if the scheduler "
            "is stopped. All Lights OFF still takes priority.\n\nIs this clock correct?",
            default="no")
        if approved and not self.clock_ready:
            if abs(time.time() - time.monotonic() - offset) > 5:
                self.raise_alert("Clock moved during verification. Check it again.")
                return
            log.warning("Clock verified manually for this session by uid=%s at %s",
                        getattr(os, "getuid", lambda: "unknown")(), stamp)
            self._accept_clock()

    def _accept_clock(self):
        self.clock_ready = True
        self.wall_offset = time.time() - time.monotonic()
        if hasattr(self, "clock_button"):
            self.clock_button.pack_forget()
        self._show_alerts()
        self._restore_timed_outputs()
        if self.scheduler_running:
            self._run_schedule_check()

    def _clock_result(self, ready):
        # A manual verification can complete while a system check is in flight.
        if not self.clock_ready:
            if ready:
                log.info("Clock synchronised. Evaluating scheduled chambers.")
                self._accept_clock()
            elif time.monotonic() - self.clock_wait_start >= 120 and not self.clock_overdue:
                self.clock_overdue = True
                log.error("Clock unverified for two minutes. Operator verification required.")
                self._show_alerts()
        self.root.after(2000 if self.clock_ready else 5000, self._watch_clock)

    def _restore_timed_outputs(self):
        if self.master_on:
            self.apply_settings_to_multiple_boards([
                i for i, b in enumerate(self.boards)
                if self.has_schedule(self.chamber_settings.get(b.chamber_number))])

    @staticmethod
    def has_schedule(cfg):
        return bool(cfg and any(row["enabled"] for row in cfg["schedule"].values()))

    def toggle_scheduler(self, persist=True):
        """An explicit restart re-evaluates enabled channels, even after a long stop."""
        if persist and not self.save_settings(running=not self.scheduler_running):
            return
        self.scheduler_running = not self.scheduler_running
        if self.scheduler_running:
            self.last_schedule_state.clear()
            self.scheduler_button_var.set("Stop Scheduler")
            self.set_status(self.cmd_messages['scheduler_start'])
            log.info("Scheduler started.")
            self.schedule_check()
        else:
            self.scheduler_button_var.set("Start Scheduler")
            self.set_status(self.cmd_messages['scheduler_stop'])
            if self.adaptive_check_timer:
                self.root.after_cancel(self.adaptive_check_timer)
            self.adaptive_check_timer = None
            log.info("Scheduler stopped.")
            for frame in getattr(self, "channel_schedule_frames", {}).values():
                frame.config(style="ScheduleBase.TFrame")

    def start_scheduler(self):
        """Start the scheduler if not already running."""
        if not self.scheduler_running: self.toggle_scheduler()

    def schedule_check(self):
        """Periodic scheduler check (runs on the main thread)."""
        if self.adaptive_check_timer: self.root.after_cancel(self.adaptive_check_timer)
        self.adaptive_check_timer = None
        if not self.scheduler_running: return
        self._run_schedule_check()
        next_delay = max(50, self.scheduler_check_interval)
        self.adaptive_check_timer = self.root.after(next_delay, self.schedule_check)

    def _run_schedule_check(self):
        """Check every enabled channel schedule and re-apply boards whose state changed.
        At most 16 boards x 6 channels, so it is cheap enough for the main thread."""
        if not getattr(self, "clock_ready", True):
            return
        current_dt = datetime.now()
        current_time_hhmm = current_dt.strftime("%H:%M")
        min_diff = float('inf')
        boards_to_update = set()
        for board_idx, board in enumerate(self.boards):
            settings = self.chamber_settings.get(board.chamber_number)
            if not settings: continue
            for cn, sched_info in settings["schedule"].items():
                if not sched_info.get("enabled"): continue
                on_t = sched_info.get("on_time", ""); off_t = sched_info.get("off_time", "")
                if not self.validate_internal_time_format(on_t) or not self.validate_internal_time_format(off_t): continue
                try:
                    on_h, on_m = map(int, on_t.split(':')); off_h, off_m = map(int, off_t.split(':'))
                    curr_m = current_dt.hour * 60 + current_dt.minute
                    on_mins = on_h * 60 + on_m; off_mins = off_h * 60 + off_m
                    diff_on = (on_mins - curr_m + 1440) % 1440; diff_off = (off_mins - curr_m + 1440) % 1440
                    min_diff = min(min_diff, diff_on, diff_off)
                    active = self.is_time_between(current_time_hhmm, on_t, off_t)
                    cache_key = (board_idx, cn)
                    prev_active = self.last_schedule_state.get(cache_key, {}).get("active")
                    if prev_active is None or prev_active != active:
                        self.last_schedule_state[cache_key] = {"active": active, "last_check": current_dt}
                        self._shade_schedule(board_idx, cn, active)
                        boards_to_update.add(board_idx)
                except Exception as e: log.error(f"Err schedule {board_idx}-{cn}: {e}")
        if boards_to_update: self.apply_settings_to_multiple_boards(sorted(boards_to_update), automatic=True)
        self.scheduler_check_interval = self.calculate_adaptive_interval(min_diff)

    def calculate_adaptive_interval(self, min_time_diff_minutes):
        """Calculate adaptive timer interval."""
        if min_time_diff_minutes == float('inf'): return TIMINGS['scheduler_relaxed'] * 2
        if min_time_diff_minutes <= 1: return TIMINGS['scheduler_urgent']
        if min_time_diff_minutes <= 5: return TIMINGS['scheduler_normal'] // 2
        if min_time_diff_minutes <= 15: return TIMINGS['scheduler_normal']
        return TIMINGS['scheduler_relaxed']

    def scan_boards(self):
        """Detect and initialize connections to boards."""
        if self.background_operations.get('scan'): return # Scan already running
        # print("Starting board scan...") # Less verbose
        self.set_status(self.cmd_messages['scan_start'])
        self.background_operations['scan'] = True
        boards_to_disconnect = self.boards
        self.boards = []
        self._show_alerts()
        for number in [c for c in self.chamber_settings if c >= TEMP_CHAMBER_START]:
            del self.chamber_settings[number]  # temporary IDs may go to a different board next scan
        self._clear_gui_elements()
        threading.Thread(target=self._disconnect_all_boards_async,
                         args=(boards_to_disconnect,), daemon=True).start()

    def _disconnect_all_boards_async(self, boards_to_disconnect):
        """Helper to disconnect all current boards."""
        # print("Disconnecting existing boards...") # Less verbose
        threads = [threading.Thread(target=b.cleanup, name=f"Disc-{b.port}") for b in boards_to_disconnect]
        for t in threads: t.start()
        for t in threads: t.join()  # Release the old ports before rediscovering them.
        self.gui_queue.put(RunOnMain(self._start_scan_worker))

    def _clear_gui_elements(self):
        """Clears GUI elements related to boards."""
        for frame in self.board_frames:
            try: frame.destroy()
            except tk.TclError: pass
        self.board_frames = []; self.led_entries.clear(); self.channel_time_entries.clear()
        self.board_status_labels.clear(); self.board_faults.clear()
        self.channel_schedule_vars.clear(); self.channel_schedule_frames.clear(); self.channel_en_buttons.clear()
        self.chamber_to_board_idx.clear(); self.serial_to_board_idx.clear()
        self.last_schedule_state.clear()
        self.update_page_display()

    def _start_scan_worker(self):
        """Starts the background thread for scanning boards."""
        threading.Thread(target=self._scan_boards_worker, daemon=True, name="BoardScan").start()

    def _scan_boards_worker(self):
        """Background worker thread for scanning boards."""
        boards_created = []; error_msg = None
        try:
            detected_info = self.detect_xiao_boards()
            if detected_info:
                for port, sn, cn in detected_info:
                    if sn: boards_created.append(BoardConnection(port, sn, self.gui_queue, cn))
            self.gui_queue.put(BoardsDetected(boards_created))
        except Exception as e:
            error_msg = f"Error during board scan: {e}"; log.error(f"Scan Worker Error: {error_msg}")
            self.gui_queue.put(BoardsDetected([], error=error_msg))

    def detect_xiao_boards(self):
        """Detect connected XIAO boards and assign chamber numbers."""
        results = []
        try: board_ports = self._operating_ports()
        except ValueError as e:
            raise ValueError(f"Cannot identify boards safely: {e}") from e
        except Exception as e:
            log.error(f"Error listing ports: {e}")
            self.gui_queue.put(StatusUpdate(f"Error listing ports: {e}", True))
            board_ports = []
        # Give missing boards the same settings, schedule and retry path as live boards.
        detected = {sn for _, sn in board_ports}
        results.extend([None, sn, cn] for sn, cn in self.chamber_mapping.items() if sn not in detected)
        temp_ids = set(); existing_chambers = set(self.chamber_mapping.values())
        for port, sn in board_ports:
            cn = self.chamber_mapping.get(sn)
            if cn is None:
                warn_msg = f"Warn: Board S/N {sn} ({port}) not mapped."
                temp_id = 1000
                while temp_id in temp_ids or temp_id in existing_chambers: temp_id += 1
                cn = temp_id; temp_ids.add(cn)
                warn_msg += f" Assigned Temp ID {cn}"
                self.gui_queue.put(StatusUpdate(warn_msg, True))
            results.append([port, sn, cn])
        return results

    def validate_percentage(self, P):
        """Validation command for percentage entries (0-100)."""
        if P == "": return True
        try:
            if 0 <= int(P) <= 100: return True
        except ValueError: pass
        self.root.bell(); return False

    def validate_time_hhmm_format(self, P):
        """Validation command for HHMM time entries."""
        if P == "": return True
        if len(P) <= 4 and bool(TIME_PATTERN.match(P.ljust(4, '0'))):
             if len(P) == 4: return bool(TIME_PATTERN.match(P))
             return True # Allow partial
        self.root.bell(); return False

    def validate_internal_time_format(self, time_str_hhmm):
        """Validate internal HH:MM time format."""
        return valid_hhmm(time_str_hhmm)

    def apply_all_settings(self):
        """Apply All button: check every chamber's screen values first; only if all of
        them are valid, commit them all, save once and send. One invalid panel means
        nothing is applied anywhere (a partly changed treatment is never what was
        meant). A chamber that is not set and still blank on screen stays not set:
        nothing is sent to it (unless All Lights OFF holds every chamber dark).
        Boards are sent their values one after another, not at the same instant."""
        if not self.boards: messagebox.showwarning("No Boards", "No boards available."); return
        ready, problems, not_set = [], [], []
        for i, board in enumerate(self.boards):
            if board.chamber_number >= TEMP_CHAMBER_START:
                continue
            outcome, message, cfg = self.read_panel(i)
            if outcome == "ok": ready.append((i, cfg))
            elif outcome == "error": problems.append(message)
            else: not_set.append(str(board.chamber_number or i + 1))
        if problems:
            log.warning("Apply All refused, nothing applied: " + "; ".join(problems))
            self.set_status("Nothing applied: fix the chambers listed, then Apply All again.", True)
            messagebox.showerror("Nothing applied",
                                 "\n".join(problems) + "\n\nTimes must be four digits (HHMM). Nothing was "
                                 "applied, saved or sent to any chamber.")
            return
        candidate = dict(self.chamber_settings)
        candidate.update((self.boards[i].chamber_number, cfg) for i, cfg in ready)
        if not self.save_settings(chambers=candidate):
            return
        for i, cfg in ready:
            self.commit_panel(i, cfg)
            self.boards[i].reset_readback_watch()
        self.restore_light_outputs()
        if not_set:
            log.info(f"Apply All left chambers {', '.join(not_set)} alone: not set")
            self.set_status(f"Applied. Not set, left alone: chambers {', '.join(not_set)}")

    def apply_settings_to_multiple_boards(self, board_indices, *, automatic=False):
        """Send each board what its applied settings call for right now (schedules and
        the master switch included). Never reads the screen. Serial I/O runs on each
        board's own thread."""
        now = datetime.now()
        current_time = now.strftime("%H:%M")
        for idx in board_indices:
            if not 0 <= idx < len(self.boards):
                continue
            board = self.boards[idx]
            cfg = self.chamber_settings.get(board.chamber_number)
            if board.chamber_number >= TEMP_CHAMBER_START:
                continue
            if self.master_on and not getattr(self, "clock_ready", True) and self.has_schedule(cfg):
                board.clear_led_request()
                self._show_alerts()
                self.refresh_panel_status(idx)
                continue
            if cfg:
                self._record_windows(idx, cfg, now)
            duties = compute_duties(cfg, current_time, self.master_on)
            if automatic:
                with board.state_lock:
                    if (board.is_connected and board.desired_leds == tuple(duties)
                            and board.confirmed_leds == tuple(duties) and not board._force_leds):
                        continue
            board.send_led_command(duties, idx)
        if not getattr(self, "clock_ready", True):
            self._show_alerts()

    def apply_board_settings(self, board_idx):
        """Apply button: commit this chamber's screen values, then send them."""
        if board_idx >= len(self.boards): messagebox.showerror("Error", f"Invalid board index: {board_idx}"); return
        outcome, problem, cfg = self.read_panel(board_idx)
        if outcome == "not set":
            messagebox.showerror("Cannot apply", problem); return
        if outcome == "error":
            messagebox.showerror("Cannot apply", problem + "\n\nTimes must be four digits (HHMM). Nothing was sent.")
            return
        chamber = self.boards[board_idx].chamber_number or (board_idx + 1)
        if not self.save_settings(chambers={**self.chamber_settings, chamber: cfg}):
            return
        self.commit_panel(board_idx, cfg)
        self.boards[board_idx].reset_readback_watch()
        self.set_status(f"Applying settings to Chamber {chamber}...")
        self.apply_settings_to_multiple_boards([board_idx])

    def commit_screen_to_settings(self, board_idx):
        """Copy one chamber's intensities, schedule times and En boxes from the screen
        into its applied settings. Returns (outcome, message): ("ok", None),
        ("not set", text) for a chamber with no settings whose intensities are all
        blank (it stays not set), or ("error", text). On "not set" or "error" nothing
        is changed. A blank intensity is never read as 0."""
        outcome, message, cfg = self.read_panel(board_idx)
        if outcome == "ok":
            self.commit_panel(board_idx, cfg)
        return outcome, message

    def commit_panel(self, board_idx, cfg):
        self.chamber_settings[self.boards[board_idx].chamber_number] = cfg
        for channel in LED_CHANNEL_NAMES:
            self.refresh_edit_colours(board_idx, channel)
        self.refresh_panel_title(board_idx)

    def _shade_schedule(self, idx, channel, active):
        frame = getattr(self, "channel_schedule_frames", {}).get((idx, channel))
        if frame is not None:
            style = "ScheduleBase" if active is None else ("ActiveSchedule" if active else "InactiveSchedule")
            frame.config(style=style + ".TFrame")

    def _record_windows(self, idx, cfg, now):
        """Cache and shade from the same instant used to compute the command."""
        for channel, row in cfg["schedule"].items():
            active = None
            if row["enabled"] and getattr(self, "scheduler_running", False) and getattr(self, "clock_ready", True):
                active = time_in_window(now.strftime("%H:%M"), row["on_time"], row["off_time"])
                self.last_schedule_state[idx, channel] = {"active": active, "last_check": now}
            else:
                self.last_schedule_state.pop((idx, channel), None)
            self._shade_schedule(idx, channel, active)

    def read_panel(self, board_idx):
        """Check one panel without changing anything. Returns (outcome, message, settings)
        with outcome "ok", "not set" or "error" as for commit_screen_to_settings."""
        chamber = self.boards[board_idx].chamber_number
        if chamber >= TEMP_CHAMBER_START:
            return "error", "Unmapped board is read-only", None
        configured = chamber in self.chamber_settings
        intensity, schedule, problems, blank = {}, {}, [], []
        for channel in LED_CHANNEL_NAMES:
            entry = self.led_entries.get((board_idx, channel))
            on_entry = self.channel_time_entries.get((board_idx, channel, "on"))
            off_entry = self.channel_time_entries.get((board_idx, channel, "off"))
            enabled_var = self.channel_schedule_vars.get((board_idx, channel))
            if not (entry and on_entry and off_entry and enabled_var):
                return "error", f"Chamber {chamber}: its controls are not on screen", None
            text = entry.get().strip()
            if text == "":
                blank.append(channel)
            else:
                try: percent = int(text)
                except ValueError: percent = -1
                if not 0 <= percent <= 100:
                    problems.append(f"{channel} intensity '{text}'")
                intensity[channel] = percent
            on_text, off_text = on_entry.get().strip(), off_entry.get().strip()
            if not (TIME_PATTERN.match(on_text) and TIME_PATTERN.match(off_text)):
                problems.append(f"{channel} times '{on_text}'-'{off_text}'")
                continue
            schedule[channel] = {"on_time": f"{on_text[:2]}:{on_text[2:]}", "off_time": f"{off_text[:2]}:{off_text[2:]}",
                                 "enabled": bool(enabled_var.get())}
        if not configured and len(blank) == NUM_LED_CHANNELS:
            return "not set", (f"Chamber {chamber} has no values yet, so its board keeps its own. "
                               "Enter all six intensities (0 for off), then Apply."), None
        if blank:
            problems.append("no value for " + ", ".join(blank))
        if problems:
            return "error", f"Chamber {chamber}: invalid " + ", ".join(problems), None
        return "ok", None, {"intensity": intensity, "schedule": schedule}

    def channel_edits(self, board_idx, channel):
        """(intensity edited, schedule edited) for one channel: the screen differs from the
        applied settings. For a chamber that is not set, anything typed or ticked is an edit."""
        configured = self.boards[board_idx].chamber_number in self.chamber_settings
        settings = self.chamber_settings.get(self.boards[board_idx].chamber_number) or default_chamber_settings()
        entry = self.led_entries.get((board_idx, channel))
        on_entry = self.channel_time_entries.get((board_idx, channel, "on"))
        off_entry = self.channel_time_entries.get((board_idx, channel, "off"))
        enabled_var = self.channel_schedule_vars.get((board_idx, channel))
        intensity_edited = schedule_edited = False
        if entry:
            text = entry.get().strip()
            if not configured:
                intensity_edited = text != ""
            else:
                try: intensity_edited = int(text) != settings["intensity"][channel]
                except ValueError: intensity_edited = True
        if on_entry and off_entry and enabled_var:
            applied = settings["schedule"][channel]
            screen = (on_entry.get().strip(), off_entry.get().strip(), bool(enabled_var.get()))
            schedule_edited = screen != (applied["on_time"].replace(":", ""), applied["off_time"].replace(":", ""),
                                         bool(applied["enabled"]))
            if not configured:
                schedule_edited = schedule_edited and (screen[2] or intensity_edited)
        return intensity_edited, schedule_edited

    def panel_has_edits(self, board_idx):
        try:
            return any(any(self.channel_edits(board_idx, c)) for c in LED_CHANNEL_NAMES)
        except tk.TclError:
            return False

    def refresh_edit_colours(self, board_idx, channel):
        """Colour one channel's entries and its En box: red for an invalid time, the
        pending colour for an edit that is not applied yet, normal otherwise."""
        if not 0 <= board_idx < len(self.boards): return
        normal, pending, error = self.cached_colors['normal'], self.cached_colors['pending'], self.cached_colors['error']
        try:
            intensity_edited, schedule_edited = self.channel_edits(board_idx, channel)
            entry = self.led_entries.get((board_idx, channel))
            if entry and entry.winfo_exists():
                entry.config(foreground=pending if intensity_edited else normal)
            for side in ("on", "off"):
                widget = self.channel_time_entries.get((board_idx, channel, side))
                if widget and widget.winfo_exists():
                    text = widget.get().strip()
                    widget.config(foreground=error if not TIME_PATTERN.match(text) else (pending if schedule_edited else normal))
            button = getattr(self, "channel_en_buttons", {}).get((board_idx, channel))
            if button is not None:
                button.configure(style="Pending.TCheckbutton" if schedule_edited else "TCheckbutton")
        except tk.TclError: pass  # widget destroyed
        self.refresh_panel_title(board_idx)

    # --- Fans ---
    @property
    def fans_on(self):
        return self.fan_mode == "on"

    def fan_targets(self):
        """Fan commands go to mapped chambers only: an unmapped board's chamber and wiring are unknown."""
        return [(i, b) for i, b in enumerate(self.boards)
                if b.chamber_number is not None and b.chamber_number < TEMP_CHAMBER_START]

    def set_fan_state(self, mode, on_speed):
        """Change the fan setting and what the fan controls show. Sends nothing."""
        if mode not in (None, "on", "off") or (on_speed is not None and not 1 <= on_speed <= 100) \
                or (mode == "on" and on_speed is None):
            raise ValueError(f"invalid fan state {mode!r} {on_speed!r}")
        self.fan_mode, self.fan_on_speed = mode, on_speed
        self.fan_button_var.set("Turn Fans OFF" if mode == "on" else "Turn Fans ON")
        self.fan_speed_var.set("" if on_speed is None else str(on_speed))
        if mode is None:
            text = "Fans: not set by this app (each board keeps its own speed)"
        elif mode == "on":
            text = f"Fans: ON at {on_speed}%"
        else:
            text = "Fans: OFF" + (f" ({on_speed}% when turned on)" if on_speed else "")
        if on_speed is not None and on_speed < FAN_START_MIN:
            text += f". Below {FAN_START_MIN}% a stopped fan may not start"
        self.fan_state_var.set(text)
        self.refresh_fan_entry_colour()

    def refresh_fan_entry_colour(self):
        """Pending colour while the speed box differs from the applied speed."""
        entry = getattr(self, "fan_speed_entry", None)
        if entry is None: return
        applied = "" if self.fan_on_speed is None else str(self.fan_on_speed)
        changed = self.fan_speed_var.get().strip() != applied
        try: entry.config(foreground=self.cached_colors['pending' if changed else 'normal'])
        except tk.TclError: pass

    def fan_document(self):
        """The fan setting as saved and exported, or None while the app has not set the fans."""
        if self.fan_mode is None: return None
        return {"enabled": self.fan_mode == "on", "speed": self.fan_on_speed or 0}

    def adopt_fan_document(self, fan):
        """Take over a validated fan setting from saved settings or an import. "Off at 0%"
        keeps the speed already remembered for Turn Fans ON."""
        if fan is None: return
        if fan["enabled"]: self.set_fan_state("on", fan["speed"])
        else: self.set_fan_state("off", fan["speed"] or self.fan_on_speed)

    def restore_fan_outputs(self):
        """Send every mapped chamber the fan setting. Nothing while the app has not set the fans."""
        if self.fan_mode is None: return
        speed = self.fan_on_speed if self.fan_mode == "on" else 0
        for i, board in self.fan_targets():
            board.set_fan_speed_command(speed, i)

    def toggle_all_fans(self):
        """Turn Fans ON uses the applied speed (never the unapplied speed box); OFF keeps it."""
        if not self.boards: messagebox.showwarning("No Boards", "No boards available."); return
        typed = self.fan_speed_var.get().strip()
        unapplied = typed and typed != ("" if self.fan_on_speed is None else str(self.fan_on_speed))
        if self.fan_mode == "on":
            if not self.save_settings(fan={"enabled": False, "speed": self.fan_on_speed}):
                return
            self.set_fan_state("off", self.fan_on_speed)
            self.set_status("Turning fans OFF...")
        else:
            if self.fan_on_speed is None:
                messagebox.showwarning("No fan speed", "No fan speed has been applied yet.\n\n"
                                       "Enter a speed and press Apply Fans.")
                return
            if not self.save_settings(fan={"enabled": True, "speed": self.fan_on_speed}):
                return
            self.set_fan_state("on", self.fan_on_speed)
            msg = f"Turning fans ON at {self.fan_on_speed}%..."
            if unapplied:
                msg += f" The unapplied {typed}% was not used; press Apply Fans to use it."
            self.set_status(msg)
        if unapplied:  # leave the operator's edit in the box (pending colour), as the message says
            self.fan_speed_var.set(typed)
            self.refresh_fan_entry_colour()
        log.info(f"Fans {'ON at ' + str(self.fan_on_speed) + '%' if self.fans_on else 'OFF'} (button)")
        self.restore_fan_outputs()

    def apply_fan_settings(self):
        """Apply Fans: the speed box becomes the fan setting. 0 turns the fans off and keeps
        the remembered speed. Below FAN_START_MIN asks first."""
        if not self.boards: messagebox.showwarning("No Boards", "No boards available."); return
        try:
            speed = int(self.fan_speed_var.get().strip())
            if not (0 <= speed <= 100): raise ValueError
        except ValueError:
            messagebox.showerror("Invalid Speed", "Enter a fan speed from 0 to 100 (0 turns the fans off)."); return
        if speed == 0:
            if not self.save_settings(fan={"enabled": False, "speed": self.fan_on_speed or 0}):
                return
            self.set_fan_state("off", self.fan_on_speed)
            self.set_status("Setting all fans OFF...")
        else:
            if speed < FAN_START_MIN:
                answer = messagebox.askyesnocancel(
                    "Low fan speed",
                    f"Below {FAN_START_MIN}% a stopped fan may not start (Delta datasheet), and would then "
                    f"give no airflow.\n\nYes: use {FAN_START_MIN}%\nNo: keep {speed}%\nCancel: change nothing")
                if answer is None: self.set_status("Fan change cancelled."); return
                if answer: speed = FAN_START_MIN
                else: log.warning(f"Fan speed {speed}% applied below the {FAN_START_MIN}% start threshold")
            if not self.save_settings(fan={"enabled": True, "speed": speed}):
                return
            self.set_fan_state("on", speed)
            self.set_status(f"Setting all fans to {speed}%...")
        log.info(f"Fans {'ON at ' + str(speed) + '%' if speed else 'OFF'} (Apply Fans)")
        self.restore_fan_outputs()

    def export_settings(self):
        """Export current settings to a JSON file"""
        if not self.boards: messagebox.showwarning("No Boards", "No boards to export."); return
        f_path = filedialog.asksaveasfilename(initialdir=DEFAULT_DOCUMENTS_PATH, defaultextension=".json", filetypes=[("JSON files", "*.json")], title="Save Settings")
        if not f_path: self.set_status("Export cancelled."); return
        destination = os.path.realpath(f_path)
        live = os.path.realpath(SETTINGS_FILE)
        if destination == live or destination.startswith(live + "."):
            messagebox.showerror("Export", "Choose a backup file outside the live settings files.")
            return
        self.set_status(self.cmd_messages['export_start'])
        settings = self.settings_snapshot()
        threading.Thread(target=self._export_settings_worker, args=(f_path, settings), daemon=True).start()

    def _export_settings_worker(self, file_path, settings_data):
        """Background worker for saving exported settings."""
        error = None
        try:
            os.makedirs(os.path.dirname(file_path), exist_ok=True)
            with open(file_path, 'w') as f: json.dump(settings_data, f, indent=4, sort_keys=True)
        except Exception as e: error = f"Error writing file: {e}"
        if error: log.error(f"Export error: {error}"); self.gui_queue.put(FileOperationComplete('export', False, error))
        else: self.gui_queue.put(FileOperationComplete('export', True, file_path))

    def import_settings(self):
        """Import settings from a JSON file"""
        f_path = filedialog.askopenfilename(initialdir=DEFAULT_DOCUMENTS_PATH, filetypes=[("JSON files", "*.json")], title="Import Settings")
        if not f_path: self.set_status("Import cancelled."); return
        self.set_status(self.cmd_messages['import_start'])
        threading.Thread(target=self._import_settings_reader_worker, args=(f_path,), daemon=True).start()

    def _import_settings_reader_worker(self, file_path):
         """Background worker for reading the import file."""
         settings = None; error = None
         try:
             with open(file_path, 'r', encoding='utf-8') as f: settings = read_settings_text(f.read())
             if not isinstance(settings, dict): raise ValueError("Invalid format")
         except FileNotFoundError: error = f"File not found: {os.path.basename(file_path)}"
         except json.JSONDecodeError as e: error = f"Invalid JSON: {e}"
         except Exception as e: error = f"Error reading file: {e}"
         if error: log.error(f"Import error: {error}"); self.gui_queue.put(FileOperationComplete('import', False, error))
         else: self.gui_queue.put(RunOnMain(lambda d=settings, p=file_path: self._apply_imported_settings_to_ui(d, p)))

    def _apply_imported_settings_to_ui(self, imported_settings, file_path):
        """Confirm a validated snapshot before changing any widgets or applied state."""
        if not self.boards:
            self.gui_queue.put(FileOperationComplete('import', False, "No boards."))
            return
        try:
            settings = parse_import_document(imported_settings, self.chamber_to_board_idx)
        except ValueError as e:
            self.gui_queue.put(FileOperationComplete('import', False, str(e)))
            return
        if settings.get("legacy"):
            self._load_legacy_export(settings, file_path)
            return
        chambers = settings["chambers"]
        master = settings["master_on"]
        running = settings["scheduler_running"]
        fan = settings["fan"]
        summary = [f"Import {os.path.basename(file_path)}?"]
        if chambers:
            summary.append("Replace LED settings and schedules for chambers " +
                           ", ".join(map(str, sorted(chambers))) + ".")
        if master is not None:
            summary.append("All lights override: " + ("released" if master else "OFF"))
        if running is not None:
            summary.append("Scheduler: " + ("running" if running else "stopped"))
        if fan is not None:
            if fan["enabled"]:
                line = f"All mapped fans: ON at {fan['speed']}%"
                if fan["speed"] < FAN_START_MIN: line += f" (below {FAN_START_MIN}%: a stopped fan may not start)"
            else:
                line = "All mapped fans: OFF" + (f" ({fan['speed']}% kept for Turn Fans ON)" if fan["speed"] else "")
            summary.append(line)
        candidate = {**self.chamber_settings, **chambers}
        if master and not self.master_on:
            warning = self.release_warning(candidate)
            if warning:
                summary.append(warning)
        summary.append("Send to boards now?")
        if not messagebox.askyesno("Send Imported Settings", "\n".join(summary)):
            self.set_status("Import cancelled.")
            return

        if fan is not None and not fan["enabled"] and not fan["speed"] and self.fan_on_speed:
            fan = dict(fan, speed=self.fan_on_speed)
        if not self.save_settings(chambers=candidate, master=master, running=running, fan=fan):
            return
        self.keep_import_copy(file_path)
        starting = running and not self.scheduler_running
        if starting:
            self.last_schedule_state.clear()
            self.scheduler_running = True
            self.scheduler_button_var.set("Stop Scheduler")
        elif running is False and self.scheduler_running:
            self.toggle_scheduler(persist=False)
        self.chamber_settings.update(chambers)
        for number, cfg in chambers.items():
            idx = self.chamber_to_board_idx[number]
            self.fill_panel(idx, cfg)
            for channel in LED_CHANNEL_NAMES:
                self.last_schedule_state.pop((idx, channel), None)
                self.channel_schedule_frames[idx, channel].config(style="ScheduleBase.TFrame")

        if master is not None and master != self.master_on:
            self.master_on = master
            self.master_button_var.set("All Lights OFF" if master else "All Lights ON")
            self.restore_light_outputs()
        else:
            self.apply_settings_to_multiple_boards([self.chamber_to_board_idx[n] for n in chambers])
        if fan is not None:
            self.adopt_fan_document(fan)
            self.restore_fan_outputs()
        self.set_status(f"Imported {os.path.basename(file_path)}.")
        if starting:
            self.schedule_check()
            log.info("Scheduler started.")

    def raise_alert(self, text):
        """Show a problem that needs a person until someone clicks it away. Logged once."""
        if text in self.alerts: return
        log.error(f"ALERT: {text}")
        self.alerts.append(text)
        self._show_alerts()

    def clear_alerts(self):
        if self.alerts: log.info(f"Alerts dismissed by the operator: {len(self.alerts)}")
        self.alerts = [a for a in self.alerts if a == getattr(self, "save_warning", None)]
        self._show_alerts()

    def _show_alerts(self):
        notices = []
        if getattr(self, "hold_writer", None) and self.hold_writer.is_alive():
            notices.append("OFF save pending. Restart could restore light. Do not restart.")
        if getattr(self, "durability_warning", False):
            notices.append("Settings replaced. Power-loss recovery uncertain. Check storage and save again.")
        if getattr(self, "usb_warning", ""):
            notices.append(self.usb_warning)
        if not getattr(self, "master_on", True):
            notices.append(self.off_summary())
        if getattr(self, "marker_pending", False):
            notices.append("Settings saved. OFF marker cleanup failed. Release blocked until cleared.")
        if not getattr(self, "clock_ready", True):
            held = [str(n) for n, cfg in sorted(self.chamber_settings.items())
                    if self.master_on and self.has_schedule(cfg)]
            extra = " Check time service or verify manually now." if self.clock_overdue else ""
            waiting = " Previous light may persist in chambers " + ", ".join(held) + "." if held else ""
            notices.append("Clock unverified." + waiting + extra)
        if getattr(self, "save_warning", None):
            notices.append(self.save_warning)
        if not self.alerts:
            self.alert_var.set("  |  ".join(notices))
            return
        shown = notices + [a for a in self.alerts[-3:] if a not in notices]
        more = f" (+{len(self.alerts) - 3} earlier, see the log)" if len(self.alerts) > 3 else ""
        self.alert_var.set("ATTENTION: " + "  |  ".join(shown) + more + "   [click to dismiss]")

    def fill_panel(self, idx, cfg):
        """Put one chamber's values on screen. Changes nothing applied: values that
        differ from the applied settings show in the pending colour."""
        for channel in LED_CHANNEL_NAMES:
            schedule = cfg["schedule"][channel]
            entry = self.led_entries[idx, channel]
            entry.delete(0, tk.END)
            entry.insert(0, str(cfg["intensity"][channel]))
            for side in ("on", "off"):
                entry = self.channel_time_entries[idx, channel, side]
                entry.delete(0, tk.END)
                entry.insert(0, schedule[side + "_time"].replace(":", ""))
            self.channel_schedule_vars[idx, channel].set(schedule["enabled"])
            self.refresh_edit_colours(idx, channel)
        self.refresh_panel_title(idx)

    def keep_import_copy(self, file_path):
        """Keep a copy of every accepted import next to the saved settings, for the record."""
        try:
            folder = os.path.join(DATA_DIR, "imports")
            os.makedirs(folder, exist_ok=True)
            copy = os.path.join(folder, datetime.now().strftime("%Y%m%d-%H%M%S-") + os.path.basename(file_path))
            shutil.copy2(file_path, copy)
            log.info(f"Imported {file_path}; copy kept in {copy}")
        except OSError as e:
            log.warning(f"Could not keep a copy of the imported file {file_path}: {e}")

    def _load_legacy_export(self, settings, file_path):
        """An export from the previous version: put its chamber values on screen for
        checking. Nothing is applied, saved or sent until Apply or Apply All, so the
        operator can set All Lights OFF and check every chamber first."""
        name = os.path.basename(file_path)
        chambers = settings["chambers"]
        lines = [f"Load {name}? It was exported by the previous version of the app.",
                 "",
                 "Fills the panels of chambers " + ", ".join(map(str, sorted(chambers))) +
                 " for you to check. Nothing is applied or sent until you press Apply or Apply All.",
                 "Old exports record what was on screen, including values that were never applied.",
                 "All Lights, the scheduler and the fans are not changed."]
        if settings["all_zero"]:
            lines.append("Every intensity is 0 with no schedule in chambers " + ", ".join(map(str, settings["all_zero"])) +
                         " (the old app showed 0 after a restart). Check them before applying.")
        if settings["skipped"]:
            lines.append("Skipped:\n  " + "\n  ".join(settings["skipped"]))
        lines.append(settings["fan_note"])
        if not messagebox.askyesno("Load Old Export", "\n".join(lines)):
            self.set_status("Import cancelled.")
            return
        self.keep_import_copy(file_path)
        for number, cfg in chambers.items():
            self.fill_panel(self.chamber_to_board_idx[number], cfg)
        log.info(f"Loaded old export {name} onto the screen for chambers {sorted(chambers)}; nothing applied or sent. "
                 f"Skipped: {settings['skipped'] or 'none'}")
        self.set_status(f"Loaded {name} for checking: press Apply or Apply All to send it (nothing sent yet).")

    def set_status(self, message, is_error=False):
        """Update status bar using batched updates."""
        self.status_update_batch.append({'message': message, 'is_error': is_error})
        if not self.status_update_timer:
            try: self.status_update_timer = self.root.after(TIMINGS['status_update_batch'], self.process_status_updates)
            except tk.TclError: pass # Root destroyed

    def process_status_updates(self):
        """Process batched status updates."""
        self.status_update_timer = None
        if not self.status_update_batch: return
        latest = self.status_update_batch[-1]
        msg = latest['message']; is_err = latest['is_error']
        try:
             if self.status_bar_widget.winfo_exists():
                 status_text = f"Error: {msg}" if is_err else msg
                 self.status_var.set(status_text[:200]) # Limit status length
        except tk.TclError: pass
        except Exception as e: log.error(f"Error updating status bar: {e}")
        self.status_update_batch = []

    def update_channel_schedule(self, board_idx, channel_name):
        """En checkbox: an edit like any other. Nothing is applied, saved or sent until
        Apply or Apply All, which commit the whole panel (intensities, times and En) and
        send one value worked out for now. Committing one channel's En on its own would
        mix it with the other channels' applied values, and could light a chamber that
        the finished edit keeps dark (e.g. unticking En before setting the intensity to 0)."""
        if board_idx >= len(self.boards): return
        sched_var = self.channel_schedule_vars.get((board_idx, channel_name))
        if not sched_var: log.error(f"Error: Checkbox var missing {board_idx}-{channel_name}"); return
        on_entry = self.channel_time_entries.get((board_idx, channel_name, "on"))
        off_entry = self.channel_time_entries.get((board_idx, channel_name, "off"))
        chamber = self.boards[board_idx].chamber_number or (board_idx + 1)
        try:
            if sched_var.get() and not (on_entry and off_entry and TIME_PATTERN.match(on_entry.get().strip())
                                        and TIME_PATTERN.match(off_entry.get().strip())):
                sched_var.set(False)
                messagebox.showerror("Invalid Time", f"Cannot enable the schedule for {channel_name} with an invalid "
                                     "time. Enter both times as four digits (HHMM).")
            else:
                self.set_status(f"Chamber {chamber} {channel_name}: schedule {'on' if sched_var.get() else 'off'} "
                                "is not applied yet. Press Apply (or Apply All) to send it.")
            self.refresh_edit_colours(board_idx, channel_name)
        except tk.TclError: log.warning(f"Warn: Widget error updating schedule {board_idx}-{channel_name}")

    def is_time_between(self, check_time_str, start_time_str_hhmm, end_time_str_hhmm):
        """Check if check_time (HH:MM) is between start/end (HH:MM) (exclusive end)."""
        return time_in_window(check_time_str, start_time_str_hhmm, end_time_str_hhmm)

    def load_saved_settings(self):
        """At startup: take over the saved settings (before the first scan).
        Returns a problem text for the status bar, or None."""
        loaded, problem, self.settings_writable = load_settings_file(SETTINGS_FILE)
        if os.path.exists(off_marker(SETTINGS_FILE)):
            self.master_on = False
            self.master_button_var.set("All Lights ON")
            self.off_pending = True
            if loaded is not None:
                loaded["master_on"] = False
            elif problem:
                # No automatic rewrite of a malformed document. Explicit operator
                # action can save again if the original was successfully backed up.
                self.retry_hold = False
            problem = "Recovered All Lights OFF marker. Requesting OFF on mapped boards. " + (problem or "")
        if problem: log.error(problem)
        if loaded is None:
            if not problem: log.info(f"No saved settings yet ({SETTINGS_FILE}); boards are left as they are.")
            return problem
        self.chamber_settings.update(loaded["chambers"])
        self.master_on = loaded["master_on"]
        self.master_button_var.set("All Lights OFF" if self.master_on else "All Lights ON")
        self.adopt_fan_document(loaded["fan"])
        self.resume_scheduler = loaded["scheduler_running"]
        log.info(f"Loaded saved settings: chambers {sorted(loaded['chambers'])}, lights "
                 f"{'on' if self.master_on else 'OFF'}, fans {loaded['fan']}, scheduler "
                 f"{'running' if self.resume_scheduler else 'stopped'}.")
        return problem

    def settings_snapshot(self):
        """Use the same applied values for manual export and automatic restart."""
        return build_settings_document(self.chamber_settings, self.master_on, self.scheduler_running,
                                       self.fan_document())

    def _clear_hold_marker(self):
        """Only called after a committed OFF snapshot. Cleanup can be retried alone."""
        try:
            try:
                os.unlink(off_marker(SETTINGS_FILE))
            except FileNotFoundError:
                pass
            sync_directory(os.path.dirname(SETTINGS_FILE) or ".")
        except OSError as error:
            if not getattr(self, "marker_pending", False):
                log.error(f"Settings saved with lights OFF, but marker cleanup failed: {error}")
            self.marker_pending = True
            self._show_alerts()
            return False
        self.marker_pending = False
        self._show_alerts()
        return True

    def save_settings(self, *, chambers=None, master=None, running=None, fan=None):
        """Persist a proposed change before committing it to the GUI or sending it.
        The emergency OFF path also works when saving is impossible."""
        if getattr(self, "hold_writer", None) and self.hold_writer.is_alive():
            self.set_status("Change refused. OFF save still pending.", is_error=True)
            return False
        try:
            if not getattr(self, "settings_writable", True):
                raise OSError("Original file protected. Preserve it and restart before saving.")
            # Release (including import) cannot publish a new snapshot until the
            # old hold is committed and the independent latch has cleared.
            if master is True and not self.master_on:
                if getattr(self, "off_pending", False):
                    if not self.save_settings() or self.off_pending:
                        self.set_status("Release refused. OFF save is unconfirmed.", is_error=True)
                        return False
                if getattr(self, "marker_pending", False) and not self._clear_hold_marker():
                    self.set_status("Release refused. OFF marker remains.", is_error=True)
                    return False
            doc = build_settings_document(
                self.chamber_settings if chambers is None else chambers,
                self.master_on if master is None else master,
                self.scheduler_running if running is None else running,
                self.fan_document() if fan is None else fan)
            durable = save_settings_file(SETTINGS_FILE, doc)
            self.durability_warning = durable is False
            if hasattr(self, "alert_var"):
                self._show_alerts()
            if getattr(self, "off_pending", False) and not self.durability_warning:
                self.off_pending = False
                self._clear_hold_marker()
        except (OSError, TypeError, ValueError) as e:
            log.error(f"Could not save settings to {SETTINGS_FILE}: {e}")
            if getattr(self, "off_pending", False):
                message = "OFF requested. Could not save. Check storage before restarting."
                if not os.path.exists(off_marker(SETTINGS_FILE)):
                    message += " No OFF marker! Restart could restore light."
            else:
                message = "Could not save. Change refused. Fix storage and apply again."
            self.set_status(message, is_error=True)
            if getattr(self, "save_warning", None) == message:
                return False
            self.alerts = [a for a in self.alerts if a != getattr(self, "save_warning", None)]
            self.save_warning = message
            self.save_failing = True
            self.raise_alert(message)
            return False
        if getattr(self, "save_failing", False):
            self.save_failing = False
            self.alerts = [a for a in self.alerts if a != self.save_warning]
            self.save_warning = None
            self._show_alerts()
            log.info(f"Settings saved again: saving works again ({SETTINGS_FILE})")
        return True

    def resume_boards(self):
        """After a scan (startup or rescan): send each chamber what it should have.
        Chambers with no saved settings are left alone, unless All Lights is OFF,
        which holds every chamber dark. The saved fan speed goes to every mapped
        chamber; unmapped boards (temporary IDs) get no fan command."""
        starting = getattr(self, "resume_scheduler", False)
        if starting:
            self.resume_scheduler = False
            self.scheduler_running = True
            self.scheduler_button_var.set("Stop Scheduler")
            log.info("Resuming the scheduler (it was running when settings were saved).")
        self.restore_light_outputs()
        self.restore_fan_outputs()
        if starting:
            self.schedule_check()
            log.info("Scheduler started.")

    def reconcile_boards(self):
        """Every TIMINGS['reconcile'] ms: resend to any board that has not confirmed
        its desired values (a missed schedule change, a board that stopped answering).
        Confirmed boards get nothing, so their flash is not rewritten."""
        self.reconcile_timer = None
        if (getattr(self, "off_pending", False) and not self.master_on
                and getattr(self, "retry_hold", True) and getattr(self, "settings_writable", True)):
            self.save_settings()
        elif getattr(self, "marker_pending", False):
            self._clear_hold_marker()
        if self.boards and not self.background_operations.get('inventory'):
            self.background_operations['inventory'] = True
            threading.Thread(target=self._check_inventory, args=(self.boards,), daemon=True).start()
        try: self.reconcile_timer = self.root.after(TIMINGS['reconcile'], self.reconcile_boards)
        except tk.TclError: pass  # window closed

    def _operating_ports(self, boards=None):
        safe, problems = partition_ports(list_board_ports())
        if boards is not None:
            known = {board.serial_number for board in boards}
            problems.extend(f"Unmapped {sn} on {device}, scan to display"
                            for device, sn in safe if sn not in known)
        warning = "USB devices excluded. " + "; ".join(problems) if problems else ""
        def report():
            if boards is None or boards is self.boards:
                self._set_usb_warning(warning)
        self.gui_queue.put(RunOnMain(report))
        return safe

    def _set_usb_warning(self, warning):
        if warning != getattr(self, "usb_warning", ""):
            self.usb_warning = warning
            if warning:
                log.error(warning)
            else:
                log.info("USB identity conflict cleared.")
            self._show_alerts()

    def _check_inventory(self, boards):
        try:
            ports = {sn: device for device, sn in self._operating_ports(boards)}
        except ValueError as e:
            ports = {}
            self.gui_queue.put(RunOnMain(lambda msg=str(e): self.raise_alert(msg)))
        except Exception as e:
            log.warning(f"Could not check USB inventory: {e}")
            ports = None
        self.gui_queue.put(RunOnMain(lambda: self._reconcile_inventory(boards, ports)))

    def _reconcile_inventory(self, boards, ports):
        """ports: {serial number: device} from the USB inventory, or None if it failed.
        Each pass: follow boards that left or came back, notice a board that came back
        on another port (replugged or reset), resend unconfirmed values, and give every
        other present board a read-only health check."""
        self.background_operations.pop('inventory', None)
        if boards is not self.boards: return  # manual scan superseded this inventory
        for idx, board in enumerate(boards):
            if ports is not None and board.present != (board.serial_number in ports):
                board.present = board.serial_number in ports
                if board.present:
                    log.info(f"[{board.label}] USB board detected")
                else:
                    log.warning(f"[{board.label}] USB board disconnected")
                    self.board_faults.pop(board, None)
                # An observed disconnect may be a power cycle. Reconfirm on return.
                with board.state_lock:
                    board._reopen = True
                    board.confirmed_leds = board.confirmed_fan = None
            elif ports is not None and board.present and board.is_connected \
                    and ports.get(board.serial_number) not in (None, board.port):
                board.note_port_change(ports[board.serial_number])
            if board.present and board.needs_sync():
                log.info(f"[{board.label}] has not confirmed its settings; resending")
                board.request_sync(idx)
            if board.present:
                board.request_probe(idx)  # after the resend, on the same queue
            self.refresh_panel_status(idx)

    def _init_status_state(self):
        # BoardConnection -> {"leds" | "fan" | "probe": Fault}. A failure is cleared only by
        # a success of the same kind: a LED command by a LED command, a check by a check.
        self.board_faults = {}
        self.clock_overdue = False
        self.clock_wait_start = time.monotonic()
        self._episodes = {}  # (BoardConnection, kind) -> time it began: alerts once per episode

    def _set_fault(self, board, kind, message, no_answer, text=None):
        faults = self.board_faults.setdefault(board, {})
        old = faults.get(kind)
        faults[kind] = Fault(old.since if old else time.time(), message, no_answer, text)
        return old is None

    def _clear_fault(self, board, kind):
        return self.board_faults.get(board, {}).pop(kind, None) is not None

    def _episode(self, board, kind, active, alert, chamber):
        """Raise an alert when a condition begins; log when it ends. Dismissing the alert
        does not bring it back while the same condition lasts."""
        key = (board, kind)
        if active and key not in self._episodes:
            self._episodes[key] = time.time()
            self.raise_alert(f"Chamber {chamber}: {alert}")
        elif not active and key in self._episodes:
            del self._episodes[key]
            log.info(f"[{board.label}] {kind} cleared at {clock_text(time.time())}")

    def panel_status(self, board):
        """(text, colour) for a chamber panel's status line. Green only when, on this
        connection, the board confirmed every value it should have, a health check
        taken after the fan value was confirmed read it back consistently at most
        HEALTH_FRESH_SECONDS ago, the fan turns and no failure is open. The LED output
        itself is never measured, and the text says so."""
        c = self.cached_colors
        if not board.present:
            return "Disconnected, checking every 30 s", c['error']
        faults = self.board_faults.get(board, {})
        errors = []
        for kind, name in (("leds", "LED driver error"), ("fan", "Fan error"), ("probe", "Health check error")):
            fault = faults.get(kind)
            if fault is None:
                continue
            if fault.no_answer:
                errors.append(fault.text or f"Not responding since {clock_text(fault.since)}, retrying ({kind})")
            else:
                errors.append(f"{name} since {clock_text(fault.since)}: {fault.message[:45]}")
            if kind == "leds":
                errors.append("Spectrum unknown, check all channels")
        now = time.time()
        with board.state_lock:
            fan, rpm, seen = board.observed_fan, board.observed_rpm, board.observed_at
            current = seen is not None and board.observed_conn == board.conn_id and board.observed_seq == board._fan_ack_seq
            current = current and board.desired_fan == board.confirmed_fan and not board._force_fan
            fresh = current and board.is_connected and 0 <= now - seen <= HEALTH_FRESH_SECONDS
            stalled, suspect, stopped = board.stall_count >= 2, board.readback_suspect, board.resends_stopped
            confirmed_fan, desired_fan, desired_leds = board.confirmed_fan, board.desired_fan, board.desired_leds
            leds_at = board.leds_acked_at
            desired = desired_leds is not None or desired_fan is not None
            sending = board._sync_queued or board._sync_running or (desired and (
                board._force_leds or board._force_fan or
                (desired_leds is not None and desired_leds != board.confirmed_leds) or
                (desired_fan is not None and desired_fan != confirmed_fan)))
        driven = confirmed_fan if confirmed_fan is not None else fan
        warnings = []
        if stopped:
            warnings.append("Fan readback keeps changing: automatic resends stopped. Check cable and power, then Apply")
        if fresh and "probe" not in faults:
            if driven > 0 and rpm == 0:
                warnings.append(f"Fan reads 0 rpm at {driven}%: " +
                                ("check fan or tach" if stalled else "checking rotation"))
            if suspect or (confirmed_fan is not None and not fan_readback_consistent(confirmed_fan, fan)):
                warnings.append(f"Fan reads {fan}%, not the {confirmed_fan}% sent: check board")
        if errors or warnings:
            if errors and not warnings and not ("fan" in faults or "probe" in faults):
                errors.append(f"Fan {fan}% {rpm} rpm at {clock_text(seen)}" if fresh else "Fan check pending")
            return " · ".join(errors + warnings), c["error" if errors else "warning"]
        if not getattr(self, "clock_ready", True) and self.master_on and self.has_schedule(
                self.chamber_settings.get(board.chamber_number)):
            return "Waiting for clock sync · light output unknown", c["warning"]
        if sending:
            return "Sending...", c['normal']
        if not fresh:
            if current:
                return f"Health check overdue (last at {clock_text(seen)})", c['normal']
            return "Health check pending", c['normal']
        readout = f"fan {fan}% {rpm} rpm at {clock_text(seen)}"
        if board.chamber_number >= TEMP_CHAMBER_START:
            return "Read-only · " + readout, c["warning"]
        if not desired:
            configured = board.chamber_number in self.chamber_settings
            return ("No commands sent yet" if configured else "Not set: board keeps its own values") + " · " + readout, c['normal']
        leds = f"LEDs sent {clock_text(leds_at)} (not measured)" if desired_leds is not None and leds_at else "LEDs: board's own values"
        return f"OK · {leds} · {readout}", c['success']

    def mark_not_present(self, board):
        """A command found the board on no USB port. The next inventory pass brings it back
        (and resends its values) when it reappears."""
        if board.present:
            log.warning(f"[{board.label}] USB board disconnected")
        board.present = False
        self.board_faults.pop(board, None)

    def refresh_panel_status(self, idx):
        if not getattr(self, "master_on", True) and hasattr(self, "alert_var"):
            self._show_alerts()
        label = self.board_status_labels.get(idx)
        if idx >= len(self.boards) or not label: return
        text, colour = self.panel_status(self.boards[idx])
        try:
            if label.winfo_exists(): label.config(text=text, foreground=colour)
        except tk.TclError: pass

    def _record_failure(self, board, kind, message):
        """A failed command or check: no answer, or the board answered with an error."""
        previous = self.board_faults.get(board, {}).get(kind)
        if message.startswith("Board not connected"):
            self.mark_not_present(board); return
        if message.startswith("Could not list"):
            first = self._set_fault(board, kind, message, True)
            since = clock_text(self.board_faults[board][kind].since)
            self.board_faults[board][kind] = self.board_faults[board][kind]._replace(
                text=f"Cannot list USB ports since {since}, retrying")
        elif message.startswith("Board Error"):
            first = self._set_fault(board, kind, message[len("Board Error: "):], False)
        else:
            first = self._set_fault(board, kind, message, True)
        # A transport timeout and a partial driver write are distinct events.
        # The latter needs a lasting warning even while a timeout is already open.
        if kind == "leds" and message.startswith("Board Error") and (first or previous.no_answer):
            self.raise_alert(f"Chamber {board.chamber_number}: LED update failed. Spectrum may be partial. "
                             "Verify all six channels after recovery.")
        if first and kind == "probe":
            log.warning(f"[{board.label}] health check failed: {message}")

    def _handle_probe_result(self, action):
        board = action.board
        if board not in self.boards: return
        idx = self.boards.index(board)
        chamber = board.chamber_number or (idx + 1)
        if action.success:
            if self._clear_fault(board, "probe"):
                log.info(f"[{board.label}] health check answers again")
            with board.state_lock:
                stalled, stopped = board.stall_count >= 2, board.resends_stopped
                fan, target, suspect = board.observed_fan, board.confirmed_fan, board.readback_suspect
            driven = target if target is not None else fan
            self._episode(board, "stall", stalled, f"fan at {driven}% reads 0 rpm (stalled, or tach not wired)", chamber)
            self._episode(board, "readback", suspect,
                          f"fan reads {fan}%, not the {target}% sent, after resending; not resent again", chamber)
            self._episode(board, "resends stopped", stopped,
                          "fan readback keeps changing by itself; automatic resends stopped. "
                          "Check its cable and power, then press Apply", chamber)
        else:
            self._record_failure(board, "probe", action.message)
        self.refresh_panel_status(idx)

    def _handle_command_result(self, action):
        """Show a board command's outcome in its chamber panel and the status bar.
        No popup: with nobody at the screen, popups would pile up. Details are in the log."""
        if action.board not in self.boards: return  # result from a connection replaced by a rescan
        idx = self.boards.index(action.board)
        chamber = action.board.chamber_number or (idx + 1)
        prefix = f"Chamber {chamber}:"
        kind = "leds" if action.command_type == BoardConnection.CMD_SETALL else "fan"
        if action.success:
            self._clear_fault(action.board, kind)
            msg = f"{prefix} "
            if action.command_type == BoardConnection.CMD_SETALL: msg += "LEDs updated."
            elif action.command_type == BoardConnection.CMD_FAN_SET: msg += "Fan updated."
            else: msg += f"{action.command_type} OK."
            if action.extra_info: msg += f" ({action.extra_info})"
            self.set_status(msg)
        else:
            self._record_failure(action.board, kind, action.message)
            self.set_status(f"{prefix} {action.command_type} failed - {action.message}", True)
        self.refresh_panel_status(idx)

    def process_gui_queue(self):
        """Process GUI action queue."""
        processed = 0
        try:
            for _ in range(50): # Limit items per cycle
                action = self.gui_queue.get_nowait()
                processed += 1
                # --- Handle Actions ---
                if isinstance(action, StatusUpdate): self.set_status(action.message, action.is_error)
                elif isinstance(action, RunOnMain): action.callback()
                elif isinstance(action, BoardsDetected):
                    self.background_operations.pop('scan', None) # Clear scan flag
                    self.boards = action.boards if not action.error else []
                    if action.error: messagebox.showerror("Scan Error", action.error); self.set_status(f"Scan Error: {action.error}", True)
                    self.create_board_frames() # Recreate GUI
                    self.resume_boards()
                    if not action.error:
                        missing = [str(b.chamber_number) for b in self.boards if not b.present]
                        summary = f"Scan complete: Found {len(self.boards) - len(missing)} board(s)."
                        if missing: summary += " Disconnected: " + ", ".join(missing)
                        self.set_status(summary)
                elif isinstance(action, CommandComplete): self._handle_command_result(action)
                elif isinstance(action, ProbeResult): self._handle_probe_result(action)
                elif isinstance(action, FileOperationComplete):
                    op = action.operation_type.capitalize()
                    if action.success:
                        if action.operation_type == 'export':
                             self.set_status(f"Exported to {os.path.basename(action.message)}")
                             messagebox.showinfo("Export Successful", f"Settings exported to:\n{action.message}")
                    else: # Error
                        messagebox.showerror(f"{op} Error", f"Error: {action.message}")
                        self.set_status(f"{op} error: {action.message}", True)
                # --- End Handle Actions ---
                self.gui_queue.task_done()
        except queue.Empty: pass
        except Exception as e: log.exception(f"Error processing GUI queue: {e}"); self.set_status(f"GUI Error: {e}", True)
        # Schedule next check
        try: self.root.after(self.queue_check_interval, self.process_gui_queue)
        except tk.TclError: log.info("Queue Check: Root window destroyed.")

    def duty_cycle_from_percentage(self, percentage):
        """Convert percentage (0-100) to duty cycle (0-4095)."""
        try: percentage = int(percentage)
        except (ValueError, TypeError): percentage = 0
        return DUTY_CYCLE_LOOKUP.get(percentage, 0)

if __name__ == "__main__":
    root = tk.Tk()
    root.minsize(1300, 750) # Set minimum size
    app = LEDControlGUI(root)
    root.mainloop()
