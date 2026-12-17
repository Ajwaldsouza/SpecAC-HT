#!/bin/sh
# Start fans, manual channels and monitoring immediately. The Linux host
# checks timedatectl asynchronously before sending clock-dependent treatments.
# Run by the autostart entry (see deploy/install_autostart.sh), or by hand.

REPO="$(cd "$(dirname "$0")/.." && pwd)"
DATA_DIR="${SPECAC_DATA_DIR:-$HOME/Documents/SpecAC-HT}"
LOG_DIR="$DATA_DIR/logs"
STARTUP_LOG="$LOG_DIR/startup.log"


# An unwritable startup log must not prevent the controller opening for OFF.
if mkdir -p "$LOG_DIR" && ( : >> "$STARTUP_LOG" ); then
    exec >> "$STARTUP_LOG" 2>&1
else
    echo "Cannot open $STARTUP_LOG. Check storage before commissioning." >&2
fi
log() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*"; }

# Never run two copies: they would fight over the serial ports.
if pgrep -f "host/led_control_gui.py" > /dev/null 2>&1; then
    log "SpecAC-HT is already running; not starting another copy."
    exit 0
fi

log "Starting SpecAC-HT from $REPO"
cd "$REPO" || exit 1
# The app keeps its own log in $LOG_DIR/specac.log; anything it prints before that
# (for example a missing Python package) lands in startup.log.
exec python3 host/led_control_gui.py
