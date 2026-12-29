"""Faz 9 - Haber başlıkları: yfinance haber akışından varlık başına son başlıkları çeker ve news_headlines tablosuna yazar.

Kullanım (proje klasöründe, sanal ortam aktifken):
    python -m src.news
    python -m src.news --tickers ^GSPC GC=F

Önkoşul: sql/07_news.sql uygulanmış olmalı.

NOT: Haberler modele girdi DEĞİLDİR. Sadece arayüz/sohbet için bağlamdır ("bugün dolarla ilgili neler yazılıyor").
Yahoo her varlık için haber vermeyebilir (özellikle bazı BIST hisseleri ve döviz): boş sonuç hata sayılmaz.
Haber metni güvenilmeyen dış içeriktir; sohbet katmanı bunu talimat değil VERİ olarak ele alır.
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import datetime, timezone

import yfinance as yf
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from src.config import ROOT, get_engine

MAX_RETRIES = 2
RETRY_WAIT_SECONDS = 3
MAX_ITEMS_PER_TICKER = 20

log = logging.getLogger("news")


def setup_logging() -> None:
    (ROOT / "logs").mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s | %(levelname)-7s | %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not root.handlers:
        for h in (logging.StreamHandler(sys.stdout),
                  logging.FileHandler(ROOT / "logs" / "news.log", encoding="utf-8")):
            h.setFormatter(fmt)
            root.addHandler(h)


def _parse_time(value) -> datetime | None:
    """Yeni biçimde ISO metni ('2026-12-03T14:05:00Z'), eski biçimde epoch saniye gelir."""
    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, tz=timezone.utc)
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, OSError, OverflowError):
        return None


def parse_item(item: dict) -> dict | None:
    """yfinance'in iki farklı haber biçimini ortak yapıya çevirir. Başlığı veya adresi olmayanı atar."""
    if not isinstance(item, dict):
        return None
    c = item.get("content")
    if isinstance(c, dict):                                       # yeni biçim
        link = ((c.get("canonicalUrl") or {}).get("url") or (c.get("clickThroughUrl") or {}).get("url"))
        title, summary = c.get("title"), c.get("summary")
        publisher = (c.get("provider") or {}).get("displayName")
        published = _parse_time(c.get("pubDate") or c.get("displayTime"))
    else:                                                          # eski biçim
        link, title, summary = item.get("link"), item.get("title"), item.get("summary")
        publisher = item.get("publisher")
        published = _parse_time(item.get("providerPublishTime"))
    if not title or not link:
        return None
    return {"link": str(link), "title": str(title).strip(), "summary": (str(summary).strip() if summary else None),
            "publisher": publisher, "published_at": published}


def fetch_news(ticker: str) -> list[dict]:
    """Bir varlığın son haberlerini çeker (geçici ağ hatalarında yeniden dener)."""
    last_exc: Exception | None = None
    for attempt in range(1, MAX_RETRIES + 2):
        try:
            raw = yf.Ticker(ticker).news or []
            items = [p for p in (parse_item(i) for i in raw) if p]
            return items[:MAX_ITEMS_PER_TICKER]
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            log.warning("%s: haber çekilemedi (deneme %d): %s", ticker, attempt, str(exc)[:120])
            time.sleep(RETRY_WAIT_SECONDS)
    raise RuntimeError(f"haber çekilemedi: {last_exc}")


UPSERT = text("""
    INSERT INTO news_headlines (ticker, link, published_at, title, summary, publisher)
    VALUES (:ticker, :link, :published_at, :title, :summary, :publisher)
    ON CONFLICT (ticker, link) DO NOTHING""")


def run(only: list[str] | None = None, fetch=fetch_news) -> int:
    """Çıkış kodu: tüm varlıklarda hata olduysa 1 (kısmi hata/boş sonuç normaldir)."""
    engine = get_engine()
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1 FROM news_headlines LIMIT 0"))
            tickers = [r[0] for r in conn.execute(text("SELECT ticker FROM assets WHERE is_active ORDER BY ticker"))]
    except ProgrammingError:
        raise SystemExit("news_headlines tablosu yok. Önce: python scripts/apply_sql.py sql/07_news.sql")
    if only:
        unknown = set(only) - set(tickers)
        if unknown:
            raise SystemExit(f"assets tablosunda aktif olmayan/bilinmeyen ticker: {sorted(unknown)}")
        tickers = [t for t in tickers if t in only]

    failed, total_new = [], 0
    for t in tickers:
        try:
            items = fetch(t)
            with engine.begin() as conn:
                res = conn.execute(UPSERT, [{"ticker": t, **i} for i in items]) if items else None
            new = res.rowcount if res is not None else 0
            total_new += max(new, 0)
            log.info("%s: %d başlık geldi, %d yeni", t, len(items), max(new, 0))
        except Exception as exc:  # noqa: BLE001
            log.error("%s: HATA: %s", t, exc)
            failed.append(t)
    log.info("Bitti: yeni başlık %d, hatalı varlık: %s", total_new, failed or "yok")
    return 1 if tickers and len(failed) == len(tickers) else 0


def main() -> None:
    p = argparse.ArgumentParser(description="haber başlıkları")
    p.add_argument("--tickers", nargs="+")
    args = p.parse_args()
    setup_logging()
    sys.exit(run(args.tickers))


if __name__ == "__main__":
    main()
