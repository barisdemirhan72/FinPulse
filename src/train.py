"""Faz 5 - Modelleme: walk-forward doğrulama ile baseline'lar, Logistic Regression ve LightGBM.

Kullanım (proje klasöründe, sanal ortam aktifken):
    python -m src.train                                  # tüm varlıklar, iki hedef, beş model
    python -m src.train --tickers THYAO.IS GC=F
    python -m src.train --targets up                     # sadece yön hedefi
    python -m src.train --no-db                          # veritabanına yazma, sadece konsol ve CSV

Önkoşul: ingest -> quality -> features çalışmış olmalı; sql/04_model_metrics.sql uygulanmış olmalı.

YÖNTEM
  * Her varlık için AYRI modeller. Hedefler: 'up' (ertesi gün yükseliş) ve 'breakout' (ertesi gün büyük hareket).
  * Walk-forward (genişleyen pencere): ilk MIN_TRAIN_ROWS satırla eğit, sonraki TEST_BLOCK_ROWS satırı tahmin et,
    sonra eğitim penceresini o blokla genişletip tekrarla. Rastgele train/test bölmesi YOKTUR.
  * EMBARGO: Satır t'nin etiketi t+1 günü fiyatına bağlıdır. Eğitimin son satırını atmazsak, o satırın etiketi
    test döneminin ilk fiyatını içerir (sınırda gizli sızıntı). Bu yüzden eğitim, testten EMBARGO_ROWS satır önce biter.
  * Ölçekleyici ve model her fold'da SADECE eğitim verisiyle fit edilir.
  * Modele ham fiyat düzeyleri değil, ölçeksiz oranlar girer (fiyat durağan değildir).
  * Hiperparametre ayarı yapılmaz: sabit, makul varsayılanlar. Test sonuçlarına bakıp ayar yapmak test setini
    sessizce eğitim setine çevirir (iç içe çapraz doğrulama gerektirir; bu projenin kapsamı dışında).

MODELLER
  majority    baseline: eğitimdeki çoğunluk sınıfı. "Her gün yükselir" gibi aptal kural.
  naive       baseline: yön için "bugün yükseldiyse yarın da yükselir"; kırılma için "bugün kırılma varsa yarın da".
  logreg_min  Logistic Regression, sadece 2 özellikle (bugünün getirisi, 20 günlük volatilite).
  logreg      Logistic Regression, tüm özelliklerle.
  lgbm        LightGBM (sığ ağaçlar, güçlü regularization), tüm özelliklerle.

  Neden logreg_min? 'breakout' etiketi vol_20 ile tanımlıdır (|getiri| > 2 x vol_20). Bu yüzden vol_20 özelliği
  etiketle MEKANİK olarak ilişkilidir (vol_20 küçük tahmin edilmişse eşik düşer, kırılma daha olası olur).
  Karmaşık modelin getirisini bu basit modele göre okumak gerekir.
"""
from __future__ import annotations

import argparse
import logging
import sys
import warnings

import numpy as np
import pandas as pd
from lightgbm import LGBMClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (accuracy_score, average_precision_score, balanced_accuracy_score,
                             confusion_matrix, f1_score, precision_score, recall_score, roc_auc_score)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sqlalchemy import MetaData, Table, text
from sqlalchemy.exc import NoSuchTableError

from src.config import ROOT, get_engine
from src.features import BREAKOUT_SIGMA

MIN_TRAIN_ROWS = 756          # ~3 yıllık işlem günü
TEST_BLOCK_ROWS = 126         # ~6 aylık test bloğu
EMBARGO_ROWS = 1              # eğitim ile test arasında atılan satır (etiket ufku = 1 gün)
MAX_LABEL_GAP_DAYS = 10       # bir sonraki satır bundan uzaksa etiket "ertesi gün" değildir (işlem durdurma)
CHUNK_SIZE = 2000
RANDOM_STATE = 42

