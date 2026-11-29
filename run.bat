@echo off
rem Double-click to run TechGarlic Prospector. Settings are in target.toml.
rem The window stays open at the end so you can read it.
rem For Task Scheduler, run  python run.py  instead (it does not wait for Enter).
cd /d "%~dp0"
set PYTHONUTF8=1
python run.py --pause %*
