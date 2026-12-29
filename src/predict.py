"""Faz 6 - Günlük canlı tahmin: bugünün verisiyle YARIN için tahmin üretir ve live_predictions tablosuna yazar.

Kullanım (proje klasöründe, sanal ortam aktifken):
    python -m src.predict                         # tüm varlıklar, beş model, iki hedef
    python -m src.predict --tickers THYAO.IS GC=F
    python -m src.predict --models logreg lgbm
    python -m src.predict --dry-run               # sadece göster, veritabanına yazma

Önkoşul: ingest -> quality -> features çalışmış olmalı (güncel veri); sql/05_live_predictions.sql uygulanmış olmalı.
Normal sıra:  ingest -> quality -> features -> predict.   (train.py HER GÜN gerekmez: sadece raporlama içindir.)

NASIL ÇALIŞIR
  * Her varlık x model x hedef için model, o ana kadar ETİKETİ BİLİNEN tüm satırlarla (en güncel veriye kadar)
    yeniden eğitilir ve veritabanındaki EN SON gün için tahmin üretir. Bu, walk-forward'un "sonraki adımıdır";
    eğitim modeli train.py ile aynı fonksiyonları (özellikler, hiperparametreler) kullanır.
  * Sızıntı yok: eğitim satırlarının etiketleri (t+1 fiyatı) tahmin gününe kadar zaten gerçekleşmiştir; tahmin
    edilen satırın kendi etiketi henüz yoktur ve eğitime girmez.
  * Aynı gün tekrar çalıştırmak güvenlidir (idempotent): aynı (varlık, gün, model) satırı güncellenir.
  * DONMA KURALI: bir satırın gerçek etiketi (actual_label) dolduktan sonra o satır bir daha DEĞİŞTİRİLMEZ.
    Böylece "o gün ne tahmin etmiştik" sonradan veri revizyonlarıyla bozulamaz.
  * Her çalışmada önce eski canlı tahminlerin gerçekleşen sonuçları (actual_label / actual_breakout) doldurulur.
  * Pipeline bir gün çalışmazsa o günün canlı tahmini YOKTUR; geriye dönük doldurulmaz (zaten backtest bunun içindir).
"""
from __future__ import annotations

import argparse
import logging
import sys
import warnings
from datetime import date

import numpy as np
import pandas as pd
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from src.config import ROOT, get_engine
from src.models_v2 import MODEL_NAMES_V2, keras_available, version_v2
from src.train import (MIN_FEATURES, MIN_TRAIN_ROWS, MODEL_FEATURES, MODEL_NAMES, NAIVE_COL, TARGET_COL,
                       get_tickers, load_frame, log_finish, make_estimator, version)

V2_NAMES = [version_v2(m) for m in MODEL_NAMES_V2]       # logreg_v2, lgbm_v2, mlp_v2 (havuzlu, src/predict_v2.py)
ALL_MODEL_CHOICES = MODEL_NAMES + V2_NAMES
DEFAULT_MODEL = "logreg"        # panelde varsayılan olarak gösterilecek model (rapora gerekçesiyle yazılır)
STALE_WARN_DAYS = 7             # son veri bundan eskiyse uyar (ingest/quality çalışmamış olabilir)

log = logging.getLogger("predict")


def setup_logging() -> None:
    (ROOT / "logs").mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s | %(levelname)-7s | %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not root.handlers:
        for h in (logging.StreamHandler(sys.stdout),
                  logging.FileHandler(ROOT / "logs" / "predict.log", encoding="utf-8")):
            h.setFormatter(fmt)
            root.addHandler(h)


