-- Faz 4 kontrol sorguları (DBeaver'da bir sorguyu seç, Ctrl+Enter).

-- 1) Her varlık için özellik satırı sayısı, prices_daily ile aynı olmalı (fark 0)
SELECT p.ticker, p.fiyat_satiri, f.ozellik_satiri, p.fiyat_satiri - f.ozellik_satiri AS fark
FROM (SELECT ticker, count(*) AS fiyat_satiri FROM prices_daily GROUP BY ticker) p
LEFT JOIN (SELECT ticker, count(*) AS ozellik_satiri FROM features_daily GROUP BY ticker) f USING (ticker)
ORDER BY p.ticker;

-- 2) Hedef değişken dengesi: yükseliş günü oranı ~%50, kırılma oranı küçük olur (sınıf dengesizliği).
SELECT ticker,
       count(target_up_1d)                          AS etiketli_gun,
       round(100 * avg(target_up_1d), 1)            AS yukselis_yuzde,
       round(100 * avg(target_breakout_1d), 1)      AS kirilma_yuzde
FROM features_daily
GROUP BY ticker
ORDER BY ticker;

-- 3) SIZINTI KONTROLÜ: her varlığın son satırının hedefi BOŞ olmalı (yarın henüz bilinmiyor).
SELECT ticker, max(trade_date) AS son_gun,
       bool_and(target_up_1d IS NULL) FILTER (WHERE trade_date = (SELECT max(trade_date) FROM features_daily f2 WHERE f2.ticker = f.ticker)) AS son_hedef_bos
FROM features_daily f
GROUP BY ticker
ORDER BY ticker;

-- 4) Makul aralık kontrolü: RSI 0-100 arası olmalı; negatif volatilite/ATR olmamalı. 0 satır dönmeli.
SELECT ticker, trade_date, rsi_14, vol_20, atr_14
FROM features_daily
WHERE rsi_14 < 0 OR rsi_14 > 100 OR vol_20 < 0 OR atr_14 < 0;

-- 5) THYAO.IS son 10 gün: fiyat, ortalamalar, momentum (Power BI panelinin ham hali)
SELECT f.trade_date, round(p.adj_close::numeric, 2) AS adj_close,
       round(f.sma_20::numeric, 2) AS sma_20, round(f.sma_50::numeric, 2) AS sma_50,
       round(f.rsi_14::numeric, 1) AS rsi_14, round(f.macd_hist::numeric, 3) AS macd_hist,
       round((f.vol_20 * sqrt(252) * 100)::numeric, 1) AS yillik_vol_yuzde
FROM features_daily f
JOIN prices_daily p USING (ticker, trade_date)
WHERE f.ticker = 'THYAO.IS'
ORDER BY f.trade_date DESC
LIMIT 10;

-- 6) Golden cross (SMA 20, SMA 50'yi yukarı kesti) olan günler: THYAO.IS
SELECT trade_date
FROM (SELECT trade_date, sma_20 > sma_50 AS ust,
             lag(sma_20 > sma_50) OVER (ORDER BY trade_date) AS onceki_ust
      FROM features_daily WHERE ticker = 'THYAO.IS' AND sma_50 IS NOT NULL) x
WHERE ust AND onceki_ust = false
ORDER BY trade_date DESC
LIMIT 10;
