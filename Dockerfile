FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=10000 \
    WEBAPP_PORT=10000 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    fonts-dejavu-core \
    fonts-liberation \
    fonts-noto-color-emoji \
    ca-certificates \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && playwright install --with-deps chromium \
    && chmod -R 755 /ms-playwright

COPY . .

# Создаём non-root пользователя (стандарт Hugging Face Spaces UID 1000) и даём права на /app
RUN useradd -m -u 1000 user \
    && mkdir -p /app/temp /app/secrets \
    && chown -R user:user /app

USER user
EXPOSE 10000

CMD ["python", "-u", "cloud_entry.py"]
