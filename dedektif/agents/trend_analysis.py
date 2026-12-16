"""
AGENT LAYER — Trend Analysis Agent'ı

Görevi: Her ürünün fiyat geçmişini analiz etmek.
  1) Anomali Tespiti Modülü ile her gün için sahte indirim kararı üretmek
  2) Trend istatistikleri hesaplamak (hareketli ortalama, eğim, oynaklık,
     "şu an son 90 günün en düşük fiyatında mı?")
"""
from dataclasses import dataclass
from statistics import median

import numpy as np
from sqlalchemy import delete, select

from dedektif.db.database import oturum
from dedektif.db.models import Degerlendirme as DegerlendirmeKaydi
from dedektif.db.models import FiyatNoktasi, Urun
from dedektif.workflow.anomaly import Gozlem, degerlendir, zaman_serisi_aykirilik


@dataclass
class TrendOzeti:
    son_fiyat: float
    ort7: float
    ort30: float
    egim30_yuzde: float      # son 30 günde günlük ortalama % değişim (doğrusal regresyon)
    oynaklik: float          # değişim katsayısı (std / ortalama)
    min90: float
    max90: float
    en_dusukte_mi: bool      # son fiyat 90 günün en düşüğüne %2 yakın mı?
    gozlem_sayisi: int

    @property
    def yorum(self) -> str:
        if self.gozlem_sayisi < 7:
            return "Trend için yeterli geçmiş yok."
        if self.en_dusukte_mi:
            return "Fiyat son 90 günün en düşük seviyesinde: alım için iyi zaman olabilir."
        if self.egim30_yuzde > 0.2:
            return "Son 30 günde fiyat yükseliş eğiliminde."
        if self.egim30_yuzde < -0.2:
            return "Son 30 günde fiyat düşüş eğiliminde; beklemek avantajlı olabilir."
        return "Fiyat son 30 günde yatay seyrediyor."


def trend_hesapla(fiyatlar: list[float]) -> TrendOzeti:
    a = np.array(fiyatlar, dtype=float)
    son30 = a[-30:]
    if len(son30) >= 2 and son30.mean() > 0:
        egim = np.polyfit(np.arange(len(son30)), son30, 1)[0] / son30.mean() * 100
    else:
        egim = 0.0
    son90 = a[-90:]
    return TrendOzeti(
        son_fiyat=float(a[-1]), ort7=float(a[-7:].mean()), ort30=float(son30.mean()),
        egim30_yuzde=round(float(egim), 3),
        oynaklik=round(float(son90.std() / son90.mean()) if son90.mean() else 0.0, 4),
        min90=float(son90.min()), max90=float(son90.max()),
        en_dusukte_mi=bool(a[-1] <= son90.min() * 1.02), gozlem_sayisi=len(a))


