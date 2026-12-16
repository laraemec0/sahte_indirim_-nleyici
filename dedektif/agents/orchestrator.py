"""
AGENT LAYER — Orkestratör

Üç ajanı mimarideki sırayla çalıştırır:
  Price Tracker  ->  Trend Analysis  ->  Notification  ->  Raporlama
"""
import time
from datetime import date

from sqlalchemy import select

from dedektif.agents.notification import NotificationAgent
from dedektif.agents.price_tracker import PriceTrackerAgent
from dedektif.agents.trend_analysis import TrendAnalysisAgent
from dedektif.db.database import oturum, tablolari_olustur
from dedektif.db.models import Urun
from dedektif.workflow import reporting


def tam_calistir(kaggle_yolu=None, simule_et=True, sifirla=True, bitis: date | None = None, gunluk=print) -> dict:
    tablolari_olustur(sifirla=sifirla)
    yukleme = PriceTrackerAgent(gunluk).toplu_yukle(kaggle_yolu, simule_et=simule_et, bitis=bitis)
    analiz = TrendAnalysisAgent(gunluk).tumunu_analiz_et()
    bildirim = NotificationAgent(gunluk=gunluk)
    yeni_uyari = bildirim.uyarilari_uret()
    gonderilen = bildirim.gonder()
    rapor = reporting.rapor_yaz(yukleme)
    gunluk(f"[Raporlama] Rapor yazıldı: {rapor}")
    return {"yukleme": yukleme, "analiz": analiz, "uyari": yeni_uyari, "gonderilen": gonderilen, "rapor": rapor}


def kayitli_urlleri_getir() -> list[str]:
    """Veritabanında takibe alınmış (url: ön ekli) ürün URL'lerini döndürür."""
    with oturum() as s:
        satirlar = s.scalars(
            select(Urun.url).where(Urun.dis_kimlik.like("url:%"), Urun.url.is_not(None))
        ).all()
    return [u for u in satirlar if u]


def gunluk_takip(url_listesi: list[str] | None = None, gunluk=print) -> dict:
    """Kayıtlı veya verilen URL'leri kazır, analiz eder ve uyarıları gönderir."""
    tablolari_olustur()
    hedefler = list(url_listesi) if url_listesi else kayitli_urlleri_getir()
    if not hedefler:
        gunluk("[Takip] Takip edilecek kayıtlı URL bulunamadı.")
        return {"takip_edilen": 0, "basarili": 0, "hatali": 0}
    tracker, trend, bildirim = PriceTrackerAgent(gunluk), TrendAnalysisAgent(gunluk), NotificationAgent(gunluk=gunluk)
    basarili = 0
    hatali = 0
    for url in hedefler:
        sonuc = tracker.url_takip_et(url)
        gunluk(f"  {url} -> {sonuc}")
        if sonuc.get("basarili"):
            basarili += 1
            if sonuc.get("urun_id"):
                trend.tek_urun(sonuc["urun_id"])
        else:
            hatali += 1
    bildirim.uyarilari_uret()
    bildirim.gonder()
    return {"takip_edilen": len(hedefler), "basarili": basarili, "hatali": hatali}


def zamanlanmis_takip(aralik_saat: float = 24.0, bir_kez: bool = False, gunluk=print) -> dict | None:
    """Kayıtlı URL'leri belirli aralıklarla otomatik takip eder (Ctrl+C ile durur)."""
    bekleme_sn = max(1.0, aralik_saat * 3600)
    son_ozet = None
    try:
        while True:
            gunluk(f"[Zamanlayıcı] Otomatik takip başlatılıyor...")
            son_ozet = gunluk_takip(None, gunluk=gunluk)
            if bir_kez:
                return son_ozet
            gunluk(f"[Zamanlayıcı] Bir sonraki kontrol için {aralik_saat:g} saat bekleniyor...")
            time.sleep(bekleme_sn)
    except KeyboardInterrupt:
        gunluk("[Zamanlayıcı] Kullanıcı tarafından durduruldu.")
        return son_ozet
