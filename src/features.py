"""Faz 4 - Özellik mühendisliği: prices_daily (temiz) -> features_daily.

Kullanım (proje klasöründe, sanal ortam aktifken):
    python -m src.features                           # tüm aktif varlıklar
    python -m src.features --tickers THYAO.IS GC=F

Akış sırası: ingest -> quality -> features. Bu script sadece prices_daily'yi okur.

ÖNEMLİ - DATA LEAKAGE (gelecek bilgisi sızıntısı) kuralları:
  * Girdi özelliklerinin (FEATURE_COLS) t günündeki değeri SADECE t ve öncesindeki veriden hesaplanır.
    Kodda geleceğe bakan tek şey shift(-1) içeren hedef (TARGET_COLS) satırlarıdır.
  * Hedef sütunları model EĞİTİMİNDE etiket (y) olarak kullanılır, ASLA girdi (X) olarak kullanılmaz.
  * tests: özellikler, verinin sonu kesilip yeniden hesaplandığında değişmemelidir ("kesme testi").

Fiyat olarak adj_close kullanılır: temettü ve bölünmelerle düzeltilmiş seri. Böylece bedelsiz/temettü günü
sahte "çöküş" oluşmaz. ATR için high/low da aynı düzeltme oranıyla (adj_close/close) ölçeklenir,
yoksa düzeltilmiş kapanış ile düzeltilmemiş high/low karışırdı.

Idempotent: her çalışmada varlığın özellikleri tek transaction içinde silinip yeniden yazılır.
İlk günlerde yeterli geçmiş olmadığı için göstergeler NULL'dır (örn. sma_50 ilk 49 gün). Bu normaldir.
"""
from __future__ import annotations

import argparse
import logging
import sys

import numpy as np
import pandas as pd
from sqlalchemy import MetaData, Table, text

from src.config import ROOT, get_engine

# Periyotlar. Sütun adları (sma_20, rsi_14 ...) şemada sabit; periyodu değiştirirsen sütun adını da değiştir.
SMA_SHORT, SMA_LONG = 20, 50
EMA_FAST, EMA_SLOW, MACD_SIGNAL_N = 12, 26, 9
RSI_N = 14
ATR_N = 14
VOL_N = 20
BB_N, BB_K = 20, 2.0
# "Kırılma" tanımı: ertesi günün |log getirisi|, bugüne kadarki 20 günlük volatilitenin kaç katını aşıyor?
BREAKOUT_SIGMA = 2.0
CHUNK_SIZE = 2000

FEATURE_COLS = ["log_return_1d", "sma_20", "sma_50", "ema_12", "ema_26", "rsi_14",
                "macd", "macd_signal", "macd_hist", "vol_20", "atr_14",
                "bb_upper", "bb_lower", "bb_width"]
TARGET_COLS = ["target_up_1d", "target_breakout_1d"]

log = logging.getLogger("features")


def setup_logging() -> None:
    (ROOT / "logs").mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s | %(levelname)-7s | %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not root.handlers:
        for h in (logging.StreamHandler(sys.stdout),
                  logging.FileHandler(ROOT / "logs" / "features.log", encoding="utf-8")):
            h.setFormatter(fmt)
            root.addHandler(h)


# ------------------------------------------------------------------------------ HESAPLAMA
def wilder(series: pd.Series, n: int) -> pd.Series:
    """Wilder yumuşatması (RSI ve ATR'nin kullandığı): alpha = 1/n üstel ortalama.

    Ders kitaplarındaki yöntem ilk değeri SMA ile başlatır; burada ilk gözlemle başlıyoruz.
    Fark her adımda (1-1/n) çarpanıyla küçülür (n=14'te 100 gün sonra < %0.1), pratikte önemsizdir.
    """
    return series.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()