# ------------------------------------------------------------------------------ SAF HESAPLAMA
def predict_frame(frame: pd.DataFrame, models: list[str], features: list[str] = MODEL_FEATURES,
                  min_train: int = MIN_TRAIN_ROWS) -> list[dict]:
    """Bir varlığın model tablosundan (train.make_model_frame çıktısı) EN SON gün için tahmin satırları üretir.

    Saf fonksiyon: DB'ye dokunmaz. Döner: model başına bir sözlük (prob_up, prob_breakout, ...).
    """
    last = frame.iloc[-1]
    if last[features].isna().any():
        missing = [f for f in features if pd.isna(last[f])]
        raise ValueError(f"{last['trade_date']} günü için özellikler eksik: {missing} (veri çok kısa veya bozuk)")

    probs: dict[str, dict[str, float]] = {m: {} for m in models}
    train_info: dict[str, tuple[int, object]] = {}
    for tname in ("up", "breakout"):
        tcol, ncol = TARGET_COL[tname], NAIVE_COL[tname]
        # etiketi bilinen satırlar; son satırın etiketi yoktur, zaten düşer
        d = frame[frame["label_gap_ok"]].dropna(subset=list(dict.fromkeys(features + [tcol]))).reset_index(drop=True)
        if len(d) < min_train:
            raise ValueError(f"yetersiz eğitim verisi ({tname}): {len(d)} < {min_train}")
        if d["trade_date"].iloc[-1] >= last["trade_date"]:
            raise AssertionError("eğitim verisi tahmin gününü içeriyor (sızıntı)")   # savunma amaçlı
        X, y = d[features].to_numpy(float), d[tcol].to_numpy(int)
        x_last = last[features].to_numpy(float).reshape(1, -1)
        train_info[tname] = (len(d), d["trade_date"].iloc[-1])
        for m in models:
            if m == "majority":
                p = float(y.mean())
            elif m == "naive":
                p = float(last[ncol]) if pd.notna(last[ncol]) else np.nan
            else:
                cols = [features.index(f) for f in MIN_FEATURES] if m == "logreg_min" else list(range(len(features)))
                if len(np.unique(y)) < 2:
                    p = float(y.mean())
                else:
                    est = make_estimator(m, tname).fit(X[:, cols], y)
                    p = float(est.predict_proba(x_last[:, cols])[0, 1])
            probs[m]["prob_up" if tname == "up" else "prob_breakout"] = p

    rows = []
    for m in models:
        pu, pb = probs[m].get("prob_up"), probs[m].get("prob_breakout")
        rows.append({
            "trade_date": last["trade_date"], "model_version": version(m),
            "prob_up": pu, "pred_label": None if pu is None or np.isnan(pu) else int(pu >= 0.5),
            "prob_breakout": pb, "pred_breakout": None if pb is None or np.isnan(pb) else int(pb >= 0.5),
            "train_rows": train_info["up"][0], "train_end": train_info["up"][1],
        })
    return rows


# ------------------------------------------------------------------------------ VERİTABANI
UPSERT_SQL = text("""
    INSERT INTO live_predictions (ticker, trade_date, model_version, prob_up, pred_label,
                                  prob_breakout, pred_breakout, train_rows, train_end)
    VALUES (:ticker, :trade_date, :model_version, :prob_up, :pred_label,
            :prob_breakout, :pred_breakout, :train_rows, :train_end)
    ON CONFLICT (ticker, trade_date, model_version) DO UPDATE SET
        prob_up = EXCLUDED.prob_up, pred_label = EXCLUDED.pred_label,
        prob_breakout = EXCLUDED.prob_breakout, pred_breakout = EXCLUDED.pred_breakout,
        train_rows = EXCLUDED.train_rows, train_end = EXCLUDED.train_end, created_at = now()
    WHERE live_predictions.actual_label IS NULL AND live_predictions.actual_breakout IS NULL  -- donma kuralı
""")

FILL_ACTUALS_SQL = text("""
    UPDATE live_predictions lp
    SET actual_label    = COALESCE(lp.actual_label, f.target_up_1d),
        actual_breakout = COALESCE(lp.actual_breakout, f.target_breakout_1d)
    FROM features_daily f
    WHERE f.ticker = lp.ticker AND f.trade_date = lp.trade_date
      AND lp.model_version !~ '_(vol|h5)$'      -- oynaklık/haftalık satırların sonucu başka hedefle (5 gün) doldurulur
      AND ((lp.actual_label IS NULL AND f.target_up_1d IS NOT NULL)
        OR (lp.actual_breakout IS NULL AND f.target_breakout_1d IS NOT NULL))
""")


def fill_actuals(engine) -> int:
    """Önceki canlı tahminlerin gerçekleşen sonuçlarını features_daily'den doldurur."""
    with engine.begin() as conn:
        return conn.execute(FILL_ACTUALS_SQL).rowcount


