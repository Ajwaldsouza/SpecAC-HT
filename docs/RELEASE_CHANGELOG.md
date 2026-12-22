# SpecAC-HT host release v3.0-rc2: engineering change record

**Status: release candidate.** The host software has been verified in software only, against simulated boards. **Hardware commissioning is still outstanding**, so this release is neither hardware-validated nor production-approved. Follow `docs/DEPLOY_AND_TEST.md`, then take the go/no-go decisions in its Part G.

| Item | Value |
|---|---|
| Release tag | `v3.0-rc2`, on branch `review-fixes` |
| Previous deployed version | `v2.0` (commit `ea6ef60`) |
| Previous published branch head | `master` at `6859643`, never tagged and never commissioned |
| Firmware (`microcontroller/main.py`, `pca9685.py`) | **Unchanged** since `v2.0`. Do not reflash |
| Chamber mapping (`microcontroller/microcontroller_serial.txt`) | **Unchanged** since `v2.0` |
| Settings file format | `"format": 1`. `v2.0` exports have no format line. They are imported for review only (see C-3) |
| Supported host | Raspberry Pi OS bookworm (Python 3.11, Tk 8.6, pySerial 3.5 from apt). Python 3.10 also supported |

This document records:
- what changed since `v2.0`;
- why each change was made;
- how each change was verified;
- what remains open.

It is written so that someone can understand the release without access to the review conversations that produced it.

---

## 1. Architecture

### 1.1 Components

| Component | Role |
|---|---|
| `microcontroller/main.py` (MicroPython on XIAO RP2040) | Line protocol over USB serial at 115200 baud: <br>• `SETALL d0..d5` writes six 12-bit duties to the PCA9685 in channel order UV, FAR_RED, RED, WHITE, GREEN, BLUE <br>• `FAN_SET p` sets the fan PWM at 25 kHz <br>• `FAN_STATUS` returns `FAN:<duty%>:<pulses/s>` <br>`SETALL` and `FAN_SET` also save the value to flash, and the board restores it at boot. Replies are `OK` or `ERR:<reason>`. An I²C failure in the middle of `SETALL` leaves the earlier channels already changed. |
| `host/led_control_gui.py` | The Tkinter application. It holds the settings model, the scheduler, persistence and the alerts, plus one `BoardConnection` per board. Each `BoardConnection` has its own worker thread and command queue. |
| `microcontroller/microcontroller_serial.txt` | Strict `chamber:serial` mapping for chambers 1–16. USB serial numbers identify boards. Port names do not. |
| `tools/preflight.py` | Read-only check before migration. It compares USB identities with the mapping and lists any saved state and OFF marker. |
| `tools/legacy_report.py` | Read-only report on a `v2.0` export. |
| `tools/fake_board.py`, `tools/regression.py` | Board simulator (pseudo-terminals) and the end-to-end GUI regression (65 checks). |
| `tools/mutation_check.py` | Fault-injection runner. It reopens 53 protections one at a time, in disposable copies. |
| `host/tests/` | Unit and integration tests (189) against a firmware model in `firmware_rig.py`. |
| `deploy/` | The autostart launcher (`start_specac.sh`), its desktop entry, and the installer. |

### 1.2 Data flow

1. **Editor.** Typed values, times and **En** ticks are *pending edits*, shown in blue. Nothing is sent or saved until **Apply** or **Apply All** is pressed.
2. **Commit.**
   - Apply validates one whole panel. Apply All validates every populated panel.
   - A candidate settings document is built from the *proposed* state. It is **saved before** the GUI commits it and before anything is sent.
   - If any panel is invalid, or the save fails, nothing is committed, saved or sent.
