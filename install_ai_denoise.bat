@echo off
cd /d "%~dp0"
py -3 -m pip install pyrnnoise
if errorlevel 1 (
  echo Optional RNNoise package did not install. The main app still works without AI denoising.
) else (
  echo Optional RNNoise package installed. Restart FIFINE Studio and test AI Noise Removal.
)
pause
