"""Uygulama veritabanı bağlantısı. Streamlit'e bağımlı DEĞİLDİR (sohbet araçları ve testler de kullanır).

Güvenlik: .env içinde APP_DB_PASSWORD tanımlıysa uygulama SALT OKUNUR kullanıcıyla (varsayılan 'borsa_ro') bağlanır.
Böylece sohbet/arayüz hata yapsa ya da kötü niyetli bir metin karşısında kalsa bile veritabanına yazamaz.
Tanımlı değilse yönetici kullanıcıya geri döner (arayüz bunu kenar çubuğunda uyarır).
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def using_readonly() -> bool:
    return bool(os.getenv("APP_DB_PASSWORD"))


def build_url() -> URL:
    if using_readonly():
        user, password = os.getenv("APP_DB_USER", "borsa_ro"), os.environ["APP_DB_PASSWORD"]
    else:
        user, password = os.environ["POSTGRES_USER"], os.environ["POSTGRES_PASSWORD"]
    return URL.create(
        drivername="postgresql+psycopg2", username=user, password=password,
        host=os.getenv("POSTGRES_HOST", "localhost"), port=int(os.getenv("POSTGRES_PORT", "5433")),
        database=os.environ["POSTGRES_DB"])


@lru_cache(maxsize=1)
def get_engine():
    return create_engine(build_url(), pool_pre_ping=True, pool_size=3)


def query(sql: str, params: dict | None = None) -> pd.DataFrame:
    with get_engine().connect() as conn:
        return pd.read_sql(text(sql), conn, params=params or {})
