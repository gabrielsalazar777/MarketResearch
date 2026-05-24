@echo off
setlocal
cd /d "%~dp0"

echo Research Memory shared evidence sync
echo Working directory: %CD%

where docker >nul 2>nul
if errorlevel 1 (
  echo Docker is required. Install/start Docker Desktop, then run this again.
  pause
  exit /b 1
)

set "PYTHON_CMD="
where py >nul 2>nul
if not errorlevel 1 (
  py -3.12 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
  if not errorlevel 1 set "PYTHON_CMD=py -3.12"
  if "%PYTHON_CMD%"=="" (
    py -3.11 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
    if not errorlevel 1 set "PYTHON_CMD=py -3.11"
  )
  if "%PYTHON_CMD%"=="" (
    py -3.10 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
    if not errorlevel 1 set "PYTHON_CMD=py -3.10"
  )
)
if "%PYTHON_CMD%"=="" (
  where python >nul 2>nul
  if not errorlevel 1 (
    python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
    if not errorlevel 1 set "PYTHON_CMD=python"
  )
)
if "%PYTHON_CMD%"=="" (
  echo Python 3.10 or newer is required. Install Python 3.12, then run this again.
  pause
  exit /b 1
)

where docker-compose >nul 2>nul
if errorlevel 1 (
  docker compose up -d
) else (
  set "DOCKER_CONFIG=%TEMP%\marketresearch-docker-config"
  if not exist "%DOCKER_CONFIG%" mkdir "%DOCKER_CONFIG%"
  if not exist "%DOCKER_CONFIG%\config.json" > "%DOCKER_CONFIG%\config.json" echo {"auths":{}}
  docker pull pgvector/pgvector:pg16-trixie
  docker-compose up -d
)
if errorlevel 1 goto fail

if not exist ".venv" (
  %PYTHON_CMD% -m venv .venv
  if errorlevel 1 goto fail
)

call ".venv\Scripts\activate.bat"
if errorlevel 1 goto fail

python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 (
  echo Existing .venv is older than Python 3.10. Delete .venv and rerun.
  goto fail
)

python -m pip install -e .
if errorlevel 1 goto fail

set "QUALITY_LIMIT=%RESEARCH_MEMORY_QUALITY_LIMIT%"
if "%QUALITY_LIMIT%"=="" set "QUALITY_LIMIT=1000"
set "EMBED_LIMIT=%RESEARCH_MEMORY_EMBED_LIMIT%"
if "%EMBED_LIMIT%"=="" set "EMBED_LIMIT=500"
research-memory sync-shared-evidence --repo-dir . --base-dir . --quality-limit %QUALITY_LIMIT% --embed-limit %EMBED_LIMIT%
if errorlevel 1 goto fail

echo.
echo Done. Shared processed evidence from main has been synced into the local database.
pause
exit /b 0

:fail
echo.
echo Shared evidence sync failed. Check the messages above.
pause
exit /b 1
