@echo off
chcp 65001 >nul
cd /d "%~dp0"
title FocusStage - Phase 1 Real-Time Stem Separation
".venv\Scripts\focus-stage.exe" run %*
if errorlevel 1 pause
