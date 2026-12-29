-- Faz 9: haber başlıkları (bağlam amaçlı). IF NOT EXISTS: python scripts/apply_sql.py sql/07_news.sql ile güvenle çalışır.
-- Bunlar modele GİRDİ DEĞİLDİR; sohbet/arayüzde "bugün neler konuşuluyor" bağlamı olarak gösterilir.
CREATE TABLE IF NOT EXISTS news_headlines (
    ticker        TEXT NOT NULL REFERENCES assets (ticker),
    link          TEXT NOT NULL,               -- haberin adresi (aynı haber tekrar yazılmasın diye anahtarın parçası)
    published_at  TIMESTAMPTZ,
    title         TEXT NOT NULL,
    summary       TEXT,
    publisher     TEXT,
    fetched_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (ticker, link)
);
CREATE INDEX IF NOT EXISTS idx_news_published ON news_headlines (published_at DESC);