TARGET_COL = {"up": "target_up", "breakout": "target_breakout"}
NAIVE_COL = {"up": "naive_up", "breakout": "naive_breakout"}
MODEL_NAMES = ["majority", "naive", "logreg_min", "logreg", "lgbm"]
MIN_FEATURES = ["ret_0", "vol_20"]
MODEL_FEATURES = ["ret_0", "ret_1", "ret_2", "ret_3", "ret_4",
                  "close_sma20", "close_sma50", "sma20_sma50",
                  "macd_n", "macd_signal_n", "macd_hist_n",
                  "rsi_14", "vol_20", "atr_n", "bb_pos", "bb_width"]

log = logging.getLogger("train")


def setup_logging() -> None:
    (ROOT / "logs").mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s | %(levelname)-7s | %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not root.handlers:
        for h in (logging.StreamHandler(sys.stdout),
                  logging.FileHandler(ROOT / "logs" / "train.log", encoding="utf-8")):
            h.setFormatter(fmt)
            root.addHandler(h)


# ------------------------------------------------------------------------------ VERİ SETİ
def make_model_frame(df: pd.DataFrame) -> pd.DataFrame:
    """prices_daily + features_daily birleşiminden modelin göreceği ölçeksiz özellik tablosunu üretir.

    Girdi sütunları: trade_date, adj_close ve features_daily'nin tüm özellik/hedef sütunları.
    Saf fonksiyon: DB'ye dokunmaz. Her özellik sadece t ve öncesine bakar (shift(k), k >= 0).
    """
    d = df.sort_values("trade_date").reset_index(drop=True)
    adj = pd.to_numeric(d["adj_close"], errors="coerce")
    out = pd.DataFrame({"trade_date": d["trade_date"]})

    for k in range(5):                                   # bugünün ve son 4 günün getirisi
        out[f"ret_{k}"] = d["log_return_1d"].shift(k)
    out["close_sma20"] = adj / d["sma_20"] - 1           # fiyatın kısa ortalamaya uzaklığı
    out["close_sma50"] = adj / d["sma_50"] - 1
    out["sma20_sma50"] = d["sma_20"] / d["sma_50"] - 1   # golden/death cross durumu (ölçeksiz)
    out["macd_n"] = d["macd"] / adj
    out["macd_signal_n"] = d["macd_signal"] / adj
    out["macd_hist_n"] = d["macd_hist"] / adj
    out["rsi_14"] = d["rsi_14"]
    out["vol_20"] = d["vol_20"]
    out["atr_n"] = d["atr_14"] / adj
    width = d["bb_upper"] - d["bb_lower"]
    out["bb_pos"] = ((adj - d["bb_lower"]) / width).where(width > 0)   # Bollinger bandı içindeki konum
    out["bb_width"] = d["bb_width"]

    # etiketler (GELECEĞE bakar; girdi olarak kullanılmaz)
    out["target_up"] = d["target_up_1d"]
    out["target_breakout"] = d["target_breakout_1d"]

    # baseline için: bugünün bilgisi
    out["naive_up"] = (d["log_return_1d"] > 0).astype(float).where(d["log_return_1d"].notna())
    today_break = d["log_return_1d"].abs() > BREAKOUT_SIGMA * d["vol_20"]
    out["naive_breakout"] = today_break.astype(float).where(d["log_return_1d"].notna() & d["vol_20"].notna())

    # etiket, sonraki işlem günü çok uzaksa (işlem durdurma gibi) "ertesi gün" anlamını yitirir
    dates = pd.to_datetime(d["trade_date"])
    next_gap = (dates.shift(-1) - dates).dt.days
    out["label_gap_ok"] = ~(next_gap > MAX_LABEL_GAP_DAYS)
    return out


