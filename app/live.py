"""Anlık pipeline durumu: Airflow REST API'sinden (varsa) + veritabanındaki etl_run_log'dan. Yalnızca OKUR.

Airflow açıkken arayüz her birkaç saniyede bu fonksiyonu çağırır; böylece DAG'ın hangi adımda olduğu, hangi adımın
bittiği/hata verdiği canlı görünür. Airflow'a ulaşılamazsa (container kapalı) veritabanı kaydı gösterilir.

Ayarlar (.env): AIRFLOW_URL (varsayılan http://localhost:8080), AIRFLOW_ADMIN_USER / AIRFLOW_ADMIN_PASSWORD (compose ile aynı),
AIRFLOW_DAG_ID (varsayılan borsa_pipeline). Kimlik bilgileri yalnızca sunucuda tutulur, tarayıcıya gönderilmez.
"""
from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request

import db
from chat_tools import _clean, _records

TIMEOUT = 3
TASK_LABELS = {"ingest": "Veri çekme", "quality": "Kalite kontrolü", "features": "Göstergeler", "predict": "Tahmin",
               "news": "Haber başlıkları", "ozet": "Sonuç özeti", "train_v2": "Model eğitimi", "anomalies": "Anomali taraması"}
TASK_ORDER = ["ingest", "quality", "features", "predict", "anomalies", "news", "ozet"]
STATE_TR = {"success": "Bitti", "running": "Çalışıyor", "queued": "Sırada", "scheduled": "Planlandı", "failed": "Hata",
            "upstream_failed": "Önceki adım hata verdi", "skipped": "Atlandı", "up_for_retry": "Tekrar denenecek",
            "restarting": "Yeniden başlıyor", "deferred": "Bekliyor", None: "Bekliyor"}


def _get(path: str):
    base = os.getenv("AIRFLOW_URL", "http://localhost:8080").rstrip("/")
    user, pwd = os.getenv("AIRFLOW_ADMIN_USER", "admin"), os.getenv("AIRFLOW_ADMIN_PASSWORD", "admin")
    req = urllib.request.Request(base + "/api/v1" + path)
    req.add_header("Authorization", "Basic " + base64.b64encode(f"{user}:{pwd}".encode()).decode())
    req.add_header("Accept", "application/json")
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:       # sabit, sunucu tarafı URL (kullanıcı girdisi YOK)
        return json.loads(r.read().decode())


def _task(t: dict) -> dict:
    return {"id": t.get("task_id"), "ad": TASK_LABELS.get(t.get("task_id"), t.get("task_id")), "durum": t.get("state"),
            "durum_tr": STATE_TR.get(t.get("state"), str(t.get("state"))), "baslangic": t.get("start_date"),
            "bitis": t.get("end_date"), "sure_sn": round(t["duration"], 1) if t.get("duration") is not None else None,
            "deneme": t.get("try_number")}


def airflow_status(dag_id: str | None = None) -> dict:
    if os.getenv("AIRFLOW_URL", "").strip().lower() == "none":      # bulut sürümü: Airflow yok, akış GitHub Actions'ta
        return {"erisilebilir": False, "bulut": True}
    dag_id = dag_id or os.getenv("AIRFLOW_DAG_ID", "borsa_pipeline")
    try:
        dag = _get(f"/dags/{dag_id}")
        runs = _get(f"/dags/{dag_id}/dagRuns?order_by=-start_date&limit=5").get("dag_runs", [])
    except urllib.error.HTTPError as e:
        why = "kimlik bilgisi hatalı (AIRFLOW_ADMIN_USER/PASSWORD)" if e.code in (401, 403) else \
              "DAG bulunamadı" if e.code == 404 else f"HTTP {e.code}"
        return {"erisilebilir": False, "hata": f"Airflow cevap verdi ama: {why}."}
    except Exception:  # noqa: BLE001 - bağlantı yok / zaman aşımı
        return {"erisilebilir": False, "hata": "Airflow'a ulaşılamıyor (docker compose up -d airflow çalışıyor mu?)."}
    out = {"erisilebilir": True, "dag": dag_id, "duraklatildi": bool(dag.get("is_paused")),
           "sonraki_calisma": dag.get("next_dagrun"), "calismalar": [], "gorevler": []}
    for r in runs:
        out["calismalar"].append({"id": r.get("dag_run_id"), "durum": r.get("state"), "durum_tr": STATE_TR.get(r.get("state"), r.get("state")),
                                  "tur": r.get("run_type"), "baslangic": r.get("start_date"), "bitis": r.get("end_date")})
    if runs:
        try:
            run_id = runs[0]["dag_run_id"].replace("/", "%2F").replace("+", "%2B").replace(":", "%3A")
            tis = _get(f"/dags/{dag_id}/dagRuns/{run_id}/taskInstances").get("task_instances", [])
            tis.sort(key=lambda t: TASK_ORDER.index(t["task_id"]) if t.get("task_id") in TASK_ORDER else 99)
            out["gorevler"] = [_task(t) for t in tis]
        except Exception:  # noqa: BLE001
            out["gorev_hatasi"] = "Görev ayrıntıları alınamadı."
    return out


def db_status() -> dict:
    """etl_run_log + veri tazeliği. Airflow kapalıyken de çalışır."""
    steps = db.query("""
        SELECT DISTINCT ON (job_name) job_name AS adim, status AS durum, started_at AS baslangic, finished_at AS bitis,
               rows_written AS satir, left(coalesce(message, ''), 160) AS mesaj
        FROM etl_run_log ORDER BY job_name, started_at DESC""")
    running = db.query("SELECT job_name AS adim, count(*) AS adet FROM etl_run_log WHERE status = 'running' "
                       "AND started_at > now() - interval '2 hours' GROUP BY 1")
    fresh = db.query("""SELECT (SELECT max(trade_date) FROM prices_daily) AS son_fiyat_gunu,
                               (SELECT max(trade_date) FROM live_predictions) AS son_tahmin_gunu,
                               (SELECT max(created_at) FROM live_predictions) AS son_tahmin_yazimi,
                               (SELECT count(*) FROM live_predictions WHERE actual_label IS NULL) AS bekleyen_tahmin""")
    log_rows = db.query("""SELECT started_at AS baslangic, finished_at AS bitis, job_name AS adim, ticker, status AS durum,
                                  rows_written AS satir, left(coalesce(message, ''), 120) AS mesaj
                           FROM etl_run_log ORDER BY started_at DESC LIMIT 40""")
    return _clean({"adimlar": _records(steps), "calisan": _records(running), "tazelik": _records(fresh)[0], "gunluk": _records(log_rows)})


def status() -> dict:
    return {"airflow": airflow_status(), "veritabani": db_status()}
