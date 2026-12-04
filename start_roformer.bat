@echo off
chcp 65001 >nul
cd /d "%~dp0"
title FocusStage - MelBandRoformer (Ultra-Pure Vocals)
".venv\Scripts\focus-stage.exe" run --model roformer --latency balanced %*
if errorlevel 1 pause
