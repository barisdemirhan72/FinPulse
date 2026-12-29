"""Uygulama/sohbet için SALT OKUNUR bir veritabanı kullanıcısı oluşturur (idempotent).

Kullanım (proje klasöründe, .venv aktifken, Docker/veritabanı açıkken):
    1) .env dosyasına şunu ekle:   APP_DB_PASSWORD=guclu_bir_sifre     (özel karakter kullanma)
    2) python scripts/create_readonly_user.py

Kullanıcı sadece SELECT yapabilir, yazma denemeleri reddedilir; her sorgu 15 saniye ile sınırlıdır.
Aynı komutu tekrar çalıştırmak şifreyi günceller ve yetkileri yeniler.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from psycopg2 import sql  # noqa: E402

from src.config import get_engine  # noqa: E402

user = os.getenv("APP_DB_USER", "borsa_ro")
password = os.getenv("APP_DB_PASSWORD")
if not password:
    raise SystemExit("APP_DB_PASSWORD tanımlı değil. .env dosyasına APP_DB_PASSWORD=... satırını ekle.")

dbname = os.environ["POSTGRES_DB"]
fairy = get_engine().raw_connection()
conn = fairy.driver_connection          # gerçek psycopg2 bağlantısı (sarmalayıcıya autocommit yazmak işe yaramaz)
try:
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (user,))
    verb = "ALTER" if cur.fetchone() else "CREATE"
    cur.execute(sql.SQL("{} ROLE {} LOGIN PASSWORD {}").format(
        sql.SQL(verb), sql.Identifier(user), sql.Literal(password)))
    cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(dbname), sql.Identifier(user)))
    cur.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(user)))
    cur.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA public TO {}").format(sql.Identifier(user)))
    cur.execute(sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO {}").format(sql.Identifier(user)))
    cur.execute(sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(sql.Identifier(user)))
    cur.execute(sql.SQL("ALTER ROLE {} SET statement_timeout = '15s'").format(sql.Identifier(user)))
    cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (user,))
    if not cur.fetchone():
        raise SystemExit("Kullanıcı oluşturulamadı (yetki sorunu olabilir).")
finally:
    conn.autocommit = False
    fairy.close()
print(f"Hazır: '{user}' kullanıcısı yalnızca okuyabilir. .env içinde APP_DB_PASSWORD tanımlı kaldığı sürece "
      f"uygulama bu kullanıcıyla bağlanır.")
