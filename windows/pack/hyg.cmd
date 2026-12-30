@echo off
rem hyg, Hypergravity in the terminal. It runs with what came with the app and needs nothing else.
setlocal
for %%I in ("%~dp0..") do set "HYPERGRAVITY_HOME=%%~fI"
if not exist "%HYPERGRAVITY_HOME%\server\hypergravity-helper.exe" (
  echo hyg: a part of Hypergravity is missing. Install the app again. 1>&2
  exit /b 1
)
set "HYPERGRAVITY_APP=%HYPERGRAVITY_HOME%\Hypergravity.exe"
"%HYPERGRAVITY_HOME%\server\hypergravity-helper.exe" -I -B -X utf8 -m hypergravity_server.hyg %*
