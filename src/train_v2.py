"""Model v2 eğitimi: havuzlu walk-forward (logreg, lgbm, Keras MLP) + v1 ile kıyas.

Kullanım (proje klasöründe, sanal ortam aktifken):
    python -m src.train_v2                       # tüm modeller, iki hedef
    python -m src.train_v2 --models logreg lgbm  # Keras'sız hızlı deneme
    python -m src.train_v2 --no-db               # veritabanına yazma
    python -m src.train_v2 --vol                 # VOLATİLİTE seviyesi (5 gün): logreg_vol, lgbm_vol, mlp_vol
    python -m src.train_v2 --horizon 5           # HAFTALIK yön (önümüzdeki 5 işlem günü): logreg_h5, lgbm_h5, mlp_h5
    python -m src.train_v2 --min-train-days 730 --block-days 91     # (deneme için) daha kısa pencereler

Sonuçlar, v1 ile AYNI tablolara '_v2' sürüm adıyla yazılır (model_metrics, predictions): logreg_v2, lgbm_v2, mlp_v2.
Böylece v1 ve v2 aynı panelde yan yana kıyaslanır. Konsolda ve reports/model_metrics_v2.csv içinde
birleşik (tüm varlıklar toplamı) confusion matrix de gösterilir.

YÖNTEM (v1'den farkları)
  * Tüm varlıklar tek modelde (havuzlu), özellikler oynaklığa bölünmüş (dataset_v2.py).
  * Walk-forward bloklar TAKVİME göre: ilk ~3 yıl eğitim, sonra ~6 aylık test blokları; eğitim testten
    EMBARGO_DAYS takvim günü önce biter (etiket t+1'e bağlı olduğu için sınır sızıntısı olmasın).
  * Eşik eğitim penceresinin son %15'inde seçilir (models_v2.py); test dönemine hiç bakılmaz.
"""
from __future__ import annotations

import argparse
import logging
import sys
import warnings

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, roc_auc_score
from sqlalchemy import MetaData, Table
from sqlalchemy.exc import NoSuchTableError

from src.config import ROOT, get_engine
from src.dataset_v2 import FEATURES_V2, add_horizon_target, add_vol_target, load_pooled
from src.models_v2 import MODEL_NAMES_V2, fit_predict, keras_available, version_v2
from src.train import TARGET_COL, NAIVE_COL, compute_metrics, get_tickers, write_results

MIN_TRAIN_DAYS = 3 * 365       # ilk test bloğundan önce en az bu kadar takvim günü eğitim verisi
BLOCK_DAYS = 182               # ~6 aylık test bloğu
EMBARGO_DAYS = 5               # eğitim ile test arası boşluk (hafta sonu + tatil payı)
MIN_TRAIN_ROWS = 2000          # bir fold'da en az bu kadar eğitim satırı

log = logging.getLogger("train_v2")


def setup_logging() -> None:
    (ROOT / "logs").mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s | %(levelname)-7s | %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not root.handlers:
        for h in (logging.StreamHandler(sys.stdout),
                  logging.FileHandler(ROOT / "logs" / "train_v2.log", encoding="utf-8")):
            h.setFormatter(fmt)
            root.addHandler(h)


def calendar_folds(dates: pd.Series, min_train_days: int = MIN_TRAIN_DAYS, block_days: int = BLOCK_DAYS):
    """[(test_başlangıç, test_bitiş_hariç), ...] takvim bloklarını üretir."""
    d0, d1 = dates.min(), dates.max()
    start = d0 + pd.Timedelta(days=min_train_days)
    folds = []
    while start <= d1:
        end = start + pd.Timedelta(days=block_days)
        folds.append((start, end))
        start = end
    return folds


