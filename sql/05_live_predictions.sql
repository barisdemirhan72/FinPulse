-- Faz 6: CANLI tahminler (gerçekten görülmemiş veri üzerinde, her gün bir satır/varlık/model).
-- IF NOT EXISTS: python scripts/apply_sql.py sql/05_live_predictions.sql ile güvenle çalışır.
--
-- NEDEN predictions tablosundan AYRI?
--   predictions      = geçmişe dönük walk-forward (backtest) tahminleri. src.train her çalışınca yeniden üretir.
--   live_predictions = o gün, o günün verisiyle yapılan ve BİR DAHA DEĞİŞTİRİLMEYEN tahminler.
-- Karışsalardı, train.py yeniden çalışınca etiketi belli olan canlı tahminlerin üzerine backtest yazılır ve
-- "gerçekten ileriye dönük" kanıt kaybolurdu. Asıl dürüst başarı ölçüsü bu tablodur.
CREATE TABLE IF NOT EXISTS live_predictions (
    ticker          TEXT NOT NULL REFERENCES assets (ticker),
    trade_date      DATE NOT NULL,              -- tahminin dayandığı son veri günü (tahmin ertesi işlem günü içindir)
    model_version   TEXT NOT NULL,              -- 'majority_v1', 'logreg_v1', 'lgbm_v1' ...
    prob_up         DOUBLE PRECISION CHECK (prob_up BETWEEN 0 AND 1),
    pred_label      SMALLINT CHECK (pred_label IN (0, 1)),
    prob_breakout   DOUBLE PRECISION CHECK (prob_breakout BETWEEN 0 AND 1),
    pred_breakout   SMALLINT CHECK (pred_breakout IN (0, 1)),
    train_rows      INTEGER,                    -- modelin eğitildiği satır sayısı (izlenebilirlik)
    train_end       DATE,                       -- eğitimdeki son tarih
    actual_label    SMALLINT CHECK (actual_label IN (0, 1)),     -- ertesi gün yükseldi mi (sonradan dolar)
    actual_breakout SMALLINT CHECK (actual_breakout IN (0, 1)),  -- ertesi gün kırılma oldu mu (sonradan dolar)
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (ticker, trade_date, model_version)
);

CREATE INDEX IF NOT EXISTS idx_live_predictions_date ON live_predictions (trade_date);
