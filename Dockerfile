# Многостадийный образ бэкенда.
#   runtime — прод/дев/тест-стек: только рантайм-зависимости (лёгкий образ api/bot/migrate).
#   test    — runtime + dev-инструменты (ruff/mypy/pytest) + tests/ (для ./start.sh test).
# Прод и дев берут ОДИН и тот же образ (стадия runtime) — отличие сред только в env-файле.
FROM python:3.13-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Библиотеки — ДО кода и с точными версиями: правка кода не заставляет качать их заново
# (с медленным каналом сервера это десятки минут), и на прод едет ровно то, что проверено.
COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock

COPY pyproject.toml README.md ./
COPY app ./app

COPY migrations ./migrations
COPY alembic.ini ./
# Контент канала (YAML + исходники картинок) — читает сидер (./start.sh seed) внутри
# контейнера бота; на диск (том uploads) картинки копирует он же.
COPY content ./content

# По умолчанию — бот (polling). api/migrate переопределяют command в docker-compose.
CMD ["python", "-m", "app.main"]

# --- тестовый образ (в проде не участвует) ----------------------------------
FROM runtime AS test
COPY requirements-dev.lock ./
RUN pip install --no-cache-dir -r requirements-dev.lock
COPY tests ./tests
COPY scripts/*.py scripts/music_report.html ./scripts/
CMD ["pytest"]