def walk_forward(data: pd.DataFrame, target: str, model: str, folds, embargo_days: int = EMBARGO_DAYS) -> pd.DataFrame:
    """Bir model ve hedef için örneklem dışı tahminler: ticker, trade_date, y_true, prob, pred, thr, epochs."""
    tcol, ncol = TARGET_COL[target], NAIVE_COL[target]
    d = data[data["label_gap_ok"]].dropna(subset=FEATURES_V2 + [tcol, ncol]).sort_values("trade_date")
    out = []
    for i, (ts, te) in enumerate(folds):
        tr = d[d["trade_date"] < ts - pd.Timedelta(days=embargo_days)]
        te_df = d[(d["trade_date"] >= ts) & (d["trade_date"] < te)]
        if len(tr) < MIN_TRAIN_ROWS or te_df.empty:
            continue
        X, y = tr[FEATURES_V2].to_numpy(float), tr[tcol].to_numpy(int)
        prob, thr, ep = fit_predict(model, target, X, y, te_df[FEATURES_V2].to_numpy(float))
        out.append(pd.DataFrame({"ticker": te_df["ticker"].to_numpy(), "trade_date": te_df["trade_date"].to_numpy(),
                                 "y_true": te_df[tcol].to_numpy(int), "prob": prob, "pred": (prob >= thr).astype(int),
                                 "thr": thr, "epochs": ep, "fold": i}))
        log.info("    %-7s %-8s fold %d (%s…): eğitim=%d test=%d eşik=%.3f%s", model, target, i, str(ts.date()),
                 len(tr), len(te_df), thr, f" epoch={ep}" if model == "mlp" else "")
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame()


def baselines(data: pd.DataFrame, target: str, folds, embargo_days: int = EMBARGO_DAYS) -> pd.DataFrame:
    """Varlık bazında 'majority' (eğitimdeki çoğunluk) ve 'naive' referansları, test noktaları için."""
    tcol, ncol = TARGET_COL[target], NAIVE_COL[target]
    d = data[data["label_gap_ok"]].dropna(subset=FEATURES_V2 + [tcol, ncol]).sort_values("trade_date")
    out = []
    for ts, te in folds:
        tr = d[d["trade_date"] < ts - pd.Timedelta(days=embargo_days)]
        te_df = d[(d["trade_date"] >= ts) & (d["trade_date"] < te)]
        if len(tr) < MIN_TRAIN_ROWS or te_df.empty:
            continue
        maj = tr.groupby("ticker")[tcol].mean()
        out.append(pd.DataFrame({"ticker": te_df["ticker"].to_numpy(), "trade_date": te_df["trade_date"].to_numpy(),
                                 "y_true": te_df[tcol].to_numpy(int),
                                 "maj": te_df["ticker"].map(maj).fillna(0.5).to_numpy(),
                                 "naive": te_df[ncol].to_numpy(float)}))
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame()


def per_asset_metrics(oof: pd.DataFrame, base: pd.DataFrame, target: str, model: str):
    """Varlık başına [(ticker, model_metrics satırı)] + (ticker -> oof DataFrame) sözlüğü."""
    rows, per = [], {}
    for tk, g in oof.groupby("ticker"):
        b = base[base["ticker"] == tk]
        b = b.merge(g[["trade_date"]], on="trade_date")
        maj_acc = float(((b["maj"] >= 0.5).astype(int) == b["y_true"]).mean())
        m = compute_metrics(g["y_true"].to_numpy(int), g["prob"].to_numpy(float), maj_acc, pred=g["pred"].to_numpy())
        m.update(target=target, model=model, test_start=g["trade_date"].min().date(), test_end=g["trade_date"].max().date())
        rows.append((tk, m))
        per[tk] = g[["trade_date", "y_true", "prob", "pred"]].reset_index(drop=True)
    return rows, per


def pooled_confusion(rows: list[dict]) -> dict:
    t = {k: sum(r[k] for r in rows) for k in ("tn", "fp", "fn", "tp")}
    n = sum(t.values())
    rec1 = t["tp"] / (t["tp"] + t["fn"]) if (t["tp"] + t["fn"]) else np.nan
    rec0 = t["tn"] / (t["tn"] + t["fp"]) if (t["tn"] + t["fp"]) else np.nan
    prec = t["tp"] / (t["tp"] + t["fp"]) if (t["tp"] + t["fp"]) else np.nan
    maj = sum(r["majority_accuracy"] * r["n_test"] for r in rows) / n
    acc = (t["tp"] + t["tn"]) / n
    return {**t, "n": n, "accuracy": acc, "balanced_accuracy": np.nanmean([rec0, rec1]), "recall_pos": rec1,
            "precision_pos": prec, "majority_accuracy": maj, "lift": acc - maj}