def walk_forward_folds(n: int, min_train: int = MIN_TRAIN_ROWS, block: int = TEST_BLOCK_ROWS,
                       embargo: int = EMBARGO_ROWS) -> list[tuple[np.ndarray, np.ndarray]]:
    """Genişleyen pencere fold'ları: (eğitim_indeksleri, test_indeksleri).

    Eğitim [0, test_başlangıcı - embargo), test [test_başlangıcı, test_başlangıcı + block).
    """
    folds, start = [], min_train
    while start < n:
        end = min(start + block, n)
        folds.append((np.arange(0, start - embargo), np.arange(start, end)))
        start = end
    return folds


# ------------------------------------------------------------------------------ MODELLER
def make_estimator(name: str, target: str):
    cw = "balanced" if target == "breakout" else None      # kırılma %7 civarı: sınıf ağırlığıyla dengele
    if name in ("logreg", "logreg_min"):
        return Pipeline([("scaler", StandardScaler()),
                         ("clf", LogisticRegression(C=0.1, max_iter=1000, class_weight=cw))])
    if name == "lgbm":
        return LGBMClassifier(n_estimators=200, learning_rate=0.03, num_leaves=7, min_child_samples=50,
                              subsample=0.8, subsample_freq=1, colsample_bytree=0.8, reg_lambda=5.0,
                              class_weight=cw, random_state=RANDOM_STATE, n_jobs=1, verbose=-1)
    raise ValueError(f"bilinmeyen model: {name}")


def oof_predict(name: str, target: str, X: np.ndarray, y: np.ndarray, naive: np.ndarray,
                feature_names: list[str], folds) -> np.ndarray:
    """Walk-forward örneklem dışı olasılıklar. Test dışı kalan satırlar NaN kalır."""
    prob = np.full(len(y), np.nan)
    for train_idx, test_idx in folds:
        ytr = y[train_idx]
        if name == "majority":
            prob[test_idx] = ytr.mean()
        elif name == "naive":
            prob[test_idx] = naive[test_idx]
        else:
            cols = [feature_names.index(f) for f in MIN_FEATURES] if name == "logreg_min" \
                else list(range(X.shape[1]))
            if len(np.unique(ytr)) < 2:                      # tek sınıflı eğitim: sabit olasılık
                prob[test_idx] = ytr.mean()
                continue
            est = make_estimator(name, target).fit(X[train_idx][:, cols], ytr)
            prob[test_idx] = est.predict_proba(X[test_idx][:, cols])[:, 1]
    return prob


# ------------------------------------------------------------------------------ METRİKLER
def compute_metrics(y: np.ndarray, prob: np.ndarray, majority_acc: float, pred: np.ndarray | None = None) -> dict:
    """pred verilmezse eşik 0.5'tir (v1). v2, fold'a özgü eşiklerle üretilmiş sınıf tahminlerini geçirir."""
    pred = (prob >= 0.5).astype(int) if pred is None else np.asarray(pred).astype(int)
    n = len(y)
    two = len(np.unique(y)) == 2
    tn, fp, fn, tp = confusion_matrix(y, pred, labels=[0, 1]).ravel()
    acc = accuracy_score(y, pred)
    se = np.sqrt(majority_acc * (1 - majority_acc) / n) if n else np.nan
    return {
        "n_test": n, "base_rate": float(y.mean()), "accuracy": acc,
        "balanced_accuracy": balanced_accuracy_score(y, pred),
        "roc_auc": roc_auc_score(y, prob) if two else np.nan,
        "pr_auc": average_precision_score(y, prob) if two else np.nan,
        "precision_score": precision_score(y, pred, zero_division=0),
        "recall_score": recall_score(y, pred, zero_division=0),
        "f1": f1_score(y, pred, zero_division=0),
        "tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp),
        "majority_accuracy": majority_acc, "lift_vs_majority": acc - majority_acc,
        "z_vs_majority": (acc - majority_acc) / se if se and se > 0 else np.nan,
    }


