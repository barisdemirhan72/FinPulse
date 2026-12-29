"""Arayüzün veri katmanı: Power BI için yazdığımız view'lardan okur ve JSON'a uygun sözlükler döndürür.
Flask'a bağımlı değildir (test edilebilir). Yazma işlemi YOKTUR."""
from __future__ import annotations

import logging
import re

import pandas as pd

import db
import outlook
from chat_tools import _clean, _find_asset, _load_prices, _records

log = logging.getLogger("services")
RANGES = {"6ay": 126, "1yil": 252, "3yil": 756, "tumu": 0}


def assets() -> list[dict]:
    return _records(db.query("SELECT ticker, name AS ad, asset_type AS tur FROM assets WHERE is_active ORDER BY name"))


def signals() -> dict:
    df = db.query("SELECT * FROM v_son_sinyaller ORDER BY olasilik_kirilma DESC NULLS LAST")
    rows = _records(df)
    return {"sinyaller": rows,
            "son_veri_gunu": max((r["veri_gunu"] for r in rows), default=None),
            "yuksek_risk": sum(1 for r in rows if r["risk_durumu"] == "Yuksek risk")}


def asset_detail(ticker: str, aralik: str = "1yil") -> dict | None:
    a = _find_asset(ticker)
    if not a:
        return None
    n = RANGES.get(aralik, 252)
    sql = ("SELECT tarih, duzeltilmis_kapanis AS fiyat, sma_20, sma_50, bb_upper, bb_lower, rsi_14, macd, macd_signal, "
           "macd_hist, volatilite_20 FROM v_fiyat_gostergeler WHERE ticker = :t ORDER BY tarih DESC")
    df = db.query(sql + (" LIMIT :n" if n else ""), {"t": a["ticker"], "n": n} if n else {"t": a["ticker"]})
    df = df.iloc[::-1].reset_index(drop=True)
    series = {c: _clean(df[c].astype(object).where(df[c].notna(), None).tolist()) for c in df.columns}
    sig = db.query("SELECT * FROM v_son_sinyaller WHERE ticker = :t", {"t": a["ticker"]})
    try:
        news = _records(db.query("SELECT title, publisher, published_at, link FROM news_headlines WHERE ticker = :t "
                                 "ORDER BY published_at DESC NULLS LAST LIMIT 8", {"t": a["ticker"]}))
    except Exception:  # noqa: BLE001 - haber tablosu yoksa (07_news.sql uygulanmamış) sayfa yine de açılsın
        log.warning("news_headlines okunamadi (python scripts/apply_sql.py sql/07_news.sql uygulandi mi?)")
        news = []
    return {"varlik": a, "seri": series, "sinyal": (_records(sig)[0] if not sig.empty else None),
            "haberler": _safe_news(news)}


def _safe_news(rows: list[dict]) -> list[dict]:
    """Haber bağlantısı yalnızca http(s) ise tutulur (javascript: vb. engellenir)."""
    for r in rows:
        link = str(r.get("link") or "")
        r["link"] = link if link.lower().startswith(("http://", "https://")) else None
    return rows


def scorecard(hedef: str = "Yon") -> dict:
    hedef = hedef if hedef in ("Yon", "Kirilma") else "Yon"
    df = db.query("SELECT * FROM v_model_karnesi WHERE hedef = :h", {"h": hedef})
    if df.empty:
        return {"hedef": hedef, "modeller": [], "matris": [], "metrik": None}
    metric = "accuracy" if hedef == "Yon" else "pr_auc"
    order = ["majority", "naive", "logreg_min", "logreg", "lgbm"]
    models = []
    for m in [o for o in order if o in set(df["model"])]:
        g = df[df["model"] == m]
        row = {"model": m, "tip": g["tip"].iloc[0], "varlik_sayisi": int(g["ticker"].nunique()),
               "ort_metrik": g[metric].mean()}
        if hedef == "Yon":
            row.update(ort_baseline=g["majority_accuracy"].mean(), ort_fark=g["lift_vs_majority"].mean(),
                       baseline_gecen=int((g["lift_vs_majority"] > 0).sum()))
        else:
            row.update(ort_taban=g["base_rate"].mean())
        models.append(row)
    pv = df.pivot(index="varlik_adi", columns="model", values=metric)
    ref = df.drop_duplicates("varlik_adi").set_index("varlik_adi")["majority_accuracy" if hedef == "Yon" else "base_rate"]
    matrix = [{"varlik": v, "referans": ref[v], **{m: pv.loc[v].get(m) for m in order if m in pv.columns}} for v in pv.index]
    return _clean({"hedef": hedef, "metrik": metric, "modeller": models, "matris": matrix})


