# BoatWatch change log

Every saved version of every BoatWatch file, newest first. Updated with every change.

- **Phone and tablet:** `phone-tablet/bw-phone-setup.py` and `phone-tablet/bw-tablet-setup.py` (called `boatwatch_setup.py` before 2026-12-08e), the installers you download, built from the code in `phone-tablet/src/` (from 2026-12-08g). Before it existed, the phone was set up with the separate files in `phone-tablet/early/`.
- **Pi:** `pi/bw-pi.py` runs on the Raspberry Pi; `pi/bw-pi-link-setup.py` sets up a phone or tablet to follow it (called `boatwatch.py` and `boatwatch_link_setup.py` before the rename).
- **Tools:** `tools/bw-tool-forecast-check.py` runs on a computer (called `wind_vs_forecast.py` before the rename).

Each row is one commit. Rows marked (testing) are on the dev branch and not yet in the main install. Dates before 2026-12-08b are approximate; the order is exact.

| Date | Part | Version | Changes |
|---|---|---|---|
| 2026-12-08 | Phone and tablet | 2026-12-08k (testing) | **Settings in the dashboard.** Setup and tools > Settings changes alarm volume, rounds per burst, pause between bursts, how long Silence lasts, the no-data and GPS-lost times, how often GPS is checked, the Fit to boat margin, the low battery level, the compass declination and the weather advisory levels, with no reinstall. The alarms pick up changes within a few seconds. Changed settings show in yellow with their default, Reset all to defaults undoes them, and Backup saves them. All defaults are the same as before. **Code:** every setting is listed once in `settings.py`, and the dashboard page, style, script and guide are now their own files in `web/` (installed to `~/bw-web`) instead of text inside `dash.py`, which went from 1,250 to 530 lines. Tested to send the same alarm commands as 08j. |
| 2026-12-08 | Phone and tablet | 2026-12-08j | **System check: weather station time fixed.** It now uses the time of the last reading logged from the station. Before, it used a status file the wind script also updates when it starts, so after a restart it could say "Last reading 61 s ago" with no station connected. When the station is late it now says how long ago in minutes or hours. Includes 08i. |
| 2026-12-08 | Phone and tablet | 2026-12-08i | **Shared code in one place.** Sounding an alarm (notification, vibration, spoken reason, watch band buzz), running a Termux command and sharing the sounding alarm with the dashboard were copied into the wind alarm, anchor alarm and watchdog. They now live once in `boatstatus.py`. The anchor alarm uses the position, distance and coordinate helpers from `nav.py` instead of its own copies. About 70 fewer lines. Tested to send exactly the same alarm commands as before. |
| 2026-12-08 | Phone and tablet | 2026-12-08h | **Lighter dashboard, for battery.** Each log file is read once, then only the lines added since, instead of re-reading 12 hours of wind and GPS logs every 5 seconds for every screen showing the dashboard. Screens ask only for rows newer than the ones they have (about 225 KB each time before, now a few hundred bytes), weather charts are only sent when they change, the page redraws only when something changed, and running-alarm checks are reused for 3 seconds. Looks and works the same. |
| 2026-12-08 | Phone and tablet | 2026-12-08g | **Code is now kept as normal files.** `phone-tablet/src/` is the real code (scripts, icons, installer steps and version), and `dev/build.py` packs it into both installers. Before, the code lived inside the installer as long text strings. Tested to install exactly the same files as 08f. No change to how anything works. GitHub tidy-up: README sections for the main and dev branches, shorter history notes, old build scripts removed. |
| 2026-12-08 | Docs | README | **Install steps** on GitHub now start with the stop line, then the GitHub install line, and the same steps cover a first install and every update, with what to expect and what to do after. |
| 2026-12-08 | Phone and tablet | 2026-12-08f | **Anchor here shows distance and swing right away:** distance, farthest swing and the GPS age now show as soon as the first fix arrives. The startup fix is logged right away, a fresh fix from the wind alarm is used if there is one, and the old anchor track is no longer shown while waiting. When Android leaves a GPS request unanswered, a last known fix under 30 seconds old is used. The radius shows right away. |
| 2026-12-08 | Pi | bw-pi.py 8, bw-pi-link-setup.py 3 | **Named BoatWatch Pi** so it isn't confused with the phone version: dashboard title, shore radio messages, phone and tablet alerts ("BoatWatch Pi alarm") and the Wi-Fi name in the link's instructions (`BoatWatch-Pi`). Settings move to `~/bw-pi/settings.json`, matching the build guide's new `~/bw-pi` folder. |
| 2026-12-08 | Phone and tablet | 2026-12-08e | **Separate tablet installer**, `bw-tablet-setup.py` (30 KB instead of 300 KB), built from the phone installer by `dev/build_tablet.py` so the two always match. Top comments and the forecast tool's usage lines updated for the new names. The phone installer still accepts `tablet`. No change to how anything works. |
| 2026-12-08 | All | Rename | **Files renamed** so each name says which device it's for: `bw-phone-setup.py`, `bw-pi.py`, `bw-pi-link-setup.py`, `bw-tool-forecast-check.py`. Contents unchanged. |
| 2026-12-08 | Phone and tablet | 2026-12-08d | **Stop all alarms** button moved to the top of the dashboard, next to the clock button, with an on-page Yes/Cancel confirmation that closes by itself after 10 seconds. |
| 2026-12-08 | Phone and tablet | 2026-12-08c | **Last update tile** only turns red when data that a running alarm or monitor needs is late: GPS for the anchor alarm, wind for the wind alarm or Monitor. Feeds not in use show "(off)". |
| 2026-12-08 | Phone and tablet | 2026-12-08b | **Anchor alarm Silence fix:** Silence is checked again right after each GPS request, so a tap during a long GPS wait no longer gets one more alarm round. |
| 2026-12-08 | Phone and tablet | 2026-12-08a | **Dashboard server auto-restart:** while an alarm or Monitor runs, it checks once a minute that the dashboard server is up and restarts it after two failed checks, logging to `~/dash.log`. **Server down warning** on the Last update tile. |
| 2026-12-07 | Phone and tablet | 2026-12-07t | The dashboard decides the anchor alarm is on from its anchor position and a fresh heartbeat, not from GPS rows or process names, so a poor GPS fix no longer makes it look off. |
| 2026-12-07 | Phone and tablet | 2026-12-07s | **Dashboard reorganized** into Wind, Anchor and Weather sections with tiles, and a Last update tile at the top. |
| 2026-12-07 | Phone and tablet | 2026-12-07r | **Tap a chart** for a pop-up with the day, time and values, kept inside the chart. |
| 2026-12-07 | Phone and tablet | 2026-12-07q | With the anchor alarm off, the swing plot and Farthest swing are cleared ("No anchor alarm running"), and Max gust covers the last 12 hours. |
| 2026-12-07 | Phone and tablet | 2026-12-07p | **Clock button** at the top of the dashboard switches between AM/PM and 24-hour times, remembered on each device. |
| 2026-12-07 | Phone and tablet | 2026-12-07o | **Times in AM/PM** on the dashboard, notifications and Termux messages. Log files keep 24-hour timestamps so they sort correctly. |
| 2026-12-07 | Phone and tablet | 2026-12-07n | **Boat icon shows bow direction** on the swing plot, from the compass, or estimated toward the anchor when there's no compass heading. |
| 2026-12-07 | Phone and tablet | 2026-12-07m | **12 h / 24 h / 48 h buttons** for the weather charts, remembered on each device. |
| 2026-12-07 | Phone and tablet | 2026-12-07l | **Opens in Monitor** when the dashboard starts and no wind script is running. **Pressure tile** shows the 3-hour and last-hour change, "speeding up", and a plain-language outlook. |
| 2026-12-07 | Phone and tablet | 2026-12-07k | **New anchoring starts a fresh track** unless the position is exactly the same. The installer clears leftover alarm files and stops the watchdog when no alarms are running, so updating no longer sets off a watchdog alarm. |
| 2026-12-07 | Phone and tablet | 2026-12-07j | **Max gust tile** counts from when the current anchor spot was set, like Farthest swing. |
| 2026-12-07 | Phone and tablet | 2026-12-07i | **All charts show the last 12 hours** across every log file, so stopping, restarting or switching to Monitor no longer resets them. Swing plot shows only the most recent anchor spot. |
| 2026-12-07 | Phone and tablet | 2026-12-07h | **Swing plot zoom:** Fit track / Full circle and + / − zoom, remembered on each device. |
| 2026-12-07 | Phone and tablet | 2026-12-07g | **Anchor at last spot** button: restarts the anchor alarm at the saved position and radius, which survive a Stop, a dead battery and a phone restart. Asks first if the spot is over a mile away. Type **L** in Anchor-Set for the same thing. |
| 2026-12-07 | Phone and tablet | 2026-12-07f | **Dashboard keeps the phone awake:** Boat-Dashboard holds Termux's wake lock, and stopping alarms only releases it if the dashboard isn't running. |
| 2026-12-07 | Phone and tablet | 2026-12-07e | **Tablet-Dashboard finds the phone:** checks the saved phone address, scans the network if it no longer works, and shows a message if it still can't find the phone. |
| 2026-12-07 | Phone and tablet | 2026-12-07d | **House Wi-Fi mode:** on the house Wi-Fi, the bow is taken as 90° and the compass is ignored, GPS speed and course are set to zero, and logs mark these readings (`heading_src` = 3). Set it under Setup and tools with **Use current Wi-Fi**. |
| 2026-12-07 | Phone and tablet | 2026-12-07c (rebuild) | Same version number, rebuilt with **Fix-IP for the home Wi-Fi**: uses the hotspot address when the hotspot is on, otherwise the phone's Wi-Fi address. Fix-IP was the only change. |
| 2026-12-07 | Phone and tablet | 2026-12-07c | **Anchor alarm box** at the top of the anchor section: ON (radius, coordinates in chartplotter format, distance and time), SOUNDING (with the reason) or OFF. |
| 2026-12-07 | Phone and tablet | 2026-12-07b | **Cabin temperature warning turned off.** The cabin tile still shows the temperature but never turns yellow or notifies. |
| 2026-12-07 | Phone and tablet | 2026-12-07 | **Weather section:** pressure with its 3-hour trend, air temperature and dew point, humidity, rain, and cabin temperature and humidity. 12-hour pressure and air/dew point charts. Weather advisory banner and notifications for fast pressure falls, freezing spray, fast rises, fog and a cold cabin. System check gained a "Pressure and humidity" line. |
| 2026-12-07 | Pi | boatwatch.py 7 | **Battery voltage** from a Victron Smart Battery Sense over Bluetooth, shown on the Pi dashboard, with an optional low-voltage alarm. |
| 2026-12-07 | Tools | wind_vs_forecast.py | **Forecast check** (`wind_vs_forecast.py`): compares logged wind with archived NWS marine zone forecasts. Works out open water versus coves from the coastline, finds the marine zone, and reports forecast accuracy and which forecasts went with bad trips (from an optional `trips.csv`). |
| 2026-12-05 | Pi | boatwatch.py 6 | **Shore alerts** over a Meshtastic radio: alarm messages to a pocket radio ashore, repeated every 5 minutes while sounding, plus all-clear and an hourly OK. Runs fine with no radio. |
| 2026-12-05 | Pi | boatwatch.py 5 | **Compass** (Adafruit BNO085): boat heading and true wind direction, set from GPS course or a typed heading, with reverse and save-calibration buttons. |
| 2026-12-05 | Pi | boatwatch_link_setup.py 2 | Pi-Silence also quiets any old phone alarms still running, so it's the only Silence button needed. |
| 2026-12-05 | Pi | boatwatch_link_setup.py 1 | **Pi link** for the phone and tablets (`boatwatch_link_setup.py`): follows the Pi, alarms on the device when the Pi alarms, and alarms if the Pi can't be reached. Silencing on any device silences the Pi. |
| 2026-12-05 | Pi | boatwatch.py 4 | Status tells silenced alarms apart from ones still sounding. |
| 2026-12-05 | Pi | boatwatch.py 3 | **Pi dashboard** for the phone and tablets, with the same controls as the phone version. Button: short press silences, hold 3 s sets the anchor. Radius starts at 300 ft until you tap Fit. |
| 2026-12-05 | Pi | boatwatch.py 2 | Gives the console time to report after startup before warning about missing wind data. |
| 2026-12-05 | Pi | boatwatch.py 1 | **First Pi program** (`boatwatch.py`): wind alarm from the WS3900, anchor alarm from a USB GPS, a 12 V buzzer and a Silence button, with a status page. |
| 2026-12-05 | Phone and tablet | 2026-12-05d | **Dashboard starts the watchdog** when an alarm is running and the watchdog isn't. |
| 2026-12-05 | Phone and tablet | 2026-12-05c | **Renamed to BoatWatch** everywhere: dashboard and guide titles, spoken alarms, watchdog notification, installer messages and restore files. The home screen button keeps its old file name so existing shortcuts still work. |
| 2026-12-05 | Phone and tablet | 2026-12-05b | **Radius-Fit button:** sets the anchor radius to the boat's current distance from the anchor plus 25 ft. |
| 2026-12-05 | Phone and tablet | 2026-12-05 | **First single installer** (`boatwatch_setup.py`): one file sets up the phone (wind alarm, anchor alarm, dashboard, watchdog, widget buttons and icons) or, with `tablet`, a silent tablet monitor. Replaces all the earlier installers. Saves old files to a backup folder first. |
| 2026-12-05 | Phone | install_full.py V6 | Guide updated for silent tablets: any number of tablets can monitor and control the phone. |
| 2026-12-05 | Tablet | tablet_install.py V3 | **Tablets become silent monitors:** they mirror the phone's status and show when an alarm is sounding, but never make sound. The phone and watch band are the alarms. |
| 2026-12-05 | Tablet | tablet_install.py V2 | Tablet gets its own icons and buttons: Tablet-Watch, Tablet-Stop, Tablet-Dashboard and Tablet-Silence. |
| 2026-12-05 | Phone | install_restore.py | **Restore**: adds `restore.sh` and `RESTORE.txt`, and Backup saves them with every backup. |
| 2026-12-05 | Phone | icon_install.py V2 | **Color-coded home screen icons** for the widget buttons, with the text clear of the Termux badge. |
| 2026-12-05 | Tablet | tablet_install.py V1 | **First tablet installer**: the tablet repeats and controls the boat phone's alarms. |
| 2026-12-05 | Phone | install_full.py V5 | The sounding alarm is shared with the dashboard and tablet, and the dashboard gets control buttons. First version sent with the **Wind-Set** button (type any limits, like `18 12`). V4 was built during the chat but never sent as a file. |
| 2026-12-05 | Phone | install_full.py V3 | **Wind-Monitor**: wind readings, true wind and dashboard with no wind alarm, for underway. With no anchor alarm running, the dashboard shows the last 3 hours. |
| 2026-12-05 | Phone | install_full.py V2 | Alarm volume is set once per session, so turning it down with the volume buttons during an alarm sticks. |
| 2026-12-05 | Phone | install_full.py V1 | **First full installer** (`install_full.py`): installs every script and button in one consistent version and saves the old files to a backup folder first. |
| 2026-12-05 | Phone | watchdog.py | Updated `watchdog.py` on its own. |
| 2026-12-05 | Phone | install_resume.py | **Auto-resume after a restart**, a watchdog charging fix, and a **Silence-All** button. |
| 2026-12-05 | Phone | install_watchdog.py | **Watchdog** installer: alarms if the wind or anchor alarm stops running, or the phone is unplugged or low on battery. Dashboard polish. |
| 2026-12-05 | Phone | nav.py | Updated `nav.py` (compass and true wind) on its own. |
| 2026-12-05 | Phone | install_compass.py | **Compass and true wind** installer: adds `nav.py` and `compass_cal.py` and updates the wind, anchor, dashboard and logging scripts. True wind uses the phone's compass and GPS course. |
| 2026-12-05 | Phone | heading.py 2 | Compass test changed for a phone lying flat with its top toward the bow. |
| 2026-12-05 | Phone | heading.py 1 | **Compass test** (`heading.py`): prints the phone's compass heading, for a phone standing upright with its back toward the bow. |
| 2026-12-05 | Phone | buttons 8 | **Wind-Test-0-0** replaces Wind-Test-1-1: alarms on any reading, even dead calm. |
| 2026-12-05 | Phone | wind.py 6, anchor.py 5 | **Watch band alarm:** each alarm burst also starts a 2 second Clock timer, which rings the phone and buzzes the band. Applied by `patch_band.py`. |
| 2026-12-05 | Phone | wind.py 5, anchor.py 4 | Alarm notifications get their own **sound and vibration**. |
| 2026-12-05 | Phone | buttons 7 | **Backup** button: saves every script and button to a dated file in the BoatBackup folder. |
| 2026-12-05 | Phone | dash.py 5 | Guide updated: Fix-IP, a table of every button, and how to change console settings by hand. |
| 2026-12-05 | Phone | buttons 6 | **Fix-IP** button, and every wind button runs Fix-IP before it starts the alarm. |
| 2026-12-05 | Phone | fixip.py 2 | Fix-IP reads the hotspot address straight from the phone's network interface, with no extra packages needed. |
| 2026-12-05 | Phone | fixip.py 1 | **First Fix-IP** (`fixip.py`): finds the Ecowitt console on the hotspot and points its Customized upload at the phone's current address, using the console's local API. Only writes when the current settings read back exactly as expected. |
| 2026-12-05 | Phone | checkip.py | **Check-IP** button (`checkip.py`): warns when the hotspot address no longer matches the one saved for the console. |
| 2026-12-05 | Phone | buttons 5 | **Wind-10-5** button for glass-calm nights at short scope. |
| 2026-12-05 | Phone | radius.py 2 | **Radius-Set** button: type an exact anchor radius in feet. |
| 2026-12-05 | Phone | buttons 4 | **Boat-Help** button opens the guide. Log file names include seconds, so two anchorings in the same minute get separate logs. |
| 2026-12-05 | Phone | dash.py 4 | **Guide and checklists page** (`/help`) added to the dashboard: nightly setup, buttons, what to do when it alarms, scope and troubleshooting. |
| 2026-12-05 | Phone | dash.py 3 | Dashboard shows **only the current anchoring**: the newest anchor log, and wind since that anchor was set. |
| 2026-12-05 | Phone | radius.py 1 | **Radius+5 and Radius-5** buttons (`radius.py`) change the running anchor alarm's radius. `patch_radius.py` makes `anchor.py` read the radius from `~/.anchor_radius`, and Anchor-Stop removes that file. |
| 2026-12-05 | Phone | dash.py 2 | Dashboard estimates **true wind direction** at anchor, assuming the bow points toward the anchor. |
| 2026-12-05 | Phone | buttons 3 | **Boat-Dashboard** button: starts `dash.py` and opens it in Chrome. |
| 2026-12-05 | Phone | dash.py 1 | **First dashboard** (`dash.py`): a page on the phone at port 8081 showing the last 12 hours of wind and anchor logs. |
| 2026-12-04 | Phone | boatlog.py 1 | **Logging** (`boatlog.py`): every wind reading (with direction, temperature, pressure and humidity) and every anchor GPS check is saved to CSV files in the BoatLog folder. Applied to the alarms by `patch_log.py`. |
| 2026-12-04 | Phone | anchor.py 3 | GPS fixes **without an accuracy value** count as 10 m, ready for a Bluetooth GPS through a mock location app. |
| 2026-12-04 | Phone | boatstatus.py 1 | **One combined status notification** for wind and anchor (`boatstatus.py`), so the two no longer swap places. Applied to the alarms by `patch_status.py`; each Stop button clears only its own line. |
| 2026-12-04 | Phone | anchor.py 2 | Anchor position entered **on one line**, in degrees and minutes or decimal degrees, shown back in chartplotter format, with a warning if it is more than a mile from the phone. |
| 2026-12-04 | Phone | anchor.py 1 | **First anchor alarm** (`anchor.py`): enter the anchor's position (or use the current GPS position) and a radius in feet. Checks GPS every 15 seconds and alarms after two readings outside the circle, or after 3 minutes without a good fix. Anchor-Set and Anchor-Stop buttons; the Stop buttons only release the wake lock when neither alarm is running. |
| 2026-12-04 | Phone | buttons 2 | **Wind-Test-1-1** button: alarms on any wind of 1 kt or more, for testing. |
| 2026-12-04 | Phone | wind.py 4 | **Live status notification** with wind, gust, max gust and the time of the last reading. Wind-Stop clears it too. |
| 2026-12-04 | Phone | buttons 1 | **Home screen buttons** (Termux:Widget): Wind-15-10, Wind-20-15, Wind-25-20, Wind-30-25 and Wind-Stop. |
| 2026-12-04 | Phone | wind.py 3 | **Calmer alarm:** about a minute of alarm, then a 5 minute pause while it stays windy. Volume 10 of 15, the notification can be swiped away, and the no-data alarm waits for the station's first reading. |
| 2026-12-04 | Phone | wind.py 2 | Alarms on **gust or sustained wind**, with two limits, gust first (15 and 10 kt by default). |
| 2026-12-04 | Phone | wind.py 1 | **First wind alarm** (`wind.py`): listens on port 8080 for the Ecowitt console's uploads and alarms (notification, vibration and a spoken alarm) when gusts reach a limit in knots. Silence quiets it for 15 minutes, and it alarms if the station stops sending for 5 minutes. |