def run(only: list[str] | None = None, targets: list[str] | None = None, models: list[str] | None = None,
        use_db: bool = True, min_train_days: int = MIN_TRAIN_DAYS, block_days: int = BLOCK_DAYS, horizon: int = 1, vol: bool = False) -> int:
    warnings.filterwarnings("ignore")
    engine = get_engine()
    targets = targets or ["up", "breakout"]
    models = models or list(MODEL_NAMES_V2)
    embargo = EMBARGO_DAYS
    vfn = version_v2
    if vol:                                           # volatilite seviyesi (5 gün): '_vol' sürüm adı
        horizon = max(horizon, 5)
        targets = ["up"]
        embargo = 12
        vfn = lambda m: f"{m}_vol"                    # noqa: E731
    elif horizon > 1:                                 # haftalık mod: yalnızca yön hedefi, '_h5' sürüm adı, daha uzun embargo
        targets = ["up"]
        embargo = 12                                  # 5 işlem günü + hafta sonu/tatil payı: eğitim ve test etiketleri çakışmasın
        vfn = lambda m: f"{m}_h{horizon}"             # noqa: E731
    if "mlp" in models and not keras_available():
        log.warning("Keras/TensorFlow kurulu değil: 'mlp' atlandı. Kurulum: pip install tensorflow keras")
        models = [m for m in models if m != "mlp"]
    tables = None
    if use_db:
        meta = MetaData()
        try:
            tables = (Table("model_metrics", meta, autoload_with=engine), Table("predictions", meta, autoload_with=engine))
        except NoSuchTableError:
            raise SystemExit("model_metrics tablosu yok. Önce: python scripts/apply_sql.py sql/04_model_metrics.sql")
    data = load_pooled(engine)
    if vol:
        data = add_vol_target(data, horizon)
    elif horizon > 1:
        data = add_horizon_target(data, horizon)
    if only:
        keep = set(get_tickers(engine, None)) & set(only)
        data = data[data["ticker"].isin(keep)]
    log.info("Havuzlu veri: %d satır, %d varlık, %d özellik, hedefler=%s, modeller=%s", len(data),
             data["ticker"].nunique(), len(FEATURES_V2), targets, models)
    folds = calendar_folds(data["trade_date"], min_train_days, block_days)
    log.info("Walk-forward: %d test bloğu (ilk test başlangıcı %s)", len(folds), folds[0][0].date() if folds else "-")
    if not folds:
        log.error("Yeterli geçmiş yok.")
        return 1

    summary, all_rows = [], []
    results: dict[str, dict] = {}                     # ticker -> {"rows": [...], "oof": {...}}
    for target in targets:
        base = baselines(data, target, folds, embargo)
        if base.empty:
            log.warning("%s: eğitim satırı yetersiz, atlandı", target)
            continue
        for model in models + (["naive"] if horizon > 1 else []):       # haftalık/oynaklıkta basit referans da yazılır (naive_h5 / naive_vol)
            log.info("== %s / %s ==", target, model)
            if model == "naive":
                oof = pd.DataFrame({"ticker": base["ticker"], "trade_date": base["trade_date"], "y_true": base["y_true"],
                                    "prob": base["naive"], "pred": (base["naive"] >= 0.5).astype(int), "fold": 0, "epochs": 0})
            else:
                oof = walk_forward(data, target, model, folds, embargo)
            if oof.empty:
                continue
            rows, per = per_asset_metrics(oof, base, target, model)      # rows: [(ticker, metrik_sözlüğü)]
            for tk, g in per.items():
                r = results.setdefault(tk, {"rows": [], "oof": {}})
                r["oof"][(model, target)] = g
            for tk, r in rows:
                results[tk]["rows"].append(r)
                all_rows.append({"ticker": tk, **r})
            pc = pooled_confusion([r for _, r in rows])
            two = oof["y_true"].nunique() == 2
            summary.append({"hedef": target, "model": vfn(model), **pc,
                            "base_rate": float(oof["y_true"].mean()),
                            "roc_auc": float(roc_auc_score(oof["y_true"], oof["prob"])) if two else np.nan,
                            "pr_auc": float(average_precision_score(oof["y_true"], oof["prob"])) if two else np.nan,
                            "ort_epoch": float(oof.groupby("fold")["epochs"].first().mean()) if model == "mlp" else np.nan})
    if use_db:
        for tk, r in results.items():
            write_results(engine, tables, tk, r["rows"], r["oof"], list({m for (m, _t) in r["oof"]}), version_fn=vfn)
        log.info("Veritabanına yazıldı: %d varlık (model_metrics + predictions, %s).", len(results), "*_vol" if vol else "haftalık *_h%d" % horizon if horizon > 1 else "*_v2")

    if all_rows:
        out = ROOT / "reports"
        out.mkdir(exist_ok=True)
        pd.DataFrame(all_rows).to_csv(out / ("model_metrics_vol.csv" if vol else "model_metrics_h%d.csv" % horizon if horizon > 1 else "model_metrics_v2.csv"), index=False, encoding="utf-8")
        s = pd.DataFrame(summary)
        s.to_csv(out / ("model_ozeti_vol.csv" if vol else "model_ozeti_h%d.csv" % horizon if horizon > 1 else "model_ozeti_v2.csv"), index=False, encoding="utf-8")
        show_summary(s)
    return 0


