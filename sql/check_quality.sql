-- Faz 3 kontrol sorguları (DBeaver'da bir sorguyu seç, Ctrl+Enter).

-- 1) Ham -> temiz özeti: her varlıkta kaç satır var, kaçı elendi?
SELECT r.ticker,
       r.ham_satir,
       coalesce(c.temiz_satir, 0)               AS temiz_satir,
       r.ham_satir - coalesce(c.temiz_satir, 0) AS elenen
FROM (SELECT ticker, count(*) AS ham_satir FROM raw_prices GROUP BY ticker) r
LEFT JOIN (SELECT ticker, count(*) AS temiz_satir FROM prices_daily GROUP BY ticker) c USING (ticker)
ORDER BY r.ticker;

-- 2) Hangi kural kaç sorun üretti?
SELECT rule, severity, count(*) AS adet, count(DISTINCT ticker) AS varlik_sayisi
FROM data_quality_issues
GROUP BY rule, severity
ORDER BY severity, adet DESC;

-- 3) Hata düzeyindeki sorunlar (pipeline'ı başarısız yapanlar). Boş dönmesi iyidir.
SELECT ticker, trade_date, rule, detail
FROM data_quality_issues
WHERE severity = 'error'
ORDER BY ticker;

-- 4) Fiyat sıçramaları (inceleme listesi). Gerçek olaylar mı (kur şoku, savaş, kriz) veri hatası mı?
SELECT ticker, trade_date, detail
FROM data_quality_issues
WHERE rule = 'price_jump'
ORDER BY trade_date;

-- 5) Elenen tatil günü satırları: hisse başına kaç tane ve hangi tarihler?
SELECT ticker, count(*) AS elenen_gun, min(trade_date) AS ilk, max(trade_date) AS son
FROM data_quality_issues
WHERE rule = 'non_trading_day'
GROUP BY ticker
ORDER BY ticker;

-- 6) Temiz katmanda hâlâ tekrarlı satır var mı? (0 satır dönmeli)
SELECT ticker, trade_date, count(*)
FROM prices_daily
GROUP BY ticker, trade_date
HAVING count(*) > 1;

-- 7) Merak: BIST 100'de olup THYAO'da olmayan günler (eksik gün adayı)
SELECT trade_date FROM raw_prices WHERE ticker = 'XU100.IS'
EXCEPT
SELECT trade_date FROM raw_prices WHERE ticker = 'THYAO.IS'
ORDER BY 1;

-- 8) Temiz katmanda hisse takvimi ile endeks takvimi farkı (25 Aralık gibi günler kalmalı)
SELECT p.trade_date, count(*) AS hisse_sayisi, max(p.volume) AS max_hacim
FROM prices_daily p
WHERE p.ticker LIKE '%.IS' AND p.ticker NOT IN ('XU100.IS', 'XU030.IS')
  AND p.trade_date NOT IN (SELECT trade_date FROM prices_daily WHERE ticker = 'XU100.IS')
GROUP BY p.trade_date
ORDER BY p.trade_date;

-- 9) Tamamlanmamış bar (bugünün barı) ve geç gelen veri uyarıları
SELECT ticker, trade_date, rule, severity, detail
FROM data_quality_issues
WHERE rule IN ('incomplete_bar', 'late_data')
ORDER BY rule, ticker;

-- 10) Ham tabloda her varlığın son günü (temiz katmanla karşılaştır: fark = elenen/geç gelen)
SELECT r.ticker, r.ham_son_gun, c.temiz_son_gun
FROM (SELECT ticker, max(trade_date) AS ham_son_gun FROM raw_prices GROUP BY ticker) r
LEFT JOIN (SELECT ticker, max(trade_date) AS temiz_son_gun FROM prices_daily GROUP BY ticker) c USING (ticker)
ORDER BY r.ticker;
