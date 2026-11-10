@echo off
setlocal
title Install Godot Tech Connector Bridge
cd /d "%~dp0"
py -3 install_godot_bridge.py %*
if errorlevel 1 (
    if not "%AI_STUDIO_NONINTERACTIVE%"=="1" pause
    exit /b 1
)
if not "%AI_STUDIO_NONINTERACTIVE%"=="1" pause
