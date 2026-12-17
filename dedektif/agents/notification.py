"""
AGENT LAYER — Notification Agent'ı

Görevi: Değerlendirme sonuçlarından uyarı üretmek ve abonelere iletmek.
  * Sahte indirim (karar = sahte)
  * Fiyat hatası / ani düşüş (tüketici için fırsat olabilir)
  * Hedef fiyat (kullanıcının "şu fiyatın altına inince haber ver" isteği)
Aynı ürün-gün-tür için ikinci kez uyarı üretmez (veritabanında tekil kısıt var).
"""
import json

from sqlalchemy import func, select

from dedektif.db.database import oturum
from dedektif.db.models import Abonelik, Degerlendirme, Urun, Uyari
from dedektif.workflow.anomaly import tr_sayi
from dedektif.tools.bildirim_araclari import Bildirici, varsayilan_bildirici


class NotificationAgent:
    ad = "Notification Agent"

    def __init__(self, bildirici: Bildirici | None = None, gunluk=print):
        self.bildirici = bildirici or varsayilan_bildirici()
        self.log = gunluk

    def uyarilari_uret(self) -> int:
        """Her ürünün EN SON günkü değerlendirmesine bakarak uyarı oluşturur."""
        yeni = 0
        with oturum() as s:
            son_tarih = (select(Degerlendirme.urun_id, func.max(Degerlendirme.tarih).label("t"))
                         .group_by(Degerlendirme.urun_id).subquery())
            sonlar = s.execute(
                select(Degerlendirme, Urun).join(son_tarih, (Degerlendirme.urun_id == son_tarih.c.urun_id)
                                                 & (Degerlendirme.tarih == son_tarih.c.t))
                .join(Urun, Urun.id == Degerlendirme.urun_id)).all()
            mevcut = {(u.urun_id, u.tarih, u.tur) for u in s.scalars(select(Uyari)).all()}

            for d, u in sonlar:
                adaylar = []
                if d.karar == "sahte":
                    kurallar = " ".join(k["aciklama"] for k in json.loads(d.kurallar_json))
                    adaylar.append(("sahte_indirim", d.skor,
                                    f"'{u.ad[:80]}' için ilan edilen %{d.iddia_oran:.0f} indirim sahte görünüyor "
                                    f"(şüphe skoru {d.skor:.0f}/100). {kurallar}"))
                if d.sicrama == "ani_dusus":
                    adaylar.append(("fiyat_hatasi", 50,
                                    f"'{u.ad[:80]}' fiyatı aniden {u.para_birimi}{tr_sayi(d.fiyat)} seviyesine düştü. "
                                    f"Fiyat hatası olabilir."))
                for abone in s.scalars(select(Abonelik).where(Abonelik.hedef_fiyat.is_not(None),
                                                              Abonelik.urun_id == u.id)).all():
                    if d.fiyat <= abone.hedef_fiyat:
                        adaylar.append(("hedef_fiyat", 0,
                                        f"'{u.ad[:80]}' hedef fiyatınızın ({u.para_birimi}{tr_sayi(abone.hedef_fiyat)}) "
                                        f"altına indi: {u.para_birimi}{tr_sayi(d.fiyat)}."))
                for tur, skor, mesaj in adaylar:
                    if (u.id, d.tarih, tur) not in mevcut:
                        s.add(Uyari(urun_id=u.id, tarih=d.tarih, tur=tur, skor=skor, mesaj=mesaj))
                        mevcut.add((u.id, d.tarih, tur))
                        yeni += 1
        self.log(f"[{self.ad}] {yeni} yeni uyarı üretildi.")
        return yeni

    def gonder(self) -> int:
        """Gönderilmemiş uyarıları ilgili abonelere iletir."""
        gonderilen = 0
        with oturum() as s:
            aboneler = s.scalars(select(Abonelik).where(Abonelik.dogrulanmis.is_(True))).all()
            for uyari in s.scalars(select(Uyari).where(Uyari.gonderildi.is_(False))).all():
                for a in aboneler:
                    ilgili = (a.urun_id in (None, uyari.urun_id)) and (
                        uyari.tur == "hedef_fiyat" and a.urun_id == uyari.urun_id and a.hedef_fiyat is not None
                        or uyari.tur != "hedef_fiyat" and uyari.skor >= a.min_skor)
                    if ilgili:
                        try:
                            self.bildirici.gonder(a.eposta, f"İndirim Dedektifi: {uyari.tur.replace('_', ' ')}",
                                                  uyari.mesaj)
                            gonderilen += 1
                        except Exception as e:
                            self.log(f"[{self.ad}] Gönderim hatası ({a.eposta}): {e}")
                uyari.gonderildi = True
        self.log(f"[{self.ad}] {gonderilen} bildirim gönderildi ({self.bildirici.ad}).")
        return gonderilen
