-- Faz 8: Power BI için hazır görünümler (view). Tablo değil, kayıtlı sorgudur: veri kopyalanmaz, hep güncel kalır.
-- CREATE OR REPLACE sayesinde güvenle tekrar çalıştırılır:  python scripts/apply_sql.py sql/06_bi_views.sql
-- Sütun adları Power BI'da görünecek alan adlarıdır; bu yüzden Türkçe (ASCII) verildi.

-- 1) Fiyat + teknik göstergeler (varlık detay sayfası)
--    NOT: göstergeler düzeltilmiş kapanış (adj_close) üzerinden hesaplanır; grafikte onu kullan.
CREATE OR REPLACE VIEW v_fiyat_gostergeler AS
SELECT p.ticker,
       a.name        AS varlik_adi,
       a.asset_type  AS tur,
       p.trade_date  AS tarih,
       p.close       AS kapanis,
       p.adj_close   AS duzeltilmis_kapanis,
       p.volume      AS hacim,
       f.log_return_1d AS getiri,
       f.sma_20, f.sma_50, f.ema_12, f.ema_26,
       f.rsi_14, f.macd, f.macd_signal, f.macd_hist,
       f.vol_20      AS volatilite_20,
       f.atr_14, f.bb_upper, f.bb_lower, f.bb_width
FROM prices_daily p
JOIN assets a ON a.ticker = p.ticker
LEFT JOIN features_daily f ON f.ticker = p.ticker AND f.trade_date = p.trade_date;

-- 2) Her varlığın EN SON canlı sinyali (varsayılan model: logreg_v1) + geçmiş başarı bilgisi
CREATE OR REPLACE VIEW v_son_sinyaller AS
WITH son AS (
    SELECT DISTINCT ON (ticker) *
    FROM live_predictions
    WHERE model_version = 'logreg_v1'
    ORDER BY ticker, trade_date DESC
)
SELECT s.ticker,
       a.name        AS varlik_adi,
       a.asset_type  AS tur,
       s.trade_date  AS veri_gunu,
       p.adj_close   AS son_fiyat,
       f.log_return_1d AS son_gun_getiri,
       f.vol_20      AS volatilite_20,
       s.prob_up     AS olasilik_yukari,
       CASE WHEN s.pred_label = 1 THEN 'Yukari' ELSE 'Asagi' END AS yon_tahmini,
       s.prob_breakout AS olasilik_kirilma,
       CASE WHEN s.pred_breakout = 1 THEN 'Yuksek risk' ELSE 'Normal' END AS risk_durumu,
       mu.accuracy          AS gecmis_dogruluk_yon,
       mu.majority_accuracy AS gecmis_baseline_yon,
       mu.lift_vs_majority  AS gecmis_fark_yon,
       CASE WHEN mu.lift_vs_majority > 0 THEN 'Evet' ELSE 'Hayir' END AS yon_baseline_gecti,
       mb.base_rate         AS kirilma_taban_orani,
       mb.pr_auc            AS gecmis_pr_auc_kirilma,
       s.created_at  AS yazilma_zamani
FROM son s
JOIN assets a ON a.ticker = s.ticker
LEFT JOIN prices_daily p   ON p.ticker = s.ticker AND p.trade_date = s.trade_date
LEFT JOIN features_daily f ON f.ticker = s.ticker AND f.trade_date = s.trade_date
LEFT JOIN model_metrics mu ON mu.ticker = s.ticker AND mu.model_version = 'logreg_v1' AND mu.target = 'up'
LEFT JOIN model_metrics mb ON mb.ticker = s.ticker AND mb.model_version = 'logreg_v1' AND mb.target = 'breakout';

-- 3) Model karnesi (walk-forward backtest): her varlık x hedef x model
CREATE OR REPLACE VIEW v_model_karnesi AS
SELECT m.ticker,
       a.name       AS varlik_adi,
       a.asset_type AS tur,
       CASE m.target WHEN 'up' THEN 'Yon' ELSE 'Kirilma' END AS hedef,
       replace(m.model_version, '_v1', '') AS model,
       CASE WHEN m.model_version IN ('majority_v1', 'naive_v1') THEN 'Baseline' ELSE 'Model' END AS tip,
       m.n_test, m.test_start, m.test_end,
       m.base_rate,
       m.accuracy, m.balanced_accuracy, m.roc_auc, m.pr_auc,
       m.precision_score, m.recall_score, m.f1,
       m.tn, m.fp, m.fn, m.tp,
       m.majority_accuracy, m.lift_vs_majority, m.z_vs_majority