3. **Dispatch.** `apply_settings_to_multiple_boards` computes one six-channel duty tuple per board from the applied settings, the schedule windows, the master switch and the current time. It sets `desired_leds` and bumps a per-kind generation counter, then queues one `SYNC`.
4. **Board worker.** The worker sends the newest unconfirmed LED value, then the fan value. Before every write it checks that the request is still the newest (`still_wanted`). Confirmations are valid only on the connection that produced them.
5. **Reconcile, every 30 s.** Reconcile does three things:
   - re-lists USB identities;
   - resends anything unconfirmed;
   - sends a read-only `FAN_STATUS` health probe.

   Panel status and alerts are derived from acknowledgement, link state and observation, kept separately.

### 1.3 Operational guarantees in this release

Software guarantees that tests enforce (see §4):

1. **Persistence before dispatch.**
   - An ordinary change (Apply, Apply All, fans, scheduler, import, release of OFF) reaches a board only after `settings.json` has been atomically replaced: write to a temporary file, fsync it, rename it, then fsync the folder.
   - A refused change stays pending on screen. A persistent alert explains the refusal.
2. **Emergency OFF is never refused.** All Lights OFF does the following:
   - cancels every outstanding light request;
   - tries to write a separate OFF marker (`settings.json.lights-off`, fsynced), waiting at most 100 ms;
   - requests zeros on every mapped board;
   - then saves `master_on: false`.

   The marker overrides saved lighting at startup. Release is refused until both the OFF state and the marker cleanup are durable.
3. **No stale write.** A command whose request has been replaced is never written. This holds for:
   - a retry;
   - a reconnect;
   - the wait after a lost acknowledgement.

   A pending OFF pre-empts fan retries and health-probe retries on the same board.
4. **Whole-panel treatments only.** Outputs are only ever computed from complete applied panels. Apply All applies all panels or none.
5. **Clock gate.** On the Linux host, scheduled chambers receive no light command until the clock is verified. Verification comes either from `timedatectl` `NTPSynchronized=yes`, or from a supervised, session-only **Verify clock** confirmation. Unscheduled chambers, fans and All Lights OFF keep working.
6. **USB identity.** A board is controlled only when its serial number is mapped and unique and its device path is unique.
   - Colliding, serial-less and unmapped devices are excluded and reported.
   - An incomplete or malformed mapping makes every board read-only.
7. **Honest status.** Green means all of the following:
   - every desired value was acknowledged on the current connection;
   - a health probe within 70 s agreed with the fan target;
   - the fan is turning.

   Light output itself is never measured. The panel says "(not measured)".
8. **Recovery files are never overwritten.**
   - Invalid settings files are copied to `settings.json.bad-<time>-seq<N>`, and the newest 20 are kept even across backward clock steps.
   - Export refuses every `settings.json*` name in the live folder.

What the software **cannot** guarantee:
- that physical light, spectrum or darkness matches an acknowledgement;
- simultaneous updates across 16 boards;
- that a command already being written can be recalled;
- schedule control while the host is not running.

---

## 2. Release history and scope

| Range | Content |
|---|---|
| `v2.0` → `6859643` (`master`, pushed 2026-12-14) | Foundations: tests and simulator; Tk calls kept on the main thread; rotating log; reconnect by serial number; applied settings separated from the screen; resend until confirmed; autosave and resume; autostart on the Pi |
| `d91ff69` → `c5512b6` | Second round: missing chambers shown, simulator data isolated, strict import, legacy preview import, "not set" kept distinct from 0 %, 30 s health check, confirmations tied to the connection |
| `59f8eb7` → `d603bd2` | Corrections of the critical review (§3.2): firmware-faithful test model, pending En, generation checks, independent LED and fan handling, status model, strict startup files, all-or-nothing Apply All, preflight, smaller fixes |
| Stage 1 and Stage 2 (committed in this release) | Corrections of the independent pre-deployment review (§3.1): durable OFF ordering, OFF acknowledgement counts, manual clock verification and escalation, clock-step behaviour, write suppression, USB isolation, storage and backup fixes, startup log, fault-injection runner, release tests |

---

### Changes in v3.0-rc2 since v3.0-rc1

