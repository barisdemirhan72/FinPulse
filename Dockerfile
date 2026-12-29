# Web arayüzü + boru hattı komutları için imaj (Airflow imajından ayrıdır: airflow/Dockerfile).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Europe/Istanbul

# LightGBM, işletim sistemi kütüphanesi libgomp'a ihtiyaç duyar.
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements-docker.txt .
RUN pip install --no-cache-dir -r requirements-docker.txt

COPY src ./src
COPY app ./app
COPY scripts ./scripts
COPY sql ./sql

# Root olmayan kullanıcı: container ele geçirilse bile yetki sınırlı kalır.
RUN useradd -m appuser && chown -R appuser /app
USER appuser

EXPOSE 8000
# Tek işçi + çok iş parçacığı: sohbetin hız sınırı sayacı tek süreçte tutulur.
CMD ["gunicorn", "--chdir", "app", "-b", "0.0.0.0:8000", "-w", "1", "--threads", "8", "--timeout", "90", "server:create_app()"]
