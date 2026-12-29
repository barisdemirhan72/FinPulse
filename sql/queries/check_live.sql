-- Faz 6 kontrol sorguları (DBeaver'da bir sorguyu seç, Ctrl+Enter).

-- 1) En son canlı tahminler (varsayılan model: logreg_v1)
SELECT ticker, trade_date AS veri_gunu,
       round(prob_up::numeric, 3)       AS p_yukari,
       CASE pred_label WHEN 1 THEN 'YUKARI' ELSE 'ASAGI' END AS yon,
       round(prob_breakout::numeric, 3) AS p_kirilma,
       CASE pred_breakout WHEN 1 THEN 'KIRILMA?' ELSE '' END AS uyari
FROM live_predictions
WHERE model_version = 'logreg_v1'
  AND trade_date = (SELECT max(trade_date) FROM live_predictions l2 WHERE l2.ticker = live_predictions.ticker
                                                                      AND l2.model_version = 'logreg_v1')
ORDER BY p_kirilma DESC;

-- 2) Canlı karne: sonuçlanan tahminlerde doğruluk (yön) ve baseline (gerçek yükseliş oranına göre hep-çoğunluk)
SELECT model_version, count(*) AS n,
       round(avg((pred_label = actual_label)::int)::numeric, 3) AS dogruluk,
       round(greatest(avg(actual_label), 1 - avg(actual_label))::numeric, 3) AS hep_cogunluk_tavan
FROM live_predictions
WHERE actual_label IS NOT NULL
GROUP BY model_version ORDER BY model_version;

-- 3) Kırılma karnesi: uyarı verdiğimiz günlerde gerçekten kırılma oldu mu?
SELECT model_version, count(*) FILTER (WHERE pred_breakout = 1) AS uyari_sayisi,
       count(*) FILTER (WHERE pred_breakout = 1 AND actual_breakout = 1) AS isabet,
       round(avg(actual_breakout)::numeric, 3) AS genel_kirilma_orani
FROM live_predictions
WHERE actual_breakout IS NOT NULL
GROUP BY model_version ORDER BY model_version;

-- 4) Varlık başına en son canlı tahmin günü (güncellik kontrolü: hepsi yakın bir iş günü olmalı)
SELECT ticker, max(trade_date) AS son_canli_tahmin, count(DISTINCT trade_date) AS gun_sayisi
FROM live_predictions GROUP BY ticker ORDER BY ticker;

-- 5) Tekrar var mı? (0 satır dönmeli)
SELECT ticker, trade_date, model_version, count(*)
FROM live_predictions GROUP BY 1, 2, 3 HAVING count(*) > 1;

-- 6) Son çalışmalar
SELECT job_name, ticker, status, rows_written, started_at, left(message, 80) AS mesaj
FROM etl_run_log WHERE job_name = 'predict' ORDER BY run_id DESC LIMIT 20;
