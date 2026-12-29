"""Model v2 için HAVUZLU veri seti: tüm varlıklar tek tabloda, ölçeksiz özelliklerle.

NEDEN HAVUZLU?
  v1'de her varlık için ayrı model vardı ve her biri yalnızca ~2500 günlük veriyle eğitiliyordu. Derin öğrenme ve
  ağaç modelleri bu kadar az veride ezberleme eğilimindedir. Tüm varlıkları (16 x ~2500 = ~40 bin satır) tek modelde
  toplamak veriyi ~16 kat büyütür. Bunun için özellikler her varlığın kendi oynaklığına bölünerek ölçeksiz yapılır
  ("bugünkü getiri normalin kaç katı?").

YENİ BİLGİ KAYNAKLARI (v1'de yoktu)
  * Gecikmeli getiriler: 5/10/20 günlük birikmiş hareket.
  * Piyasa bağlamı: S&P 500, USD/TRY, altın, Brent, Bitcoin'in o güne kadarki getirisi (kendi oynaklığına bölünmüş).
    Zaman uyumu: bu seriler t gününün barıdır; t gününün tüm barları sabah 08:30'da (tahmin anı) kapanmış olur.
    Yani bunlar t+1 etiketi için GERÇEKTEN bilinen bilgilerdir (ör. S&P 500, BIST kapandıktan sonra 23:00'te kapanır).
  * Varlık türü (endeks/hisse/döviz/emtia/kripto).

SIZINTI YOK: her özellik yalnızca t ve öncesine bakar. Etiketler (target_*) özelliklere girmez.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sqlalchemy import text

from src.train import make_model_frame

MARKET_REFS = {"mkt_spx": "^GSPC", "mkt_usdtry": "USDTRY=X", "mkt_gold": "GC=F", "mkt_oil": "BZ=F", "mkt_btc": "BTC-USD"}
ASSET_TYPES = ["index", "equity", "fx", "commodity", "crypto"]

FEATURES_V2 = (
    [f"ret_{k}_z" for k in range(5)]                       # bugünün ve son 4 günün getirisi (oynaklığa bölünmüş)
    + ["ret_5d_z", "ret_10d_z", "ret_20d_z"]               # birikmiş hareket
    + ["close_sma20_z", "close_sma50_z", "sma20_sma50", "macd_hist_z", "rsi_c", "bb_pos", "bb_width_log",
       "vol_log", "vol_ratio", "atr_ratio"]
    + list(MARKET_REFS)
    + ["mkt_spx_5d"]
    + [f"type_{t}" for t in ASSET_TYPES]
)

SQL = text("""
    SELECT p.ticker, a.asset_type, p.trade_date, p.adj_close,
           f.log_return_1d, f.sma_20, f.sma_50, f.macd, f.macd_signal, f.macd_hist,
           f.rsi_14, f.vol_20, f.atr_14, f.bb_upper, f.bb_lower, f.bb_width,
           f.target_up_1d, f.target_breakout_1d
    FROM prices_daily p
    JOIN features_daily f ON f.ticker = p.ticker AND f.trade_date = p.trade_date
    JOIN assets a ON a.ticker = p.ticker
    WHERE a.is_active
    ORDER BY p.ticker, p.trade_date""")


def _safe_div(a, b):
    return a / b.where(b.abs() > 1e-12)


def asset_features(df: pd.DataFrame) -> pd.DataFrame:
    """Tek varlığın (tarihe göre sıralı) ham tablosundan v2 özelliklerini ve hedeflerini üretir. Saf fonksiyon."""
    d = df.sort_values("trade_date").reset_index(drop=True)
    base = make_model_frame(d)                              # v1 özellikleri + hedefler + naive + label_gap_ok
    v = d["vol_20"]
    out = pd.DataFrame({"trade_date": base["trade_date"]})
    for k in range(5):
        out[f"ret_{k}_z"] = _safe_div(base[f"ret_{k}"], v)
    logp = np.log(pd.to_numeric(d["adj_close"], errors="coerce"))
    for k in (5, 10, 20):
        out[f"ret_{k}d_z"] = _safe_div(logp - logp.shift(k), v * np.sqrt(k))
    out["close_sma20_z"] = _safe_div(base["close_sma20"], v)
    out["close_sma50_z"] = _safe_div(base["close_sma50"], v)
    out["sma20_sma50"] = base["sma20_sma50"]
    out["macd_hist_z"] = _safe_div(base["macd_hist_n"], v)
    out["rsi_c"] = (base["rsi_14"] - 50.0) / 50.0
    out["bb_pos"] = base["bb_pos"]
    out["bb_width_log"] = np.log(base["bb_width"].where(base["bb_width"] > 0))
    out["vol_log"] = np.log(v.where(v > 0))
    vol5 = d["log_return_1d"].rolling(5).std()
    out["vol_ratio"] = _safe_div(vol5, v)
    out["atr_ratio"] = _safe_div(base["atr_n"], v)
    for c in ("target_up", "target_breakout", "naive_up", "naive_breakout", "label_gap_ok"):
        out[c] = base[c]
    out["ret_raw"] = base["ret_0"]                           # ham günlük log getiri (haftalık hedefi üretmek için)
    return out


def add_horizon_target(data: pd.DataFrame, horizon: int) -> pd.DataFrame:
    """Haftalık hedef: t gününden sonraki `horizon` işlem gününün toplam getirisi > 0 mı?
    Etiket yalnızca GELECEKTEKİ getirilerden, özellikler yalnızca geçmişten üretilir. naive = son `horizon` günün yönü.
    Mevcut 'target_up'/'naive_up' sütunlarının üzerine yazar (yalnızca bellekteki kopyada)."""
    d = data.sort_values(["ticker", "trade_date"]).copy()
    fwd = d.groupby("ticker")["ret_raw"].transform(lambda r: r.rolling(horizon).sum().shift(-horizon))
    d["target_up"] = (fwd > 0).astype(float).where(fwd.notna())
    d["naive_up"] = (d["ret_5d_z"] > 0).astype(float).where(d["ret_5d_z"].notna())
    return d


def market_context(frames: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Referans varlıkların günlük getirisini (oynaklığa bölünmüş) tarih indeksli tek tabloda toplar."""
    cols = {}
    for name, tk in MARKET_REFS.items():
        f = frames.get(tk)
        if f is None:
            continue
        cols[name] = pd.Series(f["ret_0_z"].to_numpy(), index=pd.to_datetime(f["trade_date"]))
    spx = frames.get("^GSPC")
    if spx is not None:
        cols["mkt_spx_5d"] = pd.Series(spx["ret_5d_z"].to_numpy(), index=pd.to_datetime(spx["trade_date"]))
    ctx = pd.DataFrame(cols).sort_index()
    # Hafta sonu/tatil: referans piyasa kapalıysa o günkü getirisi 0'dır (hareket yok); 5 günlük değer son bilinen değerde kalır.
    # (Eskiden boş kalıyordu: Cumartesi günü BTC-USD ve USDTRY=X için v2 tahmini üretilemiyordu.)
    daily = [c for c in ctx.columns if c != "mkt_spx_5d"]
    ctx[daily] = ctx[daily].fillna(0.0)
    if "mkt_spx_5d" in ctx.columns:
        ctx["mkt_spx_5d"] = ctx["mkt_spx_5d"].ffill()
    return ctx


