#!/usr/bin/env python3
"""End-to-end regression checks: the real host app against simulated boards.

Runs LEDControlGUI with its window hidden, against tools/fake_board.py: three
boards mapped to chambers 1-3 and one unmapped. Dialogs are answered
automatically and the app's clock is faked, so schedule changes can be
tested without waiting. Every check compares what the simulated boards
actually received with what they should have received.

Run from the repository root (needs a desktop session, because Tk opens a display):
    python3 tools/regression.py
Exit status is 0 when every check passes.
"""
import datetime as dt
import json
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "host"))
sys.path.insert(0, HERE)

import fake_board  # noqa: E402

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
CHAMBER_OF_SIM_BOARD = {1: 1, 2: 2, 3: 3}  # simulator board number -> chamber; board 4 is unmapped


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
    return [appmod.DUTY_CYCLE_LOOKUP[p] for p in percentages]


def sim_board(chamber):
    for number, ch in CHAMBER_OF_SIM_BOARD.items():
        if ch == chamber:
            return sim.board(number)
    return sim.board(4)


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
    app.update_channel_schedule(i, channel)


def panel_text(chamber):
    return app.board_status_labels[index_of(chamber)].cget("text")


def log_text():
    with open(appmod.LOG_FILE, encoding="utf-8") as f:
        return f.read()


def total_commands():
    return sum(len(b.commands) for b in sim.boards)


def errors_shown():
    return [d for d in dialogs if d[0] == "showerror"]


# --- Run ---
serials = fake_board.mapped_serials([1, 2, 3]) + ["SIMUNMAPPED000001"]
sim = fake_board.Simulator(serials, PORTS_FILE, log_path=SIM_LOG, echo=False)
sim.start()

root = tk.Tk()
root.withdraw()
RECONCILE_SECONDS = 5  # the app retries every 30 s; shortened here so the checks run quickly
appmod.TIMINGS['reconcile'] = RECONCILE_SECONDS * 1000
app = appmod.LEDControlGUI(root)


def scenario():
    # 1. Scan at startup
    ok = yield wait(lambda: len(app.boards) == 4 and not app.background_operations.get("scan"), 20)
    found = [b.chamber_number for b in app.boards]
    check("1 scan finds chambers 1-3 and gives the unmapped board a temporary ID",
          ok and found[:3] == [1, 2, 3] and found[3] >= 1000, f"found {found}")

    # 2. Apply one chamber
    levels_1 = [10, 20, 30, 40, 50, 60]
    set_levels(1, levels_1)
    app.apply_board_settings(index_of(1))
    ok = yield wait(lambda: sim_board(1).duties == duties(levels_1), 10)
    check("2 Apply sends the right SETALL to that chamber only",
          ok and sim_board(2).commands == [], f"chamber 1 got {sim_board(1).duties}")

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
    ok = yield wait(lambda: all(b.duties == [0] * 6 for b in sim.boards), 10)
    check("3b All Lights OFF sets every channel to 0", ok, sim.status())
    app.toggle_all_lights()
    ok = yield wait(lambda: sim_board(1).duties == duties(levels_1) and sim_board(2).duties == duties(levels_2), 10)
    check("3c All Lights ON restores the values", ok, sim.status())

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
    set_clock("12:00")

    # 5. Fans
    app.fan_speed_var.set("40")
    app.apply_fan_settings()
    ok = yield wait(lambda: all(b.fan == 40 for b in sim.boards), 10)
    check("5a Apply Fans sets every fan to 40%", ok, sim.status())
    app.toggle_all_fans()
    ok = yield wait(lambda: all(b.fan == 0 for b in sim.boards), 10)
    check("5b Turn Fans OFF sets every fan to 0%", ok, sim.status())
    app.toggle_all_fans()
    ok = yield wait(lambda: all(b.fan == 40 for b in sim.boards), 10)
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

    # 7. Rescan
    before = [list(b.duties) for b in sim.boards]
    app.scan_boards()
    ok = yield wait(lambda: len(app.boards) == 4 and not app.background_operations.get("scan"), 20)
    yield pause(1.0)
    check("7a Rescan finds the boards again and leaves their outputs alone",
          ok and [b.duties for b in sim.boards] == before, sim.status())
    # 10. A board that stops answering: no popup, its own panel shows it, the log records it
    yield pause(1.0)
    for chamber, levels in ((1, levels_1), (2, levels_2), (3, levels_3)):
        set_levels(chamber, levels)  # a rescan currently resets the screen to 0 (fixed in step 6)
    app.toggle_all_lights()  # off, so every chamber gets a command
    ok = yield wait(lambda: all(b.duties == [0] * 6 for b in sim.boards), 15)
    ok = ok and (yield wait(lambda: all(panel_text(c).startswith("OK") for c in (1, 2, 3)), 5))
    check("10a every chamber panel shows OK after a successful command", ok,
          str({c: panel_text(c) for c in (1, 2, 3)}))
    sim.mute(2)
    app.toggle_all_lights()  # on again
    ok = yield wait(lambda: panel_text(2).startswith("No response since"), 25)
    check("10b a muted chamber shows 'No response since' in its own panel", ok, panel_text(2))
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
    ok = yield wait(lambda: panel_text(2).startswith("No response"), 25)
    check("11a an unplugged chamber shows 'No response' in its panel", ok, panel_text(2))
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
    sent_before, errors_before = len(sim_board(1).commands), len(errors_shown())
    app.apply_board_settings(i1)
    yield pause(1.0)
    refused = len(errors_shown()) == errors_before + 1 and len(sim_board(1).commands) == sent_before
    check("12e Apply refuses an incomplete time with a message and sends nothing", refused,
          f"errors {len(errors_shown()) - errors_before}, commands sent {len(sim_board(1).commands) - sent_before}")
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
    sent_1, sent_3 = len(sim_board(1).commands), len(sim_board(3).commands)
    yield pause(RECONCILE_SECONDS * 2 + 1)
    check("13c once a chamber has confirmed its values nothing more is sent",
          len(sim_board(1).commands) == sent_1 and len(sim_board(3).commands) == sent_3,
          f"extra commands: chamber 1 {len(sim_board(1).commands) - sent_1}, chamber 3 {len(sim_board(3).commands) - sent_3}")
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
    sends = log_text()[log_before:].count("CMD chamber=3 ")
    check("13d five Applies to a slow chamber end on the last value without sending all five",
          ok and sends <= 2, f"commands sent {sends}; got {sim_board(3).duties}")

    # 7b. Close the app
    final = [list(b.duties) for b in sim.boards]
    count = total_commands()
    app.on_closing()
    time.sleep(1.0)
    check("7b Closing the app sends nothing; boards keep their last values",
          total_commands() == count and [b.duties for b in sim.boards] == final, sim.status())

    check("8 no error dialogs appeared", not errors_shown(), str(errors_shown()))
    check("9 no Tk calls from background threads", not offthread_tk_calls,
          "; ".join(sorted(set(offthread_tk_calls))))


try:
    run_in_mainloop(scenario())
finally:
    try:
        root.destroy()
    except tk.TclError:
        pass
    sim.stop()

failed = [name for name, ok in results if not ok]
print(f"\n{len(results) - len(failed)}/{len(results)} checks passed. Simulator log: {SIM_LOG}")
sys.exit(1 if failed else 0)
