@echo off
setlocal
cd /d "%~dp0.."
call scripts\phase_timing.cmd init

echo Research Memory Gmail sync, inbox ingestion, and processed-evidence push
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

if not exist "inbox\tweets" mkdir "inbox\tweets"
if not exist "inbox\articles" mkdir "inbox\articles"
if not exist "inbox\pdfs" mkdir "inbox\pdfs"
if not exist "inbox\newsletters" mkdir "inbox\newsletters"
if not exist "data\processed\tweets" mkdir "data\processed\tweets"
if not exist "data\processed\articles" mkdir "data\processed\articles"
if not exist "data\processed\pdfs" mkdir "data\processed\pdfs"
if not exist "data\processed\newsletters" mkdir "data\processed\newsletters"
if not exist "data\failed\tweets" mkdir "data\failed\tweets"
if not exist "data\failed\articles" mkdir "data\failed\articles"
if not exist "data\failed\pdfs" mkdir "data\failed\pdfs"
if not exist "data\failed\newsletters" mkdir "data\failed\newsletters"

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

set "GMAIL_QUERY=%RESEARCH_MEMORY_GMAIL_QUERY%"
set "GMAIL_DAYS="
if "%GMAIL_QUERY%"=="" (
  set "GMAIL_DAYS_DEFAULT=%RESEARCH_MEMORY_GMAIL_DAYS%"
  if "%GMAIL_DAYS_DEFAULT%"=="" set "GMAIL_DAYS_DEFAULT=2"
  echo.
  set /p "GMAIL_DAYS=How many days back should Gmail sync query? [%GMAIL_DAYS_DEFAULT%]: "
  if "%GMAIL_DAYS%"=="" set "GMAIL_DAYS=%GMAIL_DAYS_DEFAULT%"
  python -c "import os, sys; value = os.environ.get('GMAIL_DAYS', ''); sys.exit(0 if value.isdigit() and int(value) > 0 else 1)"
  if errorlevel 1 (
    echo Please enter a whole number of days, such as 2, 5, or 14.
    goto fail
  )
  set "GMAIL_QUERY=from:noreply@news.bloomberg.com newer_than:%GMAIL_DAYS%d"
)
set "GMAIL_LIMIT=%RESEARCH_MEMORY_GMAIL_MAX_RESULTS%"
if "%GMAIL_LIMIT%"=="" set "GMAIL_LIMIT=25"
echo.
if "%GMAIL_DAYS%"=="" (
  echo Syncing Gmail newsletters with RESEARCH_MEMORY_GMAIL_QUERY when OAuth credentials are available...
) else (
  echo Syncing Gmail newsletters for the last %GMAIL_DAYS% day(s) when OAuth credentials are available...
)
call scripts\phase_timing.cmd start "Sync Gmail newsletters"
research-memory sync-gmail-newsletters --query "%GMAIL_QUERY%" --max-results %GMAIL_LIMIT% --skip-if-missing-credentials
if errorlevel 1 (
  echo.
  echo Gmail sync failed; continuing with local inbox ingestion.
  echo Run this command again after Gmail authorization is refreshed.
)
call scripts\phase_timing.cmd end

for /f %%i in ('python -c "from datetime import datetime, timezone; print(datetime.now(timezone.utc).isoformat())"') do set "RUN_STARTED_AT=%%i"

call scripts\phase_timing.cmd start "Ingest local inbox"
research-memory ingest-inbox --skip-migrate --hide-article-candidates
if errorlevel 1 goto fail
call scripts\phase_timing.cmd end

call scripts\phase_timing.cmd start "Verify inbox ingest"
for /f %%i in ('python scripts\docker_document_count.py') do set "DOCS_AFTER=%%i"
if errorlevel 1 goto fail
set "LATEST_LOG="
for /f "delims=" %%i in ('dir /b /o-d data\logs\ingest-inbox-*.json 2^>nul') do if not defined LATEST_LOG set "LATEST_LOG=data\logs\%%i"
python scripts\verify_inbox_ingest.py --before %DOCS_BEFORE% --after %DOCS_AFTER% --log "%LATEST_LOG%"
if errorlevel 1 goto fail
call scripts\phase_timing.cmd end

set "LANGUAGE_LIMIT=%RESEARCH_MEMORY_LANGUAGE_LIMIT%"
if "%LANGUAGE_LIMIT%"=="" set "LANGUAGE_LIMIT=10000"
echo.
echo Detecting languages with limit %LANGUAGE_LIMIT%...
call scripts\phase_timing.cmd start "Detect languages"
research-memory detect-languages --limit %LANGUAGE_LIMIT% --ingested-since "%RUN_STARTED_AT%"
if errorlevel 1 goto fail
call scripts\phase_timing.cmd end

