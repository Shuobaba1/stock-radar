@echo off
chcp 65001 >nul
setlocal
set "HERE=%~dp0"
set "BUNDLED=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"

if defined STOCKWATCH_PYTHON goto :custom
if exist "%BUNDLED%" goto :bundled
where py >nul 2>nul
if %errorlevel%==0 goto :py
goto :plain

:custom
"%STOCKWATCH_PYTHON%" "%HERE%server.py" %*
goto :eof

:bundled
"%BUNDLED%" "%HERE%server.py" %*
goto :eof

:py
py -3 "%HERE%server.py" %*
goto :eof

:plain
python "%HERE%server.py" %*
goto :eof
