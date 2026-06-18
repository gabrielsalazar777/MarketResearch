@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0.."

echo Research Memory shared theme export
echo Working directory: %CD%

where docker >nul 2>nul
if errorlevel 1 (
  echo Docker is required. Install/start Docker Desktop, then run this again.
  pause
  exit /b 1
)

where git >nul 2>nul
if errorlevel 1 (
  echo Git is required. Install Git, then run this again.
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

if not "%RESEARCH_MEMORY_ALLOW_CUSTOM_DB%"=="1" (
  set "RESEARCH_MEMORY_DATABASE_URL=postgresql://research_memory:research_memory@localhost:54329/research_memory"
)
echo Using Research Memory DB: %RESEARCH_MEMORY_DATABASE_URL%

set "GIT_REMOTE=%RESEARCH_MEMORY_GIT_REMOTE%"
if "%GIT_REMOTE%"=="" set "GIT_REMOTE=origin"
set "GIT_BRANCH=%RESEARCH_MEMORY_GIT_BRANCH%"
if "%GIT_BRANCH%"=="" set "GIT_BRANCH=main"

echo.
echo Pulling latest shared theme pack from %GIT_REMOTE%/%GIT_BRANCH%...
git pull --ff-only %GIT_REMOTE% %GIT_BRANCH%
if errorlevel 1 goto fail

set "DB_IMAGE=marketresearch/research-memory-db:pg16-pgvector-age"
set "COMPOSE_BUILD_ARGS="
if "%RESEARCH_MEMORY_REBUILD_DB%"=="1" (
  echo Rebuilding the Research Memory DB image because RESEARCH_MEMORY_REBUILD_DB=1.
  set "COMPOSE_BUILD_ARGS=--build"
) else (
  docker image inspect "%DB_IMAGE%" >nul 2>nul
  if errorlevel 1 (
    echo First-time setup: building the Research Memory DB image. This may download Docker packages once.
    set "COMPOSE_BUILD_ARGS=--build"
  ) else (
    echo Starting local DB without rebuilding the image. Set RESEARCH_MEMORY_REBUILD_DB=1 to rebuild.
  )
)

where docker-compose >nul 2>nul
if errorlevel 1 (
  docker compose up -d %COMPOSE_BUILD_ARGS%
) else (
  set "DOCKER_CONFIG=%TEMP%\marketresearch-docker-config"
  if not exist "%DOCKER_CONFIG%" mkdir "%DOCKER_CONFIG%"
  if not exist "%DOCKER_CONFIG%\config.json" > "%DOCKER_CONFIG%\config.json" echo {"auths":{}}
  docker-compose up -d %COMPOSE_BUILD_ARGS%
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

research-memory db-health
if errorlevel 1 goto fail

research-memory migrate
if errorlevel 1 goto fail

set "ACTOR_DEFAULT=%RESEARCH_MEMORY_ACTOR%"
if "%ACTOR_DEFAULT%"=="" (
  for /f "delims=" %%i in ('git config user.name 2^>nul') do if not defined ACTOR_DEFAULT set "ACTOR_DEFAULT=%%i"
)
if "%ACTOR_DEFAULT%"=="" set "ACTOR_DEFAULT=%USERNAME%"

echo.
set /p "THEME_ACTOR=Exporter name to record in the shared theme pack [%ACTOR_DEFAULT%]: "
if "%THEME_ACTOR%"=="" set "THEME_ACTOR=%ACTOR_DEFAULT%"

echo.
research-memory theme-export --actor "%THEME_ACTOR%"
if errorlevel 1 goto fail

echo.
set "THEME_PACK_CHANGED="
for /f "delims=" %%i in ('git status --short -- shared/themes/theme-pack.json') do set "THEME_PACK_CHANGED=1"
if "%THEME_PACK_CHANGED%"=="1" (
  set /p "PUSH_THEMES=Commit and push the shared theme pack to %GIT_REMOTE%/%GIT_BRANCH% now? [y/N] "
  if /i "!PUSH_THEMES!"=="y" (
    python scripts\commit_theme_pack.py --base-dir . --remote "%GIT_REMOTE%" --branch "%GIT_BRANCH%"
    if errorlevel 1 goto fail
  ) else if /i "!PUSH_THEMES!"=="yes" (
    python scripts\commit_theme_pack.py --base-dir . --remote "%GIT_REMOTE%" --branch "%GIT_BRANCH%"
    if errorlevel 1 goto fail
  ) else (
    echo Shared theme pack was exported locally but not pushed.
  )
) else (
  echo Shared theme pack has no uncommitted changes.
)

echo.
echo Done. Local themes have been reviewed for export to the shared theme pack.
pause
exit /b 0

:fail
echo.
echo Shared theme export failed. Check the messages above.
pause
exit /b 1
