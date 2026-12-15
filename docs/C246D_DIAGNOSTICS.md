# C246D dual-lens diagnostics

This document is for testing the investigation branch related to [issue #4](https://github.com/filirnd/topo/issues/4).

The probe reuses the saved Topo/Tapo session. It does not ask for the Tapo password and does not change privacy mode, pan/tilt, recording, or camera settings.

## Before starting

1. Install Python 3.10 or newer.
2. Log in to Topo once on the same computer, so a valid local Tapo session exists.
3. Close Topo before running the optional relay tests.
4. Download the files from the `investigation/issue-4-c246d` branch, keeping `tapo_c246d_probe.py`, `tapo_cloud_probe.py`, and the `certs` directory together.

## Linux

From the downloaded repository directory:

```bash
python3 tapo_c246d_probe.py --camera-index 1 --report "$HOME/topo-c246d-diagnostic.json"
```

The command first collects the camera model and read-only video capabilities. Use the camera index shown by Topo; it is one-based.

To test the candidate live-relay parameters:

```bash
python3 tapo_c246d_probe.py --camera-index 1 --relay-variants --report "$HOME/topo-c246d-relay.json"
```

Only if requested, run the bounded media test. It reads each candidate relay for at most a few seconds and discards the media; it does not save video:

```bash
python3 tapo_c246d_probe.py --camera-index 1 --media-variants --report "$HOME/topo-c246d-media.json"
```

## Windows

Open PowerShell in the downloaded repository directory:

```powershell
py -3 tapo_c246d_probe.py --camera-index 1 --report "$env:USERPROFILE\topo-c246d-diagnostic.json"
```

The relay test is:

```powershell
py -3 tapo_c246d_probe.py --camera-index 1 --relay-variants --report "$env:USERPROFILE\topo-c246d-relay.json"
```

## What to send back

Please attach the generated JSON report to the GitHub issue. It contains only:

- camera index, model, firmware/hardware values when available;
- component names and video capability names;
- redacted CIPC response codes and field names;
- candidate request names and media byte/part counts when the media test is used.

It does not contain the account password, Tapo cloud token, camera ID, relay URL, relay token, or video/audio bytes. Still review the file before uploading and remove anything you do not want to share.

Please also add the camera firmware version and report whether each command completed successfully. Do not paste the full terminal log if it contains data outside the generated report.
