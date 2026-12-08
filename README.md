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

## Installing

Requires Termux, Termux:API and Termux:Widget from F-Droid.

**First install, straight from GitHub.** On a new phone, open Termux and paste this one line. It updates Termux, installs Python and downloads and runs the newest installer:

```
yes | pkg upgrade; pkg install -y python termux-api curl && curl -L -o bw-phone-setup.py https://raw.githubusercontent.com/akpwsounder/boatwatch/main/phone-tablet/bw-phone-setup.py && python bw-phone-setup.py
```

On a tablet, the same line with the tablet installer:

```
yes | pkg upgrade; pkg install -y python termux-api curl && curl -L -o bw-tablet-setup.py https://raw.githubusercontent.com/akpwsounder/boatwatch/main/phone-tablet/bw-tablet-setup.py && python bw-tablet-setup.py
```

To update later, paste the same line again.

**From a downloaded file instead.** **Phone:** download `phone-tablet/bw-phone-setup.py`, open it with Termux, then run:

```
pkill -f 'wind.py|anchor.py|dash.py|watchdog.py'
python "$(ls -t ~/downloads/bw-phone-setup*.py | head -1)"
```

The first line also stops a running anchor alarm; restart it from the dashboard's last-spot button afterward.

**Tablet:** download `phone-tablet/bw-tablet-setup.py`, open it with Termux, then run:

```
pkill -f 'tablet_watch.py'
python "$(ls -t ~/downloads/bw-tablet-setup*.py | head -1)"
```

Both installers print their version when they finish. The phone installer saves your old scripts to a backup folder first, and keeps your settings and logs.
