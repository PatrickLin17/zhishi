@echo off
setlocal EnableExtensions DisableDelayedExpansion

set "ROOT=%~dp0"
cd /d "%ROOT%"
set "LOG_DIR=%ROOT%logs"
set "LOG_FILE=%LOG_DIR%\launcher-latest.log"
if not exist "%LOG_DIR%" mkdir "%LOG_DIR%"
> "%LOG_FILE%" echo Launcher started from "%ROOT%"

set "STAGE_START="
call :launch
set "RESULT=%ERRORLEVEL%"
call :finish_stage
>> "%LOG_FILE%" echo [%TIME%] Launcher exit code %RESULT%
exit /b %RESULT%

:launch
echo.
echo Local Scheduler - Electron + React
echo Log: "%LOG_FILE%"
echo.
call :stage "1/5  Preparing the temporary folder..."
rem Keep build tools out of the system %TEMP%: esbuild cannot always remove
rem its large temporary files there on this machine.
set "BUILD_TEMP=%ROOT%tmp\temp"
if not exist "%BUILD_TEMP%" mkdir "%BUILD_TEMP%" >nul 2>nul
if not exist "%BUILD_TEMP%" (
    echo Could not create the build temporary directory: "%BUILD_TEMP%"
    pause
    exit /b 1
)
set "TEMP=%BUILD_TEMP%"
set "TMP=%BUILD_TEMP%"

call :stage "2/5  Checking Windows folder integrity..."
rem Codex sandbox can label the workspace Low integrity, which makes Electron
rem abort at startup with exit code -2147483645. Restore the normal level, but
rem only when the label is actually wrong: propagating it over node_modules
rem costs about 25 seconds on every launch.
icacls "%ROOT%." 2>nul | findstr /i /c:"Mandatory Label\Medium" >nul 2>nul
if not errorlevel 1 goto integrity_ok
call :stage "2/5  Restoring Windows integrity labels. This can take 30 seconds or longer. Please wait..."
icacls "%ROOT%." /setintegritylevel "(OI)(CI)M" >> "%LOG_FILE%" 2>&1
if not errorlevel 1 goto integrity_ok
echo Could not restore the workspace integrity level for Electron. See the log for details.
echo Run this in an elevated Command Prompt:
echo   icacls "%ROOT%." /setintegritylevel "(OI)(CI)M"
pause
exit /b 1
:integrity_ok
call :stage "3/5  Checking Python and the local scheduling service..."
set "PYTHON_EXE=%ROOT%.venv\Scripts\python.exe"
if exist "%PYTHON_EXE%" goto check_python
echo Creating a local development environment with Python 3.12 or 3.11...
py -3.12 -c "import sys; assert sys.version_info[:2] == (3, 12)" >nul 2>nul
if not errorlevel 1 (
    call :create_environment py -3.12
    goto check_python
)
py -3.11 -c "import sys; assert sys.version_info[:2] == (3, 11)" >nul 2>nul
if not errorlevel 1 (
    call :create_environment py -3.11
    goto check_python
)
python -c "import sys; assert sys.version_info[:2] in ((3, 11), (3, 12))" >nul 2>nul
if not errorlevel 1 (
    call :create_environment python
    goto check_python
)
echo Development mode requires Python 3.11 or 3.12. Python 3.13+ is unsupported.
echo For normal use, download the Windows x64 runtime ZIP from GitHub Releases.
pause
exit /b 1

:check_python
"%PYTHON_EXE%" -c "import sys; assert sys.version_info[:2] in ((3, 11), (3, 12))" >nul 2>nul
if errorlevel 1 (
    echo The local .venv is missing, damaged, moved, or uses an unsupported Python version.
    echo No environment or business data has been deleted. Use the runtime ZIP for normal use.
    echo For development, rename .venv and recreate it with Python 3.11 or 3.12.
    pause
    exit /b 1
)

