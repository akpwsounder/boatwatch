# BoatWatch

An offline wind and anchor alarm for a boat. It runs on an Android phone in Termux, reads an Ecowitt WS3900 weather station over the phone's hotspot, and shows a dashboard on the phone and on tablets. The tablets are silent monitors; the phone and a watch band are the alarms. A standalone Raspberry Pi version is in planning.

This is a homemade aid, not a replacement for good anchoring and keeping a watch.

## What's here

| Folder | What it is |
|---|---|
| `phone-tablet/` | `bw-phone-setup.py`, the installer for the phone, and `bw-tablet-setup.py`, the installer for tablets. These are the files to download. `src/` holds the scripts packed inside the phone installer, written out so changes are easy to read (generated; don't edit). |
| `pi/` | **BoatWatch Pi**, the standalone Raspberry Pi version: `bw-pi.py` runs on the Pi, and `bw-pi-link-setup.py` sets up a phone or tablet to follow it. Not yet run on real hardware. |
| `tools/` | `bw-tool-forecast-check.py`, run on a computer to compare your wind logs with NWS marine forecasts. |
| `dev/` | `extract.py` regenerates `phone-tablet/src/`, and `build_tablet.py` builds `bw-tablet-setup.py`, both from `bw-phone-setup.py`. Edit only the phone installer, then run both. |
| `CHANGELOG.md` | Every version and what changed, newest first. |

## History

Every saved version of every file is its own commit, from the first wind alarm on 2026-12-04 to today. To get an older version on GitHub: open **Commits** (the clock icon above the file list), click the version you want, click **Browse files**, then open the file and download it.

Commit times before 2026-12-08b are approximate; the order is exact. Before the first installer, most of the phone setup was code pasted into Termux rather than downloaded files. Those steps are rebuilt from the code shown in the chat, in `phone-tablet/early/` (widget buttons in `phone-tablet/early/shortcuts/`). They show what the chat said to run, so if a step was skipped or a paste went wrong, the phone may have differed. The rebuilt scripts stay at their last pasted version once the installers (`install_compass.py` and later) take over. From `install_compass.py` on, the history is exact.

## Names

Every file starts with `bw-` and the device it runs on: `bw-phone-…`, `bw-tablet-…`, `bw-pi-…`, or `bw-tool-…` for a computer. Before 2026-12-08e the installer was called `boatwatch_setup.py`, and the Pi and tool files had other names; the history follows each file across the rename.

## Installing and updating

Install Termux, Termux:API and Termux:Widget from F-Droid first (not the Play Store). Then use the same steps for a first install and for every update.

### Phone

1. Open Termux.
2. Paste these two lines and press Enter:

```
pkill -f 'wind.py|anchor.py|dash.py|watchdog.py'
yes | pkg upgrade; pkg install -y python termux-api curl && curl -L -o bw-phone-setup.py https://raw.githubusercontent.com/akpwsounder/boatwatch/main/phone-tablet/bw-phone-setup.py && python bw-phone-setup.py
```

   The first line stops any running alarms and the dashboard so the update can replace them. On a new phone it does nothing. The second line updates Termux, installs Python, and downloads and runs the newest installer from GitHub.
3. Wait. The first time, Termux tests its download mirrors before it updates, which can take a few minutes. If it asks about a configuration file, press Enter. If a pop-up asks for storage access, tap Allow.
4. It's done when it says **BoatWatch is installed (version ...)**. Check the version matches the newest one in `CHANGELOG.md`.
5. Tap **Boat-Watch** and start your alarms again. **Anchor at last spot** puts the anchor alarm back where it was. On a new phone, add the Boat-Watch and Silence-All buttons first (long-press the home screen, Widgets, Termux:Widget, tasks/), then run **Setup and tools > Run system check**.

If it sits on the same line for more than about 5 minutes, press CTRL then c, run `termux-change-repo`, choose a mirror group near you, and paste the two lines again.

### Tablet

1. Join the phone's hotspot and open Termux.
2. Paste these two lines and press Enter:

```
pkill -f 'tablet_watch.py'
yes | pkg upgrade; pkg install -y python termux-api curl && curl -L -o bw-tablet-setup.py https://raw.githubusercontent.com/akpwsounder/boatwatch/main/phone-tablet/bw-tablet-setup.py && python bw-tablet-setup.py
```

3. Wait for it to finish, the same as on the phone, and check the version.
4. Tap **Tablet-Watch**. On a new tablet, add the Tablet-Watch and Tablet-Dashboard buttons first.

### What the installers keep

Both installers print their version when they finish. The phone installer saves your old scripts to a backup folder first, and keeps your settings, compass calibration, last anchor spot and logs. Your home screen buttons keep working.

### From a downloaded file instead

If you already downloaded the installer (for example an older version from **Commits**), open it with Termux, then run the same stop line followed by the newest download:

```
pkill -f 'wind.py|anchor.py|dash.py|watchdog.py'
python "$(ls -t ~/downloads/bw-phone-setup*.py | head -1)"
```

For a tablet, use `pkill -f 'tablet_watch.py'` and `bw-tablet-setup*.py`.