def evaluate_frame(frame: pd.DataFrame, features: list[str], targets: list[str], models: list[str],
                   min_train: int = MIN_TRAIN_ROWS, block: int = TEST_BLOCK_ROWS):
    """Bir varlığın model tablosu için tüm hedef x model kombinasyonlarını walk-forward değerlendirir.

    Döner: (metrik_satırları, oof) ; oof[(model, hedef)] = DataFrame(trade_date, y_true, prob).
    """
    metrics_rows, oof = [], {}
    for tname in targets:
        tcol, ncol = TARGET_COL[tname], NAIVE_COL[tname]
        d = frame[frame["label_gap_ok"]].dropna(subset=list(dict.fromkeys(features + [tcol, ncol])))
        d = d.reset_index(drop=True)
        folds = walk_forward_folds(len(d), min_train, block)
        if not folds:
            log.warning("  %s: yetersiz satır (%d < %d), atlandı", tname, len(d), min_train + 1)
            continue
        X, y = d[features].to_numpy(float), d[tcol].to_numpy(int)
        naive = d[ncol].to_numpy(float)
        probs = {m: oof_predict(m, tname, X, y, naive, features, folds) for m in models}
        mask = ~np.isnan(next(iter(probs.values())))
        yt, dates = y[mask], d["trade_date"].to_numpy()[mask]

        # baseline referansı her zaman hesaplanır (model listesinde olmasa bile)
        maj = probs["majority"] if "majority" in probs else oof_predict(
            "majority", tname, X, y, naive, features, folds)
        majority_acc = accuracy_score(yt, (maj[mask] >= 0.5).astype(int))

        for m, prob in probs.items():
            row = compute_metrics(yt, prob[mask], majority_acc)
            row.update(target=tname, model=m, test_start=dates[0], test_end=dates[-1])
            metrics_rows.append(row)
            oof[(m, tname)] = pd.DataFrame({"trade_date": dates, "y_true": yt, "prob": prob[mask]})
    return metrics_rows, oof


# ------------------------------------------------------------------------------ VERİTABANI
def load_frame(engine, ticker: str) -> pd.DataFrame:
    sql = text("""
        SELECT p.trade_date, p.adj_close,
               f.log_return_1d, f.sma_20, f.sma_50, f.macd, f.macd_signal, f.macd_hist,
               f.rsi_14, f.vol_20, f.atr_14, f.bb_upper, f.bb_lower, f.bb_width,
               f.target_up_1d, f.target_breakout_1d
        FROM prices_daily p
        JOIN features_daily f ON f.ticker = p.ticker AND f.trade_date = p.trade_date
        WHERE p.ticker = :t
        ORDER BY p.trade_date""")
    with engine.connect() as conn:
        df = pd.read_sql(sql, conn, params={"t": ticker})
    if df.empty:
        raise ValueError("features_daily'de satır yok (önce: python -m src.features)")
    return make_model_frame(df)


def to_records(df: pd.DataFrame) -> list[dict]:
    return df.astype(object).where(df.notna(), None).to_dict(orient="records")


def version(model: str) -> str:
    return f"{model}_v1"


def prediction_table(oof: dict, model: str) -> pd.DataFrame:  # noqa: C901
    """Bir modelin iki hedefteki OOF olasılıklarını predictions tablosu satırlarına birleştirir."""
    parts = []
    if (model, "up") in oof:
        u = oof[(model, "up")]
        parts.append(pd.DataFrame({"trade_date": u["trade_date"], "prob_up": u["prob"],
                                   "pred_label": (u["pred"] if "pred" in u else (u["prob"] >= 0.5)).astype("Int64"),
                                   "actual_label": u["y_true"].astype("Int64")}))
    if (model, "breakout") in oof:
        b = oof[(model, "breakout")]
        parts.append(pd.DataFrame({"trade_date": b["trade_date"], "prob_breakout": b["prob"]}))
    if not parts:
        return pd.DataFrame()
    out = parts[0]
    for p in parts[1:]:
        out = out.merge(p, on="trade_date", how="outer")
    for c in ("prob_up", "pred_label", "prob_breakout", "actual_label"):
        if c not in out.columns:
            out[c] = np.nan
    return out.sort_values("trade_date")


