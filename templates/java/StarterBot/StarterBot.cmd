@echo off
setlocal
set BOT_API_VERSION=1.3.1
if "%RUMBLE_JAVA_CACHE%"=="" set "RUMBLE_JAVA_CACHE=%TEMP%\rumble-bots-java"
if not exist "%RUMBLE_JAVA_CACHE%" mkdir "%RUMBLE_JAVA_CACHE%"
set "JAR=%RUMBLE_JAVA_CACHE%\robocode-tankroyale-bot-api-%BOT_API_VERSION%.jar"
rem A download of its own, so two bots that start at once never write the same file.
set "PART=%JAR%.%RANDOM%%RANDOM%.tmp"
if not exist "%JAR%" (
  curl -fsSL -o "%PART%" "https://repo.maven.apache.org/maven2/dev/robocode/tankroyale/robocode-tankroyale-bot-api/%BOT_API_VERSION%/robocode-tankroyale-bot-api-%BOT_API_VERSION%.jar"
  if errorlevel 1 (
    if exist "%PART%" del /q "%PART%"
    exit /b 1
  )
  rem Another bot that started at the same time may have placed the jar first; then this download is not needed.
  if exist "%JAR%" (del /q "%PART%") else (move /y "%PART%" "%JAR%" >nul)
)
java -cp "%JAR%" "%~dp0src\StarterBot.java" %*
exit /b %errorlevel%
