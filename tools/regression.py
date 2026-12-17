#!/usr/bin/env python3
"""End-to-end regression checks: the real host app against simulated boards.

Runs LEDControlGUI with its window hidden, against tools/fake_board.py: sixteen
mapped boards and one unmapped. Dialogs are answered
automatically and the app's clock is faked, so schedule changes can be
tested without waiting. Every check compares what the simulated boards
actually received with what they should have received.

Run from the repository root (needs a desktop session, because Tk opens a display):
    python3 tools/regression.py          # about 4 minutes
    python3 tools/regression.py --long   # adds checks at the real 30 s interval (about 2 minutes more)
Exit status is 0 when every check passes.
"""
import datetime as dt
import json
import signal
import subprocess
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "host"))
sys.path.insert(0, HERE)

import fake_board  # noqa: E402

LONG = "--long" in sys.argv[1:]
TMP = tempfile.mkdtemp(prefix="specac_regression_")
PORTS_FILE = os.path.join(TMP, "ports.json")
SIM_LOG = os.path.join(TMP, "simulator.log")
EXPORT_FILE = os.path.join(TMP, "export.json")
os.environ["SPECAC_SIM_PORTS"] = PORTS_FILE
os.environ["SPECAC_DATA_DIR"] = TMP  # keep test logs out of ~/Documents

import threading  # noqa: E402
import tkinter as tk  # noqa: E402
import led_control_gui as appmod  # noqa: E402

# --- Thread guard: record any Tk call made from a background thread ---
# Tkinter must only be used from the main thread. These wrappers still run the
# call, but note the method and thread so check 9 can report it.
offthread_tk_calls = []


def _guard(cls, name):
    original = getattr(cls, name)

    def guarded(self, *args, **kwargs):
        if threading.current_thread() is not threading.main_thread():
            offthread_tk_calls.append(f"{cls.__name__}.{name} from thread {threading.current_thread().name}")
        return original(self, *args, **kwargs)
    setattr(cls, name, guarded)


for _cls, _names in ((tk.Misc, ("after", "after_idle", "after_cancel", "winfo_exists", "update", "update_idletasks")),
                     (tk.Variable, ("get", "set")), (tk.StringVar, ("get",)), (tk.BooleanVar, ("get", "set")),
                     (tk.Entry, ("get", "insert", "delete"))):
    for _n in _names:
        _guard(_cls, _n)

CHANNELS = appmod.LED_CHANNEL_NAMES
MAPPED = list(range(1, appmod.MAX_BOARDS + 1))
UNMAPPED = len(MAPPED) + 1


# --- Fake clock: the app reads datetime.now(); the checks set it ---
class FakeClock:
    current = dt.datetime(2026, 1, 1, 12, 0)

    @classmethod
    def now(cls, tz=None):
        return cls.current


def set_clock(hhmm):
    h, m = map(int, hhmm.split(":"))
    FakeClock.current = dt.datetime(2026, 1, 1, h, m)


appmod.datetime = FakeClock

# --- Dialogs: answered automatically and recorded ---
dialogs = []


def _auto(kind, answer):
    def respond(*args, **kwargs):
        dialogs.append((kind, args[:2]))
        return answer
    return respond


for _name in ("showerror", "showwarning", "showinfo"):
    setattr(appmod.messagebox, _name, _auto(_name, "ok"))
appmod.messagebox.askokcancel = _auto("askokcancel", True)
appmod.messagebox.askyesno = _auto("askyesno", True)
appmod.messagebox.askyesnocancel = _auto("askyesnocancel", True)
appmod.filedialog.asksaveasfilename = lambda **kwargs: EXPORT_FILE
appmod.filedialog.askopenfilename = lambda **kwargs: EXPORT_FILE

# --- Check helpers ---
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"\n      {detail}" if detail and not ok else ""), flush=True)


def wait(condition, timeout=10.0):
    """Inside scenario(): `ok = yield wait(cond, timeout)` lets the Tk main loop
    run until cond() is true or the timeout passes, then returns cond()."""
    return condition, timeout


def pause(seconds):
    return (lambda: False), seconds


def run_in_mainloop(scenario):
    """Drive the scenario generator from inside root.mainloop(), the same way
    the real app runs, polling each wait condition every 20 ms."""
    def advance(value=None):
        try:
            condition, timeout = scenario.send(value)
        except StopIteration:
            try:
                root.quit()
            except tk.TclError:
                pass
            return
        started = time.time()

        def poll():
            if condition():
                advance(True)
            elif time.time() - started > timeout:
                advance(bool(condition()))
            else:
                root.after(20, poll)
        root.after(20, poll)
    root.after(0, advance)
    root.mainloop()


def duties(percentages):
    """PCA9685 duties, worked out here rather than taken from the app."""
    return [int(p / 100 * 4095) for p in percentages]


def sim_board(chamber):
    return sim.board(chamber if chamber in MAPPED else UNMAPPED)


def index_of(chamber):
    return app.chamber_to_board_idx[chamber]


def set_entry(widget, value):
    widget.delete(0, tk.END)
    widget.insert(0, str(value))


def set_levels(chamber, percentages):
    i = index_of(chamber)
    for channel, value in zip(CHANNELS, percentages):
        set_entry(app.led_entries[(i, channel)], value)


def ui_levels(chamber):
    i = index_of(chamber)
    return [app.led_entries[(i, c)].get() for c in CHANNELS]


def enable_schedule(chamber, channel, on_hhmm, off_hhmm):
    i = index_of(chamber)
    set_entry(app.channel_time_entries[(i, channel, "on")], on_hhmm)
    set_entry(app.channel_time_entries[(i, channel, "off")], off_hhmm)
    app.channel_schedule_vars[(i, channel)].set(True)
    app.update_channel_schedule(i, channel)  # only an edit: Apply commits it
    app.apply_board_settings(i)


def panel_text(chamber):
    return app.board_status_labels[index_of(chamber)].cget("text")


def log_text():
    with open(appmod.LOG_FILE, encoding="utf-8") as f:
        return f.read()