def write_results(engine, tables, ticker: str, metrics_rows: list[dict], oof: dict, models: list[str],
                  version_fn=version) -> None:
    metrics_t, preds_t = tables
    with engine.begin() as conn:                          # tek transaction
        for m in models:
            mv = version_fn(m)
            conn.execute(text("DELETE FROM model_metrics WHERE ticker = :t AND model_version = :v"),
                         {"t": ticker, "v": mv})
            pt = prediction_table(oof, m)
            if not pt.empty:
                # Sadece değerlendirme aralığını sil. (Canlı tahminler Faz 6'da AYRI tabloya, live_predictions'a yazılır.)
                conn.execute(text("DELETE FROM predictions WHERE ticker = :t AND model_version = :v "
                                  "AND trade_date <= :d"), {"t": ticker, "v": mv, "d": pt["trade_date"].max()})
                pt.insert(0, "model_version", mv)
                pt.insert(0, "ticker", ticker)
                recs = to_records(pt)
                for i in range(0, len(recs), CHUNK_SIZE):
                    conn.execute(preds_t.insert().values(recs[i:i + CHUNK_SIZE]))
        rows = []
        for r in metrics_rows:
            r = dict(r)
            r["ticker"], r["model_version"] = ticker, version_fn(r.pop("model"))
            rows.append(r)
        if rows:
            conn.execute(metrics_t.insert().values(to_records(pd.DataFrame(rows))))


def log_start(engine, ticker: str) -> int:
    with engine.begin() as conn:
        return conn.execute(
            text("INSERT INTO etl_run_log (job_name, ticker, status) "
                 "VALUES ('train', :t, 'running') RETURNING run_id"), {"t": ticker}).scalar()


def log_finish(engine, run_id: int, status: str, rows: int | None, message: str | None) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE etl_run_log SET finished_at = now(), status = :s, "
                 "rows_written = :r, message = :m WHERE run_id = :id"),
            {"s": status, "r": rows, "m": message, "id": run_id})


def get_tickers(engine, only: list[str] | None) -> list[str]:
    with engine.connect() as conn:
        active = [r[0] for r in conn.execute(
            text("SELECT ticker FROM assets WHERE is_active ORDER BY ticker")).all()]
    if not only:
        return active
    unknown = set(only) - set(active)
    if unknown:
        raise SystemExit(f"assets tablosunda aktif olmayan/bilinmeyen ticker: {sorted(unknown)}")
    return [t for t in active if t in only]


# ------------------------------------------------------------------------------ RAPOR
def summarize(m: pd.DataFrame) -> None:
    """Konsola özet: yön hedefinde doğruluk (baseline'a karşı), kırılma hedefinde PR-AUC."""
    for target, metric, title in (("up", "accuracy", "YÖN (target_up) - doğruluk"),
                                  ("breakout", "pr_auc", "KIRILMA (target_breakout) - PR-AUC")):
        t = m[m["target"] == target]
        if t.empty:
            continue
        pv = t.pivot(index="ticker", columns="model", values=metric)
        cols = [c for c in MODEL_NAMES if c in pv.columns]
        log.info("")
        log.info("=== %s ===", title)
        log.info("%-10s %6s " % ("varlık", "n_test") + " ".join(f"{c:>10}" for c in cols))
        n = t.drop_duplicates("ticker").set_index("ticker")["n_test"]
        for tk in pv.index:
            log.info("%-10s %6d " % (tk, n[tk]) + " ".join(f"{pv.loc[tk, c]:10.3f}" for c in cols))
        log.info("%-10s %6s " % ("ORTALAMA", "") + " ".join(f"{pv[c].mean():10.3f}" for c in cols))
        if target == "up" and "majority" in pv.columns:
            for c in cols:
                if c == "majority":
                    continue
                wins = int((pv[c] > pv["majority"]).sum())
                log.info("  %-10s baseline'ı (majority) %d/%d varlıkta geçti, ortalama fark %+.3f",
                         c, wins, len(pv), (pv[c] - pv["majority"]).mean())
        if target == "breakout":
            log.info("  Pozitif sınıf oranı ortalama %.3f. DİKKAT: etiket vol_20 ile tanımlı olduğu için rastgele "
                     "veride bile PR-AUC bu orandan çok yüksek çıkar (mekanik ilişki).",
                     t.drop_duplicates("ticker")["base_rate"].mean())
            log.info("  Doğru kıyas logreg_min'e göredir (karmaşık modelin ek getirisi):")
            if "logreg_min" in pv.columns:
                for c in ("logreg", "lgbm"):
                    if c in pv.columns:
                        wins = int((pv[c] > pv["logreg_min"]).sum())
                        log.info("  %-10s logreg_min'i %d/%d varlıkta geçti, ortalama fark %+.3f",
                                 c, wins, len(pv), (pv[c] - pv["logreg_min"]).mean())


