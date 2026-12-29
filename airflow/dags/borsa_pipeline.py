"""Günlük finansal piyasa pipeline'ı: ingest -> quality -> features -> predict -> özet (+ anomalies, news).

Her sabah 08:30'da (İstanbul) çalışır. Neden 08:30?
  * ABD ve emtia seansları dünden bitti; BTC ve döviz için UTC günü 03:00 (İstanbul) itibarıyla tamamlandı.
  * BIST dünkü seansı kapattı ve Yahoo genelde sabaha kadar günlük barı doldurur.
  * BIST bugünkü seansı 10:00'da açılır: tahmin, hedef gün BAŞLAMADAN kaydedilmiş olur (ileriye dönük kanıt).

Hata politikası:
  * ingest ağ hatalarına karşı 2 kez yeniden dener (kendi içinde de dener). Diğer adımlar deterministiktir:
    tekrar denemek sonucu değiştirmez, bu yüzden retries=0.
  * quality / features / predict, öncekiler başarısız olsa bile ÇALIŞIR (trigger_rule=all_done): bir varlığın
    sorunu diğer 15 varlığın tahminini engellemesin. Her script zaten varlık bazında hata yalıtımı yapar.
  * 'news' (haber başlıkları) yalnızca bağlam içindir: başarısız olsa bile çalışmayı kırmızı yapmaz.
  * Son adım 'ozet', herhangi bir adım başarısız olduysa DAG çalışmasını KIRMIZI yapar. Aksi halde son görev
    başarılı olduğu için çalışma yeşil görünür ve sorun gözden kaçardı.
"""
from __future__ import annotations

from datetime import timedelta

import pendulum
from airflow import DAG
from airflow.exceptions import AirflowException
from airflow.operators.bash import BashOperator
from airflow.operators.python import PythonOperator
from airflow.utils.trigger_rule import TriggerRule

PROJECT = "/opt/airflow/project"                       # compose: ./ -> /opt/airflow/project
PYTHON = "/home/airflow/pipeline-venv/bin/python"      # Dockerfile: proje bağımlılıklarının kurulu olduğu venv
TZ = pendulum.timezone("Europe/Istanbul")
STEPS = ["ingest", "quality", "features", "predict"]


def module_task(name: str, retries: int = 0, trigger_rule: TriggerRule = TriggerRule.ALL_DONE) -> BashOperator:
    return BashOperator(
        task_id=name,
        bash_command=f"cd {PROJECT} && {PYTHON} -m src.{name}",
        retries=retries,
        retry_delay=timedelta(minutes=10),
        execution_timeout=timedelta(minutes=30),
        trigger_rule=trigger_rule,
    )


def verdict(**context) -> None:
    """Dört adımdan biri bile başarısızsa çalışmayı başarısız yap."""
    bad = [ti.task_id for ti in context["dag_run"].get_task_instances()
           if ti.task_id in STEPS and str(ti.state) in ("failed", "upstream_failed")]
    if bad:
        raise AirflowException(f"başarısız adımlar: {bad}. Ayrıntı için ilgili görevin loguna bak.")
    print("Tüm adımlar başarılı.")


with DAG(
    dag_id="borsa_pipeline",
    description="yfinance -> kalite -> özellikler -> canlı tahmin (günlük)",
    schedule="30 8 * * *",
    start_date=pendulum.datetime(2026, 11, 24, tz=TZ),
    catchup=False,                      # geçmiş günleri tek tek çalıştırma; ingest zaten eksik günleri kapatır
    max_active_runs=1,                  # aynı anda iki çalışma veritabanında çakışmasın
    dagrun_timeout=timedelta(hours=2),
    tags=["borsa", "finans"],
    doc_md=__doc__,
) as dag:
    ingest = module_task("ingest", retries=2, trigger_rule=TriggerRule.ALL_SUCCESS)
    quality = module_task("quality")
    features = module_task("features")
    predict = module_task("predict")
    anomalies = module_task("anomalies")        # olağandışı hareket taraması (model gerektirmez); STEPS dışında: hata çalışmayı kırmızı yapmaz
    news = module_task("news", retries=1)       # ozet'in kontrol ettiği STEPS içinde değil: haber hatası çalışmayı bozmaz
    ozet = PythonOperator(task_id="ozet", python_callable=verdict, trigger_rule=TriggerRule.ALL_DONE)

    ingest >> quality >> features >> predict >> ozet
    ingest >> news >> ozet
    quality >> anomalies >> ozet
