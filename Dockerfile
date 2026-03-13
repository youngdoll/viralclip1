FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg libsndfile1 libgomp1 curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
COPY web/requirements_web.txt ./
RUN pip install --no-cache-dir -r requirements.txt
RUN pip install --no-cache-dir -r requirements_web.txt

COPY bot.py ./
COPY web/ ./web/

RUN mkdir -p web/uploads web/outputs web/static

ENV PORT=8000

CMD python -m uvicorn web.app:app --host 0.0.0.0 --port ${PORT} --workers 1
```

Единственное изменение — строка `COPY requirements.txt requirements_web.txt ./` разбита на две:
```
COPY requirements.txt ./
COPY web/requirements_web.txt ./
