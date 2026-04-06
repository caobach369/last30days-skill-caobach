@echo off
setlocal

set "SCRIPT_DIR=%~dp0"
for %%I in ("%SCRIPT_DIR%..") do set "REPO_ROOT=%%~fI"
set "BASH_EXE=C:\Program Files\Git\bin\bash.exe"

if not exist "%BASH_EXE%" (
  echo Git Bash not found at "%BASH_EXE%".
  echo Install Git for Windows or run scripts\sync.sh from a bash shell.
  exit /b 1
)

pushd "%REPO_ROOT%"
"%BASH_EXE%" "scripts/sync.sh"
set "EXIT_CODE=%ERRORLEVEL%"
popd

exit /b %EXIT_CODE%