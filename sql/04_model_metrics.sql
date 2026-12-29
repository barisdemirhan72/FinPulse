-- Faz 5: model değerlendirme sonuçları (walk-forward, sadece örneklem dışı tahminler üzerinden).
-- IF NOT EXISTS: yeni kurulumda docker initdb ile, mevcut veritabanında
-- python scripts/apply_sql.py sql/04_model_metrics.sql ile güvenle çalışır.
--
-- Her satır: bir varlık x bir hedef (up / breakout) x bir model.
-- 'majority' ve 'naive' birer BASELINE'dır; gerçek modeller bunları geçmedikçe bir şey öğrenmemiş sayılır.
CREATE TABLE IF NOT EXISTS model_metrics (
    ticker              TEXT NOT NULL REFERENCES assets (ticker),
    target              TEXT NOT NULL CHECK (target IN ('up', 'breakout')),
    model_version       TEXT NOT NULL,              -- örn. 'lgbm_v1'
    n_test              INTEGER NOT NULL,           -- örneklem dışı tahmin sayısı
    test_start          DATE,
    test_end            DATE,
    base_rate           DOUBLE PRECISION,           -- test setinde pozitif sınıfın oranı
    accuracy            DOUBLE PRECISION,
    balanced_accuracy   DOUBLE PRECISION,
    roc_auc             DOUBLE PRECISION,
    pr_auc              DOUBLE PRECISION,           -- average precision; dengesiz hedefte asıl metrik
    precision_score     DOUBLE PRECISION,
    recall_score        DOUBLE PRECISION,
    f1                  DOUBLE PRECISION,
    tn                  INTEGER,                    -- confusion matrix
    fp                  INTEGER,
    fn                  INTEGER,
    tp                  INTEGER,
    majority_accuracy   DOUBLE PRECISION,           -- aynı test noktalarında "hep çoğunluk sınıfı" doğruluğu
    lift_vs_majority    DOUBLE PRECISION,           -- accuracy - majority_accuracy
    z_vs_majority       DOUBLE PRECISION,           -- lift / standart hata (yaklaşık; seriler bağımlı)
    computed_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (ticker, target, model_version)
);

CREATE INDEX IF NOT EXISTS idx_model_metrics_model ON model_metrics (model_version, target);
