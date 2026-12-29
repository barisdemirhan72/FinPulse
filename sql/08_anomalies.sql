-- Olağandışı piyasa hareketleri (anomaliler). Kalite sorunlarından (data_quality_issues = bozuk/eksik VERİ) farklıdır:
-- burada veri doğru, ama o gün varlık kendi geçmişine göre alışılmadık davranmış (ani şok, hacim patlaması, durağan fiyat...).
-- Aynı (varlık, gün, tür) tekrar taranırsa satır güncellenir, çoğalmaz. IF NOT EXISTS: iki kez çalıştırmak zararsız.
CREATE TABLE IF NOT EXISTS anomalies (
    ticker        TEXT NOT NULL REFERENCES assets (ticker),
    trade_date    DATE NOT NULL,
    anomaly_type  TEXT NOT NULL CHECK (anomaly_type IN ('return_shock', 'volume_spike', 'stale_price', 'date_gap')),
    severity      DOUBLE PRECISION NOT NULL,      -- tür içinde büyük = daha olağandışı (return_shock: z-skoru, volume_spike: kat sayısı...)
    value         DOUBLE PRECISION,               -- ölçülen değer (getiri, hacim, gün sayısı)
    description   TEXT NOT NULL,                  -- insan okunur açıklama
    detected_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (ticker, trade_date, anomaly_type)
);
CREATE INDEX IF NOT EXISTS idx_anomalies_date ON anomalies (trade_date DESC);