| Item | Detail |
|---|---|
| Problem | Board serial numbers were compared case-sensitively. The mapping holds lowercase serials, as Linux reports them. Windows usually reports the same serials in uppercase, so mapped boards appear as unmapped and read-only |
| Correction | `canonical_serial` converts serials to lowercase in `read_mapping` and `list_board_ports`. Serials that differ only in case now count as duplicates. The mapping file is unchanged |
| Tests | `test_one_mapping_file_identifies_boards_on_linux_and_windows`, `test_serials_differing_only_in_case_are_duplicates`; fault cases M45 and M46. Totals are now 189 unit tests and 53 fault cases |
| Limits | Tested with simulated port listings only, not yet on a Windows PC. On Windows the app has no clock gate, no guard against a second copy and no autostart |

## 3. Corrections

Severity uses the review scale:
- **P0:** unintended output or loss of the treatment;
- **P1:** high operational risk;
- **P2:** medium;
- **P3:** robustness or minor.

### 3.1 Stage 1 and Stage 2: findings of the independent pre-deployment review

#### R-P1-1. Without verified time, scheduled chambers were never commanded, with no override

- **Original behaviour:**
  - On Linux, LED commands to any chamber with an enabled schedule were withheld until `timedatectl` reported `NTPSynchronized=yes`.
  - With no network, they were withheld indefinitely. Apply sent nothing, and a chamber could stay lit past its OFF time with no operator path.
- **Root cause:** the gate failed closed and had no supervised exit.
- **Impact:** a lost photoperiod in every scheduled chamber for as long as NTP was unavailable. Examples: no network after a power cut, a firewall blocking NTP, or NTP disabled.
- **Affected code:** `host/led_control_gui.py`:
  - `needs_clock_check`, `clock_synchronised`;
  - `_watch_clock`, `_clock_result`, `verify_clock`, `_accept_clock`;
  - `_show_alerts`;
  - `create_gui` (the **Verify clock** button).
- **Correction:**
  - The alert names every withheld chamber: "Clock unverified. Previous light may persist in chambers …".
  - After two minutes the alert escalates ("Check time service or verify manually now") and the log records "Clock unverified for two minutes".
  - A **Verify clock** button opens a confirmation that shows the Pi's local date, time and zone.
    - Confirming logs the user ID and the time, and applies the waiting scheduled outputs exactly once, even if the scheduler is stopped.
    - The approval is refused if the wall clock moves more than 5 s while the dialog is open.
    - The approval lasts only for the application session.
  - A late automatic confirmation adds nothing.
  - `clock_synchronised` accepts only exit code 0 with the exact answer `yes`.
- **Why it works:** the operator now has a bounded, logged way out, and nothing approves the clock silently.
- **Behaviour after the correction:**
  - With NTP: unchanged.
  - Without NTP: supervised operation is possible.
  - Unattended operation still needs reliable automatic time after a cold boot. Nobody is present to press the button, and a Pi 3 has no real-time clock.
- **Tests:**
  - `test_session_clock_cancel_overdue_and_racing_automatic_confirmation`;
  - `test_clock_rejects_negative_missing_and_invalid_answers`;
  - `test_pending_clock_defers_timed_board_only_and_restores_while_stopped`;
  - `test_unverified_scheduler_does_not_advance_window_cache`;
  - GUI regression 16a and 16b, which exercise the production startup path with an isolated time source.
- **Remaining limitation:** an unattended cold boot without network holds the scheduled chambers at their flash-restored outputs until someone verifies the clock.
- **Hardware verification:** cold boot with and without network; NTP after reboot (guide F14 and F15).

#### R-P2-1. All Lights OFF and unmapped boards

