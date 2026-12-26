@echo off
setlocal
if defined HB_PYTHON if exist "%HB_PYTHON%" set "PY=%HB_PYTHON%"
if not defined PY if exist "%~dp0python_path.txt" set /p PY=<"%~dp0python_path.txt"
if not defined PY if exist "%LocalAppData%\Programs\Python\Python312\python.exe" set "PY=%LocalAppData%\Programs\Python\Python312\python.exe"
if not defined PY if exist "%LocalAppData%\Programs\Python\Python313\python.exe" set "PY=%LocalAppData%\Programs\Python\Python313\python.exe"
if not defined PY (
  where py >nul 2>nul
  if not errorlevel 1 set "PY=py -3"
)
if not defined PY set "PY=python"
if exist "%PY%" (
  "%PY%" "%~dp0agent.py" %*
) else (
  %PY% "%~dp0agent.py" %*
)