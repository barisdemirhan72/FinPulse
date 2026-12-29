"""OLAY ÇALIŞMASI: tespit ettiğimiz anomaliler gerçekten bir şeyin habercisi mi?

Soru: Bir varlıkta sert hareket / hacim patlaması görüldükten sonraki 5 işlem gününde oynaklık, o varlığın
olağan günlerine göre daha mı yüksek? (Bekleme gerektirmez: geçmiş veriyle hemen hesaplanır.)

Kullanım (proje klasöründe, .venv aktifken):
    python scripts/anomaly_study.py
Yalnızca OKUR. Sonuç: ekrana özet + reports/anomaly_study.csv

Yöntem
  * Her gün t için: once = t'den önceki 20 günün oynaklığı (karekök ortalama kare getiri); sonra = t+1..t+5 günlerinin oynaklığı.
  * oran = sonra / once. Anomali günlerinin oranı, anomali OLMAYAN günlerle (kontrol) kıyaslanır.
  * Kontrol grubunda, herhangi bir anomaliye 5 günden yakın günler çıkarılır (karışmasın).
  * Mann-Whitney testi: anomali oranları kontrolden büyük mü? (küçük p => fark tesadüf olmayabilir)
Not: Ardışık günlerdeki anomaliler birbirine benzer olabilir; p-değerleri biraz iyimser kalır.
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PRE, POST = 20, 5
TYPES = ("return_shock", "volume_spike")


def ratios(close: pd.Series) -> pd.DataFrame:
    """Tek varlık, tarih indeksli kapanış serisi -> her gün için once/sonra oynaklık ve oran."""
    r = np.log(close.astype(float)).diff()
    sq = r ** 2
    once = np.sqrt(sq.rolling(PRE).mean().shift(1))                       # t'den önceki PRE gün (t hariç)
    sonra = np.sqrt(sq[::-1].rolling(POST).mean()[::-1].shift(-1))        # t+1 .. t+POST
    out = pd.DataFrame({"once": once, "sonra": sonra})
    out["oran"] = out["sonra"] / out["once"]
    return out.replace([np.inf, -np.inf], np.nan).dropna()


def study(px: pd.DataFrame, an: pd.DataFrame) -> pd.DataFrame:
    """px: ticker, trade_date, close. an: ticker, trade_date, anomaly_type. Tür başına özet tablo."""
    from scipy.stats import mannwhitneyu
    px = px.copy(); px["trade_date"] = pd.to_datetime(px["trade_date"])
    an = an.copy(); an["trade_date"] = pd.to_datetime(an["trade_date"])
    ev, ctl = {t: [] for t in TYPES}, []
    for tk, g in px.groupby("ticker"):
        rt = ratios(g.sort_values("trade_date").set_index("trade_date")["close"])
        if rt.empty:
            continue
        a = an[an["ticker"] == tk]
        near = pd.Series(False, index=rt.index)
        for d in a["trade_date"]:
            near |= (rt.index >= d - pd.Timedelta(days=7)) & (rt.index <= d + pd.Timedelta(days=7))
        ctl.append(rt.loc[~near, "oran"])
        for t in TYPES:
            days = a.loc[a["anomaly_type"] == t, "trade_date"]
            ev[t].append(rt.loc[rt.index.isin(days), "oran"])
    control = pd.concat(ctl) if ctl else pd.Series(dtype=float)
    rows = []
    for t in TYPES:
        e = pd.concat(ev[t]) if ev[t] else pd.Series(dtype=float)
        if len(e) < 5 or control.empty:
            rows.append({"anomali_turu": t, "olay_sayisi": len(e)}); continue
        p = mannwhitneyu(e, control, alternative="greater").pvalue
        rows.append({"anomali_turu": t, "olay_sayisi": len(e), "olay_medyan_oran": e.median(), "kontrol_medyan_oran": control.median(),
                     "olay_oran>1_payi": (e > 1).mean(), "kontrol_oran>1_payi": (control > 1).mean(), "p_degeri": p})
    return pd.DataFrame(rows)


def main() -> None:
    from src.config import get_engine
    eng = get_engine()
    px = pd.read_sql("SELECT ticker, trade_date, close FROM prices_daily ORDER BY ticker, trade_date", eng)
    an = pd.read_sql("SELECT ticker, trade_date, anomaly_type FROM anomalies", eng)
    if an.empty:
        print("anomalies tablosu boş. Önce: python -m src.anomalies --days 730"); return
    res = study(px, an)
    (ROOT / "reports").mkdir(exist_ok=True)
    res.to_csv(ROOT / "reports" / "anomaly_study.csv", index=False)
    pd.set_option("display.width", 200)
    print(f"\nAnomali sonrası 5 günlük oynaklık / önceki 20 günlük oynaklık (oran > 1: oynaklık arttı)\n")
    print(res.round(3).to_string(index=False))
    print("\nYorum: olay_medyan_oran kontrolden belirgin büyük ve p_degeri küçükse (<0.05) anomali, yükselen oynaklığın habercisidir.")


if __name__ == "__main__":
    main()