- **Original behaviour:** OFF skipped unmapped boards, as intended by the read-only rule. With an invalid mapping it reached no board, yet the status said "All mapped lights held OFF."
- **Impact:** an operator could believe every chamber was dark when none was.
- **Decision:** unmapped and ambiguous boards **stay read-only**, including during OFF. Zero light is not chamber-specific, but an unidentified device cannot be tied to a chamber or a treatment, and sending it commands would weaken the identity rule. The reporting was corrected instead.
- **Affected code:** `off_summary`, `_show_alerts`, `toggle_all_lights`.
- **Correction:** OFF now reports the following, and the summary stays visible until release:
  - "OFF requested. N/M mapped boards acknowledged.";
  - "Disconnected: …", "Unconfirmed: …" and "Unmapped, excluded: <serials>";
  - "Verify darkness physically.";
  - with no mapped boards, "No mapped boards available".

  An acknowledgement counts only if it is for the current OFF request on a live connection.
- **Tests:**
  - `test_off_counts_only_current_ack_and_lists_exclusions`;
  - `test_off_only_unmapped`;
  - `test_unmapped_read_only_even_during_master_off`.
- **Remaining limitation:** an unmapped or conflicting board keeps whatever light it has. Darkness must be checked physically.
- **Hardware verification:** OFF on all 16 chambers with a meter (guide F4 and F5).

#### R-P2-2. Clock steps while the scheduler was stopped, and redundant writes

- **Original behaviour:**
  - A wall-clock step of more than 5 s re-applied every scheduled chamber, even with the scheduler stopped.
  - Each automatic evaluation rewrote unchanged values, so each wrote flash.
  - While OFF was held, every transition wrote zeros again.
- **Correction:**
  - `_watch_clock` runs `_run_schedule_check()` only while the scheduler is running.
  - Automatic dispatch (`apply_settings_to_multiple_boards(..., automatic=True)`) skips any board whose desired value and confirmed value already equal the new value on a live connection, with no forced send pending.
  - Explicit actions (Apply, release of OFF, verification, reconnect) still send.
- **Tests:**
  - `test_running_jump_once_and_no_flash_rewrites_during_hold`;
  - `test_off_overrides_clock_gate_and_stays_held_on_sync`;
  - `test_pending_clock_defers_timed_board_only_and_restores_while_stopped`.
- **Hardware verification:** guide F13 and F14 (clock steps with the scheduler running and stopped) and the soak count of `CMD` lines (G2).

#### R-P2-3. The integrated tests never exercised the Linux clock gate

- **Correction:**
  - `tools/regression.py` now replaces `needs_clock_check` and `clock_synchronised` inside its own process only. It starts unverified with a saved scheduled chamber, and checks both that nothing is sent and that the alert names the chamber (16a).
  - It then verifies the clock and checks for exactly one restore (16b).
  - No runtime bypass flag was added to the application.
  - A unit test now covers the "no", wrong exit code, empty and unknown answers.

#### R-P2-4. Deployment guide inaccuracies

- **Correction:** the guide was rewritten for this release. It now:
  - uses Git installation;
  - corrects the section references;
  - describes OFF as covering mapped boards only;
  - adds clock tests, a soak with daily meter readings, and a printable checklist.

#### R-P3-1. OFF waited behind fan or health-probe retries

- **Original behaviour:** an OFF requested while a `FAN_SET` was retrying on a silent board waited for every fan attempt, about 7–10 s.
- **Correction:**
  - `_may_continue(kind, generation)` returns False for fan commands and probes while a forced zero LED request is pending.
  - Retries also re-check before the reconnect and before the retry delay.
  - A probe that yields records no fault.
- **Tests:**
  - `test_off_preempts_fan_retries_then_restores_fan`;
  - `test_off_preempts_health_retry_without_spurious_fault`;
  - `test_replacement_light_precedes_fan_restore_even_when_nonzero`.
- **Remaining limitation:** a command already being written must finish or time out (at most about 1 s per attempt).

#### R-P3-2. OFF dispatched before its marker existed

