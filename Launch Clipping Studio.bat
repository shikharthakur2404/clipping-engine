@echo off
cd /d "%~dp0"
where py >nul 2>nul && (set "PYTHON=py -3") || (set "PYTHON=python")
set "PYTHONPATH=src"
rem The check names anything that is missing and how to install it.
%PYTHON% -m clipping_engine.cli doctor || pause
%PYTHON% -m clipping_engine.cli studio %* || pause
