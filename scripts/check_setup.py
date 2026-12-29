"""Kurulum testi: her şeyin doğru kurulduğunu adım adım kontrol eder.

Çalıştırma (proje klasöründe, sanal ortam aktifken):
    python scripts/check_setup.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

EXPECTED_TABLES = {
    "assets", "raw_prices", "prices_daily",
    "features_daily", "predictions", "etl_run_log",
}
failed = False


def ok(msg):
    print(f"[OK]    {msg}")


def fail(msg, hint=""):
    global failed
    failed = True
    print(f"[HATA]  {msg}")
    if hint:
        print(f"        -> {hint}")


def warn(msg):
    print(f"[UYARI] {msg}")


# 1) Python sürümü
if sys.version_info >= (3, 10):
    ok(f"Python {sys.version.split()[0]}")
else:
    fail(f"Python {sys.version.split()[0]} çok eski", "Python 3.10 veya üstünü kur.")

# 2) Paketler
for pkg in ["pandas", "numpy", "yfinance", "sqlalchemy", "psycopg2", "dotenv", "sklearn", "lightgbm"]:
    try:
        __import__(pkg)
        ok(f"paket: {pkg}")
    except ImportError:
        fail(f"paket eksik: {pkg}", "pip install -r requirements.txt")

# 3) .env
if (ROOT / ".env").exists():
    ok(".env dosyası var")
else:
    fail(".env dosyası yok", "copy .env.example .env  (sonra şifreyi düzenle)")
    sys.exit(1)

# 4) Veritabanı bağlantısı
try:
    from sqlalchemy import text
    from src.config import get_engine

    engine = get_engine()
    with engine.connect() as conn:
        version = conn.execute(text("SELECT version()")).scalar()
        ok(f"veritabanına bağlanıldı: {version.split(',')[0]}")

        tables = {
            r[0] for r in conn.execute(text(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
            ))
        }
        missing = EXPECTED_TABLES - tables
        if missing:
            fail(f"eksik tablolar: {sorted(missing)}",
                 "SQL dosyaları sadece ilk kurulumda çalışır. Sıfırlamak için: docker compose down -v ; docker compose up -d")
        else:
            ok(f"{len(EXPECTED_TABLES)} tablo mevcut")

        if "assets" in tables:
            n = conn.execute(text("SELECT count(*) FROM assets")).scalar()
            (ok if n == 16 else warn)(f"assets tablosunda {n} varlık var (beklenen: 16)")

        has_airflow_db = conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname = 'airflow'")
        ).scalar()
        (ok if has_airflow_db else warn)("airflow veritabanı " + ("hazır" if has_airflow_db else "yok"))
except Exception as exc:  # noqa: BLE001
    fail(f"veritabanı hatası: {exc}",
         "Docker Desktop açık mı? 'docker compose ps' ile container'ın 'healthy' olduğunu kontrol et.")

# 5) yfinance ile gerçek veri çekme (internet gerekir)
try:
    import yfinance as yf

    # auto_adjust=False: hem 'Close' hem 'Adj Close' sütunlarını ayrı ayrı almak için.
    df = yf.download("THYAO.IS", period="5d", auto_adjust=False, progress=False)
    if df is None or df.empty:
        warn("yfinance boş veri döndürdü (internet veya Yahoo geçici sorunu olabilir, tekrar dene)")
    else:
        cols = [c[0] if isinstance(c, tuple) else c for c in df.columns]
        ok(f"yfinance çalışıyor: THYAO.IS için {len(df)} satır, sütunlar: {cols}")
except Exception as exc:  # noqa: BLE001
    warn(f"yfinance testi başarısız: {exc}")

print()
if failed:
    print("Bazı kontroller başarısız. Yukarıdaki [HATA] satırlarını çöz ve scripti tekrar çalıştır.")
    sys.exit(1)
print("Her şey hazır. Faz 2'ye (ingestion) geçebiliriz.")