def to_python(row: dict) -> dict:
    """numpy/pandas türlerini düz Python türlerine çevirir (psycopg2 numpy.float64'ü kabul etmez)."""
    out = {}
    for k, v in row.items():
        if v is None or (isinstance(v, float) and np.isnan(v)):
            out[k] = None
        elif isinstance(v, np.generic):
            out[k] = v.item()
        elif isinstance(v, pd.Timestamp):
            out[k] = v.date()
        else:
            out[k] = v
    return out


def write_predictions(engine, ticker: str, rows: list[dict]) -> int:
    recs = [to_python({"ticker": ticker, **r}) for r in rows]
    with engine.begin() as conn:
        conn.execute(UPSERT_SQL, recs)
    return len(recs)


# ------------------------------------------------------------------------------ RAPOR
def show_latest(results: dict[str, list[dict]]) -> None:
    log.info("")
    log.info("=== EN SON TAHMİNLER (model: %s_v1) ===", DEFAULT_MODEL)
    log.info("%-10s %-11s %8s %6s %12s %9s", "varlık", "veri günü", "P(yukarı)", "yön", "P(kırılma)", "uyarı")
    for tk, rows in results.items():
        r = next((x for x in rows if x["model_version"] == version(DEFAULT_MODEL)), None)
        if r is None:
            continue
        log.info("%-10s %-11s %8.3f %6s %12.3f %9s", tk, r["trade_date"], r["prob_up"],
                 "↑" if r["pred_label"] == 1 else "↓", r["prob_breakout"],
                 "KIRILMA?" if r["pred_breakout"] == 1 else "")
    log.info("(Yön tahmininin baseline'ı geçmediğini unutma: bu sütun bilgi amaçlıdır, işlem tavsiyesi değildir.)")


def show_scorecard(engine) -> None:
    """Sonuçlanmış canlı tahminlerin başarısı: asıl dürüst (ileriye dönük) ölçüm."""
    with engine.connect() as conn:
        df = pd.read_sql(text("""
            SELECT model_version, count(*) AS n,
                   avg((pred_label = actual_label)::int) AS dogruluk,
                   avg(actual_label) AS yukselis_orani
            FROM live_predictions WHERE actual_label IS NOT NULL AND model_version !~ '_(vol|h5)$'
            GROUP BY model_version ORDER BY model_version"""), conn)
    log.info("")
    if df.empty:
        log.info("Canlı tahmin karnesi: henüz sonuçlanan tahmin yok (etiket ertesi işlem günü dolar).")
        return
    log.info("=== CANLI TAHMİN KARNESİ (sonuçlanan tahminler, yön) ===")
    for r in df.itertuples():
        log.info("  %-14s n=%5d  doğruluk=%.3f  (gerçek yükseliş oranı=%.3f)", r.model_version, r.n,
                 r.dogruluk, r.yukselis_orani)


# ------------------------------------------------------------------------------ ANA AKIŞ
def run(only: list[str] | None = None, models: list[str] | None = None, dry_run: bool = False,
        today: date | None = None) -> int:
    warnings.filterwarnings("ignore")
    engine = get_engine()
    models = models or ALL_MODEL_CHOICES
    v2_models = [m[:-3] for m in models if m in V2_NAMES]                # 'mlp_v2' -> 'mlp'
    models = [m for m in models if m in MODEL_NAMES]                     # v1 (varlık başına) modeller
    today = today or date.today()
    if not dry_run:
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1 FROM live_predictions LIMIT 0"))
        except ProgrammingError:
            raise SystemExit("live_predictions tablosu yok. Önce: python scripts/apply_sql.py "
                             "sql/05_live_predictions.sql")
        filled = fill_actuals(engine)
        log.info("Önceki canlı tahminlerden %d satırın gerçek sonucu dolduruldu.", filled)

    tickers = get_tickers(engine, only)
    log.info("Başlıyor: %d varlık, modeller=%s + v2=%s%s", len(tickers), models, v2_models, "  [dry-run]" if dry_run else "")
    results, failed = {}, []
    for t in (tickers if models else []):
        run_id = None if dry_run else log_start_predict(engine, t)
        try:
            frame = load_frame(engine, t)
            rows = predict_frame(frame, models)
            age = (today - rows[0]["trade_date"]).days
            if age > STALE_WARN_DAYS:
                log.warning("%s: son veri %s, %d gün eski (ingest/quality/features çalıştı mı?)",
                            t, rows[0]["trade_date"], age)
            n = 0 if dry_run else write_predictions(engine, t, rows)
            results[t] = rows
            log.info("%s: tamam (veri günü %s, %d satır%s)", t, rows[0]["trade_date"], len(rows),
                     " yazılmadı" if dry_run else "")
            if run_id:
                log_finish(engine, run_id, "success", n, None)
        except Exception as exc:  # noqa: BLE001
            log.error("%s: HATA: %s", t, exc)
            if run_id:
                log_finish(engine, run_id, "failed", None, str(exc)[:500])
            failed.append(t)

    if v2_models:
        failed += run_v2(engine, v2_models, tickers, dry_run)
    if results and DEFAULT_MODEL in models:
        show_latest(results)
    if not dry_run:
        show_scorecard(engine)
    log.info("Bitti: işlenemeyen: %s", failed or "yok")
    return 1 if failed else 0


