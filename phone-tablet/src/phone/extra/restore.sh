#!/data/data/com.termux/files/usr/bin/bash
# BoatWatch restore. In Termux, run:   bash ~/storage/shared/BoatBackup/restore.sh
# To use an older backup:               bash ~/storage/shared/BoatBackup/restore.sh <file>
D=~/storage/shared/BoatBackup
f="${1:-$(ls -t "$D"/boatwatch-*.tar.gz 2>/dev/null | head -1)}"
if [ -z "$f" ] || [ ! -f "$f" ]; then
  echo "No backup found in $D. Copy a boatwatch-....tar.gz file into the BoatBackup folder first."
  exit 1
fi
echo "Restoring BoatWatch from: $(basename "$f")"
echo
echo "== 1/4 Updating Termux (a few minutes) =="
yes | pkg update
yes | pkg upgrade -y
echo "== 2/4 Installing Python and Termux:API tools =="
pkg install -y python termux-api procps
echo "== 3/4 Restoring scripts and buttons =="
if ls ~/*.py >/dev/null 2>&1; then
  old=~/before_restore_$(date +%Y%m%d_%H%M%S).tar.gz
  (cd ~ && tar -czf "$old" *.py .shortcuts bw-web .bw_settings.json 2>/dev/null)
  echo "Your previous files were saved to $old"
fi
tar -xzf "$f" -C ~
chmod +x ~/.shortcuts/* ~/.shortcuts/tasks/* 2>/dev/null
echo "Restored: $(ls ~/*.py | wc -l) scripts, $(ls ~/.shortcuts | grep -v -c tasks) buttons"
echo
echo "== 4/4 Finish on the phone (see RESTORE.txt in the BoatBackup folder) =="
echo " - Termux:API and Termux:Widget installed from F-Droid (same source as Termux)"
echo " - Termux and Termux:API: Battery Unrestricted, notifications on, Appear on top"
echo " - Termux:API location: Allow all the time, precise on"
echo " - Device care, Auto optimization: Auto restart off. Software update: Auto download off"
echo " - Do not disturb allows Alarms. Hotspot timeout: Never"
echo " - Galaxy Wearable: Termux:API notifications on (band uses the Clock timer)"
echo " - Add the widget buttons to the home screen"
echo " - Hotspot on, console powered, then tap Fix-IP"
[ -f ~/.compass_offset ] || echo " - Compass not calibrated: run Compass-Cal on the boat"
echo " - Test: Wind-Test-0-0, then Wind-Stop"
echo
echo "Done."