- **Original behaviour:** zeros were queued before the marker was written. A crash in that window restarted the chambers lit.
- **Correction:**
  - Outstanding light requests are cancelled first.
  - The marker is written on a helper thread, joined for at most 100 ms.
  - Then zeros are queued and the OFF state is saved.
  - Under normal storage the marker, or the saved `master_on: false`, is durable before the first zero is written.
  - While the marker write is still pending, an alert reads "OFF save pending. Restart could restore light. Do not restart.", and every other change is refused.
- **Tests:**
  - `test_marker_precedes_dispatch_under_normal_storage`;
  - `test_blocked_storage_cannot_block_off_or_race_release`;
  - `test_emergency_marker_survives_interruption_before_json_write`.
- **Remaining limitation:** if storage takes longer than 100 ms, darkness is requested before the marker is durable.

#### R-P3-3. A failed marker removal after a successful save

- **Original behaviour:** the change was reported as refused although it was already on disk, and reconcile rewrote the file every 30 s.
- **Correction:** `_clear_hold_marker` is separate from the save.
  - A failure sets `marker_pending` and shows "Settings saved. OFF marker cleanup failed. Release blocked until cleared."
  - Reconcile retries only the cleanup.
  - Release is refused until the cleanup succeeds.
  - Committed changes, such as a fan change, are kept.
- **Tests:**
  - `test_marker_cleanup_does_not_reject_committed_fan_or_release_import`;
  - `test_restart_after_marker_permission_failure_uses_exact_applied_fan`.

#### R-P3-4. Backup rotation after a backward clock step

- **Original behaviour:** after a backward step, the newest backup could be deleted.
- **Correction:**
  - Copies are named `settings.json.bad-YYYYmmdd-HHMMSS-seqN`, with a sequence number that rises across timestamps.
  - Rotation sorts by sequence number.
  - A partial copy is removed, and the folder is fsynced after a copy.
  - Copies made by earlier releases (no `seq`) are pruned first.
- **Tests:**
  - `test_backward_clock_preserves_newest_twenty`;
  - `test_backup_suffix_retention_within_same_second`.

#### R-P3-5. Export could overwrite a recovery copy

- **Correction:** export refuses `settings.json` and any `settings.json.*` name in the live folder.
- **Test:** `test_export_preserves_all_recovery_paths`.

#### R-P3-7. One duplicated USB serial made every board absent

- **Correction:**
  - `partition_ports` quarantines every participant in a collision, including the first. It also quarantines devices with a missing, blank or whitespace-padded serial, and duplicate device paths.
  - The remaining boards keep working.
  - The alert reads "USB devices excluded. …". It lists unmapped devices that appear at runtime ("scan to display"), and clears when the conflict ends.
  - `unique_ports` (used by preflight) still refuses any problem.
  - `list_board_ports` now returns the raw inventory, including devices without serial numbers, so that they are reported rather than silently dropped.
- **Tests:**
  - `test_conflict_isolated_during_scan_inventory_and_reconnect`;
  - `test_missing_serial_visible_and_preflight_refuses_extra_board`;
  - `test_unmapped_hotplug_visible_even_without_rescan`.

#### R-P3-8. Zeros rewritten while OFF was held

Resolved by the write suppression described in R-P2-2.

#### R-P3-9. Directory fsync failure ignored

- **Correction:** `save_settings_file` returns False when the folder sync fails after the rename. The app keeps the committed state, because reverting it would make a different treatment take effect on restart.
  - It shows "Settings replaced. Power-loss recovery uncertain. Check storage and save again."
  - It keeps the OFF marker until a fully durable save.
- **Test:** `test_post_rename_sync_failure_warns_without_splitting_state`.

#### R-P3-13. Nothing tested that the running app refuses an incomplete mapping

- **Correction:** the behaviour was unchanged. A test was added: `test_gui_rejects_incomplete_mapping`.

#### New: the startup log could block the launch

- **Original behaviour:** an unwritable log folder made `start_specac.sh` exit before the controller started, so All Lights OFF was unavailable.
- **Correction:** if the log cannot be opened, the script writes a warning to stderr and still launches. The app's own rotating log falls back to the console.
- **Test:** `test_startup_logging_failure_still_launches_with_isolated_stubs`.

