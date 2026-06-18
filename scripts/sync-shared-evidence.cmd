@echo off
setlocal
cd /d "%~dp0.."
call scripts\phase_timing.cmd init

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

if not "%RESEARCH_MEMORY_ALLOW_CUSTOM_DB%"=="1" (
  set "RESEARCH_MEMORY_DATABASE_URL=postgresql://research_memory:research_memory@localhost:54329/research_memory"
)
echo Using Research Memory DB: %RESEARCH_MEMORY_DATABASE_URL%

call scripts\phase_timing.cmd start "Start local Docker database"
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
call scripts\phase_timing.cmd end

call scripts\phase_timing.cmd start "Prepare Python environment"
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
call scripts\phase_timing.cmd end

call scripts\phase_timing.cmd start "Database health, migrations, and preflight"
research-memory db-health
if errorlevel 1 goto fail

research-memory migrate
if errorlevel 1 goto fail

for /f %%i in ('python scripts\docker_document_count.py') do set "DOCS_BEFORE=%%i"
if errorlevel 1 goto fail
python scripts\verify_inbox_ingest.py --preflight --current %DOCS_BEFORE%
if errorlevel 1 goto fail
call scripts\phase_timing.cmd end

set "QUALITY_LIMIT=%RESEARCH_MEMORY_QUALITY_LIMIT%"
if "%QUALITY_LIMIT%"=="" set "QUALITY_LIMIT=1000"
set "EMBED_LIMIT=%RESEARCH_MEMORY_EMBED_LIMIT%"
if "%EMBED_LIMIT%"=="" set "EMBED_LIMIT=500"
set "LANGUAGE_LIMIT=%RESEARCH_MEMORY_LANGUAGE_LIMIT%"
if "%LANGUAGE_LIMIT%"=="" set "LANGUAGE_LIMIT=10000"
set "TRANSLATION_LIMIT=%RESEARCH_MEMORY_TRANSLATION_LIMIT%"
if "%TRANSLATION_LIMIT%"=="" set "TRANSLATION_LIMIT=500"
set "TRANSLATION_EMBED_LIMIT=%RESEARCH_MEMORY_TRANSLATION_EMBED_LIMIT%"
if "%TRANSLATION_EMBED_LIMIT%"=="" set "TRANSLATION_EMBED_LIMIT=500"
call scripts\phase_timing.cmd start "Sync shared evidence pipeline"
research-memory sync-shared-evidence --repo-dir . --base-dir . --skip-migrate --language-limit %LANGUAGE_LIMIT% --quality-limit %QUALITY_LIMIT% --translation-limit %TRANSLATION_LIMIT% --translation-embed-limit %TRANSLATION_EMBED_LIMIT% --embed-limit %EMBED_LIMIT%
if errorlevel 1 goto fail
call scripts\phase_timing.cmd end

call scripts\phase_timing.cmd start "Verify shared evidence sync"
for /f %%i in ('python scripts\docker_document_count.py') do set "DOCS_AFTER=%%i"
if errorlevel 1 goto fail
python scripts\verify_inbox_ingest.py --update --current %DOCS_AFTER%
if errorlevel 1 goto fail
call scripts\phase_timing.cmd end

echo.
echo Done. Shared processed evidence from main has been synced into the local database.
call scripts\phase_timing.cmd total "Total shared sync runtime"
pause
exit /b 0

:fail
call scripts\phase_timing.cmd fail
echo.
echo Shared evidence sync failed. Check the messages above.
pause
exit /b 1
