"""
AGENT LAYER — Price Tracker Agent'ı

Görevi: Fiyat verisini toplamak, doğrulatmak ve veri katmanına yazmak.
Kullandığı modüller: Web Scraping Modülü -> Veri Doğrulama Modülü -> (ORM)
"""
import hashlib
import random
from datetime import date

from sqlalchemy import delete, select

from dedektif import config
from dedektif.data.gecmis_simulatoru import gecmis_uret
from dedektif.db.database import oturum
from dedektif.db.models import (Abonelik, Bildirim, Degerlendirme, Favori, FiyatNoktasi, Satici,
                                Urun, Uyari)
from dedektif.workflow import scraping, validation
from dedektif.workflow.anomaly import kesitsel_aykirilik


def _kategori_gorsel_url(kategori: str | None) -> str:
    metin = (kategori or "").lower()
    if "elektronik" in metin:
        return "/static/urun-gorselleri/elektronik.svg"
    if "bilgisayar" in metin or "computer" in metin:
        return "/static/urun-gorselleri/bilgisayar.svg"
    if "ev" in metin or "kitchen" in metin or "home" in metin:
        return "/static/urun-gorselleri/ev.svg"
    if "ofis" in metin or "office" in metin:
        return "/static/urun-gorselleri/ofis.svg"
    if "sağlık" in metin or "health" in metin:
        return "/static/urun-gorselleri/saglik.svg"
    if "oyuncak" in metin or "toy" in metin or "game" in metin:
        return "/static/urun-gorselleri/oyuncak.svg"
    return "/static/urun-gorselleri/diger.svg"