#### New: partial spectrum after a timeout

- **Original behaviour:** after an LED driver error that followed a communication timeout on the same board, no partial-spectrum warning was raised.
- **Correction:** an LED driver error now raises the partial-spectrum alert if it is the first fault of its episode, or if the open fault was a no-answer.
- **Test:** `test_partial_after_timeout_survives_recovery`.

#### New: lost acknowledgement during a USB identity change

- **Correction:** a board that inventory marks as moved or gone (`_reopen`) gets no write until it is reopened. A board seen disconnected is reopened before its next command.

### 3.2 Corrections of the critical review (`59f8eb7` → `d603bd2`)

| ID | Original problem and impact | Root cause | Correction (files and functions) | Tests |
|---|---|---|---|---|
| C-P0.1 (P0) | Ticking **En** committed one channel at once, mixed with the applied values of the other channels. A new or reconfigured chamber was briefly lit (`SETALL …1638…` then 0). This was a regression from an earlier change, and partly pre-existing | En was the only control that committed by itself | En is a pending edit everywhere. Only Apply and Apply All commit the whole panel (`update_channel_schedule`, `refresh_edit_colours`, `panel_title`) | `test_en_on_a_chamber_not_set_is_an_edit_that_sends_nothing`, `test_unticking_first_on_a_configured_chamber_does_not_light_it`, `test_new_chamber_scheduled_outside_its_window_stays_dark_throughout`, `test_old_export_with_en_clicks_sends_nothing_until_apply` |
| C-P0.2 (P1) | A retry resent a value that a newer request had replaced, briefly re-lighting a chamber or delaying OFF | The command bytes were fixed before the retry loop | Per-kind generations, with `still_wanted` checked immediately before every write. A superseded command is not reported as a failure (`_send_receive_command`, `_run_sync`, `_take_pending`) | `test_off_during_buffer_flush_and_during_retry_with_fan_restore`, `test_a_superseded_command_is_not_reported_as_a_failure` |
| C-P0.3 (P1) | The panel showed green from stale or impossible readings | Command acknowledgements and health observations were mixed. Observations had no connection identity. The parser had no range checks | Status model: confirmations per connection (`conn_id`); observations valid for 70 s and only after the current target was acknowledged; readback rule *p or p−1*; range-checked `FAN_STATUS`; stall after 2 readings; at most 3 mismatch resends an hour (`panel_status`, `_run_probe`, `_parse_fan_status`) | `test_readback_rule_is_the_firmware_arithmetic`, `test_readback_that_keeps_changing_is_resent_at_most_three_times_an_hour`, `test_reconnect_invalidates_the_readout_when_the_app_does_not_set_the_fan`, `test_old_stall_never_attributed_to_new_target`, `test_pending_fan_change_hides_old_reading_during_led_fault` |
| C-P0.4 (P1) | An LED driver `ERR` stopped fan control and monitoring for that board | Every failure was treated as "unreachable" | Failures are classified as transport, board error or superseded. A board error on one output lets the other output and the probes continue (`_run_sync`, `_record_failure`) | `test_led_driver_error_still_sets_the_fan_and_keeps_checking_it`, `test_sixteen_transitions_three_faults_with_independent_fans` |
| C-P1.1 (P1/P2) | Startup and Import applied different rules. A misspelt `master_on` could release OFF at startup | One parser, two policies | One validator. Uncertain global switches load nothing. A bad chamber is skipped only after a timestamped backup (`parse_settings_document`, `load_saved_settings`, `keep_bad_copy`) | `test_repeated_app_wide_key_refuses_the_file`, `test_uncertain_app_wide_switches_load_nothing`, `test_every_bad_file_is_kept`, `test_format_must_be_this_version` |
| C-P1.2 (P1) | A leftover `settings.json` was sent at the first start of a migration | No preflight | `tools/preflight.py`. A confirmation lists chambers without values before OFF is released | `test_production_preflight_refuses_bad_mapping_and_bad_usb_identity`; preflight CLI scenarios |
| C-P1.3 (P2) | Apply All applied the valid panels, saved them, then reported the bad one | Each panel was committed as it was validated | Every panel is validated first, then all of them are committed or none (`apply_all_settings`) | `test_one_invalid_panel_changes_nothing_anywhere`, `test_migration_all_16_through_restart` |
| C-P1.4 (docs) | Firmware recovery was overstated (boot fan level, PCA9685 sleep) | Documentation | Claims corrected; items listed as hardware checks | Guide Part F |
| S3 / S4 (P3) | Turn Fans ON overwrote a typed speed. `legacy_report` passed invalid current files | — | The typed value is kept. Current files are validated (exit 1) | `test_turn_fans_on_leaves_a_typed_speed_in_the_box`, `test_legacy_report_refuses_an_invalid_current_file` |
| Persistence | A change was committed and sent, then saved; a failed save only raised an alert | Ordering | `save_settings(**candidate)` before commit and dispatch. The edit stays pending on failure | `test_failed_writes_refuse_all_ordinary_changes`, `test_off_available_even_on_totally_unwritable_storage`, `test_off_survives_failed_rewrite_and_restart` |

