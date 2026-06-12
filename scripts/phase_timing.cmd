@echo off
if /i "%~1"=="init" goto init
if /i "%~1"=="start" goto start
if /i "%~1"=="end" goto end
if /i "%~1"=="fail" goto fail
if /i "%~1"=="total" goto total
exit /b 0

:init
call :now RM_TOTAL_START
set "RM_PHASE_NAME="
set "RM_PHASE_START="
exit /b 0

:start
set "RM_PHASE_NAME=%~2"
call :now RM_PHASE_START
echo.
echo [%TIME%] START: %RM_PHASE_NAME%
exit /b 0

:end
call :now RM_PHASE_END
set /a RM_PHASE_SECONDS=%RM_PHASE_END%-%RM_PHASE_START%
echo [%TIME%] DONE: %RM_PHASE_NAME% (%RM_PHASE_SECONDS%s)
set "RM_PHASE_NAME="
set "RM_PHASE_START="
exit /b 0

:fail
if "%RM_PHASE_NAME%"=="" exit /b 0
call :now RM_PHASE_END
set /a RM_PHASE_SECONDS=%RM_PHASE_END%-%RM_PHASE_START%
echo [%TIME%] FAILED: %RM_PHASE_NAME% (%RM_PHASE_SECONDS%s)
set "RM_PHASE_NAME="
set "RM_PHASE_START="
exit /b 0

:total
call :now RM_TOTAL_END
set /a RM_TOTAL_SECONDS=%RM_TOTAL_END%-%RM_TOTAL_START%
set "RM_TOTAL_LABEL=%~2"
if "%RM_TOTAL_LABEL%"=="" set "RM_TOTAL_LABEL=Total runtime"
echo.
echo [%TIME%] %RM_TOTAL_LABEL%: %RM_TOTAL_SECONDS%s
exit /b 0

:now
for /f %%i in ('powershell -NoProfile -Command "[DateTimeOffset]::UtcNow.ToUnixTimeSeconds()"') do set "%~1=%%i"
exit /b 0
