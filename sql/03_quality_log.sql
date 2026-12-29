-- Faz 3: veri kalitesi sorunlarının kaydı.
-- IF NOT EXISTS sayesinde bu dosya hem yeni kurulumda (docker initdb) hem de
-- çalışan veritabanında (python scripts/apply_sql.py sql/03_quality_log.sql) güvenle çalışır.
--
-- severity:
--   reject  : satır elendi, prices_daily'ye girmedi
--   warning : satır kaldı ama şüpheli (insan incelemesi için)
--   error   : pipeline başarısız sayılır (bayat veri, çok fazla elenen satır vb.)
CREATE TABLE IF NOT EXISTS data_quality_issues (
    issue_id     BIGSERIAL PRIMARY KEY,
    detected_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    ticker       TEXT NOT NULL REFERENCES assets (ticker),
    trade_date   DATE,                              -- varlık geneli sorunlarda boş
    rule         TEXT NOT NULL,
    severity     TEXT NOT NULL CHECK (severity IN ('reject', 'warning', 'error')),
    detail       TEXT
);

CREATE INDEX IF NOT EXISTS idx_dq_issues_ticker_date ON data_quality_issues (ticker, trade_date);
CREATE INDEX IF NOT EXISTS idx_dq_issues_rule        ON data_quality_issues (rule, severity);
