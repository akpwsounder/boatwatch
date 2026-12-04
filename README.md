# BoatWatch

An offline wind and anchor alarm for a boat. It runs on an Android phone in Termux, reads an Ecowitt WS3900 weather station over the phone's hotspot, and shows a dashboard on the phone and on tablets. The tablets are silent monitors; the phone and a watch band are the alarms. A standalone Raspberry Pi version is in planning.

This is a homemade aid, not a replacement for good anchoring and keeping a watch.

## What's here

| Folder | What it is |
|---|---|
| `phone-tablet/` | `boatwatch_setup.py`, the installer for the phone and tablets. This is the file to download. `src/` holds the scripts packed inside it, written out so changes are easy to read (generated; don't edit). |
| `pi/` | `boatwatch.py` for the Raspberry Pi, and `boatwatch_link_setup.py` to set up a phone or tablet to follow the Pi. Not yet run on real hardware. |
| `tools/` | `wind_vs_forecast.py`, run on a computer to compare your wind logs with NWS marine forecasts. |
| `dev/` | `extract.py` regenerates `phone-tablet/src/` from the installer. |
| `CHANGELOG.md` | Every version and what changed, newest first. |

## History

Every saved version of every file is its own commit, from the first wind alarm on 2026-12-04 to today. To get an older version on GitHub: open **Commits** (the clock icon above the file list), click the version you want, click **Browse files**, then open the file and download it.

Commit times before 2026-12-08b are approximate; the order is exact. Before the first installer, most of the phone setup was code pasted into Termux rather than downloaded files. Those steps are rebuilt from the code shown in the chat, in `phone-tablet/early/` (widget buttons in `phone-tablet/early/shortcuts/`). They show what the chat said to run, so if a step was skipped or a paste went wrong, the phone may have differed. The rebuilt scripts stay at their last pasted version once the installers (`install_compass.py` and later) take over. From `install_compass.py` on, the history is exact.

## Installing on the phone

Requires Termux, Termux:API and Termux:Widget from F-Droid.

1. Download `phone-tablet/boatwatch_setup.py` to the phone and open it with Termux.
2. In Termux, stop anything running, then install the newest download:

```
pkill -f 'wind.py|anchor.py|dash.py|watchdog.py'
python "$(ls -t ~/downloads/boatwatch_setup*.py | head -1)"
```

On a tablet, add ` tablet` to the end of the second line. The first line also stops a running anchor alarm; restart it from the dashboard's last-spot button afterward.

The installer prints its version when it finishes. It saves your old scripts to a backup folder first, and keeps your settings and logs.
