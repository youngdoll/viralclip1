FROM python:3.11-slim

# ── Системные зависимости (ffmpeg обязателен) ──────────────
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libsndfile1 \
    libgomp1 \
    curl \
    && rm -rf /var/lib/apt/lists/*

# ── Рабочая директория ─────────────────────────────────────
WORKDIR /app

# ── Python зависимости ──────────────────────────────────────
COPY requirements.txt ./
COPY web/requirements_web.txt ./
RUN pip install --no-cache-dir -r requirements.txt
RUN pip install --no-cache-dir -r requirements_web.txt

# ── Исходники ──────────────────────────────────────────────
COPY bot.py ./
COPY web/ ./web/

# ── Папки для данных ───────────────────────────────────────
RUN mkdir -p web/uploads web/outputs web/static

# ── Порт ───────────────────────────────────────────────────
EXPOSE 8000

# ── Запуск ─────────────────────────────────────────────────
CMD ["python", "-m", "uvicorn", "web.app:app", \
     "--host", "0.0.0.0", "--port", "8000", \
     "--workers", "1"]