class PriceTrackerAgent:
    ad = "Price Tracker Agent"

    def __init__(self, gunluk=print):
        self.log = gunluk

    # ------------------------------------------------------------------
    def toplu_yukle(self, yol=None, simule_et: bool = True, bitis: date | None = None) -> dict:
        """Kaggle CSV -> doğrulama -> ML skoru -> veritabanı (+ isteğe bağlı fiyat geçmişi simülasyonu)."""
        df, kaynak = scraping.toplu_veri_cek(yol)
        self.log(f"[{self.ad}] Veri kaynağı: {kaynak} ({len(df)} satır)")
        df, rapor = validation.tablo_dogrula(df)
        self.log(f"[{self.ad}] Doğrulama:\n{rapor.ozet()}")
        df["ml_aykirilik"] = kesitsel_aykirilik(df)

        bitis = bitis or date.today()
        rnd = random.Random(config.RASTGELE_TOHUM)
        senaryo_sayac: dict[str, int] = {}
        with oturum() as s:
            # Önceki toplu yüklemeyi temizle (kazıma ile eklenen ürünler korunur)
            eski = select(Urun.id).where(Urun.dis_kimlik.not_like("url:%"))
            s.execute(delete(Favori).where(Favori.urun_id.in_(eski)))
            for tablo in (Degerlendirme, Uyari, FiyatNoktasi):
                s.execute(delete(tablo).where(tablo.urun_id.in_(eski)))
            s.execute(delete(Abonelik).where(Abonelik.urun_id.in_(eski)))
            s.execute(delete(Urun).where(Urun.dis_kimlik.not_like("url:%")))
            satici = s.scalar(select(Satici).where(Satici.ad == "Amazon (Kaggle)"))
            if not satici:
                satici = Satici(ad="Amazon (Kaggle)", platform="Amazon.in")
                s.add(satici)
                s.flush()

            for r in df.itertuples():
                u = Urun(dis_kimlik=r.dis_kimlik, ad=r.ad[:500], kategori=r.kategori,
                         url=r.url or None, para_birimi=r.para_birimi,
                         image_url=getattr(r, "image_url", None) or _kategori_gorsel_url(r.kategori),
                         puan=None if r.puan != r.puan else float(r.puan),
                         puan_sayisi=None if r.puan_sayisi != r.puan_sayisi else int(r.puan_sayisi),
                         ml_aykirilik=float(r.ml_aykirilik), satici_id=satici.id)
                s.add(u)
                s.flush()
                if simule_et:
                    senaryo, satirlar = gecmis_uret(r.fiyat, r.liste_fiyati, bitis,
                                                    config.SIMULASYON_GUN_SAYISI, rnd)
                    u.senaryo = senaryo
                    senaryo_sayac[senaryo] = senaryo_sayac.get(senaryo, 0) + 1
                    s.add_all([FiyatNoktasi(urun_id=u.id, kaynak="simulasyon", **x) for x in satirlar])
                else:
                    s.add(FiyatNoktasi(urun_id=u.id, tarih=bitis, fiyat=r.fiyat,
                                       liste_fiyati=r.liste_fiyati, kaynak="kaggle"))
        self.log(f"[{self.ad}] {len(df)} ürün kaydedildi. Senaryolar: {senaryo_sayac or '-'}")
        return {
            "kaynak": kaynak,
            "urun_sayisi": len(df),
            "tohum": config.RASTGELE_TOHUM,
            "simulasyon_gun_sayisi": config.SIMULASYON_GUN_SAYISI if simule_et else None,
            "dogrulama": rapor,
            "senaryolar": senaryo_sayac,
        }

    # ------------------------------------------------------------------
    def url_takip_et(self, url: str, selenium_kullan: bool = False, tarih: date | None = None) -> dict:
        """Canlı bir ürün sayfasını kazır ve bugünün fiyatını geçmişe ekler."""
        sonuc = scraping.canli_veri_cek(url, selenium_kullan)
        if sonuc.hata:
            return {"basarili": False, "hata": sonuc.hata}
        return self.gozlem_ekle_url(url, sonuc.ad, sonuc.fiyat, sonuc.liste_fiyati,
                                    sonuc.para_birimi, tarih, kaynak="kazima", image_url=sonuc.image_url)

    def gozlem_ekle_url(self, url, ad, fiyat, liste_fiyati, para_birimi=None,
                        tarih: date | None = None, kaynak="kazima", image_url: str | None = None) -> dict:
        tarih = tarih or date.today()
        kimlik = "url:" + hashlib.sha1(url.encode()).hexdigest()[:16]
        with oturum() as s:
            u = s.scalar(select(Urun).where(Urun.dis_kimlik == kimlik))
            if not u:
                u = Urun(dis_kimlik=kimlik, ad=(ad or url)[:500], kategori="Takip edilen", url=url,
                         para_birimi={"TRY": "₺", "USD": "$", "EUR": "€"}.get(para_birimi or "TRY", "₺"),
                         image_url=image_url or _kategori_gorsel_url("Takip edilen"))
                s.add(u)
                s.flush()
            elif image_url and not u.image_url:
                u.image_url = image_url
            onceki = s.scalar(select(FiyatNoktasi).where(FiyatNoktasi.urun_id == u.id)
                              .order_by(FiyatNoktasi.tarih.desc()).limit(1))
            karsilastirma = onceki
            if onceki and onceki.tarih == tarih:
                karsilastirma = s.scalar(
                    select(FiyatNoktasi).where(FiyatNoktasi.urun_id == u.id,
                                               FiyatNoktasi.tarih < tarih)
                    .order_by(FiyatNoktasi.tarih.desc()).limit(1)
                )
            kontrol = validation.gozlem_dogrula(fiyat, liste_fiyati, onceki.fiyat if onceki else None)
            if not kontrol.gecerli:
                return {"basarili": False, "hata": f"Doğrulama: {kontrol.neden}", "urun_id": u.id}
            favori_mi = s.scalar(select(Favori.id).where(Favori.urun_id == u.id)) is not None
            if favori_mi and karsilastirma and abs(karsilastirma.fiyat - fiyat) > 0.0001:
                yon = "arttı" if fiyat > karsilastirma.fiyat else "düştü"
                s.add(Bildirim(
                    urun_id=u.id,
                    tur="fiyat_degisti",
                    baslik="Favori ürünün fiyatı değişti",
                    mesaj=f"{u.ad}: fiyat {u.para_birimi}{karsilastirma.fiyat:,.2f}'den "
                          f"{u.para_birimi}{fiyat:,.2f}'ye {yon}.",
                ))
            mevcut = s.scalar(select(FiyatNoktasi).where(FiyatNoktasi.urun_id == u.id,
                                                         FiyatNoktasi.tarih == tarih))
            if mevcut:  # aynı gün ikinci kez kazındıysa güncelle
                mevcut.fiyat, mevcut.liste_fiyati, mevcut.kaynak = fiyat, liste_fiyati, kaynak
            else:
                s.add(FiyatNoktasi(urun_id=u.id, tarih=tarih, fiyat=fiyat,
                                   liste_fiyati=liste_fiyati, kaynak=kaynak))
            return {"basarili": True, "urun_id": u.id, "uyari": kontrol.neden or None}