def confusion(ticker: str, model: str, hedef: str) -> dict | None:
    a = _find_asset(ticker)
    if not a:
        return None
    df = db.query("SELECT tn, fp, fn, tp, n_test, accuracy FROM v_model_karnesi WHERE ticker = :t AND model = :m AND hedef = :h",
                  {"t": a["ticker"], "m": model, "h": hedef})
    return _records(df)[0] if not df.empty else None


def live(sadece_ileri_donuk: bool = True) -> dict:
    where = "WHERE ileri_donuk" if sadece_ileri_donuk else ""
    df = db.query(f"SELECT * FROM v_canli_karne {where}")
    res = df[df["durum"] == "Sonuclandi"] if not df.empty else df
    models = [{"model": m, "tip": g["tip"].iloc[0], "sonuclanan": int(len(g)), "yon_dogrulugu": g["yon_dogru"].mean(),
               "kirilma_isabeti": g["kirilma_dogru"].mean()} for m, g in res.groupby("model")] if not res.empty else []
    pending = df[(df["durum"] == "Bekliyor") & (df["model"] == "logreg")] if not df.empty else df
    cols = ["varlik_adi", "veri_gunu", "olasilik_yukari", "olasilik_kirilma", "yazilma_zamani"]
    return _clean({"sonuclanan": int(len(res)), "bekleyen": int((df["durum"] == "Bekliyor").sum()) if not df.empty else 0,
                   "modeller": models, "bekleyenler": _records(pending[cols].sort_values("veri_gunu", ascending=False).head(30))
                   if not pending.empty else []})


def pipeline() -> dict:
    runs = db.query("SELECT adim, durum, baslangic, bitis, sure_sn, ticker, mesaj FROM v_pipeline_sagligi "
                    "WHERE baslangic > now() - interval '14 days' ORDER BY baslangic DESC")
    last = runs.groupby("adim").head(1)
    daily = pd.DataFrame()
    if not runs.empty:
        runs["gun"] = pd.to_datetime(runs["baslangic"], utc=True).dt.tz_convert("Europe/Istanbul").dt.date.astype(str)
        daily = runs.groupby(["gun", "durum"]).size().reset_index(name="adet")
    failed = runs[runs["durum"] == "failed"].head(20)
    q = db.query("SELECT kural, siddet, count(*) AS adet FROM v_veri_kalitesi GROUP BY 1, 2 ORDER BY adet DESC")
    qlast = db.query("SELECT varlik_adi, tarih, kural, siddet, detay FROM v_veri_kalitesi ORDER BY tespit_zamani DESC, issue_id DESC LIMIT 20")
    return _clean({"son_calismalar": _records(last[["adim", "durum", "baslangic", "sure_sn"]]),
                   "gunluk": _records(daily), "hatalar": _records(failed[["adim", "ticker", "baslangic", "mesaj"]]),
                   "kalite_ozet": _records(q), "kalite_son": _records(qlast)})


MAX_PORTFOLIO_ASSETS = 10
MAX_AMOUNT = 1_000_000_000


def portfolio(items) -> dict:
    """Portföy simülatörü. items = [{"ticker": "...", "tutar": 1000}, ...]. Geçerli değilse ValueError (kullanıcıya gösterilir).
    Hesap tamamen geçmiş fiyatlara bakar (outlook.py); veritabanına yazmaz."""
    if not isinstance(items, list) or not items:
        raise ValueError("En az bir varlik sec.")
    if len(items) > MAX_PORTFOLIO_ASSETS:
        raise ValueError(f"En fazla {MAX_PORTFOLIO_ASSETS} varlik secilebilir.")
    amounts, names = {}, {}
    for it in items:
        if not isinstance(it, dict):
            raise ValueError("Gecersiz secim.")
        a = _find_asset(str(it.get("ticker", "")))
        if not a:
            raise ValueError(f"Bilinmeyen varlik: {str(it.get('ticker'))[:20]!r}")
        raw = it.get("tutar")
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or raw != raw or not (0 < raw <= MAX_AMOUNT):
            raise ValueError("Tutar 0'dan buyuk ve makul bir sayi olmali.")
        if a["ticker"] in amounts:
            raise ValueError("Ayni varlik iki kez secilmis.")
        amounts[a["ticker"]] = float(raw)
        names[a["ticker"]] = a["name"]
    px = _load_prices(list(amounts))
    missing = [t for t in amounts if t not in px.columns]
    if px.empty or missing:
        raise ValueError(f"Su varliklar icin fiyat verisi yok: {missing or list(amounts)}")
    res = outlook.portfolio_outlook(px, amounts)
    res["adlar"] = names
    res["tutarlar"] = amounts
    return _clean(res)