def boards_idle():
    return all(not (b._sync_queued or b._sync_running) and b.command_queue.empty() for b in app.boards)


def read_saved():
    try:
        with open(appmod.SETTINGS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def writes(board):
    """Commands that change a board (and its flash). FAN_STATUS health checks are read-only."""
    return [c for c in board.commands if c[1] != "FAN_STATUS"]


def total_commands():
    return sum(len(writes(b)) for b in sim.boards)


def errors_shown():
    return [d for d in dialogs if d[0] == "showerror"]


# --- Run ---
serials = fake_board.mapped_serials(MAPPED) + ["SIMUNMAPPED000001"]
sim = fake_board.Simulator(serials, PORTS_FILE, log_path=SIM_LOG, echo=False)
sim.start()
sim.board(16).saved_duties = [123] * 6
sim.unplug(16)

root = tk.Tk()
root.withdraw()
RECONCILE_SECONDS = 5  # the app retries every 30 s; shortened here so the checks run quickly
appmod.TIMINGS['reconcile'] = RECONCILE_SECONDS * 1000
# Exercise the production startup path with an isolated clock source.
# These substitutions live only in this process. No runtime bypass flag.
verified = threading.Event()
appmod.needs_clock_check = lambda: True
appmod.clock_synchronised = verified.is_set
timed = appmod.default_chamber_settings()
timed["intensity"]["RED"] = 40
timed["schedule"]["RED"] = {"on_time":"08:00", "off_time":"20:00", "enabled":True}
appmod.save_settings_file(appmod.SETTINGS_FILE,
                          appmod.build_settings_document({1:timed}, True, False, None))
app = appmod.LEDControlGUI(root)


def scenario():
    # 1. Scan at startup
    ok = yield wait(lambda: len(app.boards) == len(serials) and not app.background_operations.get("scan"), 20)
    found = [b.chamber_number for b in app.boards]
    check("1 scan includes all mapped chambers and gives the unmapped board a temporary ID",
          ok and found[:-1] == MAPPED and found[-1] >= 1000, f"found {found}")
    check("1a missing chamber 16 has its own disconnected panel",
          not app.boards[index_of(16)].present and panel_text(16).startswith("Disconnected"))
    yield pause(0.5)
    check("16a unverified clock withholds the saved scheduled chamber and shows its number",
          not app.clock_ready and not writes(sim_board(1))
          and "chambers 1" in app.alert_var.get() and "Waiting for clock" in panel_text(1)
          and bool(app.clock_button.winfo_manager()), app.alert_var.get())
    verified.set()
    ok = yield wait(lambda: app.clock_ready and boards_idle() and writes(sim_board(1)), 20)
    yield pause(1.0)
    check("16b clock approval restores once and clears the warning",
          ok and [cmd for _, cmd, _ in writes(sim_board(1))] == ["SETALL 0 0 1638 0 0 0"]
          and "Clock unverified" not in app.alert_var.get() and not app.clock_button.winfo_manager(),
          str(writes(sim_board(1))))
    app.toggle_all_lights()
    sim.replug(16)
    ok = yield wait(lambda: sim.board(16).duties == [0] * 6 and panel_text(16).startswith("OK"), 15)
    check("1b late board gets master OFF automatically without a rescan",
          ok and writes(sim.board(16))[0][1] == "SETALL 0 0 0 0 0 0")
    app.toggle_all_lights()
    yield wait(boards_idle, 15)
    before_2 = len(writes(sim_board(2)))

    app.channel_schedule_vars[index_of(1), "RED"].set(False)
    # 2. Apply one chamber
    levels_1 = [10, 20, 30, 40, 50, 60]
    set_levels(1, levels_1)
    app.apply_board_settings(index_of(1))
    ok = yield wait(lambda: sim_board(1).duties == duties(levels_1), 10)
    check("2 Apply sends the right SETALL to that chamber only",
          ok and len(writes(sim_board(2))) == before_2, f"chamber 1 got {sim_board(1).duties}")

    # 3. Apply All, then All Lights OFF and ON
    levels_2 = [5, 0, 70, 0, 0, 100]
    levels_3 = [0, 0, 0, 0, 0, 1]
    set_levels(2, levels_2)
    set_levels(3, levels_3)
    app.apply_all_settings()
    ok = yield wait(lambda: sim_board(2).duties == duties(levels_2) and sim_board(3).duties == duties(levels_3)
              and sim_board(1).duties == duties(levels_1), 10)
    check("3a Apply All sends every chamber its values", ok, sim.status())
    app.toggle_all_lights()
    ok = yield wait(lambda: all(sim_board(c).duties == [0] * 6 for c in MAPPED), 10)
    check("3b All Lights OFF sets every channel to 0", ok, sim.status())
    app.toggle_all_lights()
    ok = yield wait(lambda: sim_board(1).duties == duties(levels_1) and sim_board(2).duties == duties(levels_2), 10)
    check("3c All Lights ON restores the values", ok, sim.status())
    yield wait(boards_idle, 10)
    # Chambers 10 and 11 were never given values: they run their own saved values.
    # Apply All must not turn their blank panels into 0%, and ticking En is only an edit.
    sim.board(10).duties = [7] * 6; sim.board(11).duties = [9] * 6
    before_10, before_11 = len(writes(sim.board(10))), len(writes(sim.board(11)))
    set_entry(app.led_entries[index_of(1), "RED"], levels_1[2])  # nothing else changed
    app.apply_all_settings()
    yield wait(boards_idle, 10)
    i11 = index_of(11)
    set_entry(app.channel_time_entries[(i11, "BLUE", "on")], "0800")
    set_entry(app.channel_time_entries[(i11, "BLUE", "off")], "2000")
    app.channel_schedule_vars[(i11, "BLUE")].set(True)
    app.update_channel_schedule(i11, "BLUE")
    yield pause(0.5); yield wait(boards_idle, 10)
    title_11 = app.board_frames[i11].cget("text")
    app.channel_schedule_vars[(i11, "BLUE")].set(False)  # take the edit back
    app.update_channel_schedule(i11, "BLUE")
    check("3d Apply All and En leave chambers that were never set alone (blank, not 0)",
          sim.board(10).duties == [7] * 6 and sim.board(11).duties == [9] * 6
          and len(writes(sim.board(10))) == before_10 and len(writes(sim.board(11))) == before_11
          and 10 not in app.chamber_settings and 11 not in app.chamber_settings
          and ui_levels(10) == [""] * 6 and "unapplied" in title_11
          and "unapplied" not in app.board_frames[i11].cget("text")
          and "(not set)" in app.board_frames[index_of(10)].cget("text")
          and "(not set)" not in app.board_frames[index_of(1)].cget("text"),
          f"10: {sim.board(10).duties}, 11: {sim.board(11).duties}, screen 10 {ui_levels(10)}, title 11 {title_11!r}")

    # 4. Schedules: chamber 2 RED 08:00-20:00, BLUE overnight 20:00-08:00
    set_clock("07:59")
    enable_schedule(2, "RED", "0800", "2000")
    enable_schedule(2, "BLUE", "2000", "0800")
    ok = yield wait(lambda: sim_board(2).duties == duties([5, 0, 0, 0, 0, 100]), 10)
    check("4a at 07:59 the daytime channel is off and the overnight one is on", ok, f"got {sim_board(2).duties}")
    app.toggle_scheduler()
    yield pause(0.5)
    set_clock("08:00")
    ok = yield wait(lambda: sim_board(2).duties == duties([5, 0, 70, 0, 0, 0]), 12)
    check("4b at 08:00 the scheduler switches both", ok, f"got {sim_board(2).duties}")
    set_clock("20:00")
    ok = yield wait(lambda: sim_board(2).duties == duties([5, 0, 0, 0, 0, 100]), 15)
    check("4c at 20:00 they switch back", ok, f"got {sim_board(2).duties}")
    app.toggle_scheduler()
    # Apply during the opposite window while stopped. Resume in the same
    # window as the last scheduler check, with an unrelated pending edit.
    set_clock("12:00")
    app.apply_board_settings(index_of(2))
    ok = yield wait(lambda: sim_board(2).duties == duties([5, 0, 70, 0, 0, 0]))
    set_entry(app.led_entries[index_of(2), "BLUE"], 5)
    set_clock("20:00")
    app.start_scheduler()
    restored_night = yield wait(lambda: sim_board(2).duties == duties([5, 0, 0, 0, 0, 100]))
    check("4d scheduler restart restores overnight outputs and ignores pending edits",
          ok and restored_night and ui_levels(2)[5] == "5")
    app.toggle_scheduler()
    set_entry(app.led_entries[index_of(2), "BLUE"], 100)
    set_clock("12:00")

    # 5. Fans (mapped chambers only: an unmapped board's wiring and chamber are unknown)
    unmapped_fan_commands = lambda: [c for _, c, _ in writes(sim.board(UNMAPPED)) if c.startswith("FAN")]
    app.fan_speed_var.set("40")
    app.apply_fan_settings()
    ok = yield wait(lambda: all(sim_board(c).fan == 40 for c in MAPPED), 10)
    check("5a Apply Fans sets every mapped chamber's fan to 40%, none to the unmapped board",
          ok and unmapped_fan_commands() == [], sim.status())
    app.toggle_all_fans()
    ok = yield wait(lambda: all(sim_board(c).fan == 0 for c in MAPPED), 10)
    check("5b Turn Fans OFF sets every fan to 0%", ok, sim.status())
    app.toggle_all_fans()
    ok = yield wait(lambda: all(sim_board(c).fan == 40 for c in MAPPED) and unmapped_fan_commands() == [], 10)
    check("5c Turn Fans ON sets them back to 40%", ok, sim.status())

    # 6. Export, then Import
    app.export_settings()
    ok = yield wait(lambda: os.path.exists(EXPORT_FILE) and any(d[0] == "showinfo" for d in dialogs), 10)
    exported = json.load(open(EXPORT_FILE)) if os.path.exists(EXPORT_FILE) else {}
    ch1 = exported.get("chamber_1", {}).get("intensity", {})
    check("6a Export writes the chamber values", ok and [ch1.get(c) for c in CHANNELS] == levels_1, str(ch1))
    set_levels(1, [0] * 6)
    app.import_settings()
    ok = yield wait(lambda: ui_levels(1) == [str(v) for v in levels_1], 10)
    red = app.channel_schedule_vars.get((index_of(2), "RED"))
    check("6b Import puts the values and schedules back on screen",
          ok and red is not None and red.get(), f"chamber 1 shows {ui_levels(1)}")
    yield pause(1.0)

    # An import must not commit a different chamber's pending edit.
    one = appmod.default_chamber_settings()
    one["intensity"]["RED"] = 50
    partial = {"format": 1, "chamber_1": one}
    set_entry(app.led_entries[index_of(2), "RED"], 99)
    before = len(writes(sim_board(2)))
    app._apply_imported_settings_to_ui(partial, "one.json")
    ok = yield wait(lambda: sim_board(1).duties[2] == duties([50])[0] and boards_idle())
    check("6c partial import leaves chamber 2 and its pending edit alone",
          ok and ui_levels(2)[2] == "99" and len(writes(sim_board(2))) == before
          and read_saved()["chamber_2"]["intensity"]["RED"] == levels_2[2])

    off = appmod.build_settings_document({1: one}, False, False, {"enabled": False, "speed": 60})
    app.toggle_scheduler()
    yield wait(boards_idle)
    app._apply_imported_settings_to_ui(off, "off.json")
    ok = yield wait(lambda: boards_idle() and all(sim_board(c).fan == 0 and
                        sim_board(c).duties == [0] * 6 for c in MAPPED))
    saved = read_saved()
    check("6d imported OFF overrides, stopped scheduler and remembered fan speed survive saving",
          ok and not app.master_on and not app.scheduler_running and not app.fans_on
          and saved["fan"] == off["fan"] and not saved["master_on"] and not saved["scheduler_running"]
          and saved["chamber_2"]["intensity"]["RED"] == levels_2[2])

    before = total_commands()
    appmod.messagebox.askyesno = _auto("askyesno", False)
    app._apply_imported_settings_to_ui(exported, EXPORT_FILE)
    appmod.messagebox.askyesno = _auto("askyesno", True)
    yield pause(0.3)
    check("6e declined import leaves the editor, settings, outputs and fan state alone",
          total_commands() == before and read_saved() == saved and ui_levels(2)[2] == "99"
          and not app.fans_on and app.fan_speed_var.get() == "60" and not app.master_on)

    app._apply_imported_settings_to_ui({"chamber_1": exported["chamber_1"], "chamber_2": {}}, "bad.json")
    ok = yield wait(lambda: bool(errors_shown()), 2)
    check("6f invalid second chamber prevents any part of an import from being applied",
          ok and total_commands() == before and read_saved() == saved and ui_levels(1)[2] == "50")
    if ok: dialogs.remove(errors_shown()[-1])
    app._apply_imported_settings_to_ui(exported, EXPORT_FILE)
    ok = yield wait(lambda: boards_idle() and sim_board(1).duties == duties(levels_1))
    check("6g export and import restore applied global and chamber settings",
          ok and app.master_on and all(sim_board(c).fan == 40 for c in MAPPED)
          and ui_levels(2)[2] == str(levels_2[2]))

    # 6h. An export from the previous version (ea6ef60) only fills the editors: nothing is
    # sent, saved or switched until Apply, and its fan entries and temporary IDs are not used.
    legacy_path = os.path.join(ROOT, "host", "tests", "fixtures", "legacy_export_with_unmapped.json")
    with open(legacy_path, encoding="utf-8") as f:
        legacy = appmod.read_settings_text(f.read())
    yield wait(boards_idle)
    before, saved_before = total_commands(), read_saved()
    asked = len([d for d in dialogs if d[0] == "askyesno"])
    app._apply_imported_settings_to_ui(legacy, legacy_path)
    yield pause(1.0)
    question = [d for d in dialogs if d[0] == "askyesno"][asked:]
    pending = appmod.UI_COLORS["pending"]
    copies = os.listdir(os.path.join(appmod.DATA_DIR, "imports")) if os.path.isdir(os.path.join(appmod.DATA_DIR, "imports")) else []
    check("6h old export fills the editors only: nothing sent or saved, fans, master and scheduler unchanged",
          total_commands() == before and read_saved() == saved_before
          and ui_levels(1) == [str(legacy["chamber_1"]["intensity"][c]) for c in CHANNELS]
          and str(app.led_entries[index_of(1), "RED"].cget("foreground")) == pending
          and app.fans_on and app.fan_on_speed == 40 and app.master_on
          and len(question) == 1 and "chamber_1000" in question[0][1][1] and "not changed" in question[0][1][1]
          and any(n.endswith("legacy_export_with_unmapped.json") for n in copies),
          f"commands {total_commands() - before}, chamber 1 shows {ui_levels(1)}, copies {copies}")
    for idx, board in enumerate(app.boards):  # put the screen back as it was for the later checks
        if board.chamber_number in app.chamber_settings:
            app.fill_panel(idx, app.chamber_settings[board.chamber_number])
        else:
            for c in CHANNELS:
                set_entry(app.led_entries[idx, c], "")
                app.channel_schedule_vars[(idx, c)].set(False)
                app.refresh_edit_colours(idx, c)

    # 7. Rescan
    before = [list(b.duties) for b in sim.boards]
    app.scan_boards()
    ok = yield wait(lambda: len(app.boards) == len(serials) and not app.background_operations.get("scan"), 20)
    yield pause(1.0)
    check("7a Rescan finds the boards again and leaves their outputs alone",
          ok and [b.duties for b in sim.boards] == before, sim.status())
    # 10. A board that stops answering: no popup, its own panel shows it, the log records it
    yield pause(1.0)
    for chamber, levels in ((1, levels_1), (2, levels_2), (3, levels_3)):
        set_levels(chamber, levels)  # settings survive the rescan in 7a, schedules from check 4 included,
        for channel in CHANNELS:     # so clear those schedules and apply plain values first
            app.channel_schedule_vars[(index_of(chamber), channel)].set(False)
        app.apply_board_settings(index_of(chamber))
    yield wait(lambda: [sim_board(c).duties for c in (1, 2, 3)] == [duties(levels_1), duties(levels_2), duties(levels_3)], 15)
    app.toggle_all_lights()  # off, so every chamber gets a command
    ok = yield wait(lambda: all(sim_board(c).duties == [0] * 6 for c in MAPPED), 15)
    ok = ok and (yield wait(lambda: all(panel_text(c).startswith("OK") for c in (1, 2, 3)), 5))
    check("10a every chamber panel shows OK after a successful command", ok,
          str({c: panel_text(c) for c in (1, 2, 3)}))
    sim.mute(2)
    app.toggle_all_lights()  # on again
    ok = yield wait(lambda: panel_text(2).startswith("Not responding since"), 25)
    check("10b a muted chamber shows 'Not responding since' in its own panel", ok, panel_text(2))
    check("10c the other chambers still show OK", all(panel_text(c).startswith("OK") for c in (1, 3)),
          str({c: panel_text(c) for c in (1, 3)}))
    check("10d the failure is logged with its retries",
          "attempt 1 of 3" in log_text() and "attempt 3 of 3" in log_text() and "result=FAILED" in log_text() and "chamber=2" in log_text())
    sim.mute(2, False)
    app.apply_board_settings(index_of(2))
    ok = yield wait(lambda: panel_text(2).startswith("OK") and sim_board(2).duties == duties(levels_2), 20)
    check("10e after it answers again, Apply brings it back to OK", ok, panel_text(2))
    check("10f every command is in the audit log",
          f"chamber=1 serial={sim_board(1).serial}" in log_text() and "sent='SETALL 409 819 1228 1638 2047 2457' result=OK" in log_text())

    # 11. A board that is unplugged and comes back under a new port name
    old_port = sim_board(2).device
    sim.unplug(2)
    app.apply_board_settings(index_of(2))
    ok = yield wait(lambda: panel_text(2) == "Disconnected, checking every 30 s", 25)
    check("11a an unplugged chamber shows 'Disconnected, checking every 30 s' in its panel", ok, panel_text(2))
    sim.replug(2)
    new_port = sim_board(2).device
    levels_2b = [1, 2, 3, 4, 5, 6]
    set_levels(2, levels_2b)
    app.apply_board_settings(index_of(2))
    ok = yield wait(lambda: sim_board(2).duties == duties(levels_2b) and panel_text(2).startswith("OK"), 25)
    check("11b after a replug under a new port name, Apply reaches it without a Scan",
          ok and new_port != old_port, f"{old_port} -> {new_port}; panel: {panel_text(2)}; got {sim_board(2).duties}")
    check("11c the app now uses the new port and logged the change",
          app.boards[index_of(2)].port == new_port and f"port changed to {new_port}" in log_text(),
          f"app port {app.boards[index_of(2)].port}")
    sim.reboot(2)  # unplug + replug straight away, while the app still has the old port open
    set_levels(2, levels_2)
    app.apply_board_settings(index_of(2))
    ok = yield wait(lambda: sim_board(2).duties == duties(levels_2) and panel_text(2).startswith("OK"), 25)
    check("11d a board that reboots while connected is reached within the same command", ok,
          f"panel: {panel_text(2)}; got {sim_board(2).duties}")

    # 11e. A board that resets by itself and comes back with older values (its port name
    # changes while the app still holds the old one open) is corrected with no button pressed.
    yield wait(boards_idle, 10)
    yield pause(RECONCILE_SECONDS + 1)
    b2, fan_now = sim_board(2), sim_board(2).fan
    b2.saved_duties, b2.saved_fan = [7] * 6, 99
    log_before = len(log_text())
    sim.reboot(2)
    ok = yield wait(lambda: b2.duties == duties(levels_2) and b2.fan == fan_now, RECONCILE_SECONDS * 2 + 10)
    yield wait(lambda: panel_text(2).startswith("OK"), RECONCILE_SECONDS * 2 + 5)
    check("11e a board that resets by itself gets its lights and fan back with no button pressed",
          ok and "replugged or reset" in log_text()[log_before:] and panel_text(2).startswith("OK"),
          f"got {b2.duties} fan {b2.fan}; panel {panel_text(2)}")
    # 11f. A fan that is driven but reports 0 rpm raises one alert; it clears when it turns again.
    alerts_before = list(app.alerts)
    b3 = sim_board(3)
    b3.tach_broken = True
    ok = yield wait(lambda: "check fan or tach" in panel_text(3), RECONCILE_SECONDS * 3 + 10)
    stall_alerts = [a for a in app.alerts if a not in alerts_before and "Chamber 3" in a and "0 rpm" in a]
    yield pause(RECONCILE_SECONDS + 1)
    repeated = [a for a in app.alerts if a not in alerts_before]
    b3.tach_broken = False
    cleared = yield wait(lambda: panel_text(3).startswith("OK") and " rpm" in panel_text(3), RECONCILE_SECONDS * 2 + 10)
    check("11f a driven fan reading 0 rpm shows in its panel with one alert, and clears when it turns",
          ok and len(stall_alerts) == 1 and len(repeated) == 1 and cleared and b3.fan == 40 and b3.fan == b3.saved_fan,
          f"panel {panel_text(3)}; new alerts {repeated}")
    app.clear_alerts()

    # 11g. Commands for an unplugged chamber are not attempted; on return it gets only the newest.
    sim.unplug(2)
    gone = yield wait(lambda: panel_text(2) == "Disconnected, checking every 30 s", RECONCILE_SECONDS * 2 + 5)
    log_before = len(log_text())
    for value in (21, 22, 23):
        set_entry(app.led_entries[index_of(2), "UV"], value)
        app.apply_board_settings(index_of(2))
    yield pause(2)
    attempts = log_text()[log_before:].count("CMD chamber=2 ")
    sim.replug(2)
    newest = list(levels_2); newest[0] = 23
    back = yield wait(lambda: sim_board(2).duties == duties(newest), RECONCILE_SECONDS * 2 + 10)
    yield wait(boards_idle, 10)
    setall_after = log_text()[log_before:].count("CMD chamber=2 serial") - log_text()[log_before:].count("sent='FAN_SET")
    check("11g an unplugged chamber is not sent anything; on return it gets only the newest values",
          gone and attempts == 0 and back and setall_after == 1,
          f"attempts while unplugged {attempts}; SETALL after return {setall_after}; got {sim_board(2).duties}")
    set_entry(app.led_entries[index_of(2), "UV"], levels_2[0])
    app.apply_board_settings(index_of(2))
    yield wait(lambda: sim_board(2).duties == duties(levels_2), 10)

    # 11h. All Lights OFF then ON while a chamber that was never set is unplugged:
    # when it comes back it keeps its own values (the OFF was released, not left pending).
    sim.unplug(10)
    gone = yield wait(lambda: panel_text(10) == "Disconnected, checking every 30 s", RECONCILE_SECONDS * 2 + 5)
    sim.board(10).saved_duties = [7] * 6
    app.toggle_all_lights(); yield wait(boards_idle, 15)   # OFF
    app.toggle_all_lights(); yield wait(boards_idle, 15)   # ON
    sent_10 = len(writes(sim.board(10)))
    sim.replug(10)
    yield pause(RECONCILE_SECONDS * 2 + 2)
    lights_sent = [c for _, c, _ in writes(sim.board(10))[sent_10:] if c.startswith("SETALL")]
    check("11h OFF then ON while a never-set chamber is unplugged: on return it keeps its own light values "
          "(it gets only the app-wide fan setting)",
          gone and sim.board(10).duties == [7] * 6 and lights_sent == [] and 10 not in app.chamber_settings,
          f"chamber 10 now {sim.board(10).duties}; commands {writes(sim.board(10))[sent_10:]}")

    # 12. What runs is what was applied, never unapplied edits on screen
    yield pause(0.5)
    i1 = index_of(1)
    set_clock("12:00")
    levels_1c = [0, 0, 30, 0, 0, 0]
    set_levels(1, levels_1c)
    app.apply_board_settings(i1)
    yield wait(lambda: sim_board(1).duties == duties(levels_1c), 15)
    enable_schedule(1, "RED", "0800", "2000")  # on at 12:00, so RED stays at 30
    yield pause(1.0)
    set_entry(app.channel_time_entries[(i1, "RED", "on")], "1300")  # edit the times while En is ticked
    set_entry(app.channel_time_entries[(i1, "RED", "off")], "1400")
    app.apply_board_settings(i1)
    ok = yield wait(lambda: sim_board(1).duties == [0] * 6, 15)
    check("12a after editing times with En ticked, Apply uses the new times", ok, f"got {sim_board(1).duties}")

    red_entry = app.led_entries[(i1, "RED")]
    set_entry(red_entry, 99)  # typed but not applied
    app.toggle_scheduler()
    yield pause(0.5)
    set_clock("13:00")
    ok = yield wait(lambda: sim_board(1).duties[2] != 0, 12)
    check("12b at a schedule change the applied value goes out, not the unapplied one on screen",
          ok and sim_board(1).duties == duties(levels_1c), f"got {sim_board(1).duties}")
    app.toggle_scheduler()

    infos = len([d for d in dialogs if d[0] == "showinfo"])
    app.export_settings()
    ok = yield wait(lambda: len([d for d in dialogs if d[0] == "showinfo"]) > infos, 10)
    exp = json.load(open(EXPORT_FILE)).get("chamber_1", {}) if ok else {}
    check("12c Export shows what is running, not unapplied edits",
          exp.get("intensity", {}).get("RED") == 30
          and exp.get("schedule", {}).get("RED") == {"on_time": "13:00", "off_time": "14:00", "enabled": True},
          str(exp))

    pending = appmod.UI_COLORS.get("pending")
    shown_pending = pending is not None and str(red_entry.cget("foreground")) == pending
    set_entry(red_entry, 30)  # back to the applied value
    check("12d an unapplied edit shows in the pending colour until it matches the applied value",
          shown_pending and str(red_entry.cget("foreground")) != pending,
          f"pending colour {pending}, entry colour {red_entry.cget('foreground')}")

    uv_on = app.channel_time_entries[(i1, "UV", "on")]
    set_entry(uv_on, "08")  # incomplete time
    sent_before, errors_before = len(writes(sim_board(1))), len(errors_shown())
    app.apply_board_settings(i1)
    yield pause(1.0)
    refused = len(errors_shown()) == errors_before + 1 and len(writes(sim_board(1))) == sent_before
    check("12e Apply refuses an incomplete time with a message and sends nothing", refused,
          f"errors {len(errors_shown()) - errors_before}, commands sent {len(writes(sim_board(1))) - sent_before}")
    if len(errors_shown()) > errors_before:
        dialogs.remove(errors_shown()[-1])  # expected; check 8 counts only unexpected errors
    set_entry(uv_on, "0800")

    # 13. A chamber that misses a schedule change is retried until it has it
    set_clock("15:00")
    sched_levels = [0, 0, 50, 0, 0, 0]
    for chamber in (1, 3):
        set_levels(chamber, sched_levels)
        enable_schedule(chamber, "RED", "1600", "1700")
        app.apply_board_settings(index_of(chamber))
    ok = yield wait(lambda: sim_board(1).duties == [0] * 6 and sim_board(3).duties == [0] * 6
                    and panel_text(1).startswith("OK") and panel_text(3).startswith("OK"), 15)
    sim.mute(1)
    app.toggle_scheduler()
    yield pause(0.5)
    set_clock("16:00")
    ok = yield wait(lambda: sim_board(3).duties == duties(sched_levels), 12)
    ok = ok and (yield wait(lambda: "retrying" in panel_text(1), 25))
    check("13a a muted chamber misses the change and shows it is retrying; the others switch",
          ok, f"panel 1: {panel_text(1)}; chamber 3 got {sim_board(3).duties}")
    sim.mute(1, False)
    ok = yield wait(lambda: sim_board(1).duties == duties(sched_levels) and panel_text(1).startswith("OK"),
                    RECONCILE_SECONDS * 2 + 20)
    check("13b after it answers again it gets the missed change by itself, with no button pressed",
          ok, f"panel 1: {panel_text(1)}; got {sim_board(1).duties}")
    sent_1, sent_3 = len(writes(sim_board(1))), len(writes(sim_board(3)))
    yield pause(RECONCILE_SECONDS * 2 + 1)
    check("13c once a chamber has confirmed its values nothing more is sent",
          len(writes(sim_board(1))) == sent_1 and len(writes(sim_board(3))) == sent_3,
          f"extra commands: chamber 1 {len(writes(sim_board(1))) - sent_1}, chamber 3 {len(writes(sim_board(3))) - sent_3}")
    app.toggle_scheduler()

    # While a board is slow, repeated Applies must not pile up: only the newest values go out
    i3 = index_of(3)
    log_before = len(log_text())
    sim.mute(3)
    for value in (11, 12, 13, 14, 15):
        set_entry(app.led_entries[(i3, "UV")], value)
        app.apply_board_settings(i3)
    yield pause(1.0)
    sim.mute(3, False)
    final = [15, 0, 50, 0, 0, 0]
    ok = yield wait(lambda: sim_board(3).duties == duties(final), 30)
    yield pause(2.0)
    sent = log_text()[log_before:]
    sends = sent.count("CMD chamber=3 serial") - sent.count("sent='FAN_SET")
    fan_resends = sent.count("sent='FAN_SET")  # the reconnect after the timeouts resends the fan once
    check("13d five Applies to a slow chamber end on the last value without sending all five",
          ok and sends <= 2 and fan_resends <= 1,
          f"lights sent {sends}, fan resent {fan_resends}; got {sim_board(3).duties}")

    # 14. Settings are saved on every applied change and survive a rescan
    unmapped = next(b for b in app.boards if b.chamber_number >= appmod.TEMP_CHAMBER_START)
    app.chamber_settings.pop(unmapped.chamber_number, None)  # as if never applied
    sim.board(UNMAPPED).duties = [5] * 6  # running its own saved values
    app.toggle_all_lights(); yield wait(boards_idle, 15)  # OFF
    off_ok = sim.board(UNMAPPED).duties == [5] * 6 and not writes(sim.board(UNMAPPED))
    sim.board(UNMAPPED).duties = [5] * 6
    sent_unmapped = len(writes(sim.board(UNMAPPED)))
    app.toggle_all_lights(); yield wait(boards_idle, 15)  # ON
    check("14h unmapped board stays read-only including during master OFF and ON",
          off_ok and sim.board(UNMAPPED).duties == [5] * 6 and len(writes(sim.board(UNMAPPED))) == sent_unmapped,
          f"off ok {off_ok}; unmapped board now {sim.board(UNMAPPED).duties}")
    saved = read_saved()
    check("14a every applied change is saved; chambers never given values and unmapped boards are left out",
          saved is not None
          and all(saved.get(f"chamber_{c}", {}).get("intensity") == app.chamber_settings[c]["intensity"]
                  and saved[f"chamber_{c}"]["schedule"] == app.chamber_settings[c]["schedule"] for c in (1, 2, 3))
          and {k for k in saved if k.startswith("chamber_")}
              == {f"chamber_{c}" for c in app.chamber_settings if c < appmod.TEMP_CHAMBER_START}
          and "chamber_10" not in saved
          and saved.get("master_on") is True and saved.get("fan") is not None
          and not os.path.exists(appmod.SETTINGS_FILE + ".tmp"),
          json.dumps(saved)[:300])

    applied = {c: json.loads(json.dumps(app.chamber_settings[c])) for c in (1, 2, 3)}
    app.scan_boards()
    ok = yield wait(lambda: len(app.boards) == len(serials) and not app.background_operations.get("scan"), 20)
    pending = appmod.UI_COLORS["pending"]
    def screen_matches(c):
        i = index_of(c)
        return all(app.led_entries[(i, ch)].get() == str(applied[c]["intensity"][ch])
                   and app.channel_schedule_vars[(i, ch)].get() == applied[c]["schedule"][ch]["enabled"]
                   and app.channel_time_entries[(i, ch, "on")].get() == applied[c]["schedule"][ch]["on_time"].replace(":", "")
                   and str(app.led_entries[(i, ch)].cget("foreground")) != pending for ch in CHANNELS)
    check("14b a rescan keeps every chamber's settings and shows them, not zeros",
          ok and all(screen_matches(c) for c in (1, 2, 3))
          and all(app.chamber_settings[c] == applied[c] for c in (1, 2, 3)),
          f"chamber 1 shows {ui_levels(1)}")

    app.toggle_scheduler()  # running when the app goes away, so a restart must resume it
    yield pause(1.0)
    yield wait(boards_idle, 30)  # let the rescan's and scheduler's sends finish before 7b counts
    saved_before_close = open(appmod.SETTINGS_FILE, encoding="utf-8").read()

    # 7b. Close the app
    final = [list(b.duties) for b in sim.boards]
    count = total_commands()
    app.on_closing()
    time.sleep(1.0)
    check("7b Closing the app sends nothing; boards keep their last values",
          total_commands() == count and [b.duties for b in sim.boards] == final, sim.status())
    check("7c closing leaves the saved settings as they were, the same as being killed",
          open(appmod.SETTINGS_FILE, encoding="utf-8").read() == saved_before_close)

    check("8 no error dialogs appeared", not errors_shown(), str(errors_shown()))
    check("9 no Tk calls from background threads", not offthread_tk_calls,
          "; ".join(sorted(set(offthread_tk_calls))))


# --- Phase 2: the real app as its own process: fresh start, kill -9, corrupt file ---
APP = os.path.join(ROOT, "host", "led_control_gui.py")


def start_app():
    out = open(os.path.join(TMP, "app_process.log"), "a")
    return subprocess.Popen([sys.executable, APP], env=dict(os.environ), stdout=out, stderr=subprocess.STDOUT)


def kill_app(proc):
    os.kill(proc.pid, signal.SIGKILL)  # no cleanup, no chance to save: like a crash or power cut
    proc.wait(10)


def poll(condition, timeout):
    end = time.time() + timeout
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.2)
    return condition()


