-- DBeaver'da çalıştırmak için kontrol sorguları.
-- Bir sorguyu seç ve Ctrl+Enter ile çalıştır.

-- 1) Her varlık için kaç gün veri var, hangi tarih aralığı?
SELECT ticker,
       count(*)        AS gun_sayisi,
       min(trade_date) AS ilk_tarih,
       max(trade_date) AS son_tarih
FROM raw_prices
GROUP BY ticker
ORDER BY ticker;

-- 2) Idempotency testi: tekrarlı satır olmamalı. Sonuç 0 satır dönmeli.
SELECT ticker, trade_date, count(*)
FROM raw_prices
GROUP BY ticker, trade_date
HAVING count(*) > 1;

-- 3) Pipeline çalışma geçmişi (en yeni üstte). Hatalar 'failed' olarak görünür.
SELECT run_id, ticker, status, rows_written,
       started_at, finished_at - started_at AS sure, message
FROM etl_run_log
ORDER BY run_id DESC
LIMIT 50;

-- 4) Close ile Adj Close farkı: bedelsiz/temettü olan hisselerde eski tarihlerde fark görülür.
SELECT trade_date, close, adj_close, round((adj_close / close)::numeric, 4) AS oran
FROM raw_prices
WHERE ticker = 'THYAO.IS'
ORDER BY trade_date
LIMIT 10;

-- 5) Hafta sonu işlem gören varlık: sadece BTC-USD'nin Cumartesi/Pazar satırı olmalı.
SELECT ticker, count(*) AS hafta_sonu_gun
FROM raw_prices
WHERE extract(isodow FROM trade_date) IN (6, 7)
GROUP BY ticker
ORDER BY hafta_sonu_gun DESC;
