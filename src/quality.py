"""Faz 3 - Veri kalitesi: raw_prices -> prices_daily (temizlenmiş katman).

Kullanım (proje klasöründe, sanal ortam aktifken):
    python -m src.quality                           # tüm aktif varlıklar
    python -m src.quality --tickers THYAO.IS GC=F   # sadece bunlar

Her varlığın tüm ham geçmişi kurallardan geçirilir. Üç ciddiyet düzeyi vardır:
  reject  : satır ELENİR, prices_daily'ye girmez (data_quality_issues'a yazılır)
  warning : satır KALIR ama şüpheli diye işaretlenir (insan incelemesi için)
  error   : pipeline BAŞARISIZ sayılır (çıkış kodu 1); Airflow bunu görünce sonraki görevleri çalıştırmaz

Raw katmana hiç dokunulmaz: neyi neden elediğimizi her zaman geriye dönüp görebiliriz.

Idempotent: her çalışmada varlığın temiz verisi tek transaction içinde silinip yeniden yazılır
("replace" deseni). Bu ölçekte (varlık başına ~3 bin satır) ucuzdur ve eski/bayat satır kalma riskini
ortadan kaldırır. Veri büyürse incremental pencereye geçilir.
"""
from __future__ import annotations

import argparse
import logging
import sys
import warnings
from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import MetaData, Table, text

from src.config import ROOT, get_engine

# ------------------------------------------------------------------ eşikler (tek yerde)
MAX_REJECT_RATIO = 0.05      # bir varlığın %5'inden fazlası elenirse kaynakta sistematik sorun vardır
JUMP_THRESHOLD = 0.20        # günlük |log getiri| > 0.20 (~%22) -> uyarı (silinmez: gerçek olabilir)
MAX_GAP_DAYS = 10            # iki işlem günü arası bundan uzunsa uyarı (en uzun bayram tatili ~9 gün)
MAX_GAP_DAYS_BY_TYPE = {"crypto": 1}     # kripto her gün işlem görür: tek bir eksik gün bile (fark=2) şüpheli
STALE_DAYS_DEFAULT = 5       # son veri bugünden bu kadar günden eskiyse "bayat veri" hatası
STALE_DAYS_BY_TYPE = {"crypto": 2}
MIN_ROWS = 250               # ~1 yıllık işlem günü; altı uyarı
CHUNK_SIZE = 2000

NUMERIC_COLS = ["open", "high", "low", "close", "adj_close", "volume"]
log = logging.getLogger("quality")


def setup_logging() -> None:
    (ROOT / "logs").mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s | %(levelname)-7s | %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not root.handlers:
        for h in (logging.StreamHandler(sys.stdout),
                  logging.FileHandler(ROOT / "logs" / "quality.log", encoding="utf-8")):
            h.setFormatter(fmt)
            root.addHandler(h)


# ------------------------------------------------------------------------------ KURALLAR
def make_issue(ticker, trade_date, rule, severity, detail):
    return {"ticker": ticker, "trade_date": trade_date, "rule": rule,
            "severity": severity, "detail": detail}


def expected_last_day(asset_type: str, today: date) -> date:
    """Bugün çalıştırılınca verisi TAMAMLANMIŞ olması beklenen son gün.

    Bugünün barı henüz tamamlanmadığı için dünden geriye bakılır. Kripto her gün işlem görür;
    diğerleri (borsa, döviz, emtia) hafta sonu kapalıdır. Resmi tatiller bilinmediği için tatil
    sonrası bu kural yanlış alarm (warning) verebilir; hata düzeyinde değildir.
    """
    d = today - timedelta(days=1)
    if asset_type != "crypto":
        while d.weekday() >= 5:     # Cumartesi/Pazar
            d -= timedelta(days=1)
    return d


