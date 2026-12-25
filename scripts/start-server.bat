@echo off
rem Запуск сервера AI Chat в фоне с записью логов
cd /d "%~dp0.."
set "PY=C:\Users\Owner\AppData\Local\Python\pythoncore-3.14-64\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -m uvicorn app.main:app --host 0.0.0.0 --port 8010 >> "%~dp0..\server.log" 2>> "%~dp0..\server_err.log"