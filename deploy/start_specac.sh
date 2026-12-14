#!/bin/sh
# Start SpecAC-HT once the clock is right.
#
# The Raspberry Pi 3 has no battery-backed clock. At boot it starts from the time it
# last saved (fake-hwclock) and is corrected only when it reaches a time server over
# the network. Schedules follow this clock, so this script waits up to
# SPECAC_CLOCK_WAIT seconds (default 120) for the time to be synchronised, then starts
# the app either way. If it starts unsynchronised, schedules correct themselves as soon
# as the clock does.
#
# Run by the autostart entry (see deploy/install_autostart.sh), or by hand.

REPO="$(cd "$(dirname "$0")/.." && pwd)"
DATA_DIR="${SPECAC_DATA_DIR:-$HOME/Documents/SpecAC-HT}"
LOG_DIR="$DATA_DIR/logs"
STARTUP_LOG="$LOG_DIR/startup.log"
WAIT="${SPECAC_CLOCK_WAIT:-120}"

mkdir -p "$LOG_DIR"
log() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*" >> "$STARTUP_LOG"; }

# Never run two copies: they would fight over the serial ports.
if pgrep -f "host/led_control_gui.py" > /dev/null 2>&1; then
    log "SpecAC-HT is already running; not starting another copy."
    exit 0
fi

if command -v timedatectl > /dev/null 2>&1; then
    waited=0
    while [ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" != "yes" ]; do
        if [ "$waited" -ge "$WAIT" ]; then
            log "WARNING: clock still not synchronised after ${WAIT}s (no network?). Starting anyway;" \
                "schedules use the current clock, $(date '+%H:%M'), until it is corrected."
            break
        fi
        sleep 2
        waited=$((waited + 2))
    done
    [ "$waited" -lt "$WAIT" ] && log "Clock synchronised after ${waited}s: $(date '+%Y-%m-%d %H:%M %Z')."
else
    log "timedatectl not found; starting without waiting for the clock."
fi

log "Starting SpecAC-HT from $REPO"
cd "$REPO" || exit 1
# The app keeps its own log in $LOG_DIR/specac.log; anything it prints before that
# (for example a missing Python package) lands in startup.log.
exec python3 host/led_control_gui.py >> "$STARTUP_LOG" 2>&1
