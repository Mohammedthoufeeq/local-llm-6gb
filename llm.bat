@echo off
python "%~dp0llm.py" %*
if "%~1"=="" if errorlevel 1 pause