def check_ticker(raw: pd.DataFrame, ticker: str, asset_type: str, today: date):
    """Bir varlığın ham satırlarını kurallardan geçirir. DB'ye dokunmaz (saf fonksiyon, test edilebilir).

    Döner: (temiz_df, sorun_listesi)
    """
    df = raw.copy()
    for c in NUMERIC_COLS:   # sütun tamamen boşsa object olabilir; sayıya zorla
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.sort_values("trade_date").reset_index(drop=True)
    issues: list[dict] = []

    # ---- satır bazlı kurallar (reject) ----
    bad_price = (df["close"].isna() | df["adj_close"].isna()
                 | (df["close"] <= 0) | (df["adj_close"] <= 0))
    bad_hl = df["high"].notna() & df["low"].notna() & (df["high"] < df["low"])
    flat = (df["open"] == df["high"]) & (df["high"] == df["low"]) & (df["low"] == df["close"])
    no_volume = df["volume"].fillna(0) == 0
    # Yahoo, Borsa İstanbul hisseleri için tatil günlerine de "fiyat değişmedi, hacim 0" satırı uyduruyor.
    # Kural SADECE hisse senedine uygulanır: döviz/endeks/vadelide hacim 0 normaldir.
    # Hacme bakıyoruz, endeks takvimine değil: endeks verisi 25 Aralık gibi gerçek işlem günlerini atlıyor.
    fake_day = no_volume if asset_type == "equity" else pd.Series(False, index=df.index)
    # Henüz tamamlanmamış gün: bugünün (ve sonrasının) barı eksiktir (örn. gece 03:35'te BTC ve döviz için
    # günün ilk 35 dakikası). Yarım bar özellikleri ve tahmini bozar; ertesi gün tam hâliyle gelip üzerine yazılır.
    incomplete = pd.to_datetime(df["trade_date"]) >= pd.Timestamp(today)

    reason = pd.Series([None] * len(df), index=df.index, dtype=object)
    for rule, mask in (("incomplete_bar", incomplete),
                       ("invalid_price", bad_price),
                       ("high_below_low", bad_hl),
                       ("non_trading_day", fake_day)):
        reason = reason.where(reason.notna() | ~mask, rule)    # ilk eşleşen kural kazanır

    for i in df.index[reason.notna()]:
        r = df.loc[i]
        shape = "O=H=L=C" if bool(flat[i]) else "OHLC farklı"
        issues.append(make_issue(ticker, r["trade_date"], reason[i], "reject",
                                 f"close={r['close']}, volume={r['volume']}, {shape}"))

    clean = df[reason.isna()].reset_index(drop=True)

    # ---- seri bazlı kurallar (warning) ----
    if len(clean) > 1:
        lr = np.log(clean["adj_close"] / clean["adj_close"].shift(1))
        for i in clean.index[lr.abs() > JUMP_THRESHOLD]:
            issues.append(make_issue(ticker, clean.at[i, "trade_date"], "price_jump", "warning",
                                     f"günlük log getiri {lr[i]:+.3f} (gerçek olay mı veri hatası mı incele)"))

        gaps = pd.to_datetime(clean["trade_date"]).diff().dt.days
        limit = MAX_GAP_DAYS_BY_TYPE.get(asset_type, MAX_GAP_DAYS)
        for i in clean.index[gaps > limit]:
            issues.append(make_issue(ticker, clean.at[i, "trade_date"], "date_gap", "warning",
                                     f"{clean.at[i - 1, 'trade_date']} -> {clean.at[i, 'trade_date']}: "
                                     f"{int(gaps[i])} gün boşluk"))

    # ---- varlık bazlı kurallar (error / warning) ----
    n_raw, n_rej = len(df), int(reason.notna().sum())
    if n_raw and n_rej / n_raw > MAX_REJECT_RATIO:
        issues.append(make_issue(ticker, None, "reject_ratio", "error",
                                 f"{n_rej}/{n_raw} satır elendi (%{100 * n_rej / n_raw:.1f} > "
                                 f"%{100 * MAX_REJECT_RATIO:.0f}): kaynakta sistematik sorun olabilir"))
    if clean.empty:
        issues.append(make_issue(ticker, None, "no_clean_rows", "error", "temiz satır yok"))
    else:
        last = clean["trade_date"].max()
        age = (today - last).days
        stale_limit = STALE_DAYS_BY_TYPE.get(asset_type, STALE_DAYS_DEFAULT)
        expected = expected_last_day(asset_type, today)
        if age > stale_limit:
            issues.append(make_issue(ticker, last, "stale_data", "error",
                                     f"son veri {last}, {age} gün önce (limit {stale_limit})"))
        elif last < expected:
            issues.append(make_issue(ticker, last, "late_data", "warning",
                                     f"beklenen son gün {expected}, son veri {last} "
                                     f"(kaynak gecikmiş veya resmi tatil olabilir)"))
        if len(clean) < MIN_ROWS:
            issues.append(make_issue(ticker, None, "short_history", "warning",
                                     f"yalnızca {len(clean)} temiz satır (< {MIN_ROWS})"))
    return clean, issues


# ------------------------------------------------------------------------------ VERİTABANI
def to_records(clean: pd.DataFrame, ticker: str) -> list[dict]:
    out = clean[["trade_date", "open", "high", "low", "close", "adj_close", "volume"]].copy()
    out["volume"] = out["volume"].round().astype("Int64")
    out.insert(0, "ticker", ticker)
    return out.astype(object).where(out.notna(), None).to_dict(orient="records")