CHANNEL_ORDER = ["UV", "FAR_RED", "RED", "WHITE", "GREEN", "BLUE"]  # SETALL order on the board


def independent_duties(cfg, now, master_on):
    """What a chamber should run at 'now', worked out here and not with the app's
    compute_duties, so an error shared by the app and its tests would still show."""
    if not master_on:
        return [0] * 6
    minutes = lambda hhmm: int(hhmm[:2]) * 60 + int(hhmm[3:])
    out = []
    for channel in CHANNEL_ORDER:
        sched = cfg["schedule"][channel]
        lit = True
        if sched["enabled"]:
            t, on, off = minutes(now), minutes(sched["on_time"]), minutes(sched["off_time"])
            lit = on == off or (on <= t < off if on < off else (t >= on or t < off))
        out.append(int(cfg["intensity"][channel] / 100 * 4095) if lit else 0)
    return out


def expected_outputs(chambers=(1, 2, 3)):
    """What each mapped chamber should run now, from the saved file."""
    doc = read_saved()
    now = dt.datetime.now().strftime("%H:%M")
    fan = doc["fan"]["speed"] if doc.get("fan") and doc["fan"]["enabled"] else 0
    if chambers is None:
        chambers = [c for c in MAPPED if f"chamber_{c}" in doc]
    return {c: (independent_duties(doc[f"chamber_{c}"], now, doc["master_on"]), fan) for c in chambers}