class TrendAnalysisAgent:
    ad = "Trend Analysis Agent"

    def __init__(self, gunluk=print):
        self.log = gunluk

    @staticmethod
    def seri_getir(s, urun_id: int) -> list[Gozlem]:
        satirlar = s.scalars(select(FiyatNoktasi).where(FiyatNoktasi.urun_id == urun_id)
                             .order_by(FiyatNoktasi.tarih)).all()
        return [Gozlem(r.tarih, r.fiyat, r.liste_fiyati) for r in satirlar]

    @staticmethod
    def piyasa_fiyatlari_hesapla(s, urunler: list[Urun], seriler: dict[int, list[Gozlem]]) -> dict[int, float]:
        """Aynı barkodu paylaşan diğer satıcıların son fiyat medyanını hesaplar."""
        barkod_gruplari: dict[str, list[tuple[int, float]]] = {}
        for u in urunler:
            if u.barkod and seriler.get(u.id):
                barkod_gruplari.setdefault(u.barkod, []).append((u.id, seriler[u.id][-1].fiyat))
        piyasa: dict[int, float] = {}
        for ciftler in barkod_gruplari.values():
            if len(ciftler) < 2:
                continue
            for uid, _ in ciftler:
                digerleri = [f for did, f in ciftler if did != uid]
                if digerleri:
                    piyasa[uid] = float(median(digerleri))
        return piyasa

    def urun_analiz_et(
        self,
        s,
        urun: Urun,
        zorla: bool = False,
        piyasa_fiyati: float | None = None,
        kategori_esigi: float | None = None,
        seri: list[Gozlem] | None = None,
    ) -> int:
        seri = seri if seri is not None else self.seri_getir(s, urun.id)
        if not seri:
            return 0
        if zorla or piyasa_fiyati is not None:
            baslangic_idx = 0
        else:
            mevcut_kayitlar = s.scalars(
                select(DegerlendirmeKaydi).where(DegerlendirmeKaydi.urun_id == urun.id)
                .order_by(DegerlendirmeKaydi.tarih)
            ).all()
            mevcut = {r.tarih: r for r in mevcut_kayitlar}
            seri_tarihler = {g.tarih for g in seri}
            if not set(mevcut).issubset(seri_tarihler):
                baslangic_idx = 0
            else:
                baslangic_idx = len(seri)
                for idx, g in enumerate(seri):
                    kayit = mevcut.get(g.tarih)
                    if kayit is None or kayit.fiyat != g.fiyat or kayit.liste_fiyati != g.liste_fiyati:
                        baslangic_idx = idx
                        break

        if baslangic_idx >= len(seri):
            return 0
        if baslangic_idx == 0:
            s.execute(delete(DegerlendirmeKaydi).where(DegerlendirmeKaydi.urun_id == urun.id))
        else:
            kesim = seri[baslangic_idx].tarih
            s.execute(delete(DegerlendirmeKaydi).where(
                DegerlendirmeKaydi.urun_id == urun.id,
                DegerlendirmeKaydi.tarih >= kesim,
            ))

        sonuclar = [
            degerlendir(
                seri,
                idx,
                urun.cabuk_bozulur,
                piyasa_fiyati=(piyasa_fiyati if idx == len(seri) - 1 else None),
                kategori_esigi=kategori_esigi,
            )
            for idx in range(baslangic_idx, len(seri))
        ]
        s.add_all([DegerlendirmeKaydi(
            urun_id=urun.id, tarih=d.tarih, fiyat=d.fiyat, liste_fiyati=d.liste_fiyati,
            referans_fiyat=d.referans_fiyat, iddia_oran=d.iddia_oran, gercek_oran=d.gercek_oran,
            pencere_gun=d.pencere_gun, skor=d.skor, karar=d.karar, sicrama=d.fiyat_sicramasi,
            kurallar_json=d.kurallar_json()) for d in sonuclar])
        return len(sonuclar)

    def tumunu_analiz_et(self, zorla: bool = False) -> dict:
        toplam = 0
        with oturum() as s:
            urunler = s.scalars(select(Urun)).all()
            seriler = {u.id: self.seri_getir(s, u.id) for u in urunler}
            piyasa = self.piyasa_fiyatlari_hesapla(s, urunler, seriler)
            ts_skorlar = zaman_serisi_aykirilik(seriler)
            for u in urunler:
                if u.id in ts_skorlar:
                    u.ts_ml_aykirilik = ts_skorlar[u.id]
                toplam += self.urun_analiz_et(
                    s, u, zorla=zorla, piyasa_fiyati=piyasa.get(u.id), seri=seriler[u.id]
                )
        self.log(f"[{self.ad}] {len(urunler)} ürün için {toplam} fiyat noktası değerlendirildi.")
        return {"urun": len(urunler), "degerlendirme": toplam}

    def tek_urun(self, urun_id: int) -> None:
        with oturum() as s:
            u = s.get(Urun, urun_id)
            if u:
                self.urun_analiz_et(s, u)

    def trend(self, urun_id: int) -> TrendOzeti | None:
        with oturum() as s:
            seri = self.seri_getir(s, urun_id)
        return trend_hesapla([g.fiyat for g in seri]) if seri else None
