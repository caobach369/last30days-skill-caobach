@echo off
setlocal

set "SCRIPT_DIR=%~dp0"
for %%I in ("%SCRIPT_DIR%..") do set "REPO_ROOT=%%~fI"
set "PYTHON_EXE=%REPO_ROOT%\venv312\Scripts\python.exe"

if not exist "%PYTHON_EXE%" (
  set "PYTHON_EXE=python"
)

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=UTF-8"

pushd "%REPO_ROOT%"
"%PYTHON_EXE%" "%SCRIPT_DIR%last30days.py" %*
set "EXIT_CODE=%ERRORLEVEL%"
popd

exit /b %EXIT_CODE%