def scramble():
    """Change what the boards run, as if they lost their state while the app was away."""
    for c in (1, 2, 3):
        sim_board(c).duties = [7] * 6
        sim_board(c).fan = 99


def restored(expected):
    return all([sim_board(c).duties, sim_board(c).fan] == [exp[0], exp[1]] for c, exp in expected.items())


def long_phase():
    """At the real 30 s interval: all 16 mapped boards absent at start and plugged in
    together, then a board that resets by itself. Each must be back within one interval
    and a margin."""
    doc = read_saved()
    for c in MAPPED:  # give every chamber its own values, so a mix-up would show
        if f"chamber_{c}" not in doc:
            cfg = appmod.default_chamber_settings()
            cfg["intensity"]["RED"] = c
            cfg["intensity"]["BLUE"] = 100 - c
            doc[f"chamber_{c}"] = cfg
        # This pass checks exact wire history. A real-time schedule boundary
        # must not create an extra legitimate write partway through the pass.
        for row in doc[f"chamber_{c}"]["schedule"].values():
            row["enabled"] = False
    appmod.save_settings_file(appmod.SETTINGS_FILE, doc)
    expected = expected_outputs(None)
    before_writes = {c: len(writes(sim_board(c))) for c in MAPPED}
    for c in MAPPED:
        sim.unplug(c)
        sim_board(c).saved_duties, sim_board(c).saved_fan = [7] * 6, 99  # what they come back with
    unmapped_before = len(writes(sim.board(UNMAPPED)))
    log_start = len(log_text())
    proc = start_app()
    try:
        started = poll(lambda: "Sending saved settings" in log_text()[log_start:], 30)
        time.sleep(3)
        sent_while_absent = total_commands()
        for c in MAPPED:
            sim.replug(c)
        plugged = time.time()
        ok = poll(lambda: restored(expected), 40)
        took = time.time() - plugged
        check(f"15a [long] all {len(expected)} chambers absent at start, plugged in together: "
              "each gets its own values within one 30 s interval",
              started and len(expected) == len(MAPPED) and ok and took <= 35 and total_commands() > sent_while_absent,
              f"started {started}; took {took:.1f} s; wrong: "
              f"{[(c, sim_board(c).duties, sim_board(c).fan) for c in expected if [sim_board(c).duties, sim_board(c).fan] != list(expected[c])]}")
        check("15b [long] the unmapped board got no output-changing command", len(writes(sim.board(UNMAPPED))) == unmapped_before,
              str(writes(sim.board(UNMAPPED))[unmapped_before:]))
        time.sleep(5)
        actual = {c: [cmd for _, cmd, _ in writes(sim_board(c))[before_writes[c]:]] for c in MAPPED}
        wanted = {c: ["SETALL " + " ".join(map(str, levels)), f"FAN_SET {fan}"]
                  for c, (levels, fan) in expected.items()}
        check("15d [long] every board got exactly one correct LED and fan command in order",
              actual == wanted, f"wanted {wanted}, got {actual}")
        b = sim_board(2)
        b.saved_duties, b.saved_fan = [7] * 6, 99
        sim.reboot(2)
        rebooted = time.time()
        ok = poll(lambda: [b.duties, b.fan] == [expected[2][0], expected[2][1]], 40)
        took = time.time() - rebooted
        check("15c [long] a board that resets by itself is corrected within one 30 s interval",
              ok and took <= 35, f"took {took:.1f} s; got {b.duties} fan {b.fan}")
    finally:
        kill_app(proc)