def build_pooled(raw: pd.DataFrame) -> pd.DataFrame:
    """raw: SQL çıktısı (tüm varlıklar). Döner: ticker, asset_type, trade_date + FEATURES_V2 + hedefler.
    Piyasa bağlamı, her varlığın tarihine 'o tarihte veya öncesindeki son değer' olarak bağlanır (ileriye bakmaz)."""
    per, extra = {}, {}      # varlık -> özellik tablosu, varlık -> tür
    for tk, g in raw.groupby("ticker", sort=True):
        f = asset_features(g)
        per[tk] = f
        extra[tk] = g["asset_type"].iloc[0]
    ctx = market_context(per)
    parts = []
    for tk, f in per.items():
        f = f.copy()
        f["trade_date"] = pd.to_datetime(f["trade_date"])
        f = f.sort_values("trade_date")
        if not ctx.empty:
            c = ctx.reset_index().rename(columns={"index": "trade_date"}).sort_values("trade_date")
            f = pd.merge_asof(f, c, on="trade_date", direction="backward", allow_exact_matches=True)
        for name in list(MARKET_REFS) + ["mkt_spx_5d"]:
            if name not in f.columns:
                f[name] = 0.0                                # referans varlık veritabanında yoksa nötr değer
        for t in ASSET_TYPES:
            f[f"type_{t}"] = float(extra[tk] == t)
        f.insert(0, "asset_type", extra[tk])
        f.insert(0, "ticker", tk)
        parts.append(f)
    out = pd.concat(parts, ignore_index=True)
    out[FEATURES_V2] = out[FEATURES_V2].replace([np.inf, -np.inf], np.nan)
    return out


def load_pooled(engine) -> pd.DataFrame:
    with engine.connect() as conn:
        raw = pd.read_sql(SQL, conn)
    if raw.empty:
        raise ValueError("features_daily boş (önce: ingest -> quality -> features)")
    return build_pooled(raw)


def add_vol_target(data: pd.DataFrame, horizon: int = 5, quantile: float = 0.66, min_hist: int = 250) -> pd.DataFrame:
    """Volatilite SEVİYESİ hedefi: t'den sonraki `horizon` günün gerçekleşen oynaklığı, varlığın KENDİ GEÇMİŞİNİN
    (yalnızca t'ye kadar olan vol_20 değerlerinin) üst üçte birinde mi (yüksek oynaklık = 1)?
    Eşik genişleyen pencerede ve shift(1) ile hesaplanır: geleceğe bakmaz. naive = bugünkü vol_20 de aynı eşiğin üstünde mi
    ('oynaklık süreklidir' referansı; gerçek rakip budur). 'target_up'/'naive_up' sütunlarının üzerine yazar (bellekte)."""
    d = data.sort_values(["ticker", "trade_date"]).copy()
    d["vol20"] = np.exp(d["vol_log"])
    g = d.groupby("ticker")
    fwd = g["ret_raw"].transform(lambda r: np.sqrt((r ** 2).rolling(horizon).mean().shift(-horizon)))
    thr = g["vol20"].transform(lambda v: v.expanding(min_periods=min_hist).quantile(quantile).shift(1))
    ok = fwd.notna() & thr.notna()
    d["target_up"] = (fwd > thr).astype(float).where(ok)
    d["naive_up"] = (d["vol20"] > thr).astype(float).where(thr.notna())
    return d.drop(columns=["vol20"])