# ---------------------------------------------------------------------------------------------------------------
# Tek sayfalık sade PANEL: bugünün sinyalleri + model sonuçları + canlı test. Yalnızca okur.
# ---------------------------------------------------------------------------------------------------------------
MODEL_TR = {"majority": "Hep çoğunluk (baseline)", "naive": "Dünkü yön (baseline)", "logreg_min": "Basit lojistik",
            "logreg": "Lojistik regresyon", "lgbm": "LightGBM", "mlp": "Derin öğrenme (Keras)"}


def _model_label(mv: str) -> str:
    base, _, ver = mv.rpartition("_")
    if base == "naive" and ver == "vol":
        return "Basit kural: bugün hareketliyse yarın da · oynaklık (5 gün)"
    if base == "naive" and ver == "h5":
        return "Basit kural: son 5 günün yönü · haftalık (5 gün)"
    tag = {"v2": "v2 (yeni)", "h5": "haftalık (5 gün)", "vol": "oynaklık (5 gün)"}.get(ver, "v1 (eski)")
    return f"{MODEL_TR.get(base, base)} · {tag}"


def _agg_metrics() -> pd.DataFrame:
    """Varlıklar üzerinde toplanmış backtest sonuçları (confusion matrix hücreleri toplanır)."""
    df = db.query("""SELECT model_version, target, count(*) AS varlik, sum(n_test) AS n, sum(tn) AS tn, sum(fp) AS fp,
                            sum(fn) AS fn, sum(tp) AS tp, sum(accuracy * n_test) / nullif(sum(n_test), 0) AS acc,
                            sum(majority_accuracy * n_test) / nullif(sum(n_test), 0) AS baseline,
                            avg(pr_auc) AS pr_auc, avg(base_rate) AS taban
                     FROM model_metrics GROUP BY 1, 2""")
    if df.empty:
        return df
    for c in ("n", "tn", "fp", "fn", "tp"):
        df[c] = df[c].astype(float)
    rec1 = df["tp"] / (df["tp"] + df["fn"]).replace(0, float("nan"))
    rec0 = df["tn"] / (df["tn"] + df["fp"]).replace(0, float("nan"))
    df["bal_acc"] = (rec1 + rec0) / 2
    return df


def primary_model(agg: pd.DataFrame | None = None) -> str:
    """Yön için ana model: v2 modelleri içinde en yüksek dengeli doğruluk; yoksa logreg_v1."""
    agg = _agg_metrics() if agg is None else agg
    if not agg.empty:
        c = agg[(agg["target"] == "up") & agg["model_version"].str.endswith("_v2")].dropna(subset=["bal_acc"])
        if not c.empty:
            return str(c.sort_values("bal_acc", ascending=False).iloc[0]["model_version"])
    return "logreg_v1"


def _reliability(bal: float | None) -> str:
    if bal is None or bal != bal:
        return "Bilinmiyor"
    return "Orta" if bal >= 0.53 else "Düşük" if bal < 0.51 else "Zayıf"


