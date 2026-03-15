FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg libsndfile1 libgomp1 curl fontconfig \
    fonts-dejavu-core fonts-liberation fonts-noto-core \
    && rm -rf /var/lib/apt/lists/* \
    && fc-cache -fv

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
 && pip install --no-cache-dir --upgrade yt-dlp

COPY bot.py ./
# cookies.txt копируется только если существует и валиден
COPY cookies.txt ./
COPY web/ ./web/
RUN mkdir -p web/uploads web/outputs web/static

ENV PORT=8000
ENV PYTHONUNBUFFERED=1

CMD python -m uvicorn web.app:app \
    --host 0.0.0.0 --port ${PORT} --workers 1 \
    --timeout-keep-alive 300 \
    --limit-concurrency 10
