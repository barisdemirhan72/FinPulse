"""Model v2'nin günlük canlı tahmini (havuzlu): logreg_v2, lgbm_v2, mlp_v2 -> live_predictions.

src.predict içinden çağrılır (python -m src.predict). Her gün, etiketi bilinen TÜM satırlarla (tüm varlıklar) her model ve
hedef için yeniden eğitilir (6 eğitim; birkaç dakika), sonra her varlığın en son günü için tahmin üretilir.
Eşik ve erken durdurma yalnızca eğitim verisinin son %15'inden gelir (models_v2.fit_predict).
Donma kuralı ve upsert predict.py'deki ile aynıdır (aynı tabloya yazılır).
"""
from __future__ import annotations

import logging
import pandas as pd

from src.dataset_v2 import FEATURES_V2, add_horizon_target, add_vol_target, load_pooled
from src.models_v2 import fit_predict, version_v2
from src.train import TARGET_COL

log = logging.getLogger("predict")
MIN_TRAIN_ROWS = 2000


def predict_pooled(data: pd.DataFrame, models: list[str]) -> dict[str, list[dict]]:
    """Saf fonksiyon (DB yok). data: dataset_v2.build_pooled çıktısı. Döner: ticker -> [model satırları]."""
    d_all = data.sort_values(["trade_date", "ticker"])
    last = d_all.groupby("ticker").tail(1)
    ok = last[FEATURES_V2].notna().all(axis=1)
    for _, r in last[~ok].iterrows():                      # sessizce atlama: hangi varlık ve hangi özellik eksik, açıkça yaz
        eksik = [c for c in FEATURES_V2 if pd.isna(r[c])]
        log.warning("v2: %s atlandı (veri günü %s), eksik özellikler: %s", r["ticker"], r["trade_date"], ", ".join(eksik[:6]))
    last = last[ok]
    if last.empty:
        raise ValueError("hiçbir varlıkta son gün için özellikler tam değil")
    out: dict[str, list[dict]] = {tk: [] for tk in last["ticker"]}
    probs = {m: {} for m in models}
    info: dict[str, tuple[int, object]] = {}
    for target in ("up", "breakout"):
        tcol = TARGET_COL[target]
        train = d_all[d_all["label_gap_ok"]].dropna(subset=FEATURES_V2 + [tcol])
        if len(train) < MIN_TRAIN_ROWS:
            raise ValueError(f"yetersiz havuzlu eğitim verisi ({target}): {len(train)} < {MIN_TRAIN_ROWS}")
        # savunma: tahmin edilen satırların hiçbiri eğitimde olmamalı (etiketleri henüz yok)
        key = set(zip(train["ticker"], train["trade_date"]))
        if any((t, d) in key for t, d in zip(last["ticker"], last["trade_date"])):
            raise AssertionError("tahmin satırı eğitim verisinde (sızıntı)")
        X, y = train[FEATURES_V2].to_numpy(float), train[tcol].to_numpy(int)
        info[target] = (len(train), train["trade_date"].max())
        for m in models:
            p, thr, ep = fit_predict(m, target, X, y, last[FEATURES_V2].to_numpy(float))
            probs[m][target] = (p, thr)
            log.info("  %s/%s: eğitim=%d eşik=%.3f%s", m, target, len(train), thr, f" epoch={ep}" if m == "mlp" else "")
    for i, (tk, td) in enumerate(zip(last["ticker"], last["trade_date"])):
        for m in models:
            (pu, tu), (pb, tb) = probs[m]["up"], probs[m]["breakout"]
            out[tk].append({"trade_date": td, "model_version": version_v2(m),
                            "prob_up": float(pu[i]), "pred_label": int(pu[i] >= tu),
                            "prob_breakout": float(pb[i]), "pred_breakout": int(pb[i] >= tb),
                            "train_rows": info["up"][0], "train_end": info["up"][1]})
    return out


# ------------------------------------------------------------------------------ OYNAKLIK (5 gün) ve HAFTALIK YÖN (5 gün)
KINDS = {"vol": ("vol", add_vol_target), "h5": ("h5", add_horizon_target)}


