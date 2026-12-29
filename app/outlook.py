"""Geçmişe bakarak 1 gün / 1 hafta / 1 ay "olası aralık" hesabı. Flask ve veritabanına bağlı DEĞİLDİR (saf pandas).

ÖNEMLİ: Bu bir makine öğrenmesi TAHMİNİ değildir. Soru şudur: "Bu varlık (veya portföy) son ~3 yılda, herhangi bir
başlangıç gününden sonraki 1/5/21 iş gününde ne kadar değişti?" Cevap bir ARALIKTIR (kötü / tipik / iyi senaryo).
Aralığın dışına çıkmak mümkündür; geçmiş geleceği garanti etmez. Portföy simülatörü ve sohbet aynı hesabı kullanır.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

HORIZONS = {"1 gün": 1, "1 hafta": 5, "1 ay": 21}     # iş günü sayısı
LOOKBACK = 756                                          # ~3 yıl (iş günü)
MIN_ROWS = 120                                          # bundan az gözlemle aralık hesaplanmaz


def to_weekday_grid(prices: pd.DataFrame | pd.Series) -> pd.DataFrame | pd.Series:
    """Tüm varlıkları aynı hafta içi takvimine oturtur (tatil/hafta sonu: son fiyat taşınır).
    Böylece 5 satır = 1 hafta, 21 satır ≈ 1 ay; kripto (7 gün) ile borsa (5 gün) aynı ölçüde karşılaştırılır."""
    p = prices.sort_index()
    p.index = pd.to_datetime(p.index)
    grid = pd.bdate_range(p.index.min(), p.index.max())
    return p[~p.index.duplicated(keep="last")].reindex(grid).ffill()


def window_returns(prices: pd.DataFrame | pd.Series, h: int) -> pd.DataFrame | pd.Series:
    """Her başlangıç günü için h iş günü sonraki basit getiri (p[t+h]/p[t] - 1); son LOOKBACK pencere."""
    r = (prices.shift(-h) / prices - 1).dropna(how="any")
    return r.tail(LOOKBACK)


def summarize(values: pd.Series) -> dict:
    v = values.to_numpy(dtype=float)
    q = np.quantile(v, [0.10, 0.50, 0.90])
    return {"kotu_senaryo": float(q[0]), "tipik": float(q[1]), "iyi_senaryo": float(q[2]),
            "en_kotu": float(v.min()), "en_iyi": float(v.max()),
            "yukselen_donem_orani": float((v > 0).mean()), "ornek_sayisi": int(len(v))}


def asset_outlook(prices: pd.Series) -> dict:
    """{ '1 gün': {...}, '1 hafta': {...}, '1 ay': {...} } ; yeterli veri yoksa ilgili ufuk None."""
    grid = to_weekday_grid(prices.dropna())
    out = {}
    for name, h in HORIZONS.items():
        r = window_returns(grid, h)
        out[name] = summarize(r) if len(r) >= MIN_ROWS - h else None
    return out


def portfolio_outlook(prices: pd.DataFrame, amounts: dict[str, float]) -> dict:
    """prices: sütun = ticker (kapanış, tarih indeksli). amounts: ticker -> yatırılan tutar.
    Al-tut portföyü: tutarlar başlangıçta sabit, yeniden dengeleme yok. Kâr/zarar tutar olarak döner."""
    cols = list(amounts)
    grid = to_weekday_grid(prices[cols].dropna(how="all"))
    grid = grid.dropna(how="any")                       # tüm varlıkların verisi olan günlerden başla
    if len(grid) < MIN_ROWS:
        raise ValueError("Seçilen varlıkların ortak geçmişi çok kısa; daha az/başka varlık dene.")
    total = float(sum(amounts.values()))
    w = pd.Series(amounts, dtype=float)[cols]
    out = {"toplam_tutar": total, "ufuklar": {}, "varliklar": {}}
    for name, h in HORIZONS.items():
        r = window_returns(grid, h)
        pl = (r * w).sum(axis=1)                         # tutar cinsinden kâr/zarar
        s = summarize(pl / total)
        s.update({k + "_tl": s[k] * total for k in ("kotu_senaryo", "tipik", "iyi_senaryo", "en_kotu", "en_iyi")})
        s["zarar_orani"] = float((pl < 0).mean())
        s["dagilim"] = [round(float(x), 2) for x in pl.iloc[:: max(1, len(pl) // 300)]]   # histogram için en çok ~300 nokta
        out["ufuklar"][name] = s
    for c in cols:
        out["varliklar"][c] = {}
        for name, h in HORIZONS.items():
            q = summarize(window_returns(grid[c], h))
            out["varliklar"][c][name] = {"kotu_tl": q["kotu_senaryo"] * amounts[c], "tipik_tl": q["tipik"] * amounts[c],
                                         "iyi_tl": q["iyi_senaryo"] * amounts[c], "yukselen_donem_orani": q["yukselen_donem_orani"]}
    tail = grid.tail(252)
    value = (tail / tail.iloc[0] * w).sum(axis=1)
    out["gecmis_deger"] = {"tarih": [d.strftime("%Y-%m-%d") for d in value.index], "deger": [round(float(x), 2) for x in value]}
    out["veri_araligi"] = [grid.index[0].strftime("%Y-%m-%d"), grid.index[-1].strftime("%Y-%m-%d")]
    return out
