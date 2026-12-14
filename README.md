# FIFINE Studio Ultimate 2 — Windows 11

## What's included
- Real-time microphone processing and device routing
- One-click presets: Natural / Stream, Gaming / Discord, Broadcast / Stream, Soft / Conversation
- 48-band spectrum visualizer and output peak meter
- Tone controls, noise gate, compressor and output protection
- Optional RNNoise integration (AI noise removal backend)
- Per-user Windows Startup shortcut
- Save/load settings
- PyInstaller build script for a standalone Windows EXE

## Install
1. Install 64-bit Python 3.10+ from https://www.python.org/downloads/windows/
2. Extract the archive.
3. Run `install.bat`.
4. Run `run.bat`.

## AI noise removal
AI denoising is an optional dependency and is OFF by default. Run `install_ai_denoise.bat` to try installing `pyrnnoise`. Restart the app and enable AI Noise Removal in the AI & Cleanup tab.
The integration is defensive: if the optional package/API is missing or incompatible, the app continues audio processing without AI denoising. Gate is not AI noise removal. For reliable production noise reduction, test the installed RNNoise backend on your machine before relying on it live.

## OBS routing
1. Install VB-CABLE: https://vb-audio.com/Cable/
2. In this app choose FIFINE AM8 as Microphone and `CABLE Input (VB-Audio Virtual Cable)` as Output.
3. In OBS add **Audio Input Capture** and select `CABLE Output (VB-Audio Virtual Cable)`.
4. Disable the raw FIFINE AM8 capture in OBS to avoid doubled sound.
5. Monitor only one path to avoid echo.

## Build standalone EXE
Run `build_exe.bat`. Output will be in `dist\FIFINE Studio Ultimate 2\`.
This build is created on Windows with Python and PyInstaller. It is not a signed installer; Windows SmartScreen may show a warning for an unsigned personal build.

## Important
- This project has not been tested against your specific Windows audio device configuration from this environment.
- Audio uses 48 kHz full-duplex capture/playback. If a device rejects 48 kHz, set the Windows device format to 48 kHz or choose a compatible device.
- Windows Startup launches the application UI; it intentionally does not auto-start live audio to avoid unexpectedly opening the microphone.
- Hardware AM8 gain, mute and RGB are controlled on the microphone itself.


## Build online on GitHub (no local Python needed)
1. Create a repository at https://github.com/new.
2. Upload the contents of this project folder to the repository root. `app.py`, `requirements.txt`, and `.github/workflows/build-windows.yml` must be at the root / correct `.github` path.
3. Open the **Actions** tab and select **Build FIFINE Studio EXE**.
4. Click **Run workflow** if the workflow has not already started.
5. When the run finishes, open it and download the artifact named `FIFINE-Studio-Ultimate-2-Windows`.
6. Extract that ZIP; the application executable is inside the output folder.

The build runs on a hosted Windows runner. It is not code-signed, so SmartScreen may show a warning. This produces a portable application folder, not an installer.
