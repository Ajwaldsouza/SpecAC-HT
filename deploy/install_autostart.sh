#!/bin/sh
# Make SpecAC-HT start by itself when the Pi's desktop starts, and check the setup.
# Run it as the user who logs in to the desktop (not with sudo):
#     sh deploy/install_autostart.sh
# To undo: rm ~/.config/autostart/specac-ht.desktop

REPO="$(cd "$(dirname "$0")/.." && pwd)"
AUTOSTART_DIR="$HOME/.config/autostart"
problems=0

mkdir -p "$AUTOSTART_DIR"
sed "s|@REPO@|$REPO|g" "$REPO/deploy/specac-ht.desktop" > "$AUTOSTART_DIR/specac-ht.desktop"
chmod +x "$REPO/deploy/start_specac.sh"
echo "Installed $AUTOSTART_DIR/specac-ht.desktop (starts $REPO/deploy/start_specac.sh)"

# Checks only; nothing below changes the system.
if ! python3 -c "import serial, tkinter" 2>/dev/null; then
    echo "MISSING: Python packages. Run: sudo apt install python3-serial python3-tk"; problems=1
fi
if ! id -nG | tr ' ' '\n' | grep -qx dialout; then
    echo "MISSING: '$(id -un)' is not in the dialout group, so the boards' serial ports cannot be opened."
    echo "         Run: sudo usermod -aG dialout $(id -un)   then log out and back in (or reboot)."; problems=1
fi
if [ ! -f "$REPO/microcontroller/microcontroller_serial.txt" ]; then
    echo "MISSING: $REPO/microcontroller/microcontroller_serial.txt (chamber numbers)"; problems=1
fi
if command -v raspi-config > /dev/null 2>&1; then
    # 0 = autologin on for the current boot mode
    if [ "$(sudo -n raspi-config nonint get_autologin 2>/dev/null)" = "1" ]; then
        echo "CHECK:   desktop auto-login appears to be off. Without it nothing starts until someone logs in."
        echo "         Turn it on with: sudo raspi-config  ->  System Options  ->  Boot / Auto Login  ->  Desktop Autologin"
    fi
fi
echo "Time zone: $(timedatectl show -p Timezone --value 2>/dev/null || echo unknown)  (schedules follow this local clock)"

[ "$problems" -eq 0 ] && echo "Setup looks complete. Reboot to test: the app should open by itself and resume."
exit "$problems"