def insert_chunks(conn, table: Table, records: list[dict]) -> None:
    for i in range(0, len(records), CHUNK_SIZE):
        conn.execute(table.insert().values(records[i:i + CHUNK_SIZE]))


def process_ticker(engine, ticker: str, asset_type: str, today: date, tables) -> dict:
    prices_t, issues_t = tables
    with engine.begin() as conn:     # tek transaction: ya hepsi uygulanır ya hiçbiri
        raw = pd.read_sql(
            text("SELECT trade_date, open, high, low, close, adj_close, volume "
                 "FROM raw_prices WHERE ticker = :t ORDER BY trade_date"),
            conn, params={"t": ticker})
        clean, issues = check_ticker(raw, ticker, asset_type, today)

        conn.execute(text("DELETE FROM prices_daily WHERE ticker = :t"), {"t": ticker})
        insert_chunks(conn, prices_t, to_records(clean, ticker))
        conn.execute(text("DELETE FROM data_quality_issues WHERE ticker = :t"), {"t": ticker})
        if issues:
            insert_chunks(conn, issues_t, issues)

    sev = pd.Series([i["severity"] for i in issues], dtype=object).value_counts()
    return {"ticker": ticker, "raw": len(raw), "clean": len(clean),
            "reject": int(sev.get("reject", 0)), "warning": int(sev.get("warning", 0)),
            "error": int(sev.get("error", 0)),
            "last": clean["trade_date"].max() if len(clean) else None}


def log_start(engine, ticker: str) -> int:
    with engine.begin() as conn:
        return conn.execute(
            text("INSERT INTO etl_run_log (job_name, ticker, status) "
                 "VALUES ('quality', :t, 'running') RETURNING run_id"), {"t": ticker}).scalar()


def log_finish(engine, run_id: int, status: str, rows: int | None, message: str | None) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE etl_run_log SET finished_at = now(), status = :s, "
                 "rows_written = :r, message = :m WHERE run_id = :id"),
            {"s": status, "r": rows, "m": message, "id": run_id})


def get_assets(engine, only: list[str] | None) -> list[tuple[str, str]]:
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT ticker, asset_type FROM assets WHERE is_active ORDER BY ticker")).all()
    assets = [(r[0], r[1]) for r in rows]
    if not only:
        return assets
    unknown = set(only) - {t for t, _ in assets}
    if unknown:
        raise SystemExit(f"assets tablosunda aktif olmayan/bilinmeyen ticker: {sorted(unknown)}")
    return [(t, a) for t, a in assets if t in only]


# ------------------------------------------------------------------------------ ANA AKIŞ
def run(only: list[str] | None = None, today: date | None = None) -> int:
    warnings.filterwarnings("ignore", message=".*inplace.*")
    engine = get_engine()
    today = today or date.today()
    meta = MetaData()
    tables = (Table("prices_daily", meta, autoload_with=engine),
              Table("data_quality_issues", meta, autoload_with=engine))
    assets = get_assets(engine, only)
    log.info("Başlıyor: %d varlık, bugün=%s", len(assets), today)

    results, failed = [], []
    for ticker, asset_type in assets:
        run_id = log_start(engine, ticker)
        try:
            res = process_ticker(engine, ticker, asset_type, today, tables)
            results.append(res)
            msg = f"elenen={res['reject']} uyarı={res['warning']} hata={res['error']}"
            log_finish(engine, run_id, "failed" if res["error"] else "success", res["clean"], msg)
        except Exception as exc:  # noqa: BLE001
            log.error("%s: HATA: %s", ticker, exc)
            log_finish(engine, run_id, "failed", None, str(exc)[:500])
            failed.append(ticker)

    log.info("%-10s %6s %6s %7s %6s %5s  %s", "varlık", "ham", "temiz", "elenen", "uyarı", "hata", "son tarih")
    for r in results:
        log.info("%-10s %6d %6d %7d %6d %5d  %s", r["ticker"], r["raw"], r["clean"],
                 r["reject"], r["warning"], r["error"], r["last"])
    n_err = sum(r["error"] for r in results)
    log.info("Bitti: %d varlık işlendi, %d hata düzeyinde sorun, işlenemeyen: %s",
             len(results), n_err, failed or "yok")
    if n_err:
        log.error("Hata düzeyindeki sorunlar için: SELECT * FROM data_quality_issues WHERE severity = 'error';")
    return 1 if (failed or n_err) else 0


def main() -> None:
    p = argparse.ArgumentParser(description="raw_prices -> prices_daily (kalite kontrolleri)")
    p.add_argument("--tickers", nargs="+", help="sadece bu varlıkları işle")
    args = p.parse_args()
    setup_logging()
    sys.exit(run(args.tickers))


if __name__ == "__main__":
    main()
