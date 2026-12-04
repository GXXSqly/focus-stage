@echo off
chcp 65001 >nul
cd /d "%~dp0"
title FocusStage - SCNet-Large (Ultra-Fast 4-Stem)
".venv\Scripts\focus-stage.exe" run --model scnet --latency balanced %*
if errorlevel 1 pause