def show_summary(s: pd.DataFrame) -> None:
    log.info("")
    log.info("=== BİRLEŞİK SONUÇ (tüm varlıklar toplamı, örneklem dışı) ===")
    for target, title in (("up", "YÖN (yarın yükselir mi?)"), ("breakout", "BÜYÜK HAREKET (kırılma)")):
        t = s[s["hedef"] == target]
        if t.empty:
            continue
        log.info("")
        log.info("--- %s ---", title)
        log.info("%-10s %7s %8s %8s %9s %7s %7s %7s %7s | %6s %6s %6s %6s", "model", "doğruluk", "dengeli", "baseline",
                 "fark", "recall+", "prec+", "ROC-AUC", "PR-AUC", "TN", "FP", "FN", "TP")
        for r in t.itertuples():
            log.info("%-10s %8.3f %8.3f %8.3f %+9.3f %7.3f %7.3f %7.3f %7.3f | %6d %6d %6d %6d", r.model, r.accuracy,
                     r.balanced_accuracy, r.majority_accuracy, r.lift, r.recall_pos,
                     r.precision_pos if r.precision_pos == r.precision_pos else 0, r.roc_auc, r.pr_auc,
                     r.tn, r.fp, r.fn, r.tp)
        log.info("  pozitif sınıf oranı (rastgele tahminin PR-AUC'si): %.3f", t["base_rate"].iloc[0])
    log.info("")
    log.info("Not: 'dengeli' = iki sınıfın ortalama yakalama oranı (0.5 = yazı-tura). Baseline'ı geçmek (fark > 0) yön için "
             "zordur; asıl iyileşme confusion matrix'in tek sütuna çökmemesi ve dengeli doğruluğun 0.5'in üstünde olmasıdır.")


def main() -> None:
    p = argparse.ArgumentParser(description="model v2: havuzlu walk-forward")
    p.add_argument("--tickers", nargs="+")
    p.add_argument("--targets", nargs="+", choices=list(TARGET_COL))
    p.add_argument("--models", nargs="+", choices=MODEL_NAMES_V2)
    p.add_argument("--no-db", action="store_true")
    p.add_argument("--min-train-days", type=int, default=MIN_TRAIN_DAYS)
    p.add_argument("--block-days", type=int, default=BLOCK_DAYS)
    p.add_argument("--horizon", type=int, default=1, help="1 = ertesi gün (varsayılan); 5 = önümüzdeki 5 işlem günü (haftalık yön)")
    p.add_argument("--vol", action="store_true", help="volatilite SEVİYESİ hedefi (önümüzdeki 5 gün, varlığın kendi geçmişinin üst üçte biri): *_vol")
    a = p.parse_args()
    setup_logging()
    sys.exit(run(a.tickers, a.targets, a.models, not a.no_db, a.min_train_days, a.block_days, a.horizon, a.vol))


if __name__ == "__main__":
    main()