def run_v2(engine, v2_models: list[str], tickers: list[str], dry_run: bool) -> list[str]:
    """Havuzlu v2 modelleri. Hata olursa etl_run_log'a 'failed' yazılır (DAG özeti görsün); v1 sonuçlarını etkilemez."""
    from src.dataset_v2 import load_pooled
    from src.predict_v2 import horizon_actuals, predict_horizon, predict_pooled
    if "mlp" in v2_models and not keras_available():
        log.warning("Keras/TensorFlow kurulu değil: mlp_v2 atlandı (pip install tensorflow keras).")
        v2_models = [m for m in v2_models if m != "mlp"]
    if not v2_models:
        return []
    run_id = None if dry_run else log_start_predict(engine, "v2-havuzlu")
    try:
        data = load_pooled(engine)
        data = data[data["ticker"].isin(tickers)]
        if not dry_run:                                   # 5 günlük (oynaklık / haftalık) tahminlerin gerçek sonuçları
            with engine.connect() as conn:
                pend = pd.read_sql(text("SELECT ticker, trade_date, model_version FROM live_predictions "
                                        "WHERE actual_label IS NULL AND model_version ~ '_(vol|h5)$'"), conn)
            upd = horizon_actuals(data, pend)
            if upd:
                with engine.begin() as conn:
                    conn.execute(text("UPDATE live_predictions SET actual_label = :v WHERE ticker = :ticker AND trade_date = :trade_date "
                                      "AND model_version = :model_version AND actual_label IS NULL"), upd)
            log.info("5 günlük (oynaklık/haftalık) tahminlerden %d satırın gerçek sonucu dolduruldu.", len(upd))
        rows_by_ticker = predict_pooled(data, v2_models)
        for kind in ("vol", "h5"):                        # oynaklık seviyesi + haftalık yön (aynı havuz, aynı modeller)
            extra = predict_horizon(data, v2_models, kind)
            for tk, rows in extra.items():
                rows_by_ticker.setdefault(tk, []).extend(rows)
        n = 0
        for tk, rows in rows_by_ticker.items():
            if not dry_run:
                n += write_predictions(engine, tk, rows)
        log.info("v2 havuzlu tahmin (günlük + oynaklık + haftalık): %d varlık x %d model%s", len(rows_by_ticker), len(v2_models),
                 " (yazılmadı)" if dry_run else f", {n} satır yazıldı")
        if run_id:
            log_finish(engine, run_id, "success", n, None)
        return []
    except Exception as exc:  # noqa: BLE001
        log.error("v2 havuzlu tahmin HATA: %s", exc)
        if run_id:
            log_finish(engine, run_id, "failed", None, str(exc)[:500])
        return ["v2-havuzlu"]


def log_start_predict(engine, ticker: str) -> int:
    with engine.begin() as conn:
        return conn.execute(text("INSERT INTO etl_run_log (job_name, ticker, status) "
                                 "VALUES ('predict', :t, 'running') RETURNING run_id"), {"t": ticker}).scalar()


def main() -> None:
    p = argparse.ArgumentParser(description="günlük canlı tahmin")
    p.add_argument("--tickers", nargs="+", help="sadece bu varlıkları işle")
    p.add_argument("--models", nargs="+", choices=ALL_MODEL_CHOICES, help="modeller (varsayılan: hepsi, v1 + v2)")
    p.add_argument("--dry-run", action="store_true", help="veritabanına yazma, sadece göster")
    args = p.parse_args()
    setup_logging()
    sys.exit(run(args.tickers, args.models, dry_run=args.dry_run))


if __name__ == "__main__":
    main()
