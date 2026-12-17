"""Uygulama iş kuralları için ince servis katmanı."""
import random

from sqlalchemy import func, select

from dedektif.db.database import oturum
from dedektif.db.models import Bildirim, Degerlendirme, Favori, Urun


class BasitAsistanServisi:
    """Kurallara dayalı basit niyet algılama ve gerçek indirim önerileri."""

    def kategoriler(self) -> list[str]:
        with oturum() as s:
            return s.scalars(
                select(Urun.kategori).where(Urun.kategori.is_not(None))
                .distinct().order_by(Urun.kategori)
            ).all()

    def yanitla(self, soru: str, adet: int = 3) -> dict:
        metin = (soru or "").strip()
        metin_kucuk = metin.lower()
        kategoriler = self.kategoriler()

        if metin_kucuk in ("merhaba", "selam", "sa", "hey", "iyi günler"):
            return {
                "mesaj": "Merhaba! Bir kategori söyleyebilir veya kulaklık, saat gibi bir ürün adı isteyebilirsiniz.",
                "kategori": None,
                "urunler": [],
                "kategoriler": kategoriler,
            }
        if any(metin_kucuk.startswith(k) for k in ("kategori", "kategoriler", "neler var", "ne önerirsin")):
            liste = ", ".join(kategoriler[:12]) if kategoriler else "Henüz kategori bulunmuyor"
            return {
                "mesaj": f"Şu kategorileri inceleyebilirim: {liste}.",
                "kategori": None,
                "urunler": [],
                "kategoriler": kategoriler,
            }
        if any(k in metin_kucuk for k in ("yardım", "yardim", "nasıl çalış", "nasil calis")):
            return {
                "mesaj": "Kategori, örneğin “Elektronik”, veya ürün adı, örneğin “kulaklık öner”, yazabilirsiniz.",
                "kategori": None,
                "urunler": [],
                "kategoriler": kategoriler,
            }

        kategori = None
        for ad in kategoriler:
            if ad and ad.lower() in metin_kucuk:
                kategori = ad
                break

        urun_aramasi = None
        temiz = metin_kucuk
        for onek in ("ürün", "urun", "bana", "ara", "bul", "öner", "oner", "kategori", "göster"):
            temiz = temiz.replace(onek, " ")
        if kategori:
            temiz = temiz.replace(kategori.lower(), " ")
        aday = " ".join(temiz.split())
        if len(aday) >= 3:
            urun_aramasi = aday

        with oturum() as s:
            son = (
                select(Degerlendirme.urun_id, func.max(Degerlendirme.tarih).label("t"))
                .group_by(Degerlendirme.urun_id).subquery()
            )
            sorgu = (
                select(Urun, Degerlendirme)
                .join(son, son.c.urun_id == Urun.id)
                .join(Degerlendirme, (
                    Degerlendirme.urun_id == Urun.id
                ) & (Degerlendirme.tarih == son.c.t))
                .where(Degerlendirme.karar == "gercek")
            )
            if kategori:
                sorgu = sorgu.where(Urun.kategori.ilike(f"%{kategori}%"))
            if urun_aramasi:
                sorgu = sorgu.where(Urun.ad.ilike(f"%{urun_aramasi}%"))

            sonuc = s.execute(sorgu).all()

        oneriler = random.sample(list(sonuc), k=min(max(adet, 1), len(sonuc))) if sonuc else []
        if kategori:
            mesaj = f"{kategori} kategorisindeki güncel gerçek indirimlerden rastgele {len(oneriler)} öneri seçtim."
        elif urun_aramasi:
            mesaj = f"Aradığınız '{metin.strip()}' ile eşleşen gerçek indirim seçeneklerini listeledim."
        else:
            mesaj = f"Güncel gerçek indirimlerden rastgele {len(oneriler)} öneri seçtim."

        if not oneriler:
            mesaj = "Bu kategoride veya ürün aramasında şimdilik gerçek indirim bulunamadı."

        return {
            "mesaj": mesaj,
            "kategori": kategori,
            "urunler": [
                {
                    "id": urun.id,
                    "ad": urun.ad,
                    "kategori": urun.kategori,
                    "fiyat": degerlendirme.fiyat,
                    "liste_fiyati": degerlendirme.liste_fiyati,
                    "gercek_oran": degerlendirme.gercek_oran,
                    "image_url": urun.image_url,
                }
                for urun, degerlendirme in oneriler
            ],
            "kategoriler": kategoriler,
        }


class FavoriServisi:
    def listesi(self) -> list[Urun]:
        with oturum() as s:
            favori_ids = s.scalars(select(Favori.urun_id)).all()
            if not favori_ids:
                return []
            return s.scalars(select(Urun).where(Urun.id.in_(favori_ids)).order_by(Urun.ad)).all()

    def id_kumesi(self) -> set[int]:
        with oturum() as s:
            return set(s.scalars(select(Favori.urun_id)).all())

    def mi(self, urun_id: int) -> bool:
        with oturum() as s:
            return s.scalar(select(Favori.id).where(Favori.urun_id == urun_id)) is not None

    def degistir(self, urun_id: int) -> bool | None:
        with oturum() as s:
            urun = s.get(Urun, urun_id)
            if urun is None:
                return None
            favori = s.scalar(select(Favori).where(Favori.urun_id == urun_id))
            if favori:
                s.delete(favori)
                s.add(Bildirim(
                    urun_id=urun_id,
                    tur="favori_cikarildi",
                    baslik="Favorilerden çıkarıldı",
                    mesaj=f"{urun.ad} favori listenizden çıkarıldı.",
                ))
                return False
            s.add(Favori(urun_id=urun_id))
            s.add(Bildirim(
                urun_id=urun_id,
                tur="favori_eklendi",
                baslik="Favorilere eklendi",
                mesaj=f"{urun.ad} favori listenize eklendi.",
            ))
            return True

    def sil(self, urun_id: int) -> bool:
        with oturum() as s:
            favori = s.scalar(select(Favori).where(Favori.urun_id == urun_id))
            if favori is None:
                return False
            urun = s.get(Urun, urun_id)
            s.delete(favori)
            if urun:
                s.add(Bildirim(
                    urun_id=urun_id,
                    tur="favori_cikarildi",
                    baslik="Favorilerden çıkarıldı",
                    mesaj=f"{urun.ad} favori listenizden çıkarıldı.",
                ))
            return True