def panel() -> dict:
    agg = _agg_metrics()
    pm = primary_model(agg)
    sig = db.query("""
        WITH son AS (SELECT DISTINCT ON (ticker) * FROM live_predictions WHERE model_version = :m ORDER BY ticker, trade_date DESC)
        SELECT a.ticker, a.name AS ad, a.asset_type AS tur, s.trade_date AS veri_gunu, p.adj_close AS fiyat,
               f.log_return_1d AS gunluk_getiri, s.prob_up, s.pred_label, s.prob_breakout, s.pred_breakout,
               mu.balanced_accuracy AS gecmis_bal
        FROM son s JOIN assets a ON a.ticker = s.ticker
        LEFT JOIN prices_daily p ON p.ticker = s.ticker AND p.trade_date = s.trade_date
        LEFT JOIN features_daily f ON f.ticker = s.ticker AND f.trade_date = s.trade_date
        LEFT JOIN model_metrics mu ON mu.ticker = s.ticker AND mu.model_version = :m AND mu.target = 'up'
        ORDER BY a.name""", {"m": pm})
    signals_ = [{"ticker": r["ticker"], "ad": r["ad"], "tur": r["tur"], "veri_gunu": r["veri_gunu"], "fiyat": r["fiyat"],
                 "gunluk_getiri": r["gunluk_getiri"], "yon": "Yukarı" if r["pred_label"] == 1 else "Aşağı",
                 "yukari_olasilik": r["prob_up"], "buyuk_hareket": "Evet" if r["pred_breakout"] == 1 else "Hayır",
                 "hareket_olasilik": r["prob_breakout"], "guvenilirlik": _reliability(r["gecmis_bal"])}
                for r in _records(sig)]
    models = []
    order = ["majority_v1", "naive_v1", "logreg_min_v1", "logreg_v1", "lgbm_v1", "logreg_v2", "lgbm_v2", "mlp_v2",
             "logreg_h5", "lgbm_h5", "mlp_h5", "naive_h5", "logreg_vol", "lgbm_vol", "mlp_vol", "naive_vol"]
    for _, r in agg.iterrows():
        models.append({"model_version": r["model_version"], "model": _model_label(r["model_version"]),
                       "hedef": "week" if r["model_version"].endswith("_h5") else "vol" if r["model_version"].endswith("_vol") else r["target"],
                       "ana": r["model_version"] == pm and r["target"] == "up", "varlik": int(r["varlik"]), "n": int(r["n"]),
                       "dogruluk": r["acc"], "baseline": r["baseline"], "fark": (r["acc"] - r["baseline"]) if r["baseline"] == r["baseline"] else None,
                       "dengeli_dogruluk": r["bal_acc"], "tn": int(r["tn"]), "fp": int(r["fp"]), "fn": int(r["fn"]), "tp": int(r["tp"]),
                       "pr_auc": r["pr_auc"], "taban": r["taban"]})
    models.sort(key=lambda m: (m["hedef"] not in ("up", "week", "vol"), order.index(m["model_version"]) if m["model_version"] in order else 99))
    pending = db.query("SELECT count(DISTINCT ticker) AS n, max(trade_date) AS gun FROM live_predictions WHERE actual_label IS NULL")
    return _clean({"ana_model": pm, "ana_model_ad": _model_label(pm), "sinyaller": signals_,
                   "son_veri_gunu": max((r["veri_gunu"] for r in signals_), default=None), "modeller": models,
                   "bekleyen": _records(pending)[0]})


def live_test(ticker: str, model_version: str, target: str, since: str = "") -> dict | None:
    """Canlı (ileriye dönük) test: seçilen varlık/model/hedef için sonuçlanmış tahminler. Yalnızca okur."""
    if target not in ("up", "breakout") or not re.fullmatch(r"[a-z_]+_(v[12]|h5|vol)", model_version or ""):
        return None
    try:
        start = pd.Timestamp(since).date() if since else pd.Timestamp("1900-01-01").date()
    except ValueError:
        return None
    ad = "Tüm varlıklar"
    params = {"d": start}
    where = "lp.trade_date >= :d"
    if ticker != "ALL":
        a = _find_asset(ticker)
        if not a:
            return None
        ad, params["k"] = a["name"], a["ticker"]
        where += " AND lp.ticker = :k"
    pred, act = ("pred_label", "actual_label") if target == "up" else ("pred_breakout", "actual_breakout")
    df = db.query(f"""SELECT lp.trade_date AS gun, s.name AS ad, lp.model_version, lp.{pred} AS tahmin, lp.{act} AS gercek
                      FROM live_predictions lp JOIN assets s ON s.ticker = lp.ticker
                      WHERE {where} AND lp.{pred} IS NOT NULL ORDER BY lp.trade_date DESC, s.name""", params)
    # aynı hedefi tahmin eden modeller birlikte karşılaştırılır (günlük v1/v2, haftalık h5, oynaklık vol)
    kind = model_version.rsplit("_", 1)[1]
    family = ("v1", "v2") if kind in ("v1", "v2") else (kind,)
    df = df[df["model_version"].str.rsplit("_", n=1).str[-1].isin(family)]
    sel = df[df["model_version"] == model_version]
    done = sel[sel["gercek"].notna()].copy()
    done[["tahmin", "gercek"]] = done[["tahmin", "gercek"]].astype(int)
    count = lambda p, g: int(((done["tahmin"] == p) & (done["gercek"] == g)).sum())
    n = len(done)
    days = [{"gun": d, "adet": len(g), "dogru": int((g.tahmin == g.gercek).sum())} for d, g in done.groupby("gun")]
    days.sort(key=lambda x: str(x["gun"]), reverse=True)
    compare = []
    for mv, g in df[df["gercek"].notna()].groupby("model_version"):
        compare.append({"model_version": mv, "adet": len(g), "dogru": int((g.tahmin.astype(int) == g.gercek.astype(int)).sum())})
    compare.sort(key=lambda x: x["dogru"] / x["adet"], reverse=True)
    share = float((done["gercek"] == 1).mean()) if n else None
    return _clean({"varlik": ad, "n": n, "bekleyen": int(len(sel) - n), "tn": count(0, 0), "fp": count(1, 0), "fn": count(0, 1), "tp": count(1, 1),
                   "cogunluk": max(share, 1 - share) if n else None, "gunler": days, "karsilastirma": compare,
                   "satirlar": _records(done[["gun", "ad", "tahmin", "gercek"]])})


