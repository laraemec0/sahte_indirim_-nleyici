"""
TOOL LAYER — Veritabanı ORM aracı.

Tüm modüller veritabanına bu dosyadaki `oturum()` üzerinden erişir.
Böylece SQLite yerine PostgreSQL'e geçmek istersek tek satır değişir.
"""
from contextlib import contextmanager

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from dedektif import config
from dedektif.db.models import Base

_motor = None
_OturumFabrikasi = None


def motor_al(url: str | None = None):
    global _motor, _OturumFabrikasi
    if _motor is None or url is not None:
        _motor = create_engine(url or config.VERITABANI_URL, future=True)
        _OturumFabrikasi = sessionmaker(bind=_motor, expire_on_commit=False)
    return _motor


def tablolari_olustur(sifirla: bool = False, url: str | None = None):
    motor = motor_al(url)
    if sifirla:
        Base.metadata.drop_all(motor)
    Base.metadata.create_all(motor)
    # Mevcut SQLite veritabanlarında yeni eklenen sütunları güvenli biçimde tamamla
    mevcut_sutunlar = {c["name"] for c in inspect(motor).get_columns("urun")}
    eksikler = [
        ("barkod", "VARCHAR(64)"),
        ("ts_ml_aykirilik", "FLOAT"),
    ]
    with motor.begin() as baglanti:
        for ad, tip in eksikler:
            if ad not in mevcut_sutunlar:
                baglanti.execute(text(f"ALTER TABLE urun ADD COLUMN {ad} {tip}"))


@contextmanager
def oturum():
    """`with oturum() as s:` şeklinde kullanılır; hata olursa geri alır."""
    motor_al()
    s = _OturumFabrikasi()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
