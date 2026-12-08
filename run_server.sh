#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
export DEBUG=True

if [ ! -d ".venv" ]; then
  echo "Создаём виртуальное окружение .venv..."
  python3 -m venv .venv
  .venv/bin/pip install --upgrade pip
  .venv/bin/pip install -r requirements.txt
fi

.venv/bin/python manage.py migrate
.venv/bin/python manage.py seed_demo
echo "Новый сайт QuizPulse запущен: http://127.0.0.1:8090"
.venv/bin/python manage.py runserver 0.0.0.0:8090
