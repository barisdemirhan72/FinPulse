"""Haftalık model yeniden değerlendirmesi: v2 modellerini walk-forward ile baştan sınar ve model_metrics'i günceller.

Günlük DAG (borsa_pipeline) tahmin üretir; bu DAG ise modelin geçmiş karnesini (confusion matrix, doğruluk, AUC) yeniler.
Her pazar 10:00 (İstanbul). Süre veriye göre 5-20 dakika. Günlük DAG ile aynı anda çalışmasın diye pazar günü seçildi.
"""
from __future__ import annotations

from datetime import timedelta

import pendulum
from airflow import DAG
from airflow.operators.bash import BashOperator

PROJECT = "/opt/airflow/project"
PYTHON = "/home/airflow/pipeline-venv/bin/python"
TZ = pendulum.timezone("Europe/Istanbul")

with DAG(
    dag_id="borsa_haftalik_egitim",
    description="model v2 walk-forward değerlendirmesi (haftalık)",
    schedule="0 10 * * 0",
    start_date=pendulum.datetime(2026, 12, 1, tz=TZ),
    catchup=False,
    max_active_runs=1,
    tags=["borsa", "model"],
    doc_md=__doc__,
) as dag:
    BashOperator(
        task_id="train_v2",
        bash_command=f"cd {PROJECT} && {PYTHON} -m src.train_v2 && {PYTHON} -m src.train_v2 --horizon 5 && {PYTHON} -m src.train_v2 --vol",
        execution_timeout=timedelta(hours=2),
        retries=0,
    )