# ------------------------------------------------------------------------------ ANA AKIŞ
def run(only: list[str] | None = None, targets: list[str] | None = None,
        models: list[str] | None = None, use_db: bool = True) -> int:
    warnings.filterwarnings("ignore")
    engine = get_engine()
    targets = targets or ["up", "breakout"]
    models = models or MODEL_NAMES
    tables = None
    if use_db:
        meta = MetaData()
        try:
            tables = (Table("model_metrics", meta, autoload_with=engine),
                      Table("predictions", meta, autoload_with=engine))
        except NoSuchTableError:
            raise SystemExit("model_metrics tablosu yok. Önce: python scripts/apply_sql.py sql/04_model_metrics.sql")
    tickers = get_tickers(engine, only)
    log.info("Başlıyor: %d varlık, hedefler=%s, modeller=%s", len(tickers), targets, models)

    all_rows, failed = [], []
    for t in tickers:
        run_id = log_start(engine, t)
        try:
            frame = load_frame(engine, t)
            rows, oof = evaluate_frame(frame, MODEL_FEATURES, targets, models)
            if not rows:
                raise ValueError("değerlendirilecek yeterli veri yok")
            if use_db:
                write_results(engine, tables, t, rows, oof, models)
            for r in rows:
                all_rows.append({"ticker": t, **r})
            log.info("%s: tamam (%d metrik satırı)", t, len(rows))
            log_finish(engine, run_id, "success", len(rows), None)
        except Exception as exc:  # noqa: BLE001
            log.error("%s: HATA: %s", t, exc)
            log_finish(engine, run_id, "failed", None, str(exc)[:500])
            failed.append(t)

    if all_rows:
        m = pd.DataFrame(all_rows)
        out = ROOT / "reports"
        out.mkdir(exist_ok=True)
        m.to_csv(out / "model_metrics.csv", index=False, encoding="utf-8")
        summarize(m)
        log.info("")
        log.info("Metrikler: %s", out / "model_metrics.csv")
    log.info("Bitti: işlenemeyen: %s", failed or "yok")
    return 1 if failed else 0


def main() -> None:
    p = argparse.ArgumentParser(description="walk-forward modelleme")
    p.add_argument("--tickers", nargs="+", help="sadece bu varlıkları işle")
    p.add_argument("--targets", nargs="+", choices=list(TARGET_COL), help="hedefler (varsayılan: ikisi)")
    p.add_argument("--models", nargs="+", choices=MODEL_NAMES, help="modeller (varsayılan: hepsi)")
    p.add_argument("--no-db", action="store_true", help="veritabanına yazma")
    args = p.parse_args()
    setup_logging()
    sys.exit(run(args.tickers, args.targets, args.models, use_db=not args.no_db))


if __name__ == "__main__":
    main()
