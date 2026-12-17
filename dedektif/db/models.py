"""
DATA LAYER — E-Commerce Data Layer

Mimarideki dört veri türü burada tablo olarak tanımlanır:
  * Satıcı bilgileri        -> Satici
  * Ürün metaverileri       -> Urun
  * Ürün fiyat verileri ve
    tarihsel fiyat serileri -> FiyatNoktasi (her gün için bir satır)
Ek olarak sistemin ürettiği çıktılar:
  * Degerlendirme (her fiyat noktası için sahte indirim kararı)
  * Uyari ve Abonelik (Notification Agent için)

SQLAlchemy ORM kullanıyoruz: Python sınıfları <-> SQL tabloları.
"""
from datetime import date, datetime

from sqlalchemy import (Boolean, Date, DateTime, Float, ForeignKey, Integer,
                        String, Text, UniqueConstraint)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Satici(Base):
    __tablename__ = "satici"
    id: Mapped[int] = mapped_column(primary_key=True)
    ad: Mapped[str] = mapped_column(String(200))
    platform: Mapped[str] = mapped_column(String(100))  # ör. "Amazon (Kaggle)", "Trendyol"
    urunler: Mapped[list["Urun"]] = relationship(back_populates="satici")


class Urun(Base):
    __tablename__ = "urun"
    id: Mapped[int] = mapped_column(primary_key=True)
    dis_kimlik: Mapped[str] = mapped_column(String(100), unique=True)  # kaynak sistemdeki ürün kodu
    ad: Mapped[str] = mapped_column(String(500))
    kategori: Mapped[str] = mapped_column(String(200), default="Diğer")
    barkod: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)  # çoklu satıcı eşleştirme
    cabuk_bozulur: Mapped[bool] = mapped_column(Boolean, default=False)  # meyve-sebze kuralı için
    url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    image_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    para_birimi: Mapped[str] = mapped_column(String(5), default="₺")
    puan: Mapped[float | None] = mapped_column(Float, nullable=True)         # müşteri puanı (1-5)
    puan_sayisi: Mapped[int | None] = mapped_column(Integer, nullable=True)
    senaryo: Mapped[str | None] = mapped_column(String(50), nullable=True)  # yalnızca simülasyonda: gerçek etiket
    ml_aykirilik: Mapped[float | None] = mapped_column(Float, nullable=True)  # Isolation Forest skoru (0-1)
    ts_ml_aykirilik: Mapped[float | None] = mapped_column(Float, nullable=True)  # Zaman serisi ML skoru (0-1)
    satici_id: Mapped[int | None] = mapped_column(ForeignKey("satici.id"), nullable=True)

    satici: Mapped[Satici | None] = relationship(back_populates="urunler")
    fiyatlar: Mapped[list["FiyatNoktasi"]] = relationship(
        back_populates="urun", order_by="FiyatNoktasi.tarih", cascade="all, delete-orphan")


class FiyatNoktasi(Base):
    """Bir ürünün bir gündeki fiyatı.

    fiyat        : tüketicinin ödediği satış fiyatı
    liste_fiyati : sitede "üstü çizili" gösterilen eski fiyat (indirim yoksa None)
    sahte_etiketi: yalnızca simülasyonda bilinen gerçek durum (modeli ölçmek için)
    """
    __tablename__ = "fiyat_noktasi"
    __table_args__ = (UniqueConstraint("urun_id", "tarih", "kaynak"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    urun_id: Mapped[int] = mapped_column(ForeignKey("urun.id"), index=True)
    tarih: Mapped[date] = mapped_column(Date, index=True)
    fiyat: Mapped[float] = mapped_column(Float)
    liste_fiyati: Mapped[float | None] = mapped_column(Float, nullable=True)
    kaynak: Mapped[str] = mapped_column(String(30), default="kaggle")  # kaggle | simulasyon | kazima | manuel
    sahte_etiketi: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    urun: Mapped[Urun] = relationship(back_populates="fiyatlar")


class Degerlendirme(Base):
    """Anomali Tespiti Modülü'nün bir fiyat noktası için verdiği karar."""
    __tablename__ = "degerlendirme"
    id: Mapped[int] = mapped_column(primary_key=True)
    urun_id: Mapped[int] = mapped_column(ForeignKey("urun.id"), index=True)
    tarih: Mapped[date] = mapped_column(Date, index=True)
    fiyat: Mapped[float] = mapped_column(Float)
    liste_fiyati: Mapped[float | None] = mapped_column(Float, nullable=True)
    referans_fiyat: Mapped[float | None] = mapped_column(Float, nullable=True)
    iddia_oran: Mapped[float | None] = mapped_column(Float, nullable=True)
    gercek_oran: Mapped[float | None] = mapped_column(Float, nullable=True)
    pencere_gun: Mapped[int | None] = mapped_column(Integer, nullable=True)
    skor: Mapped[float] = mapped_column(Float, default=0)
    karar: Mapped[str] = mapped_column(String(20))  # sahte | supheli | gercek | indirim_yok | veri_yetersiz
    sicrama: Mapped[str | None] = mapped_column(String(20), nullable=True)  # ani_dusus | ani_artis
    kurallar_json: Mapped[str] = mapped_column(Text, default="[]")


class Abonelik(Base):
    __tablename__ = "abonelik"
    id: Mapped[int] = mapped_column(primary_key=True)
    eposta: Mapped[str] = mapped_column(String(200))
    urun_id: Mapped[int | None] = mapped_column(ForeignKey("urun.id"), nullable=True)  # None = tüm ürünler
    min_skor: Mapped[float] = mapped_column(Float, default=60)
    hedef_fiyat: Mapped[float | None] = mapped_column(Float, nullable=True)  # "bu fiyatın altına inince haber ver"
    dogrulanmis: Mapped[bool] = mapped_column(Boolean, default=True)
    dogrulama_token: Mapped[str | None] = mapped_column(String(128), nullable=True)


class Favori(Base):
    __tablename__ = "favori"
    __table_args__ = (UniqueConstraint("urun_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    urun_id: Mapped[int] = mapped_column(ForeignKey("urun.id", ondelete="CASCADE"), unique=True, index=True)


class Bildirim(Base):
    __tablename__ = "uygulama_bildirimi"
    id: Mapped[int] = mapped_column(primary_key=True)
    urun_id: Mapped[int | None] = mapped_column(ForeignKey("urun.id", ondelete="CASCADE"), nullable=True, index=True)
    tur: Mapped[str] = mapped_column(String(30))  # favori_eklendi | favori_cikarildi | fiyat_degisti
    baslik: Mapped[str] = mapped_column(String(200))
    mesaj: Mapped[str] = mapped_column(Text)
    okunmadi: Mapped[bool] = mapped_column(Boolean, default=True)
    olusturma: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class Uyari(Base):
    __tablename__ = "uyari"
    __table_args__ = (UniqueConstraint("urun_id", "tarih", "tur"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    urun_id: Mapped[int] = mapped_column(ForeignKey("urun.id"), index=True)
    tarih: Mapped[date] = mapped_column(Date)
    tur: Mapped[str] = mapped_column(String(30))  # sahte_indirim | fiyat_hatasi | hedef_fiyat
    skor: Mapped[float] = mapped_column(Float, default=0)
    mesaj: Mapped[str] = mapped_column(Text)
    olusturma: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    gonderildi: Mapped[bool] = mapped_column(Boolean, default=False)
