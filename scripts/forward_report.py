"""İLERİYE DÖNÜK (canlı) test raporu: her sabah yazılan tahminlerin ertesi günün gerçek sonucuyla karşılaştırması.

Kullanım (proje klasöründe, .venv aktifken):
    python scripts/forward_report.py                 # tüm sonuçlanmış canlı tahminler
    python scripts/forward_report.py --since 2026-12-19   # test haftasının ilk günü

Ne yapar?
  * live_predictions içinde sonucu belli olan (actual_label dolu) satırları alır; model başına doğruluk, dengeli doğruluk,
    confusion matrix ve "hep yukarı" baseline'ı ile farkı hesaplar; gün gün doğruluğu yazar.
  * Sonucu reports/forward_test.csv ve reports/forward_test_gunluk.csv dosyalarına kaydeder (rapor için).
  * Yalnızca OKUR (veritabanına yazmaz).
Dürüst not: 5 işlem günü x 16 varlık = ~80 tahmin. Bu az bir örnektir; %50'den farkın tesadüf olup olmadığı p-değeriyle gösterilir.
"""
import argparse
import sys
from math import comb
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config import get_engine  # noqa: E402


def binom_p(k: int, n: int, p0: float) -> float:
    """Tek yönlü p-değeri: p0 olasılıkla n denemede en az k başarı gelme ihtimali."""
    return sum(comb(n, i) * p0 ** i * (1 - p0) ** (n - i) for i in range(k, n + 1))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="1900-01-01", help="Bu tarihten (dahil) sonraki tahminler, YYYY-MM-DD")
    args = ap.parse_args()
    df = pd.read_sql("SELECT ticker, trade_date, model_version, pred_label, actual_label, pred_breakout, actual_breakout "
                     "FROM live_predictions WHERE actual_label IS NOT NULL AND trade_date >= %(d)s",
                     get_engine(), params={"d": args.since})
    if df.empty:
        print("Henüz sonuçlanmış canlı tahmin yok. Tahminler ertesi işlem günü verisi gelince sonuçlanır.")
        return
    rows = []
    up_rate = df.groupby("model_version")["actual_label"].mean()
    for mv, g in df.groupby("model_version"):
        n = len(g)
        tp = int(((g.pred_label == 1) & (g.actual_label == 1)).sum()); tn = int(((g.pred_label == 0) & (g.actual_label == 0)).sum())
        fp = int(((g.pred_label == 1) & (g.actual_label == 0)).sum()); fn = int(((g.pred_label == 0) & (g.actual_label == 1)).sum())
        r1 = tp / (tp + fn) if tp + fn else float("nan"); r0 = tn / (tn + fp) if tn + fp else float("nan")
        acc = (tp + tn) / n
        base = max(up_rate[mv], 1 - up_rate[mv])                      # "hep çoğunluk" baseline'ı (o dönemde bilinen sonuçla)
        gb = g.dropna(subset=["actual_breakout"])
        brk = float((gb.pred_breakout == gb.actual_breakout).mean()) if len(gb) else float("nan")
        rows.append({"model": mv, "n": n, "dogruluk": round(acc, 4), "dengeli_dogruluk": round((r1 + r0) / 2, 4),
                     "baseline_hep_cogunluk": round(base, 4), "fark": round(acc - base, 4),
                     "p_degeri_yazi_tura": round(binom_p(tp + tn, n, 0.5), 3), "tp": tp, "fp": fp, "fn": fn, "tn": tn,
                     "kirilma_dogruluk": round(brk, 4)})
    out = pd.DataFrame(rows).sort_values("model")
    daily = (df.assign(dogru=(df.pred_label == df.actual_label).astype(int))
               .groupby(["trade_date", "model_version"]).agg(adet=("dogru", "size"), dogru=("dogru", "sum")).reset_index())
    daily["dogruluk"] = (daily.dogru / daily.adet).round(3)
    (ROOT / "reports").mkdir(exist_ok=True)
    out.to_csv(ROOT / "reports" / "forward_test.csv", index=False)
    daily.to_csv(ROOT / "reports" / "forward_test_gunluk.csv", index=False)
    pd.set_option("display.width", 200); pd.set_option("display.max_columns", 30)
    print(f"\nSonuçlanmış canlı tahmin: {len(df)} satır, {df.trade_date.nunique()} gün ({df.trade_date.min()} → {df.trade_date.max()})\n")
    print(out.to_string(index=False))
    print("\nGün gün doğruluk:\n" + daily.pivot(index="trade_date", columns="model_version", values="dogruluk").to_string())
    print("\nYorum: p-değeri küçükse (<0.05) sonuç yazı-turadan anlamlı iyidir; az örnekte genelde büyük çıkar. Kesin hüküm vermeyin.")


if __name__ == "__main__":
    main()
