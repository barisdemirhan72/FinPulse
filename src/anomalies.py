"""Anomali (olağandışı hareket) taraması: prices_daily üzerinde, model gerektirmeyen dayanıklı istatistik kuralları.

Kullanım (proje klasöründe, .venv aktifken):
    python scripts/apply_sql.py sql/08_anomalies.sql      # bir kez: tabloyu oluşturur
    python -m src.anomalies                               # son 5 günü tara (günlük DAG böyle çalıştırır)
    python -m src.anomalies --days 730                    # geçmişi de tara (ilk kurulumda bir kez)
    python -m src.anomalies --dry-run                     # yazmadan göster

KURALLAR (hepsi yalnızca o güne KADAR olan veriye bakar; geçmiş pencere shift(1) ile bugünü içermez)
  return_shock : |günlük log getiri| / robust sigma >= 4. robust sigma = 1.4826 x MAD (son 60 gün; aşırı uçlardan etkilenmez) VE mutlak hareket >= MIN_MOVE (çok sakin serilerdeki önemsiz sıçramalar uyarı olmasın).
  volume_spike : hacim / son 20 günün medyanı >= 4 (medyan 0 ise atlanır). Art arda uyarılarda yalnızca İLK gün raporlanır.
  stale_price  : kapanış 3+ işlem günü ardı ardına HİÇ değişmemiş (kapanış yenilenmiyor olabilir).
  date_gap     : iki kayıt arasında 7+ takvim günü boşluk (veri eksik olabilir ya da uzun tatil).
Eşikler dosyanın başındaki sabitlerdir; gerçek veride kaç uyarı çıktığına bakıp ayarlanır.
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from src.config import ROOT, get_engine

SHOCK_Z = 4.0
SHOCK_WINDOW = 60
VOL_RATIO = 4.0
VOL_WINDOW = 20
STALE_DAYS = 3
GAP_DAYS = 7
MIN_HISTORY = 30
MIN_MOVE = {"fx": 0.004, "default": 0.015}     # istatistiksel eşiğe EK: en az bu kadar mutlak günlük hareket (kur %0,4; diğerleri %1,5)

log = logging.getLogger("anomalies")


def setup_logging() -> None:
    (ROOT / "logs").mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s | %(levelname)-7s | %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not root.handlers:
        for h in (logging.StreamHandler(sys.stdout), logging.FileHandler(ROOT / "logs" / "anomalies.log", encoding="utf-8")):
            h.setFormatter(fmt)
            root.addHandler(h)


def detect(df: pd.DataFrame, since: date | None = None, min_move: float = MIN_MOVE["default"]) -> list[dict]:
    """Saf fonksiyon (DB yok). df: TEK varlığın trade_date, close, volume sütunları. since: yalnızca bu günden itibaren raporla."""
    d = df.sort_values("trade_date").reset_index(drop=True).copy()
    d["trade_date"] = pd.to_datetime(d["trade_date"])
    close = pd.to_numeric(d["close"], errors="coerce")
    ret = np.log(close).diff()
    rows: list[dict] = []

    def add(i: int, kind: str, severity: float, value: float, desc: str) -> None:
        day = d.loc[i, "trade_date"].date()
        if since is None or day >= since:
            rows.append({"trade_date": day, "anomaly_type": kind, "severity": float(severity), "value": float(value), "description": desc})

    # 1) getiri şoku: bugünün getirisi, SON 60 günün (bugün hariç) medyan/MAD'ine göre
    past = ret.shift(1)
    med = past.rolling(SHOCK_WINDOW, min_periods=MIN_HISTORY).median()
    mad = (past - med).abs().rolling(SHOCK_WINDOW, min_periods=MIN_HISTORY).median()
    sigma = 1.4826 * mad
    z = (ret - med) / sigma.where(sigma > 0)
    for i in np.where((z.abs() >= SHOCK_Z) & (ret.abs() >= min_move))[0]:
        pct = (np.exp(ret[i]) - 1) * 100
        add(i, "return_shock", abs(z[i]), ret[i], f"günlük değişim %{pct:+.2f}; normal oynaklığın {abs(z[i]):.1f} katı")

    # 2) hacim patlaması
    vol = pd.to_numeric(d["volume"], errors="coerce")
    vmed = vol.shift(1).rolling(VOL_WINDOW, min_periods=10).median()
    ratio = vol / vmed.where(vmed > 0)
    flag = (ratio >= VOL_RATIO).to_numpy()
    for i in np.where(flag & ~np.r_[False, flag[:-1]])[0]:          # ardışık koşunun ilk günü
        add(i, "volume_spike", ratio[i], vol[i], f"hacim son {VOL_WINDOW} günün medyanının {ratio[i]:.1f} katı")

    # 3) durağan fiyat: aynı kapanış STALE_DAYS+ gün üst üste (yalnızca koşunun ilk ulaştığı gün raporlanır)
    same = (close.diff() == 0).astype(int)
    run = same.groupby((same == 0).cumsum()).cumsum()
    for i in np.where(run == STALE_DAYS)[0]:
        add(i, "stale_price", STALE_DAYS, close[i], f"kapanış {STALE_DAYS} gündür hiç değişmedi ({close[i]:.4g}); veri yenilenmiyor olabilir")

    # 4) tarih boşluğu
    gap = d["trade_date"].diff().dt.days
    for i in np.where(gap >= GAP_DAYS)[0]:
        add(i, "date_gap", gap[i], gap[i], f"önceki kayıttan {int(gap[i])} gün sonra; arada veri eksik olabilir")
    return rows


def run(only: list[str] | None = None, days: int = 5, dry_run: bool = False) -> int:
    engine = get_engine()
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1 FROM anomalies LIMIT 0"))
    except ProgrammingError:
        raise SystemExit("anomalies tablosu yok. Önce: python scripts/apply_sql.py sql/08_anomalies.sql")
    run_id = None
    if not dry_run:
        with engine.begin() as conn:
            run_id = conn.execute(text("INSERT INTO etl_run_log (job_name, ticker, status) VALUES ('anomalies', 'tum-varliklar', 'running') "
                                       "RETURNING run_id")).scalar()
    try:
        with engine.connect() as conn:
            tick = pd.read_sql(text("SELECT ticker FROM assets WHERE is_active ORDER BY ticker"), conn)["ticker"].tolist()
            if only:
                tick = [t for t in tick if t in set(only)]
            px = pd.read_sql(text("SELECT ticker, trade_date, close, volume FROM prices_daily WHERE ticker = ANY(:t) ORDER BY ticker, trade_date"),
                             conn, params={"t": tick})
            kinds = dict(pd.read_sql(text("SELECT ticker, asset_type FROM assets"), conn).itertuples(index=False))
        # tarama penceresi: son veri gününden geriye `days` takvim günü (bugünden değil: veri gecikmeli olabilir)
        latest = pd.to_datetime(px["trade_date"]).max().date() if not px.empty else date.today()
        since = latest - timedelta(days=days)
        found = []
        for tk, g in px.groupby("ticker"):
            for r in detect(g, since, MIN_MOVE.get(kinds.get(tk), MIN_MOVE["default"])):
                found.append({"ticker": tk, **r})
        log.info("%d varlık tarandı (%s ve sonrası): %d anomali%s", len(tick), since, len(found), "  [dry-run]" if dry_run else "")
        for r in sorted(found, key=lambda x: (x["trade_date"], -x["severity"]))[-25:]:
            log.info("  %s  %-9s %-13s sev=%6.1f  %s", r["trade_date"], r["ticker"], r["anomaly_type"], r["severity"], r["description"])
        if not dry_run:
            with engine.begin() as conn:
                # taranan pencereyi önce temizle: eşikler değişince eski (artık geçerli olmayan) uyarılar kalmasın
                conn.execute(text("DELETE FROM anomalies WHERE trade_date >= :s AND ticker = ANY(:t)"), {"s": since, "t": tick})
                if found:
                    conn.execute(text("""
                    INSERT INTO anomalies (ticker, trade_date, anomaly_type, severity, value, description)
                    VALUES (:ticker, :trade_date, :anomaly_type, :severity, :value, :description)
                    ON CONFLICT (ticker, trade_date, anomaly_type) DO UPDATE SET
                        severity = EXCLUDED.severity, value = EXCLUDED.value, description = EXCLUDED.description, detected_at = now()"""), found)
        if run_id:
            with engine.begin() as conn:
                conn.execute(text("UPDATE etl_run_log SET finished_at = now(), status = 'success', rows_written = :n WHERE run_id = :i"),
                             {"n": len(found), "i": run_id})
        return 0
    except Exception as exc:  # noqa: BLE001
        log.error("anomali taraması HATA: %s", exc)
        if run_id:
            with engine.begin() as conn:
                conn.execute(text("UPDATE etl_run_log SET finished_at = now(), status = 'failed', message = :m WHERE run_id = :i"),
                             {"m": str(exc)[:500], "i": run_id})
        return 1


def main() -> None:
    p = argparse.ArgumentParser(description="anomali taraması")
    p.add_argument("--tickers", nargs="+")
    p.add_argument("--days", type=int, default=5, help="son veri gününden geriye kaç takvim günü taransın (varsayılan 5)")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    setup_logging()
    sys.exit(run(a.tickers, a.days, a.dry_run))


if __name__ == "__main__":
    main()
