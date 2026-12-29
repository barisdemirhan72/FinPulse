"""Tanılama: assets listesindeki her sembol için Yahoo'dan veri gelip gelmediğini test eder.

Çalıştırma (proje klasöründe, .venv aktifken):
    python scripts/probe_tickers.py
"""
import sys
import warnings

warnings.filterwarnings("ignore")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import yfinance as yf

TICKERS = [
    "AAPL",  # kontrol: bunun çalıştığını biliyoruz
    "XU100.IS", "XU030.IS", "^GSPC",
    "THYAO.IS", "GARAN.IS", "ASELS.IS", "EREGL.IS", "KCHOL.IS", "BIMAS.IS", "TUPRS.IS",
    "USDTRY=X", "EURTRY=X",
    "GC=F", "SI=F", "BZ=F",
    "BTC-USD",
]

print(f"yfinance {yf.__version__}\n")
print(f"{'sembol':<10} {'durum':<8} {'satır':>6}  son tarih / hata")
print("-" * 60)
for t in TICKERS:
    try:
        df = yf.Ticker(t).history(period="1mo", auto_adjust=False)
        if df is None or df.empty:
            print(f"{t:<10} {'BOŞ':<8} {0:>6}")
        else:
            print(f"{t:<10} {'OK':<8} {len(df):>6}  {df.index[-1].date()}")
    except Exception as exc:  # noqa: BLE001
        print(f"{t:<10} {'HATA':<8} {'':>6}  {type(exc).__name__}: {str(exc)[:80]}")

# Yahoo'nun ham yanıtı: yfinance'ı araya katmadan THYAO.IS için ne söylediğini gösterir.
print("\n--- THYAO.IS ham Yahoo yanıtı ---")
try:
    from curl_cffi import requests as cr

    url = "https://query1.finance.yahoo.com/v8/finance/chart/THYAO.IS?range=5d&interval=1d"
    r = cr.get(url, impersonate="chrome", timeout=20)
    print("HTTP durum:", r.status_code)
    print(r.text[:500])
except Exception as exc:  # noqa: BLE001
    print("ham istek başarısız:", type(exc).__name__, str(exc)[:200])
