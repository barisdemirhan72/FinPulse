"""Proje ayarları: .env dosyasını okur ve veritabanı bağlantısını (engine) üretir."""
import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import URL

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def get_db_url() -> URL:
    # URL.create kullanıyoruz: şifrede @, / gibi özel karakter olsa bile bağlantı bozulmaz.
    return URL.create(
        drivername="postgresql+psycopg2",
        username=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=int(os.getenv("POSTGRES_PORT", "5433")),
        database=os.environ["POSTGRES_DB"],
    )


def get_engine():
    return create_engine(get_db_url(), pool_pre_ping=True)