def compute_features(prices: pd.DataFrame) -> pd.DataFrame:
    """Bir varlığın fiyat tablosundan özellik ve hedef tablosu üretir. DB'ye dokunmaz (saf fonksiyon).

    prices sütunları: trade_date, open, high, low, close, adj_close
    """
    p = prices.sort_values("trade_date").reset_index(drop=True).copy()
    for c in ("open", "high", "low", "close", "adj_close"):
        p[c] = pd.to_numeric(p[c], errors="coerce")
    adj = p["adj_close"]
    f = pd.DataFrame({"trade_date": p["trade_date"]})

    # ---- getiri ----
    f["log_return_1d"] = np.log(adj / adj.shift(1))

    # ---- trend: hareketli ortalamalar ----
    f["sma_20"] = adj.rolling(SMA_SHORT, min_periods=SMA_SHORT).mean()
    f["sma_50"] = adj.rolling(SMA_LONG, min_periods=SMA_LONG).mean()
    f["ema_12"] = adj.ewm(span=EMA_FAST, adjust=False, min_periods=EMA_FAST).mean()
    f["ema_26"] = adj.ewm(span=EMA_SLOW, adjust=False, min_periods=EMA_SLOW).mean()

    # ---- MACD ----
    f["macd"] = f["ema_12"] - f["ema_26"]
    f["macd_signal"] = f["macd"].ewm(span=MACD_SIGNAL_N, adjust=False, min_periods=MACD_SIGNAL_N).mean()
    f["macd_hist"] = f["macd"] - f["macd_signal"]

    # ---- RSI (Wilder) ----
    delta = adj.diff()
    avg_gain = wilder(delta.clip(lower=0), RSI_N)
    avg_loss = wilder((-delta).clip(lower=0), RSI_N)
    rsi = 100 - 100 / (1 + avg_gain / avg_loss)
    # Hiç düşüş yoksa RS sonsuz olur: RSI 100 (hiç hareket de yoksa 50).
    rsi = rsi.where(avg_loss != 0, np.where(avg_gain > 0, 100.0, 50.0))
    f["rsi_14"] = rsi

    # ---- volatilite (günlük, yıllıklandırılmamış; yıllık için x sqrt(252)) ----
    f["vol_20"] = f["log_return_1d"].rolling(VOL_N, min_periods=VOL_N).std()

    # ---- ATR: düzeltilmiş high/low/close ile ----
    factor = adj / p["close"]
    h, l = p["high"] * factor, p["low"] * factor
    prev_c = adj.shift(1)
    true_range = pd.concat([h - l, (h - prev_c).abs(), (l - prev_c).abs()], axis=1).max(axis=1, skipna=False)
    f["atr_14"] = wilder(true_range, ATR_N)

    # ---- Bollinger (standart sapma: popülasyon, ddof=0) ----
    sd = adj.rolling(BB_N, min_periods=BB_N).std(ddof=0)
    f["bb_upper"] = f["sma_20"] + BB_K * sd
    f["bb_lower"] = f["sma_20"] - BB_K * sd
    f["bb_width"] = (f["bb_upper"] - f["bb_lower"]) / f["sma_20"]

    # ================= HEDEFLER: GELECEĞE BAKAR (shift(-1)), girdi olarak KULLANILMAZ =================
    next_ret = f["log_return_1d"].shift(-1)          # t+1 günü getirisi
    f["target_up_1d"] = np.where(next_ret.isna(), np.nan, (next_ret > 0).astype(float))
    ok = next_ret.notna() & f["vol_20"].notna() & (f["vol_20"] > 0)
    f["target_breakout_1d"] = np.where(ok, (next_ret.abs() > BREAKOUT_SIGMA * f["vol_20"]).astype(float), np.nan)

    f = f.replace([np.inf, -np.inf], np.nan)
    return f[["trade_date"] + FEATURE_COLS + TARGET_COLS]


# ------------------------------------------------------------------------------ VERİTABANI
def to_records(f: pd.DataFrame, ticker: str) -> list[dict]:
    out = f.copy()
    for c in TARGET_COLS:
        out[c] = out[c].astype("Int64")
    out.insert(0, "ticker", ticker)
    return out.astype(object).where(out.notna(), None).to_dict(orient="records")


def process_ticker(engine, ticker: str, table: Table) -> dict:
    with engine.begin() as conn:     # tek transaction: ya hepsi uygulanır ya hiçbiri
        prices = pd.read_sql(
            text("SELECT trade_date, open, high, low, close, adj_close "
                 "FROM prices_daily WHERE ticker = :t ORDER BY trade_date"),
            conn, params={"t": ticker})
        if prices.empty:
            raise ValueError("prices_daily'de satır yok (önce: python -m src.quality)")
        f = compute_features(prices)

        conn.execute(text("DELETE FROM features_daily WHERE ticker = :t"), {"t": ticker})
        records = to_records(f, ticker)
        for i in range(0, len(records), CHUNK_SIZE):
            conn.execute(table.insert().values(records[i:i + CHUNK_SIZE]))

    full = f[FEATURE_COLS].notna().all(axis=1)
    return {"ticker": ticker, "rows": len(f),
            "first_full": f.loc[full, "trade_date"].min() if full.any() else None,
            "up_rate": f["target_up_1d"].mean(),
            "breakout_rate": f["target_breakout_1d"].mean(),
            "last": f["trade_date"].max()}


def log_start(engine, ticker: str) -> int:
    with engine.begin() as conn:
        return conn.execute(
            text("INSERT INTO etl_run_log (job_name, ticker, status) "
                 "VALUES ('features', :t, 'running') RETURNING run_id"), {"t": ticker}).scalar()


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


# ------------------------------------------------------------------------------ ANA AKIŞ
def run(only: list[str] | None = None) -> int:
    engine = get_engine()
    table = Table("features_daily", MetaData(), autoload_with=engine)
    tickers = get_tickers(engine, only)
    log.info("Başlıyor: %d varlık", len(tickers))

    results, failed = [], []
    for t in tickers:
        run_id = log_start(engine, t)
        try:
            res = process_ticker(engine, t, table)
            results.append(res)
            log_finish(engine, run_id, "success", res["rows"], None)
        except Exception as exc:  # noqa: BLE001
            log.error("%s: HATA: %s", t, exc)
            log_finish(engine, run_id, "failed", None, str(exc)[:500])
            failed.append(t)

    log.info("%-10s %6s %12s %9s %9s  %s", "varlık", "satır", "ilk tam gün", "yükseliş", "kırılma", "son tarih")
    for r in results:
        log.info("%-10s %6d %12s %8.1f%% %8.1f%%  %s", r["ticker"], r["rows"], r["first_full"],
                 100 * r["up_rate"], 100 * r["breakout_rate"], r["last"])
    log.info("Bitti: %d varlık işlendi, işlenemeyen: %s", len(results), failed or "yok")
    return 1 if failed else 0


def main() -> None:
    p = argparse.ArgumentParser(description="prices_daily -> features_daily")
    p.add_argument("--tickers", nargs="+", help="sadece bu varlıkları işle")
    args = p.parse_args()
    setup_logging()
    sys.exit(run(args.tickers))


if __name__ == "__main__":
    main()
