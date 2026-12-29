"""Bir .sql dosyasını çalışan veritabanına uygular (docker'ı sıfırlamadan şema eklemek için).

Kullanım (proje klasöründe, .venv aktifken):
    python scripts/apply_sql.py sql/03_quality_log.sql

Not: sql/ klasöründeki dosyalar docker tarafından sadece İLK kurulumda çalışır.
Veri kaybetmeden yeni tablo eklemek için bu script kullanılır
(gerçek projelerde buna "migration" denir). Dosyalar IF NOT EXISTS ile yazıldığı için
aynı dosyayı iki kez çalıştırmak zararsızdır.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config import get_engine  # noqa: E402

if len(sys.argv) != 2:
    raise SystemExit("Kullanım: python scripts/apply_sql.py <dosya.sql>")

path = Path(sys.argv[1])
if not path.is_absolute():
    path = ROOT / path
if not path.exists():
    raise SystemExit(f"Dosya bulunamadı: {path}")

sql = path.read_text(encoding="utf-8-sig")
with get_engine().begin() as conn:      # tek transaction: hata olursa hiçbiri uygulanmaz
    conn.exec_driver_sql(sql)
print(f"Uygulandı: {path.name}")
