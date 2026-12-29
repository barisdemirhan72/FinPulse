"""Faz 2 - Ingestion: yfinance'tan fiyat verisini çekip raw_prices tablosuna yazar.

Kullanım (proje klasöründe, sanal ortam aktifken):
    python -m src.ingest --backfill                    # ilk kurulum: geçmiş yılların tamamı
    python -m src.ingest                               # günlük çalışma: sadece eksik günler
    python -m src.ingest --tickers THYAO.IS GC=F       # sadece belirli varlıklar
    python -m src.ingest --backfill --start 2018-01-01

Temel fikirler:
  * Idempotent: aynı komutu kaç kez çalıştırırsan çalıştır tabloda tekrarlı satır oluşmaz
    (PRIMARY KEY + INSERT ... ON CONFLICT DO UPDATE).
  * Incremental: her gün 10 yılı yeniden çekmek yerine tablodaki son tarihten itibaren çeker.
  * Hata izolasyonu: bir varlık hata verirse diğerleri devam eder, hata etl_run_log'a yazılır.
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
import warnings
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import yfinance as yf
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy import MetaData, Table

from src.config import ROOT, get_engine

DEFAULT_BACKFILL_START = "2015-01-01"
# Incremental çalışmada son günden kaç gün GERİ gidilsin?
# Neden: Yahoo bazen son günün verisini sonradan düzeltir (örn. seans içinde çekilmiş eksik kapanış).
# Upsert sayesinde üst üste binen günler zararsızdır, sadece güncellenir.
OVERLAP_DAYS = 5
MAX_RETRIES = 4
RETRY_WAIT_SECONDS = 5
# yfinance'ın varsayılan bağlantı zaman aşımı 10 sn; yavaş/dalgalı ağlarda yetmiyor.
REQUEST_TIMEOUT = 30
CHUNK_SIZE = 2000

log = logging.getLogger("ingest")


def setup_logging() -> None:
    # yfinance'ın pandas 3 ile verdiği zararsız "inplace deprecated" uyarılarını logdan çıkar.
    warnings.filterwarnings("ignore", message=".*inplace.*")
    (ROOT / "logs").mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s | %(levelname)-7s | %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not root.handlers:
        for h in (logging.StreamHandler(sys.stdout),
                  logging.FileHandler(ROOT / "logs" / "ingest.log", encoding="utf-8")):
            h.setFormatter(fmt)
            root.addHandler(h)


# ----------------------------------------------------------------------------- EXTRACT
def fetch_prices(ticker: str, start: str) -> pd.DataFrame:
    """yfinance'tan [start, bugün] aralığını çeker. Geçici sorunlarda yeniden dener (retry).

    Önemli: yfinance bağlantı zaman aşımında hata FIRLATMAZ, sadece mesaj yazıp BOŞ tablo döndürür.
    Bu yüzden hem istisnaları hem de boş yanıtı "başarısız deneme" sayıyoruz.
    Tüm denemeler boş dönerse boş tablo döner; kararı (hata mı, normal mi) çağıran verir.
    """
    last_exc: Exception | None = None
    saw_empty = False
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            # auto_adjust=False: 'Close' (ham) ve 'Adj Close' (düzeltilmiş) ayrı ayrı gelsin.
            df = yf.download(ticker, start=start, auto_adjust=False,
                             progress=False, threads=False, timeout=REQUEST_TIMEOUT)
            if df is not None and not df.empty:
                return df
            saw_empty = True
            log.warning("%s: deneme %d/%d boş yanıt (zaman aşımı veya geçici Yahoo sorunu olabilir)",
                        ticker, attempt, MAX_RETRIES)
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            log.warning("%s: deneme %d/%d başarısız: %s", ticker, attempt, MAX_RETRIES, exc)
        if attempt < MAX_RETRIES:
            time.sleep(RETRY_WAIT_SECONDS * attempt)  # bekleme süresi her denemede artar (backoff)
    if last_exc is not None and not saw_empty:
        raise RuntimeError(f"{ticker}: {MAX_RETRIES} denemeden sonra veri alınamadı") from last_exc
    return pd.DataFrame()


# --------------------------------------------------------------------------- TRANSFORM
def normalize(df: pd.DataFrame, ticker: str) -> pd.DataFrame:
    """yfinance çıktısını raw_prices tablosunun sütunlarına uyarlar.

    Bu aşamada veriyi 'temizlemiyoruz' (raw katmanı): sadece şekil ve isim düzeltiyoruz.
    """
    if df is None or df.empty:
        return pd.DataFrame()

    df = df.copy()
    # Yeni yfinance sürümleri tek varlıkta bile çok katmanlı sütun döndürür: ('Close', 'THYAO.IS').
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    df = df.rename(columns={
        "Open": "open", "High": "high", "Low": "low",
        "Close": "close", "Adj Close": "adj_close", "Volume": "volume",
    })
    if "adj_close" not in df.columns:      # bazı varlıklarda gelmeyebilir
        df["adj_close"] = df["close"]

    # İndeks = tarih. Saat dilimi bilgisini atıp sadece günün tarihini alıyoruz.
    idx = pd.to_datetime(df.index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    df["trade_date"] = idx.date
    df["ticker"] = ticker

    cols = ["ticker", "trade_date", "open", "high", "low", "close", "adj_close", "volume"]
    df = df[cols].drop_duplicates(subset=["ticker", "trade_date"], keep="last")

    # NaN -> None (PostgreSQL'de NULL olsun). Volume BIGINT olduğu için tam sayıya çeviriyoruz.
    df["volume"] = df["volume"].round().astype("Int64")
    return df.astype(object).where(df.notna(), None)


# ------------------------------------------------------------------------------- LOAD
def upsert_raw(engine, df: pd.DataFrame) -> int:
    """raw_prices'a yazar. Satır zaten varsa üzerine yazar (idempotency)."""
    if df.empty:
        return 0
    table = Table("raw_prices", MetaData(), autoload_with=engine)
    records = df.to_dict(orient="records")
    update_cols = ["open", "high", "low", "close", "adj_close", "volume"]

    with engine.begin() as conn:  # tek transaction: ya hepsi yazılır ya hiçbiri
        for i in range(0, len(records), CHUNK_SIZE):
            stmt = pg_insert(table).values(records[i:i + CHUNK_SIZE])
            stmt = stmt.on_conflict_do_update(
                index_elements=["ticker", "trade_date"],
                set_={c: stmt.excluded[c] for c in update_cols} | {"ingested_at": text("now()")},
            )
            conn.execute(stmt)
    return len(records)