Each row corrects a hardware-relevant behaviour, so each needs the matching hardware test in `docs/DEPLOY_AND_TEST.md` Part F.

---

## 4. Traceability: independent pre-deployment review findings

The **Evidence** column cites two kinds of test:
- *independent check*: a scenario in the reviewer's own harness, which has its own firmware model and computes its own expected values;
- *mutant*: a fault-injection case in `tools/mutation_check.py`. Each is detected by the named unit tests.

| Finding | Classification | Justification | Evidence |
|---|---|---|---|
| P1-1 clock gate with no override | **Partially resolved**; unattended part **deferred pending hardware verification** | Supervised override, escalation and chamber list implemented. Without automatic time, an unattended boot still holds the scheduled chambers | M31, M42, M12, M12b; regression 16a/16b; independent checks S1a–S1e |
| P2-1 OFF and unmapped boards | **Intentionally retained behaviour** (read-only); reporting **resolved** | Identity safety outweighs darkening an unknown device. The summary now lists every excluded device | M13b, M34; independent E4 (false claim no longer shown), S8 |
| P2-2 clock step while stopped and redundant writes | **Resolved** | Steps act only while the scheduler runs. Automatic writes of unchanged values are suppressed | M39, M40, M12c; independent S2a, S2b, B2, B9b |
| P2-3 clock gate not in integrated tests | **Resolved** | Regression 16a/16b; tests for the "no" and invalid answers | M31, M12b |
| P2-4 guide inaccuracies | **Resolved** | Guide rewritten for this release | Document review |
| P3-1 OFF behind fan retries | **Resolved** | OFF pre-empts fan and probe retries | M35, M36, M03; independent C1, S5 |
| P3-2 crash before marker | **Resolved**, with an **accepted residual risk** | The marker precedes dispatch under normal storage. Storage slower than 100 ms leaves a window, and an alert is shown | M17, M44; independent S3a, S3b, S9 |
| P3-3 marker unlink failure | **Resolved** | Cleanup is separate, retried, and blocks release | M32; independent S4a, S4b |
| P3-4 backups after a backward clock step | **Resolved** | Rotation by sequence number | M43, M16, M16b; independent F2, F2b |
| P3-5 export over a recovery copy | **Resolved** | All `settings.json.*` names refused | M28; independent F3, F3b |
| P3-6 BOM or inline comment in mapping | **Intentionally retained behaviour** | A strict parser is fail-safe (all boards read-only, with an alert), and preflight refuses the file. Keep the supplied format | Independent E1, E1b |
| P3-7 one duplicate serial disables all | **Resolved** | Only the colliding devices are quarantined | M14, M41, M37; independent E3g, S7 |
| P3-8 zeros rewritten during OFF | **Resolved** | Write suppression | M40; independent B9b |
| P3-9 directory fsync ignored | **Resolved** | Visible warning; marker kept until durable | M38; independent A2 |
| P3-10 invisible reset (same fan, same port) | **Deferred pending a future firmware revision** | The firmware has no status or boot counter | Independent C4 (still shown) |
| P3-11 1 % fan reads as 0 % | **Accepted residual risk**; firmware item deferred | MicroPython PWM arithmetic. Rely on rpm and avoid 1–2 % | Independent D1b (still shown) |
| P3-12 time-zone change while running | **Accepted residual risk** | Python reads the zone at start. The guide says to restart after a zone change | Documentation |
| P3-13 incomplete mapping untested | **Resolved** | New test | M27 |
| A3c storage fully unwritable | **Accepted residual risk** | Neither the marker nor the settings can be written. OFF is still sent, and the alert warns that a restart could restore light | Independent A3a, A3b, A3c |

