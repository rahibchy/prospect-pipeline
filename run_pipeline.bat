@echo off
rem Double-click to run the whole pipeline. The window stays open at the end so you can read it.
rem For Task Scheduler, run  python run_pipeline.py  instead (it does not wait for Enter).
rem Extra options are passed through, e.g.  run_pipeline.bat --no-search
cd /d "%~dp0"
set PYTHONUTF8=1
python run_pipeline.py --pause %*
