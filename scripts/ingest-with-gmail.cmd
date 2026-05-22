@echo off
setlocal
cd /d "%~dp0"

echo Research Memory Gmail sync and inbox ingestion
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
research-memory sync-gmail-newsletters --query "%GMAIL_QUERY%" --max-results %GMAIL_LIMIT% --skip-if-missing-credentials
if errorlevel 1 goto fail

research-memory ingest-inbox
if errorlevel 1 goto fail

set "QUALITY_LIMIT=%RESEARCH_MEMORY_QUALITY_LIMIT%"
if "%QUALITY_LIMIT%"=="" set "QUALITY_LIMIT=1000"
echo.
echo Scoring document quality with limit %QUALITY_LIMIT%...
research-memory score-quality --limit %QUALITY_LIMIT%
if errorlevel 1 goto fail

set "EMBED_LIMIT=%RESEARCH_MEMORY_EMBED_LIMIT%"
if "%EMBED_LIMIT%"=="" set "EMBED_LIMIT=500"
python -c "from research_memory.config import env_value; raise SystemExit(0 if env_value('OPENAI_API_KEY','OPENAI_KEY') else 1)" >nul 2>nul
if errorlevel 1 (
  echo.
  echo Skipping embeddings: no OPENAI_KEY or OPENAI_API_KEY found.
) else (
  echo.
  echo Embedding missing chunks with limit %EMBED_LIMIT%...
  research-memory embed-chunks --limit %EMBED_LIMIT%
  if errorlevel 1 goto fail
)

echo.
echo Done. Gmail sync ran first, then inbox ingestion. Use ingest.cmd when you want inbox ingestion without Gmail.
pause
exit /b 0

:fail
echo.
echo Ingestion failed. Check the messages above.
pause
exit /b 1