No finding is **unresolved**.

---

## 5. Verification record for this release

All of the following were executed with simulated boards only, an isolated `HOME`, and temporary data folders. No serial port was opened.

| Check | Command | Result |
|---|---|---|
| v3.0-rc2: unit tests (Python 3.10 and 3.11), GUI regression, fault injection | the same commands as below | 189/189, 65/65, 53/53 |
| v3.0-rc1: unit and integration tests, Python 3.10.10 | `python3 -B -m unittest discover -s host/tests` | 187/187 OK |
| Same, Python 3.11.3 (the Pi version family), pySerial 3.5 | same | 187/187 OK |
| Full GUI regression, real 30 s interval, 16 mapped boards plus 1 unmapped | `python3 -B tools/regression.py --long` | 65/65, about 220 s |
| Fault injection | `python3 -B tools/mutation_check.py` | 51/51 detected by assertion failures |
| Independent reviewer harness (outside the repository) | — | 59/59 guard checks. Of the 17 earlier findings, 12 no longer reproduce. The 5 that still do are classified in §4 |
| Preflight exit codes, 10 simulated inventories | — | 10/10, with no data changes |
| Legacy report on `host/tests/fixtures/*.json` | `python3 tools/legacy_report.py <file>` | 3/3 processed, with the expected warnings |
| Shell syntax | `sh -n deploy/*.sh` | OK |
| Firmware and mapping | `git diff v2.0 -- microcontroller/` | Only the removal of `.DS_Store` |

Hardware commissioning and the soak (guide Parts F and G) are **not yet done**.

---

## 6. Known limits carried into commissioning

- Light output, spectrum and darkness are never measured by the host.
- A board reset that restores older LED values, with the same fan duty and the same port name, cannot be detected (firmware).
- A PCA9685-only power loss leaves its oscillator asleep. Only a board reset fixes it (firmware).
- Flash-save errors are hidden by the firmware, which replies `OK`.
- The 16 boards update at slightly different times. A command already being written cannot be recalled.
- Without automatic time after a cold boot, scheduled chambers hold their last output until an operator verifies the clock.
- Unmapped, conflicting and serial-less devices are never commanded, including by OFF.
- If storage accepts neither the OFF marker nor the settings, a restart can restore earlier light. The operator is warned.
- A fan at 1 % reads 0 % by duty. Fan start below 30 % is not guaranteed.
- Restart the controller after a time-zone change.

Deferred to a future firmware revision, which needs a bench evaluation and then a reflash of all 16 boards:
- a `STATUS` command (boot counter, reset cause, version, last save result, PCA9685 state);
- `OK:SAVEFAIL`;
- PCA9685 wake on SLEEP;
- a fan kick-start;
- the `pca9685.duty()` getter fix.

The PWM frequency, polarity and output mode stay frozen.
