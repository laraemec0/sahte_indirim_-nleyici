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
    urun_sutunlari = {c["name"] for c in inspect(motor).get_columns("urun")}
    urun_eksikler = [
        ("barkod", "VARCHAR(64)"),
        ("ts_ml_aykirilik", "FLOAT"),
        ("image_url", "VARCHAR(1000)"),
    ]
    with motor.begin() as baglanti:
        for ad, tip in urun_eksikler:
            if ad not in urun_sutunlari:
                baglanti.execute(text(f"ALTER TABLE urun ADD COLUMN {ad} {tip}"))
        abonelik_sutunlari = {c["name"] for c in inspect(motor).get_columns("abonelik")}
        for ad, tip in [
            ("dogrulanmis", "BOOLEAN DEFAULT 1"),
            ("dogrulama_token", "VARCHAR(128)"),
        ]:
            if ad not in abonelik_sutunlari:
                baglanti.execute(text(f"ALTER TABLE abonelik ADD COLUMN {ad} {tip}"))

        kategori_dosyalari = (
            ("elektronik", ("elektronik", "electronics")),
            ("bilgisayar", ("bilgisayar", "computer")),
            ("ev", ("ev", "home")),
            ("ofis", ("ofis", "office")),
            ("saglik", ("sağlık", "health")),
            ("oyuncak", ("oyuncak", "toy")),
        )
        urunler = baglanti.execute(text(
            "SELECT id, kategori, image_url FROM urun"
        )).mappings().all()
        for urun in urunler:
            if urun["image_url"]:
                continue
            kategori = (urun["kategori"] or "").lower()
            dosya = "diger"
            for aday_dosya, anahtarlar in kategori_dosyalari:
                if any(anahtar in kategori for anahtar in anahtarlar):
                    dosya = aday_dosya
                    break
            baglanti.execute(
                text("UPDATE urun SET image_url=:resim WHERE id=:id"),
                {"resim": f"/static/urun-gorselleri/{dosya}.svg", "id": urun["id"]},
            )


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