"%PYTHON_EXE%" -c "import fastapi, uvicorn, pandas, openpyxl, numpy, ortools, xlrd" >nul 2>nul
if errorlevel 1 (
    echo Installing Python dependencies...
    "%PYTHON_EXE%" -m pip install -r "%ROOT%requirements.txt"
    if errorlevel 1 (
        echo Default Python package source failed. Trying Tsinghua mirror...
        "%PYTHON_EXE%" -m pip install -r "%ROOT%requirements.txt" -i https://pypi.tuna.tsinghua.edu.cn/simple
    )
    if errorlevel 1 (
        echo Python dependency installation failed. Please check your network or security policy.
        echo.
        pause
        exit /b 1
    )
)

call :stage "4/5  Checking Node.js and desktop dependencies..."
where npm.cmd >nul 2>nul
if errorlevel 1 (
    echo npm was not found. Install Node.js LTS, then run this launcher again.
    echo Download: https://nodejs.org/
    echo.
    pause
    exit /b 1
)

node -e "const [major,minor]=process.versions.node.split('.').map(Number); if (!(major === 24 || (major === 22 && minor >= 12))) process.exit(1)" >nul 2>nul
if errorlevel 1 (
    echo Development mode requires Node.js 22.12+ in the 22 series, or Node.js 24.
    echo For normal use, download the runtime ZIP. It includes the desktop runtime.
    pause
    exit /b 1
)

if not exist "%ROOT%node_modules\electron\dist\electron.exe" (
    echo Installing frontend and Electron dependencies...
    call npm.cmd ci >> "%LOG_FILE%" 2>&1
    if errorlevel 1 (
        echo npm install failed. Please check your network or npm configuration.
        echo Log: "%LOG_FILE%"
        echo.
        pause
        exit /b 1
    )
)

if "%LOCAL_SCHEDULER_LAUNCHER_CHECK_ONLY%"=="1" (
    echo Launcher dependency check passed.
    exit /b 0
)

echo.
call :stage "5/5  Building the desktop client. It will open automatically. Please wait..."
call npm.cmd run build >> "%LOG_FILE%" 2>&1
if errorlevel 1 (
    echo.
    echo Build failed. Please check the messages above.
    echo Log: "%LOG_FILE%"
    type "%LOG_FILE%"
    pause
    exit /b 1
)

echo.
call :finish_stage
echo [%TIME%] Starting desktop client. Keep this window open.
>> "%LOG_FILE%" echo [%TIME%] Starting desktop client
call npm.cmd run start >> "%LOG_FILE%" 2>&1
set "EXIT_CODE=%ERRORLEVEL%"

if not "%EXIT_CODE%"=="0" (
    echo.
    echo Startup failed. Exit code: %EXIT_CODE%
    echo Log: "%LOG_FILE%"
    type "%LOG_FILE%"
    pause
)
if "%EXIT_CODE%"=="0" (
    echo.
    echo Desktop client closed.
    echo Log: "%LOG_FILE%"
    pause
)
exit /b %EXIT_CODE%

:stage
call :finish_stage
set "STAGE_NAME=%~1"
set "STAGE_START=%TIME: =0%"
echo [%STAGE_START%] %STAGE_NAME%
>> "%LOG_FILE%" echo [%STAGE_START%] %STAGE_NAME%
exit /b 0

:finish_stage
if not defined STAGE_START exit /b 0
rem Parse local HH:MM:SS.cc without treating leading zeroes as octal.
set "NOW=%TIME: =0%"
set /a "ELAPSED=(1%NOW:~0,2%-1%STAGE_START:~0,2%)*360000+(1%NOW:~3,2%-1%STAGE_START:~3,2%)*6000+(1%NOW:~6,2%-1%STAGE_START:~6,2%)*100+1%NOW:~9,2%-1%STAGE_START:~9,2%"
if %ELAPSED% lss 0 set /a "ELAPSED+=8640000"
set /a "MILLIS=ELAPSED*10"
>> "%LOG_FILE%" echo [%NOW%] %STAGE_NAME% - %MILLIS% ms
set "STAGE_START="
exit /b 0

:create_environment
%* -m venv "%ROOT%.venv"
if errorlevel 1 echo Failed to create development environment. See the error above.
exit /b %ERRORLEVEL%
