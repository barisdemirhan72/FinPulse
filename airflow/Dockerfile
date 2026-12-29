# Airflow + proje bağımlılıkları (ayrı sanal ortamda).
FROM apache/airflow:2.10.5-python3.11

# LightGBM, işletim sistemi kütüphanesi libgomp'a ihtiyaç duyar.
USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgomp1 \
 && rm -rf /var/lib/apt/lists/*

USER airflow
COPY requirements-airflow.txt /tmp/requirements-airflow.txt
# Proje kodu bu venv ile çalışır: DAG içindeki komutlar /home/airflow/pipeline-venv/bin/python kullanır.
RUN python -m venv /home/airflow/pipeline-venv \
 && /home/airflow/pipeline-venv/bin/pip install --no-cache-dir -r /tmp/requirements-airflow.txt
