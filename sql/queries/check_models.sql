-- Faz 5 kontrol sorguları (DBeaver'da bir sorguyu seç, Ctrl+Enter).

-- 1) YÖN hedefi: her modelin doğruluğu, baseline'a (hep çoğunluk sınıfı) göre farkı ve z skoru
SELECT ticker, model_version, n_test,
       round(accuracy::numeric, 3)          AS dogruluk,
       round(majority_accuracy::numeric, 3) AS baseline,
       round(lift_vs_majority::numeric, 3)  AS fark,
       round(z_vs_majority::numeric, 2)     AS z,
       round(roc_auc::numeric, 3)           AS roc_auc
FROM model_metrics
WHERE target = 'up'
ORDER BY ticker, model_version;

-- 2) Model karşılaştırması (tüm varlıklar üzerinden ortalama), yön hedefi
SELECT model_version,
       round(avg(accuracy)::numeric, 3)          AS ort_dogruluk,
       round(avg(lift_vs_majority)::numeric, 3)  AS ort_fark,
       count(*) FILTER (WHERE lift_vs_majority > 0) AS baseline_gecen_varlik,
       count(*)                                   AS varlik,
       round(avg(roc_auc)::numeric, 3)           AS ort_roc_auc
FROM model_metrics
WHERE target = 'up'
GROUP BY model_version
ORDER BY ort_fark DESC;

-- 3) KIRILMA hedefi: PR-AUC pozitif sınıf oranının (base_rate) ne kadar üstünde?
SELECT ticker, model_version, round(base_rate::numeric, 3) AS pozitif_oran,
       round(pr_auc::numeric, 3) AS pr_auc, round(roc_auc::numeric, 3) AS roc_auc,
       round(precision_score::numeric, 3) AS precision, round(recall_score::numeric, 3) AS recall
FROM model_metrics
WHERE target = 'breakout' AND model_version IN ('logreg_min_v1', 'logreg_v1', 'lgbm_v1')
ORDER BY ticker, model_version;

-- 4) Confusion matrix (Power BI için): THYAO.IS, LightGBM, yön
SELECT ticker, model_version, tn, fp, fn, tp
FROM model_metrics
WHERE ticker = 'THYAO.IS' AND target = 'up' AND model_version = 'lgbm_v1';

-- 5) Yıllara göre yön doğruluğu (rejim değişimi): LightGBM, tüm varlıklar
SELECT extract(year FROM trade_date)::int AS yil,
       count(*) AS tahmin,
       round(avg((pred_label = actual_label)::int)::numeric, 3) AS dogruluk,
       round(avg(actual_label)::numeric, 3)                    AS yukselis_orani
FROM predictions
WHERE model_version = 'lgbm_v1' AND actual_label IS NOT NULL
GROUP BY 1
ORDER BY 1;

-- 6) SIZINTI KONTROLÜ: ilk tahmin tarihi, her varlığın ilk ~3 yıllık eğitim penceresinden sonra olmalı
SELECT ticker, min(trade_date) AS ilk_tahmin, count(*) AS tahmin_sayisi
FROM predictions
WHERE model_version = 'lgbm_v1'
GROUP BY ticker
ORDER BY ticker;

-- 7) predictions tablosunda tekrar var mı? (0 satır dönmeli)
SELECT ticker, trade_date, model_version, count(*)
FROM predictions
GROUP BY ticker, trade_date, model_version
HAVING count(*) > 1;