def process_phase():
    expected = expected_outputs()
    scramble()
    unmapped_before = len(writes(sim.board(UNMAPPED)))
    log_start = len(log_text())
    proc = start_app()
    try:
        ok = poll(lambda: restored(expected), 35)
        later = log_text()[log_start:]
        check("14c a fresh start sends every chamber its saved settings and resumes the scheduler",
              ok and "Resuming the scheduler" in later and "Scheduler started." in later,
              f"expected {expected}; got {[(sim_board(c).duties, sim_board(c).fan) for c in (1, 2, 3)]}")
        check("14d a board with no saved settings (unmapped) is left alone",
              len(writes(sim.board(UNMAPPED))) == unmapped_before, writes(sim.board(UNMAPPED))[-1:])
    finally:
        kill_app(proc)

    check("14e after kill -9 the saved file is complete and readable", read_saved() is not None)
    expected = expected_outputs()
    scramble()
    proc = start_app()
    try:
        ok = poll(lambda: restored(expected), 35)
        check("14f after kill -9 and a restart every chamber gets its settings back", ok,
              f"got {[(sim_board(c).duties, sim_board(c).fan) for c in (1, 2, 3)]}")
    finally:
        kill_app(proc)

    if LONG:
        long_phase()

    garbage = '{"chamber_1": {"intensity": '  # cut off mid-write, as by a crash in older versions
    with open(appmod.SETTINGS_FILE, "w", encoding="utf-8") as f:
        f.write(garbage)
    before = total_commands()
    log_start = len(log_text())
    proc = start_app()
    try:
        noticed = poll(lambda: "Saved settings could not be read" in log_text()[log_start:], 20)
        time.sleep(10)  # scan, connect, and give it every chance to send something
        folder, name = os.path.split(appmod.SETTINGS_FILE)
        copies = [os.path.join(folder, f) for f in os.listdir(folder) if f.startswith(name + ".bad-")]
        kept = any(open(c, encoding="utf-8").read() == garbage for c in copies)
        check("14g a corrupt settings file: nothing is sent, a timestamped copy is kept, the log says so",
              noticed and total_commands() == before and kept,
              f"noticed {noticed}; commands sent {total_commands() - before}; copies {copies}")
    finally:
        kill_app(proc)


try:
    run_in_mainloop(scenario())
    try:
        root.destroy()
    except tk.TclError:
        pass
    process_phase()
finally:
    try:
        root.destroy()
    except tk.TclError:
        pass
    sim.stop()

failed = [name for name, ok in results if not ok]
print(f"\n{len(results) - len(failed)}/{len(results)} checks passed. Simulator log: {SIM_LOG}")
sys.exit(1 if failed else 0)