FROM model_metrics m
JOIN assets a ON a.ticker = m.ticker;

-- 4) Confusion matrix için uzun format (Power BI "Matris" görseli için)
CREATE OR REPLACE VIEW v_confusion AS
SELECT ticker, varlik_adi, hedef, model, 'Gercek: Dusmedi/Yok' AS gercek, 'Tahmin: Dusmedi/Yok' AS tahmin, tn AS adet FROM v_model_karnesi
UNION ALL
SELECT ticker, varlik_adi, hedef, model, 'Gercek: Dusmedi/Yok', 'Tahmin: Yukseldi/Var', fp FROM v_model_karnesi
UNION ALL
SELECT ticker, varlik_adi, hedef, model, 'Gercek: Yukseldi/Var', 'Tahmin: Dusmedi/Yok', fn FROM v_model_karnesi
UNION ALL
SELECT ticker, varlik_adi, hedef, model, 'Gercek: Yukseldi/Var', 'Tahmin: Yukseldi/Var', tp FROM v_model_karnesi;

-- 5) Canlı tahmin karnesi: sonuçlanan tahminler birikir
--    ileri_donuk = tahmin, hedef günden önce (sabah 10:00'dan önce) ve veri gününden SONRA yazılmış mı?
--    Elle/öğleden sonra yapılan denemeleri bu bayrakla ayıklayabilirsin.
CREATE OR REPLACE VIEW v_canli_karne AS
SELECT l.ticker,
       a.name       AS varlik_adi,
       a.asset_type AS tur,
       l.trade_date AS veri_gunu,
       replace(l.model_version, '_v1', '') AS model,
       CASE WHEN l.model_version IN ('majority_v1', 'naive_v1') THEN 'Baseline' ELSE 'Model' END AS tip,
       l.prob_up AS olasilik_yukari, l.pred_label,
       l.prob_breakout AS olasilik_kirilma, l.pred_breakout,
       l.actual_label, l.actual_breakout,
       CASE WHEN l.actual_label IS NULL THEN 'Bekliyor' ELSE 'Sonuclandi' END AS durum,
       CASE WHEN l.actual_label IS NULL THEN NULL
            WHEN l.pred_label = l.actual_label THEN 1 ELSE 0 END AS yon_dogru,
       CASE WHEN l.actual_breakout IS NULL THEN NULL
            WHEN l.pred_breakout = l.actual_breakout THEN 1 ELSE 0 END AS kirilma_dogru,
       l.created_at AS yazilma_zamani,
       ((l.created_at AT TIME ZONE 'Europe/Istanbul')::time < TIME '10:00'
        AND (l.created_at AT TIME ZONE 'Europe/Istanbul')::date > l.trade_date) AS ileri_donuk
FROM live_predictions l
JOIN assets a ON a.ticker = l.ticker;

-- 6) Pipeline sağlığı: çalışma kayıtları
CREATE OR REPLACE VIEW v_pipeline_sagligi AS
SELECT r.run_id, r.job_name AS adim, r.ticker, a.name AS varlik_adi,
       r.started_at AS baslangic, r.finished_at AS bitis,
       r.status AS durum, r.rows_written AS yazilan_satir,
       round(extract(epoch FROM (r.finished_at - r.started_at))::numeric, 1) AS sure_sn,
       r.message AS mesaj
FROM etl_run_log r
LEFT JOIN assets a ON a.ticker = r.ticker;

-- 7) Veri kalitesi sorunları
CREATE OR REPLACE VIEW v_veri_kalitesi AS
SELECT q.issue_id, q.ticker, a.name AS varlik_adi, a.asset_type AS tur,
       q.trade_date AS tarih, q.rule AS kural, q.severity AS siddet,
       q.detail AS detay, q.detected_at AS tespit_zamani
FROM data_quality_issues q
JOIN assets a ON a.ticker = q.ticker;