set "QUALITY_LIMIT=%RESEARCH_MEMORY_QUALITY_LIMIT%"
if "%QUALITY_LIMIT%"=="" set "QUALITY_LIMIT=1000"
echo.
echo Scoring document quality with limit %QUALITY_LIMIT%...
call scripts\phase_timing.cmd start "Score document quality"
research-memory score-quality --limit %QUALITY_LIMIT% --ingested-since "%RUN_STARTED_AT%"
if errorlevel 1 goto fail
call scripts\phase_timing.cmd end

set "HAS_OPENAI=0"
python -c "from research_memory.config import env_value; raise SystemExit(0 if env_value('OPENAI_API_KEY','OPENAI_KEY') else 1)" >nul 2>nul
if not errorlevel 1 set "HAS_OPENAI=1"

set "TRANSLATION_LIMIT=%RESEARCH_MEMORY_TRANSLATION_LIMIT%"
if "%TRANSLATION_LIMIT%"=="" set "TRANSLATION_LIMIT=500"
if "%HAS_OPENAI%"=="1" (
  echo.
  echo Translating missing non-English chunks with limit %TRANSLATION_LIMIT%...
  call scripts\phase_timing.cmd start "Translate missing non-English chunks"
  research-memory translate-missing --limit %TRANSLATION_LIMIT% --ingested-since "%RUN_STARTED_AT%"
  if errorlevel 1 echo Translation failed; continuing after preserving completed ingestion.
  call scripts\phase_timing.cmd end
) else (
  echo.
  echo Skipping translations: no OPENAI_KEY or OPENAI_API_KEY found.
)

echo.
echo Syncing graph projection...
call scripts\phase_timing.cmd start "Sync graph projection"
research-memory graph-sync
if errorlevel 1 goto fail
call scripts\phase_timing.cmd end

set "EMBED_LIMIT=%RESEARCH_MEMORY_EMBED_LIMIT%"
if "%EMBED_LIMIT%"=="" set "EMBED_LIMIT=500"
if "%HAS_OPENAI%"=="1" (
  echo.
  echo Embedding missing chunks with limit %EMBED_LIMIT%...
  call scripts\phase_timing.cmd start "Embed original chunks"
  research-memory embed-chunks --limit %EMBED_LIMIT% --ingested-since "%RUN_STARTED_AT%"
  if errorlevel 1 goto fail
  call scripts\phase_timing.cmd end
) else (
  echo.
  echo Skipping embeddings: no OPENAI_KEY or OPENAI_API_KEY found.
)

set "TRANSLATION_EMBED_LIMIT=%RESEARCH_MEMORY_TRANSLATION_EMBED_LIMIT%"
if "%TRANSLATION_EMBED_LIMIT%"=="" set "TRANSLATION_EMBED_LIMIT=500"
if "%HAS_OPENAI%"=="1" (
  echo.
  echo Embedding translated chunks with limit %TRANSLATION_EMBED_LIMIT%...
  call scripts\phase_timing.cmd start "Embed translated chunks"
  research-memory embed-translations --limit %TRANSLATION_EMBED_LIMIT% --ingested-since "%RUN_STARTED_AT%"
  if errorlevel 1 echo Translation embedding failed; continuing after preserving completed ingestion.
  call scripts\phase_timing.cmd end
)

set "GIT_REMOTE=%RESEARCH_MEMORY_GIT_REMOTE%"
if "%GIT_REMOTE%"=="" set "GIT_REMOTE=origin"
set "GIT_BRANCH=%RESEARCH_MEMORY_GIT_BRANCH%"
if "%GIT_BRANCH%"=="" set "GIT_BRANCH=main"
echo.
echo Committing and pushing shareable processed files...
call scripts\phase_timing.cmd start "Commit and push processed evidence"
python scripts\commit_processed_from_log.py --log "%LATEST_LOG%" --base-dir . --remote "%GIT_REMOTE%" --branch "%GIT_BRANCH%"
if errorlevel 1 goto fail
call scripts\phase_timing.cmd end

echo.
echo Done. Gmail sync ran first, then inbox ingestion, then shareable processed evidence was pushed.
echo.
call scripts\phase_timing.cmd start "Print X Article candidates"
research-memory article-candidates-from-log "%LATEST_LOG%"
if errorlevel 1 goto fail
call scripts\phase_timing.cmd end
call scripts\phase_timing.cmd total "Total ingestion runtime"
pause
exit /b 0

:fail
call scripts\phase_timing.cmd fail
echo.
echo Gmail ingest and processed-evidence push failed. Check the messages above.
pause
exit /b 1
