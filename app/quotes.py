"""Tahminden BAĞIMSIZ anlık piyasa izleme: Yahoo'dan gün içi (5 dakikalık) fiyatlar. Veritabanına YAZMAZ.

Yahoo verisi bazı borsalarda (ör. BIST) ~15 dk gecikmelidir; piyasa kapalıyken son işlemin fiyatı görünür. Bu tablo bilgi içindir:
modeller yalnızca günlük kapanış verisiyle çalışır, burası onların girdisi DEĞİLDİR. Sonuç 30 sn bellekte tutulur; kaç kişi
bakarsa baksın Yahoo'ya en fazla 30 sn'de bir istek gider.
"""
from __future__ import annotations

import logging
import time

import pandas as pd

import db
from chat_tools import _clean

log = logging.getLogger("quotes")
TTL = 30
_cache: dict = {"t": 0.0, "data": None}


# Yahoo'dan sırayla denenen (dönem, aralık) çiftleri: ince taneli veri gelmezse kaba taneliye düşülür.
ATTEMPTS = [("2d", "5m"), ("5d", "60m"), ("5d", "1d")]


_good: dict[str, pd.Series] = {}     # varlık -> en son başarıyla alınan seri (Yahoo aralıklı reddederse satır boşalmasın)


def _one(tk: str) -> pd.Series:
    import yfinance as yf              # ağır paket: yalnızca gerektiğinde
    for attempt in range(2):           # Yahoo aralıklı reddedebilir: kısa beklemeyle bir kez daha dene
        s = _try(yf, tk)
        if not s.empty:
            _good[tk] = s
            return s
        time.sleep(1.0)
    return _good.get(tk, pd.Series(dtype=float))


def _try(yf, tk: str) -> pd.Series:
    for period, interval in ATTEMPTS:
        try:
            h = yf.Ticker(tk).history(period=period, interval=interval, auto_adjust=False)
            s = h["Close"].dropna() if not h.empty and "Close" in h else pd.Series(dtype=float)
        except Exception as exc:  # noqa: BLE001 - bu deneme olmadı, sıradakine geç
            log.info("%s %s/%s: %s", tk, period, interval, type(exc).__name__)
            continue
        if not s.empty:
            return s
    return pd.Series(dtype=float)


def _fetch(tickers: list[str]) -> dict[str, pd.Series]:
    """Her varlık için Close serisi. Az paralel (Yahoo'yu zorlamamak için), toplu indirme kullanılmaz."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=2) as ex:
        return dict(zip(tickers, ex.map(_one, tickers)))


def build(raw: dict[str, pd.Series], last_close: dict[str, float], names: dict[str, str],
          last_date: dict[str, str] | None = None) -> list[dict]:
    """Saf fonksiyon (test edilebilir). raw: varlık -> Close serisi (zaman indeksli)."""
    rows = []
    for tk, name in names.items():
        s = raw.get(tk)
        if s is None or s.empty:
            lc0 = last_close.get(tk)       # Yahoo vermedi: veritabanındaki son günlük kapanışı göster (canlı değil, ama boş da değil)
            rows.append({"ticker": tk, "ad": name, "fiyat": lc0, "saat_degisim": None, "kapanis_degisim": None,
                         "zaman": (last_date or {}).get(tk),
                         "durum": "Son kapanış (veritabanı)" if lc0 else "Veri yok"})
            continue
        last, ts = float(s.iloc[-1]), s.index[-1]
        fine = len(s) > 2 and s.index.to_series().diff().median() <= pd.Timedelta(minutes=70)    # saatlik/dakikalık veri mi?
        ago = s[s.index <= ts - pd.Timedelta(hours=1)] if fine else s.iloc[:0]
        hour = (last / float(ago.iloc[-1]) - 1) if len(ago) else None
        lc = last_close.get(tk)
        tsu = ts.tz_convert("UTC") if ts.tzinfo else ts.tz_localize("UTC")
        age = (pd.Timestamp.now(tz="UTC") - tsu).total_seconds() / 60
        rows.append({"ticker": tk, "ad": name, "fiyat": last, "saat_degisim": hour,
                     "kapanis_degisim": (last / lc - 1) if lc else None, "zaman": ts.isoformat(),
                     "durum": "Canlı" if age <= 30 else "Piyasa kapalı / bekliyor" if fine else "Günlük veri (gün içi gelmedi)"})
    return rows


def snapshot() -> dict:
    now = time.time()
    if _cache["data"] is not None and now - _cache["t"] < TTL:
        return {**_cache["data"], "onbellek": True}
    a = db.query("SELECT ticker, name FROM assets WHERE is_active ORDER BY name")
    names = dict(zip(a["ticker"], a["name"]))
    lc = db.query("SELECT DISTINCT ON (ticker) ticker, adj_close, trade_date FROM prices_daily ORDER BY ticker, trade_date DESC")
    last_close = dict(zip(lc["ticker"], lc["adj_close"].astype(float)))
    last_date = dict(zip(lc["ticker"], lc["trade_date"].astype(str)))
    try:
        raw = _fetch(list(names))
        data = {"satirlar": _clean(build(raw, last_close, names, last_date)), "alinma": pd.Timestamp.now(tz="UTC").isoformat()}
    except Exception as exc:  # noqa: BLE001 - Yahoo'ya ulaşılamadı: varsa eski veriyi göster
        log.warning("quotes alinamadi: %s", type(exc).__name__)
        if _cache["data"] is not None:
            return {**_cache["data"], "onbellek": True, "uyari": "Yahoo'ya ulaşılamadı; en son alınan veri gösteriliyor."}
        raise
    _cache.update(t=now, data=data)
    return {**data, "onbellek": False}