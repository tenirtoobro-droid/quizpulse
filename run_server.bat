@echo off
setlocal
cd /d "%~dp0"
set "DEBUG=True"

if not exist ".venv\Scripts\python.exe" (
    echo Создаём виртуальное окружение .venv...
    python -m venv .venv
    if errorlevel 1 (
        echo Ошибка: не найден Python. Установите Python 3.10+ и добавьте в PATH.
        pause
        exit /b 1
    )
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)

".venv\Scripts\python.exe" manage.py migrate
if errorlevel 1 (
    echo Не удалось применить миграции.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" manage.py seed_demo
echo.
echo Новый сайт QuizPulse запущен! Откройте в браузере: http://127.0.0.1:8090
echo.
".venv\Scripts\python.exe" manage.py runserver 0.0.0.0:8090
