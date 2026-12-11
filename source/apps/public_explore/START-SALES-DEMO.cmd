@echo off
setlocal
cd /d "%~dp0\..\.."
if not exist "data\private\sales-demo-runtime\Scripts\python.exe" (
  py -3.12 -m venv data\private\sales-demo-runtime
  if errorlevel 1 (
    echo Python 3.12 is required. Install it from python.org, then reopen this file.
    pause
    exit /b 1
  )
)
if not exist "data\private\sales-demo-runtime\terra-requirements.ok" (
  data\private\sales-demo-runtime\Scripts\python.exe -m pip install -r apps\public_explore\requirements.txt
  if errorlevel 1 (
    echo Setup did not finish. Check the connection and reopen this file.
    pause
    exit /b 1
  )
  type nul > data\private\sales-demo-runtime\terra-requirements.ok
)
data\private\sales-demo-runtime\Scripts\python.exe apps\public_explore\run_sales_demo.py
if errorlevel 1 pause
