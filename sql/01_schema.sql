-- =====================================================================
-- 01_schema.sql  |  Borsa Pipeline - Veritabanı şeması (Faz 1)
--
-- Katmanlı mimari (raw -> clean -> features -> predictions):
--   assets         : takip edilen varlıkların listesi (boyut tablosu)
--   raw_prices     : API'den gelen veri, DOKUNULMADAN saklanır
--   prices_daily   : doğrulanmış/temizlenmiş fiyatlar
--   features_daily : teknik göstergeler + hedef değişkenler
--   predictions    : modelin günlük tahminleri
--   etl_run_log    : her pipeline çalışmasının kaydı (izlenebilirlik)
--
-- Önemli tasarım kararı: (ticker, trade_date) PRIMARY KEY'dir.
-- Bu sayede aynı gün script 3 kez çalışsa da tekrarlı satır oluşmaz;
-- Python tarafında "INSERT ... ON CONFLICT DO UPDATE" (upsert) ile yazacağız (idempotency).
--
-- Fiyatlar için DOUBLE PRECISION kullanıyoruz: piyasa verisi analiz/ML içindir,
-- muhasebe değildir; kuruş hassasiyeti gerekmez ve pandas ile uyumludur.
-- =====================================================================

-- ---------- 1) Varlık listesi ----------
CREATE TABLE assets (
    ticker      TEXT PRIMARY KEY,                 -- yfinance sembolü, örn. THYAO.IS
    name        TEXT NOT NULL,
    asset_type  TEXT NOT NULL
                CHECK (asset_type IN ('index', 'equity', 'fx', 'commodity', 'crypto')),
    currency    TEXT,                             -- fiyatın para birimi
    is_active   BOOLEAN NOT NULL DEFAULT TRUE     -- false yaparsak pipeline atlar, veri silinmez
);

-- ---------- 2) Ham veri katmanı (raw) ----------
-- Kasıtlı olarak kısıt koymuyoruz: API ne verdiyse onu saklarız.
-- Bozuk veri bulursak kaynağı buradan görüp inceleyebiliriz.
CREATE TABLE raw_prices (
    ticker       TEXT NOT NULL REFERENCES assets (ticker),
    trade_date   DATE NOT NULL,
    open         DOUBLE PRECISION,
    high         DOUBLE PRECISION,
    low          DOUBLE PRECISION,
    close        DOUBLE PRECISION,
    adj_close    DOUBLE PRECISION,
    volume       BIGINT,
    source       TEXT NOT NULL DEFAULT 'yfinance',
    ingested_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (ticker, trade_date)
);

-- ---------- 3) Temiz veri katmanı ----------
-- Burada kısıtlar var: kalite kontrolünden geçemeyen satır buraya giremez.
CREATE TABLE prices_daily (
    ticker       TEXT NOT NULL REFERENCES assets (ticker),
    trade_date   DATE NOT NULL,
    open         DOUBLE PRECISION,
    high         DOUBLE PRECISION,
    low          DOUBLE PRECISION,
    close        DOUBLE PRECISION NOT NULL,
    adj_close    DOUBLE PRECISION NOT NULL,
    volume       BIGINT,                          -- döviz/endekslerde 0 veya boş olabilir
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (ticker, trade_date),
    CHECK (close > 0 AND adj_close > 0),
    CHECK (high IS NULL OR low IS NULL OR high >= low)
);

-- ---------- 4) Özellik katmanı ----------
-- DİKKAT (data leakage): Göstergeler sadece o güne (dahil) kadar olan veriden hesaplanır.
-- "target_*" sütunları ise GELECEĞE bakar; bunlar sadece eğitimde etiket (y) olarak kullanılır,
-- asla model girdisi (X) olarak kullanılmaz.
CREATE TABLE features_daily (
    ticker              TEXT NOT NULL REFERENCES assets (ticker),
    trade_date          DATE NOT NULL,

    -- Girdi özellikleri (X): sadece geçmiş + bugün
    log_return_1d       DOUBLE PRECISION,
    sma_20              DOUBLE PRECISION,
    sma_50              DOUBLE PRECISION,
    ema_12              DOUBLE PRECISION,
    ema_26              DOUBLE PRECISION,
    rsi_14              DOUBLE PRECISION,
    macd                DOUBLE PRECISION,
    macd_signal         DOUBLE PRECISION,
    macd_hist           DOUBLE PRECISION,
    vol_20              DOUBLE PRECISION,         -- 20 günlük log getiri std (günlük, yıllıklandırılmamış)
    atr_14              DOUBLE PRECISION,
    bb_upper            DOUBLE PRECISION,
    bb_lower            DOUBLE PRECISION,
    bb_width            DOUBLE PRECISION,

    -- Etiketler (y): GELECEĞE bakar, X olarak KULLANMA
    target_up_1d        SMALLINT CHECK (target_up_1d IN (0, 1)),        -- ertesi gün kapanış > bugün kapanış
    target_breakout_1d  SMALLINT CHECK (target_breakout_1d IN (0, 1)),  -- tanımı Faz 4'te netleşecek

    computed_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (ticker, trade_date)
);

-- ---------- 5) Tahmin katmanı ----------
-- trade_date = tahminin yapıldığı gün (o günün kapanışına kadar olan veriyle).
-- actual_label, ertesi gün gerçekleşince sonradan doldurulur (başarı oranı için).
CREATE TABLE predictions (
    ticker          TEXT NOT NULL REFERENCES assets (ticker),
    trade_date      DATE NOT NULL,
    model_version   TEXT NOT NULL,                -- örn. 'lgbm_v1'; modelleri karşılaştırmak için
    prob_up         DOUBLE PRECISION CHECK (prob_up BETWEEN 0 AND 1),
    pred_label      SMALLINT CHECK (pred_label IN (0, 1)),
    prob_breakout   DOUBLE PRECISION CHECK (prob_breakout BETWEEN 0 AND 1),
    actual_label    SMALLINT CHECK (actual_label IN (0, 1)),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (ticker, trade_date, model_version)
);

-- ---------- 6) Çalışma kaydı ----------
CREATE TABLE etl_run_log (
    run_id        BIGSERIAL PRIMARY KEY,
    job_name      TEXT NOT NULL,                  -- 'ingest', 'features', 'predict' ...
    ticker        TEXT,
    started_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at   TIMESTAMPTZ,
    status        TEXT NOT NULL CHECK (status IN ('running', 'success', 'failed')),
    rows_written  INTEGER,
    message       TEXT                            -- hata olursa mesajı buraya yazarız
);

-- ---------- İndeksler ----------
-- PRIMARY KEY (ticker, trade_date) "ticker ile ara" sorgularını zaten hızlandırır.
-- Aşağıdakiler "belirli bir gün için tüm varlıklar" sorguları içindir (Power BI günlük panel).
CREATE INDEX idx_prices_daily_date    ON prices_daily (trade_date);
CREATE INDEX idx_features_daily_date  ON features_daily (trade_date);
CREATE INDEX idx_predictions_date     ON predictions (trade_date);
CREATE INDEX idx_etl_run_log_started  ON etl_run_log (started_at DESC);
