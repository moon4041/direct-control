@echo off
rem Запуск сервера AI Chat в фоне с записью логов
cd /d "%~dp0.."
set "PY=python"
where python >nul 2>nul || set "PY=py -3"
"%PY%" -m uvicorn app.main:app --host 0.0.0.0 --port 8010 >> "%~dp0..\server.log" 2>> "%~dp0..\server_err.log"