# ----------------------------------------------------------------------------- HELPERS
def get_tickers(engine, only: list[str] | None) -> list[str]:
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT ticker FROM assets WHERE is_active ORDER BY ticker")).all()
    active = [r[0] for r in rows]
    if not only:
        return active
    unknown = set(only) - set(active)
    if unknown:
        raise SystemExit(f"assets tablosunda aktif olmayan/bilinmeyen ticker: {sorted(unknown)}")
    return only


def get_last_date(engine, ticker: str) -> date | None:
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT max(trade_date) FROM raw_prices WHERE ticker = :t"), {"t": ticker}
        ).scalar()


def decide_start(last: date | None, backfill: bool, backfill_start: str) -> str:
    if backfill or last is None:
        return backfill_start
    return (last - timedelta(days=OVERLAP_DAYS)).isoformat()


def log_start(engine, ticker: str) -> int:
    with engine.begin() as conn:
        return conn.execute(
            text("INSERT INTO etl_run_log (job_name, ticker, status) "
                 "VALUES ('ingest', :t, 'running') RETURNING run_id"), {"t": ticker}
        ).scalar()


def log_finish(engine, run_id: int, status: str, rows: int | None, message: str | None) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE etl_run_log SET finished_at = now(), status = :s, "
                 "rows_written = :r, message = :m WHERE run_id = :id"),
            {"s": status, "r": rows, "m": message, "id": run_id},
        )


# ------------------------------------------------------------------------------- MAIN
def ingest_ticker(engine, ticker: str, backfill: bool, backfill_start: str,
                  fetch=fetch_prices) -> int:
    last = get_last_date(engine, ticker)
    start = decide_start(last, backfill, backfill_start)
    log.info("%s: son kayıtlı tarih=%s, çekilecek başlangıç=%s", ticker, last, start)

    run_id = log_start(engine, ticker)
    try:
        df = normalize(fetch(ticker, start), ticker)
        if df.empty:
            # Incremental modda istek, son kayıtlı günden OVERLAP_DAYS gün öncesinden başlar.
            # Yani hafta sonu veya tatilde bile en azından son işlem günü geri döner.
            # Bu yüzden boş yanıt "yeni veri yok" değil, API/ağ sorunudur: hata say.
            raise RuntimeError("API tüm denemelerde boş veri döndürdü (ağ zaman aşımı veya Yahoo sorunu)")
        n = upsert_raw(engine, df)
        log.info("%s: %d satır yazıldı (%s -> %s)", ticker, n,
                 df["trade_date"].min(), df["trade_date"].max())
        log_finish(engine, run_id, "success", n, None)
        return n
    except Exception as exc:  # noqa: BLE001
        log.error("%s: HATA: %s", ticker, exc)
        log_finish(engine, run_id, "failed", None, str(exc)[:500])
        raise


def run(backfill: bool, backfill_start: str, only: list[str] | None, fetch=fetch_prices) -> int:
    engine = get_engine()
    tickers = get_tickers(engine, only)
    log.info("Başlıyor: %d varlık, mod=%s", len(tickers), "BACKFILL" if backfill else "INCREMENTAL")

    failed: list[str] = []
    total = 0
    for t in tickers:
        try:
            total += ingest_ticker(engine, t, backfill, backfill_start, fetch)
        except Exception:  # noqa: BLE001  (bir varlığın hatası diğerlerini durdurmasın)
            failed.append(t)

    log.info("Bitti: toplam %d satır yazıldı, başarısız: %s", total, failed or "yok")
    return 1 if failed else 0   # sıfırdan farklı çıkış kodu = zamanlayıcıya "hata oldu" der


def main() -> None:
    p = argparse.ArgumentParser(description="yfinance -> raw_prices")
    p.add_argument("--backfill", action="store_true", help="geçmişi baştan yükle")
    p.add_argument("--start", default=DEFAULT_BACKFILL_START, help="backfill başlangıç tarihi (YYYY-MM-DD)")
    p.add_argument("--tickers", nargs="+", help="sadece bu varlıkları çek")
    args = p.parse_args()
    setup_logging()
    sys.exit(run(args.backfill, args.start, args.tickers))


if __name__ == "__main__":
    main()