def asset_last_days(ticker: str, n: int = 10) -> dict | None:
    a = _find_asset(ticker)
    if not a:
        return None
    px = db.query("""SELECT p.trade_date AS tarih, p.adj_close AS kapanis, f.log_return_1d AS getiri, f.rsi_14 AS rsi
                     FROM prices_daily p LEFT JOIN features_daily f ON f.ticker = p.ticker AND f.trade_date = p.trade_date
                     WHERE p.ticker = :t ORDER BY p.trade_date DESC LIMIT :n""", {"t": a["ticker"], "n": max(1, min(int(n), 30))})
    try:
        news = _safe_news(_records(db.query("SELECT title, publisher, published_at, link FROM news_headlines WHERE ticker = :t "
                                            "ORDER BY published_at DESC NULLS LAST LIMIT 5", {"t": a["ticker"]})))
    except Exception:  # noqa: BLE001
        news = []
    return _clean({"varlik": a, "gunler": _records(px), "haberler": news})


def confusion_v2(ticker: str, model_version: str, target: str) -> dict | None:
    """Karışıklık matrisi (confusion matrix). ticker='ALL' -> tüm varlıkların toplamı. Yalnızca okur."""
    if target not in ("up", "breakout") or not re.fullmatch(r"[a-z_]+_(v[12]|h5|vol)", model_version or ""):
        return None
    if ticker == "ALL":
        df = db.query("SELECT sum(tn) AS tn, sum(fp) AS fp, sum(fn) AS fn, sum(tp) AS tp, sum(n_test) AS n FROM model_metrics "
                      "WHERE model_version = :m AND target = :t", {"m": model_version, "t": target})
        ad = "Tüm varlıklar (toplam)"
    else:
        a = _find_asset(ticker)
        if not a:
            return None
        df = db.query("SELECT tn, fp, fn, tp, n_test AS n FROM model_metrics WHERE ticker = :k AND model_version = :m AND target = :t",
                      {"k": a["ticker"], "m": model_version, "t": target})
        ad = a["name"]
    if df.empty or df.iloc[0].isna().any():
        return None
    r = {k: int(df.iloc[0][k]) for k in ("tn", "fp", "fn", "tp", "n")}
    return {"varlik": ad, "model": _model_label(model_version), "hedef": target, **r}


ANOMALY_TR = {"return_shock": "Ani fiyat şoku", "volume_spike": "Hacim patlaması", "stale_price": "Fiyat durağan", "date_gap": "Veri boşluğu"}


def anomalies(limit: int = 60) -> list[dict]:
    """Son anomaliler (en yeni gün önce). Tablo henüz yoksa boş liste döner."""
    try:
        df = db.query("""SELECT a.trade_date AS gun, s.name AS ad, a.ticker, a.anomaly_type AS tur, a.severity AS siddet,
                                a.description AS aciklama
                         FROM anomalies a JOIN assets s ON s.ticker = a.ticker
                         ORDER BY a.trade_date DESC, a.severity DESC LIMIT :n""", {"n": max(1, min(int(limit), 200))})
    except Exception:  # noqa: BLE001 - sql/08 henüz uygulanmamış
        return []
    out = _records(df)
    for r in out:
        r["tur_tr"] = ANOMALY_TR.get(r["tur"], r["tur"])
    return _clean(out)