def _horizon_frame(data: pd.DataFrame, kind: str) -> pd.DataFrame:
    return KINDS[kind][1](data, 5)


def predict_horizon(data: pd.DataFrame, models: list[str], kind: str) -> dict[str, list[dict]]:
    """Saf fonksiyon. kind='vol': önümüzdeki 5 günün oynaklığı yüksek mi? kind='h5': 5 günlük getiri pozitif mi?
    Sonuç live_predictions'a prob_up/pred_label alanlarına yazılır; model_version = '<model>_vol' / '<model>_h5'.
    Ek olarak basit referans 'naive_<kind>' satırı yazılır (vol: 'bugünkü oynaklık yüksekse süreklidir')."""
    suffix = KINDS[kind][0]
    d_all = _horizon_frame(data, kind).sort_values(["trade_date", "ticker"])
    last = d_all.groupby("ticker").tail(1)
    last = last[last[FEATURES_V2].notna().all(axis=1) & last["naive_up"].notna()]
    if last.empty:
        raise ValueError(f"{kind}: hiçbir varlıkta son gün için özellikler tam değil")
    train = d_all[d_all["label_gap_ok"]].dropna(subset=FEATURES_V2 + ["target_up"])
    if len(train) < MIN_TRAIN_ROWS:
        raise ValueError(f"yetersiz havuzlu eğitim verisi ({kind}): {len(train)} < {MIN_TRAIN_ROWS}")
    key = set(zip(train["ticker"], train["trade_date"]))
    if any((t, d) in key for t, d in zip(last["ticker"], last["trade_date"])):
        raise AssertionError("tahmin satırı eğitim verisinde (sızıntı)")
    X, y = train[FEATURES_V2].to_numpy(float), train["target_up"].to_numpy(int)
    out: dict[str, list[dict]] = {tk: [] for tk in last["ticker"]}
    base_row = lambda td, v: {"trade_date": td, "prob_up": float(v), "pred_label": int(v), "prob_breakout": None,   # noqa: E731
                              "pred_breakout": None, "train_rows": len(train), "train_end": train["trade_date"].max()}
    for m in models:
        p, thr, ep = fit_predict(m, "up", X, y, last[FEATURES_V2].to_numpy(float))
        log.info("  %s/%s: eğitim=%d eşik=%.3f%s", m, kind, len(train), thr, f" epoch={ep}" if m == "mlp" else "")
        for i, (tk, td) in enumerate(zip(last["ticker"], last["trade_date"])):
            out[tk].append({**base_row(td, 0), "model_version": f"{m}_{suffix}", "prob_up": float(p[i]), "pred_label": int(p[i] >= thr)})
    for tk, td, nv in zip(last["ticker"], last["trade_date"], last["naive_up"]):
        out[tk].append({**base_row(td, nv), "model_version": f"naive_{suffix}"})
    return out


def horizon_actuals(data: pd.DataFrame, pending: pd.DataFrame) -> list[dict]:
    """pending: live_predictions'ın sonucu henüz boş '_vol'/'_h5' satırları (ticker, trade_date, model_version).
    Etiketi artık bilinenler için [{ticker, trade_date, model_version, v}] döner. Saf fonksiyon."""
    if pending.empty:
        return []
    out = []
    for kind, (suffix, _fn) in KINDS.items():
        part = pending[pending["model_version"].str.endswith("_" + suffix)]
        if part.empty:
            continue
        lab = _horizon_frame(data, kind)[["ticker", "trade_date", "target_up"]].dropna()
        lab["trade_date"] = pd.to_datetime(lab["trade_date"])
        m = part.assign(trade_date=pd.to_datetime(part["trade_date"])).merge(lab, on=["ticker", "trade_date"])
        out += [{"ticker": r.ticker, "trade_date": r.trade_date.date(), "model_version": r.model_version, "v": int(r.target_up)}
                for r in m.itertuples()]
    return out
