FROM python:3.12-slim

# مكتبات النظام للصوت: ffmpeg لتشغيل الصوت، libopus لفك/ترميز الصوت، libsodium للتشفير
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg libopus0 libsodium23 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt requirements-voice.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-voice.txt

COPY . .
ADD https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.js static/chart.umd.js

CMD ["python", "main.py"]
