"""
Otomatik testler:  python -m pytest -q
Her test, bir modülün "sözleşmesini" kontrol eder. Raporda "yazılım doğrulama"
başlığı altında anlatılabilir.
"""
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from dedektif.data.kaggle_loader import kaggle_amazon_yukle, para_cevir
from dedektif.tools.kazima_araclari import html_coz
from dedektif.workflow.anomaly import Gozlem, degerlendir, fiyat_sicramasi, yasal_pencere
from dedektif.workflow.validation import gozlem_dogrula, tablo_dogrula

BUGUN = date(2026, 12, 9)


def test_env_dosyasi_bom_ve_bos_ortam_degerini_yukler(tmp_path, monkeypatch):
    import os
    from dedektif.config import _env_dosyasi_yukle

    monkeypatch.setenv("DEDEKTIF_TEST_SMTP_HOST", "")
    env_dosyasi = tmp_path / ".env"
    env_dosyasi.write_text(
        "\ufeffDEDEKTIF_TEST_SMTP_HOST=smtp.example.test\n",
        encoding="utf-8",
    )
    _env_dosyasi_yukle(env_dosyasi)
    assert os.environ["DEDEKTIF_TEST_SMTP_HOST"] == "smtp.example.test"


def seri_yap(fiyatlar, kampanya, bitis=BUGUN):
    """fiyatlar: geçmiş günlük fiyatlar; kampanya: [(fiyat, liste), ...] son günler."""
    tum = [(f, None) for f in fiyatlar] + kampanya
    bas = bitis - timedelta(days=len(tum) - 1)
    return [Gozlem(bas + timedelta(days=i), f, l) for i, (f, l) in enumerate(tum)]


# ---------------------------------------------------------------- yardımcılar
@pytest.mark.parametrize("metin,beklenen", [
    ("₹1,099", 1099.0), ("1.299,90 TL", 1299.9), ("₺12,5", 12.5), ("399", 399.0),
    ("1.099 TL", 1099.0), ("1.250.000 TL", 1250000.0), ("1299.90", 1299.9), ("0.250", 0.25), ("", None)])
def test_para_cevir(metin, beklenen):
    sonuc = para_cevir(metin)
    assert (np.isnan(sonuc) if beklenen is None else sonuc == pytest.approx(beklenen))


def test_kaggle_inr_try_donusumu(tmp_path):
    csv = tmp_path / "karma.csv"
    csv.write_text(
        "product_id,product_name,category,discounted_price,actual_price,discount_percentage\n"
        "P1,Urun Hint,Electronics,₹1000,₹2000,50%\n"
        "P2,Urun TR,Electronics,\"₺500,00\",\"₺1.000,00\",50%\n",
        encoding="utf-8",
    )
    df = kaggle_amazon_yukle(csv, inr_try_kuru=0.5)
    assert list(df["fiyat"]) == pytest.approx([500.0, 500.0])
    assert list(df["liste_fiyati"]) == pytest.approx([1000.0, 1000.0])
    assert list(df["para_birimi"]) == ["₺", "₺"]


def test_kaggle_urun_gorseli_alinir(tmp_path):
    from dedektif.data.kaggle_loader import kaggle_amazon_yukle

    csv = tmp_path / "resimli.csv"
    csv.write_text(
        "product_id,product_name,category,discounted_price,actual_price,discount_percentage,image_link\n"
        "P1,Resimli Urun,Electronics,500,1000,50,https://ornek.test/urun.jpg\n",
        encoding="utf-8",
    )
    df = kaggle_amazon_yukle(csv)
    assert df.iloc[0]["image_url"] == "https://ornek.test/urun.jpg"


def test_mevcut_urunlere_kategori_gorseli_backfill_edilir(tmp_path, monkeypatch):
    from sqlalchemy import select
    from dedektif import config
    from dedektif.db import database
    from dedektif.db.database import oturum, tablolari_olustur
    from dedektif.db.models import Urun

    monkeypatch.setattr(config, "VERITABANI_URL", f"sqlite:///{tmp_path / 'image.db'}")
    database._motor = None
    tablolari_olustur(sifirla=True)
    with oturum() as s:
        s.add(Urun(dis_kimlik="IMG1", ad="Elektronik Ürün", kategori="Elektronik"))
    tablolari_olustur()
    with oturum() as s:
        urun = s.scalar(select(Urun).where(Urun.dis_kimlik == "IMG1"))
        assert urun.image_url == "/static/urun-gorselleri/elektronik.svg"
    database._motor = None


def test_yasal_pencere_tarihe_gore_degisir():
    assert yasal_pencere(date(2026, 7, 31)) == 30
    assert yasal_pencere(date(2026, 8, 1)) == 10
    assert yasal_pencere(date(2026, 9, 1), cabuk_bozulur=True) is None


# ---------------------------------------------------------------- kurallar
def test_durust_indirim_gercek_sayilir():
    d = degerlendir(seri_yap([1000] * 40, [(700, 1000)] * 3))
    assert d.karar == "gercek" and d.gercek_oran == pytest.approx(30)


def test_kisa_once_zam_sahte_sayilir():
    # 40 gün 500 TL, 5 gün 1000 TL'ye zam, sonra "%50 indirim"
    d = degerlendir(seri_yap([500] * 40 + [1000] * 5, [(500, 1000)]))
    assert d.karar == "sahte"
    assert {k.kod for k in d.kurallar} >= {"K1", "K2"}


def test_kampanya_baslangici_referansa_dahil_edilmez():
    # Kampanyanın 8. günü: referans, kampanya günlerinden değil kampanya öncesinden hesaplanmalı
    d = degerlendir(seri_yap([1000] * 40, [(700, 1000)] * 8))
    assert d.referans_fiyat == 1000 and d.karar == "gercek"


def test_uzun_once_zam_yasal_ama_supheli():
    # Zam 15 gün sürmüş: 10 günlük yasal pencereye takılmaz, davranışsal kural yakalar
    d = degerlendir(seri_yap([500] * 40 + [1000] * 15, [(600, 1000)]))
    assert "K1" not in {k.kod for k in d.kurallar}
    assert d.karar == "supheli"


def test_ayni_senaryo_eski_kuralda_ihlal():
    # Aynı durum 1 Ağustos 2026 öncesinde 30 günlük kurala takılır
    d = degerlendir(seri_yap([500] * 40 + [1000] * 15, [(600, 1000)], bitis=date(2026, 6, 1)))
    assert d.pencere_gun == 30 and "K1" in {k.kod for k in d.kurallar}


def test_hayali_liste_fiyati():
    seri = seri_yap([], [(400, 1000)] * 60)
    d = degerlendir(seri)
    assert d.karar == "sahte" and {k.kod for k in d.kurallar} == {"K3", "K4"}

def test_kalici_zam_sahte_uyari_vermez():
    seri = seri_yap([100] * 40 + [120] * 25, [(108, 120)])
    d = degerlendir(seri)
    assert "K2" not in {k.kod for k in d.kurallar}

def test_k3_eksik_gozlem_veri_yetersiz():
    seri = [Gozlem(BUGUN - timedelta(days=60), 100, None),
            Gozlem(BUGUN - timedelta(days=30), 100, None),
            Gozlem(BUGUN - timedelta(days=2), 90, 120),
            Gozlem(BUGUN, 90, 120)]
    d = degerlendir(seri)
    assert "K3-DATA" in {k.kod for k in d.kurallar}


def test_cabuk_bozulan_mal_onceki_fiyat():
    d = degerlendir(seri_yap([30] * 10 + [25], [(20, 30)]), cabuk_bozulur=True)
    assert d.referans_fiyat == 25 and d.karar == "sahte"


def test_indirim_yoksa_karar_indirim_yok():
    assert degerlendir(seri_yap([100] * 10, [(100, None)])).karar == "indirim_yok"


def test_fiyat_hatasi_tespiti():
    seri = seri_yap([1000] * 30 + [100], [])
    assert fiyat_sicramasi(seri, len(seri) - 1) == "ani_dusus"


# ---------------------------------------------------------------- doğrulama
def test_tablo_dogrulama_kirli_satirlari_eler():
    df = pd.DataFrame({
        "dis_kimlik": ["a", "a", "b", "c", "d"], "ad": ["x"] * 5, "kategori": ["K"] * 5,
        "fiyat": [50, 50, np.nan, 200, 0], "liste_fiyati": [100, 100, 100, 100, 100],
        "iddia_oran": [50, 50, 0, 0, 0], "puan": [4, 4, 9, 4, 4], "puan_sayisi": [1] * 5, "url": [""] * 5})
    temiz, rapor = tablo_dogrula(df)
    assert list(temiz["dis_kimlik"]) == ["a"]
    assert rapor.elenenler["tekrar eden ürün"] == 1
    assert rapor.elenenler["satış fiyatı > liste fiyatı"] == 1


def test_gozlem_dogrula():
    assert not gozlem_dogrula(None, None).gecerli
    assert not gozlem_dogrula(100, 50).gecerli
    assert gozlem_dogrula(100, 150).gecerli


# ---------------------------------------------------------------- kazıma
def test_jsonld_fiyat_cikarma():
    html = """<html><head><script type="application/ld+json">
    {"@context":"https://schema.org","@type":"Product","name":"Test Kulaklık",
     "image":"https://ornek.test/kulaklik.jpg",
     "offers":{"@type":"Offer","price":"1299.90","priceCurrency":"TRY"}}</script></head>
    <body><del>1.999,00 TL</del></body></html>"""
    s = html_coz(html, "https://ornek.com/u")
    assert s.ad == "Test Kulaklık" and s.fiyat == pytest.approx(1299.9)
    assert s.liste_fiyati == pytest.approx(1999.0) and s.yontem == "jsonld"
    assert s.image_url == "https://ornek.test/kulaklik.jpg"


# ---------------------------------------------------------------- uçtan uca
def test_uctan_uca(tmp_path, monkeypatch):
    from dedektif import config
    from dedektif.db import database
    monkeypatch.setattr(config, "VERITABANI_URL", f"sqlite:///{tmp_path / 't.db'}")
    monkeypatch.setattr(config, "RAPOR_DIZINI", tmp_path)
    monkeypatch.setattr(config, "GIDEN_KUTUSU", tmp_path / "giden")
    database._motor = None
    from dedektif.agents.orchestrator import tam_calistir
    from dedektif.data.ornek_veri import ornek_csv_uret
    csv = ornek_csv_uret(tmp_path / "ornek.csv", urun_sayisi=60)
    sonuc = tam_calistir(csv, bitis=BUGUN, gunluk=lambda *_: None)
    assert sonuc["yukleme"]["urun_sayisi"] > 50
    from dedektif.workflow.reporting import performans
    p = performans()
    assert p["esik_sahte_veya_supheli"]["precision"] > 0.9

    from web.app import uygulama_olustur
    c = uygulama_olustur().test_client()
    assert c.get("/").status_code == 200
    urunler_json = c.get("/api/urunler").get_json()
    assert urunler_json["toplam"] > 50
    assert all(u["para_birimi"] == "₺" for u in urunler_json["urunler"])
    database._motor = None


def test_trend_hesapla():
    from dedektif.agents.trend_analysis import trend_hesapla
    artan = trend_hesapla([100 + i * 2 for i in range(30)])
    assert artan.egim30_yuzde > 0.2 and not artan.en_dusukte_mi
    dusen = trend_hesapla([200 - i * 3 for i in range(30)])
    assert dusen.en_dusukte_mi and "en düşük" in dusen.yorum


def test_notification_agent_uyari_ve_tekillestirme(tmp_path, monkeypatch):
    from dedektif import config
    from dedektif.agents.notification import NotificationAgent
    from dedektif.db import database
    from dedektif.db.database import oturum, tablolari_olustur
    from dedektif.db.models import Abonelik, Degerlendirme, Urun

    monkeypatch.setattr(config, "VERITABANI_URL", f"sqlite:///{tmp_path / 'n.db'}")
    monkeypatch.setattr(config, "GIDEN_KUTUSU", tmp_path / "giden")
    monkeypatch.setattr(config, "SMTP_SUNUCU", None)
    monkeypatch.setattr(config, "SMTP_KULLANICI", None)
    monkeypatch.setattr(config, "SMTP_SIFRE", None)
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", None)
    monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", None)
    monkeypatch.setattr(config, "DISCORD_WEBHOOK_URL", None)
    database._motor = None
    tablolari_olustur(sifirla=True)

    with oturum() as s:
        u = Urun(dis_kimlik="T1", ad="Test Ürün", kategori="Elektronik", para_birimi="₺")
        s.add(u)
        s.flush()
        s.add(Degerlendirme(
            urun_id=u.id, tarih=BUGUN, fiyat=500.0, liste_fiyati=1000.0,
            iddia_oran=50.0, skor=75.0, karar="sahte",
            kurallar_json='[{"aciklama": "Test gerekçe"}]',
        ))
        s.add(Abonelik(eposta="genel@example.com", urun_id=None, min_skor=60))
        s.add(Abonelik(eposta="hedef@example.com", urun_id=u.id, min_skor=60, hedef_fiyat=600.0))

    ajan = NotificationAgent(gunluk=lambda *_: None)
    assert ajan.uyarilari_uret() == 2
    assert ajan.uyarilari_uret() == 0  # aynı gün/ürün/tür için tekrar üretilmez
    assert ajan.gonder() == 3  # 2 sahte_indirim (genel + ürün abonesi) + 1 hedef_fiyat
    assert len(list((tmp_path / "giden").glob("*.txt"))) == 3
    assert ajan.gonder() == 0
    database._motor = None


def test_favori_bildirimleri_ve_fiyat_degisimleri(tmp_path, monkeypatch):
    from sqlalchemy import select
    from dedektif import config
    from dedektif.db import database
    from dedektif.db.database import oturum
    from dedektif.db.models import Bildirim, Favori, FiyatNoktasi, Urun
    from dedektif.services import FavoriServisi
    from dedektif.agents.price_tracker import PriceTrackerAgent

    monkeypatch.setattr(config, "VERITABANI_URL", f"sqlite:///{tmp_path / 'bildirim.db'}")
    database._motor = None
    from dedektif.db.database import tablolari_olustur
    tablolari_olustur(sifirla=True)

    tracker = PriceTrackerAgent(gunluk=lambda *_: None)
    ilk = tracker.gozlem_ekle_url(
        "https://ornek.test/bildirim", "Bildirim Ürünü", 1000.0, 1200.0,
        "TRY", tarih=BUGUN - timedelta(days=1), kaynak="kazima",
    )
    assert ilk["basarili"]
    urun_id = ilk["urun_id"]

    servis = FavoriServisi()
    assert servis.degistir(urun_id) is True
    with oturum() as s:
        bildirim = s.scalar(select(Bildirim).where(Bildirim.tur == "favori_eklendi"))
        assert bildirim is not None
        assert bildirim.okunmadi

    PriceTrackerAgent(gunluk=lambda *_: None).gozlem_ekle_url(
        "https://ornek.test/bildirim", "Bildirim Ürünü", 850.0, 1200.0,
        "TRY", tarih=BUGUN, kaynak="kazima",
    )
    with oturum() as s:
        fiyat_bildirimleri = s.scalars(
            select(Bildirim).where(Bildirim.tur == "fiyat_degisti")
        ).all()
        assert len(fiyat_bildirimleri) == 1
        assert "düştü" in fiyat_bildirimleri[0].mesaj

    assert servis.degistir(urun_id) is False
    with oturum() as s:
        assert s.scalar(select(Favori).where(Favori.urun_id == urun_id)) is None
        assert s.scalar(select(Bildirim).where(Bildirim.tur == "favori_cikarildi")) is not None

    from web.app import uygulama_olustur
    c = uygulama_olustur().test_client()
    bildirim_sayfasi = c.get("/bildirimler")
    assert bildirim_sayfasi.status_code == 200
    assert b"Favori" in bildirim_sayfasi.data
    database._motor = None


def test_basit_asistan_real_indirim_onerileri(tmp_path, monkeypatch):
    from datetime import timedelta
    from dedektif import config
    from dedektif.db import database
    from dedektif.db.database import oturum, tablolari_olustur
    from dedektif.db.models import Degerlendirme, Urun
    from dedektif.services import BasitAsistanServisi
    from web.app import uygulama_olustur

    monkeypatch.setattr(config, "VERITABANI_URL", f"sqlite:///{tmp_path / 'asistan.db'}")
    database._motor = None
    tablolari_olustur(sifirla=True)
    with oturum() as s:
        kulaklik = Urun(dis_kimlik="AI1", ad="Kablosuz Kulaklık", kategori="Elektronik")
        saat = Urun(dis_kimlik="AI2", ad="Akıllı Saat", kategori="Elektronik")
        kahve = Urun(dis_kimlik="AI3", ad="Kahve Makinesi", kategori="Ev & Mutfak")
        s.add_all([kulaklik, saat, kahve])
        s.flush()
        s.add_all([
            Degerlendirme(urun_id=kulaklik.id, tarih=BUGUN, fiyat=700.0,
                          liste_fiyati=1000.0, gercek_oran=30.0, skor=20.0,
                          karar="gercek", kurallar_json="[]"),
            Degerlendirme(urun_id=saat.id, tarih=BUGUN, fiyat=800.0,
                          liste_fiyati=1200.0, gercek_oran=33.0, skor=15.0,
                          karar="gercek", kurallar_json="[]"),
            Degerlendirme(urun_id=kahve.id, tarih=BUGUN, fiyat=1500.0,
                          liste_fiyati=2000.0, gercek_oran=25.0, skor=10.0,
                          karar="gercek", kurallar_json="[]"),
        ])

    sonuc = BasitAsistanServisi().yanitla("Elektronik kulaklık öner", adet=3)
    assert sonuc["kategori"] == "Elektronik"
    assert len(sonuc["urunler"]) >= 1
    assert all(u["kategori"] == "Elektronik" for u in sonuc["urunler"])
    assert "gerçek indirim" in sonuc["mesaj"]

    c = uygulama_olustur().test_client()
    assert c.get("/asistan").status_code == 200
    api = c.post("/api/asistan", json={"soru": "Ev & Mutfak", "adet": 2})
    assert api.status_code == 200
    assert api.get_json()["kategori"] == "Ev & Mutfak"
    assert c.post("/api/asistan", json={}).status_code == 400
    selam = c.post("/api/asistan", json={"soru": "Merhaba"})
    assert selam.status_code == 200
    assert "Merhaba" in selam.get_json()["mesaj"]
    assert c.get("/asistan").get_data().find(b"ai-balon") >= 0
    database._motor = None


def test_mimari_saglik_api_limit_ve_404(tmp_path, monkeypatch):
    from dedektif import config
    from dedektif.db import database
    from web.app import uygulama_olustur

    monkeypatch.setattr(config, "VERITABANI_URL", f"sqlite:///{tmp_path / 'health.db'}")
    database._motor = None
    c = uygulama_olustur().test_client()

    saglik = c.get("/api/saglik")
    assert saglik.status_code == 200
    assert saglik.get_json()["durum"] == "ok"

    assert c.get("/api/olmayan").status_code == 404
    assert c.get("/api/urunler?limit=1").get_json()["urunler"] == []
    assert c.get("/olmayan-sayfa").status_code == 404
    database._motor = None


def test_favori_urun_toggle(tmp_path, monkeypatch):
    from sqlalchemy import select
    from dedektif import config
    from dedektif.db import database
    from dedektif.db.database import oturum
    from dedektif.db.models import Favori, Urun
    from web.app import uygulama_olustur

    monkeypatch.setattr(config, "VERITABANI_URL", f"sqlite:///{tmp_path / 'favori.db'}")
    database._motor = None
    c = uygulama_olustur().test_client()
    with oturum() as s:
        urun = Urun(dis_kimlik="FAV1", ad="Favori Ürün", kategori="Elektronik")
        s.add(urun)
        s.flush()
        urun_id = urun.id

    assert c.post(f"/urun/{urun_id}/favori").status_code == 302
    with oturum() as s:
        assert s.scalar(select(Favori).where(Favori.urun_id == urun_id)) is not None

    sayfa = c.get("/")
    assert b"Favoriler" in sayfa.data
    assert "Favori Ürün".encode() in sayfa.data

    assert c.post(f"/favoriler/{urun_id}/sil").status_code == 302
    with oturum() as s:
        assert s.scalar(select(Favori).where(Favori.urun_id == urun_id)) is None
    database._motor = None


def test_api_kontrol_ve_abonelik_silme(tmp_path, monkeypatch):
    from sqlalchemy import select
    from dedektif import config
    from dedektif.db import database
    from dedektif.db.database import oturum
    from dedektif.db.models import Abonelik
    from dedektif.tools.bildirim_araclari import EpostaBildirici
    import web.app as web_app
    from web.app import uygulama_olustur

    monkeypatch.setattr(config, "VERITABANI_URL", f"sqlite:///{tmp_path / 'w.db'}")
    database._motor = None
    monkeypatch.setattr(web_app, "varsayilan_bildirici",
                        lambda: EpostaBildirici())
    monkeypatch.setattr(
        EpostaBildirici,
        "gonder",
        lambda self, alici, konu, metin, html_icerik=None: True,
    )
    c = uygulama_olustur().test_client()

    resp = c.post("/api/kontrol", json={
        "gecmis": [500] * 40 + [1000] * 5,
        "fiyat": 500, "liste_fiyati": 1000, "tarih": "2026-12-09",
    })
    assert resp.status_code == 200
    assert resp.get_json()["karar"] == "sahte"

    assert c.post("/api/kontrol", json={"gecmis": ["bozuk"]}).status_code == 400
    assert c.post("/api/takip", json={}).status_code == 400

    assert c.get("/abonelik").status_code == 200
    assert b"Yeni abonelik olu" in c.get("/abonelik").data
    assert b'name="eposta"' not in c.get("/uyarilar").data

    assert c.post("/uyarilar", data={"eposta": "sil@example.com", "min_skor": "60"}).status_code == 405
    assert c.post("/abonelik", data={"eposta": "sil@example.com", "min_skor": "60"}).status_code == 302
    with oturum() as s:
        abone = s.scalar(select(Abonelik).where(Abonelik.eposta == "sil@example.com"))
        assert abone is not None
        abone_id = abone.id

    assert c.post(f"/abonelik/{abone_id}/sil").status_code == 302
    with oturum() as s:
        assert s.get(Abonelik, abone_id) is None
    assert c.post(f"/abonelik/{abone_id}/sil").status_code == 404
    database._motor = None


def test_abonelik_eposta_dogrulama(tmp_path, monkeypatch):
    from sqlalchemy import select
    from dedektif import config
    from dedektif.db import database
    from dedektif.db.database import oturum
    from dedektif.db.models import Abonelik
    from dedektif.tools.bildirim_araclari import EpostaBildirici
    import web.app as web_app
    from web.app import uygulama_olustur

    monkeypatch.setattr(config, "VERITABANI_URL", f"sqlite:///{tmp_path / 'verify.db'}")
    monkeypatch.setattr(config, "DEDEKTIF_PUBLIC_URL", "https://indirim.example.test")
    database._motor = None
    gonderilenler = []
    monkeypatch.setattr(web_app, "varsayilan_bildirici",
                        lambda: EpostaBildirici())
    monkeypatch.setattr(
        EpostaBildirici,
        "gonder",
        lambda self, alici, konu, metin, html_icerik=None:
            gonderilenler.append((alici, konu, metin, html_icerik)) or True,
    )
    c = uygulama_olustur().test_client()

    assert c.post("/abonelik", data={
        "eposta": "dogrulama@example.com",
        "min_skor": "60",
    }).status_code == 302
    with oturum() as s:
        pending = s.scalar(select(Abonelik).where(Abonelik.eposta == "dogrulama@example.com"))
        assert pending is not None
        assert pending.dogrulanmis is False
        assert pending.dogrulama_token
        token = pending.dogrulama_token
    onay_url = f"https://indirim.example.test/uyarilar/dogrula/{token}/evet"
    assert onay_url in gonderilenler[0][2]
    assert f'<a href="{onay_url}"' in gonderilenler[0][3]
    assert "Aboneliği Onayla" in gonderilenler[0][3]

    assert c.get(f"/uyarilar/dogrula/{token}/evet").status_code == 302
    with oturum() as s:
        confirmed = s.scalar(select(Abonelik).where(Abonelik.eposta == "dogrulama@example.com"))
        assert confirmed.dogrulanmis is True
        assert confirmed.dogrulama_token is None
        confirmed_id = confirmed.id

    assert c.post("/abonelik", data={
        "eposta": "reddet@example.com",
        "min_skor": "60",
    }).status_code == 302
    with oturum() as s:
        rejected = s.scalar(select(Abonelik).where(Abonelik.eposta == "reddet@example.com"))
        rejected_token = rejected.dogrulama_token
        rejected_id = rejected.id

    assert c.get(f"/uyarilar/dogrula/{rejected_token}/hayir").status_code == 302
    with oturum() as s:
        assert s.get(Abonelik, confirmed_id) is not None
        assert s.get(Abonelik, rejected_id) is None
    database._motor = None


def test_eposta_html_linkleri_tiklanabilir():
    from dedektif.tools.bildirim_araclari import _html_icerik_olustur

    icerik = _html_icerik_olustur(
        "Onayla: https://ornek.test/uyarilar/dogrula/abc/evet"
    )
    assert '<a href="https://ornek.test/uyarilar/dogrula/abc/evet">' in icerik


def test_gomulu_json_ve_tr_secici_fiyat_cikarma():
    html_json = """<html><body>
    <script id="__NEXT_DATA__" type="application/json">
    {"props":{"pageProps":{"product":{"productName":"Akıllı Süpürge","sellingPrice":{"value":4500},"originalPrice":{"value":6000}}}}}
    </script></body></html>"""
    s1 = html_coz(html_json, "https://www.ornek.com/u")
    assert s1.ad == "Akıllı Süpürge" and s1.fiyat == pytest.approx(4500.0)
    assert s1.liste_fiyati == pytest.approx(6000.0) and s1.yontem == "json_state"

    html_css = """<html><body><h1 class="pr-new-br">TR Kulaklık</h1>
    <span class="prc-org">2.499,00 TL</span><span class="prc-dsc">1.799,00 TL</span></body></html>"""
    s2 = html_coz(html_css, "https://www.trendyol.com/urun-p-1")
    assert s2.ad == "TR Kulaklık" and s2.fiyat == pytest.approx(1799.0)
    assert s2.liste_fiyati == pytest.approx(2499.0) and s2.yontem == "css"


def test_telegram_ve_discord_bildirici(monkeypatch):
    import requests
    from dedektif import config
    from dedektif.tools.bildirim_araclari import (DiscordBildirici,
                                                 TelegramBildirici,
                                                 varsayilan_bildirici)

    cagrilar = []

    class SahteYanit:
        def raise_for_status(self):
            return None

    def sahte_post(url, json=None, timeout=None):
        cagrilar.append((url, json))
        return SahteYanit()

    monkeypatch.setattr(requests, "post", sahte_post)
    monkeypatch.setattr(config, "SMTP_SUNUCU", None)
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "123:ABC")
    monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", "999")
    monkeypatch.setattr(config, "DISCORD_WEBHOOK_URL", "https://discord.example/hook")

    assert isinstance(varsayilan_bildirici(), TelegramBildirici)
    assert varsayilan_bildirici().gonder("kullanici@x.com", "Konu", "Mesaj")
    assert "api.telegram.org/bot123:ABC/sendMessage" in cagrilar[-1][0]
    assert cagrilar[-1][1]["chat_id"] == "999"

    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", None)
    assert isinstance(varsayilan_bildirici(), DiscordBildirici)
    assert varsayilan_bildirici().gonder("kullanici@x.com", "Konu", "Mesaj")
    assert cagrilar[-1][0] == "https://discord.example/hook"


def test_artimli_analiz_tam_analizle_ayni(tmp_path, monkeypatch):
    from sqlalchemy import select
    from dedektif import config
    from dedektif.agents.trend_analysis import TrendAnalysisAgent
    from dedektif.db import database
    from dedektif.db.database import oturum, tablolari_olustur
    from dedektif.db.models import Degerlendirme as DegerlendirmeKaydi
    from dedektif.db.models import FiyatNoktasi, Urun

    monkeypatch.setattr(config, "VERITABANI_URL", f"sqlite:///{tmp_path / 'inc.db'}")
    database._motor = None
    tablolari_olustur(sifirla=True)

    with oturum() as s:
        u = Urun(dis_kimlik="INC1", ad="Artımlı Test", kategori="Elektronik")
        s.add(u)
        s.flush()
        bas = BUGUN - timedelta(days=34)
        for i in range(34):
            s.add(FiyatNoktasi(urun_id=u.id, tarih=bas + timedelta(days=i), fiyat=1000.0, kaynak="kazima"))
        uid = u.id

    ajan = TrendAnalysisAgent(gunluk=lambda *_: None)
    with oturum() as s:
        u = s.get(Urun, uid)
        assert ajan.urun_analiz_et(s, u) == 34
    with oturum() as s:
        u = s.get(Urun, uid)
        assert ajan.urun_analiz_et(s, u) == 0  # değişiklik yok -> 0 değerlendirme

    with oturum() as s:
        s.add(FiyatNoktasi(urun_id=uid, tarih=BUGUN, fiyat=700.0, liste_fiyati=1000.0, kaynak="kazima"))
    with oturum() as s:
        u = s.get(Urun, uid)
        assert ajan.urun_analiz_et(s, u) == 1  # yalnızca yeni gün hesaplanır

    with oturum() as s:
        artimli = [(d.tarih, d.karar, d.skor) for d in s.scalars(
            select(DegerlendirmeKaydi).where(DegerlendirmeKaydi.urun_id == uid).order_by(DegerlendirmeKaydi.tarih)
        ).all()]
        u = s.get(Urun, uid)
        assert ajan.urun_analiz_et(s, u, zorla=True) == 35
    with oturum() as s:
        tam = [(d.tarih, d.karar, d.skor) for d in s.scalars(
            select(DegerlendirmeKaydi).where(DegerlendirmeKaydi.urun_id == uid).order_by(DegerlendirmeKaydi.tarih)
        ).all()]
    assert artimli == tam
    database._motor = None


def test_otomatik_takip_kayitli_urller(tmp_path, monkeypatch):
    from dedektif import config
    from dedektif.agents.orchestrator import zamanlanmis_takip
    from dedektif.agents.price_tracker import PriceTrackerAgent
    from dedektif.db import database
    from dedektif.db.database import tablolari_olustur
    from dedektif.tools.kazima_araclari import KazimaSonucu
    from dedektif.workflow import scraping

    monkeypatch.setattr(config, "VERITABANI_URL", f"sqlite:///{tmp_path / 'z.db'}")
    monkeypatch.setattr(config, "GIDEN_KUTUSU", tmp_path / "giden")
    database._motor = None
    tablolari_olustur(sifirla=True)

    url = "https://www.trendyol.com/test-urun-p-123"
    PriceTrackerAgent(gunluk=lambda *_: None).gozlem_ekle_url(
        url, "Takip Ürünü", 1000.0, None, "TRY", tarih=BUGUN - timedelta(days=1)
    )
    monkeypatch.setattr(
        scraping, "canli_veri_cek",
        lambda u, selenium_kullan=False: KazimaSonucu(
            url=u, ad="Takip Ürünü", fiyat=750.0, liste_fiyati=1000.0, para_birimi="TRY", yontem="css"
        ),
    )
    ozet = zamanlanmis_takip(bir_kez=True, gunluk=lambda *_: None)
    assert ozet == {"takip_edilen": 1, "basarili": 1, "hatali": 0}
    database._motor = None


def test_web_raporlar_ve_csv_yukleme(tmp_path, monkeypatch):
    import io
    from dedektif import config
    from dedektif.db import database
    from web.app import uygulama_olustur

    monkeypatch.setattr(config, "VERITABANI_URL", f"sqlite:///{tmp_path / 'r.db'}")
    monkeypatch.setattr(config, "RAPOR_DIZINI", tmp_path / "raporlar")
    monkeypatch.setattr(config, "VERI_DIZINI", tmp_path / "veri")
    monkeypatch.setattr(config, "GIDEN_KUTUSU", tmp_path / "giden")
    database._motor = None

    c = uygulama_olustur().test_client()
    csv_icerik = (
        "product_id,product_name,category,discounted_price,actual_price,discount_percentage\n"
        "C1,Web CSV Ürün,Electronics,\"₺500,00\",\"₺1.000,00\",50%\n"
    ).encode("utf-8")
    resp = c.post("/kontrol", data={
        "tur": "csv",
        "simule_et": "on",
        "dosya": (io.BytesIO(csv_icerik), "yukle.csv"),
    }, content_type="multipart/form-data")
    assert resp.status_code == 302
    assert c.get("/api/urunler").get_json()["toplam"] == 1

    r_olustur = c.post("/raporlar/olustur")
    assert r_olustur.status_code == 302
    dosya_adi = r_olustur.headers["Location"].rsplit("/", 1)[-1]
    assert c.get("/raporlar").status_code == 200
    indir = c.get(f"/raporlar/{dosya_adi}?indir=1")
    assert indir.status_code == 200
    assert "attachment" in indir.headers.get("Content-Disposition", "")
    assert c.get("/raporlar/olmayan.md").status_code == 404
    assert c.get("/api/ozet").headers.get("Access-Control-Allow-Origin") == "*"
    database._motor = None


def test_k0_soguk_baslangic_ve_k5_coklu_satici(tmp_path, monkeypatch):
    from sqlalchemy import select
    from dedektif import config
    from dedektif.agents.trend_analysis import TrendAnalysisAgent
    from dedektif.db import database
    from dedektif.db.database import oturum, tablolari_olustur
    from dedektif.db.models import Degerlendirme as DegerlendirmeKaydi
    from dedektif.db.models import FiyatNoktasi, Urun

    # K0 (15 gün sürekli hayali indirim)
    d_k0 = degerlendir(seri_yap([], [(400, 1000)] * 15))
    assert "K0" in {k.kod for k in d_k0.kurallar} and d_k0.karar == "supheli"

    # K0 (yetersiz geçmiş + kategori eşiği aşımı)
    d_k0_kat = degerlendir(seri_yap([], [(200, 1000)]), kategori_esigi=65.0)
    assert "K0" in {k.kod for k in d_k0_kat.kurallar}

    # K5 (çoklu satıcı piyasa karşılaştırması)
    monkeypatch.setattr(config, "VERITABANI_URL", f"sqlite:///{tmp_path / 'k5.db'}")
    database._motor = None
    tablolari_olustur(sifirla=True)
    with oturum() as s:
        u1 = Urun(dis_kimlik="S1", ad="Kulaklık Satıcı A", barkod="8690001")
        u2 = Urun(dis_kimlik="S2", ad="Kulaklık Satıcı B", barkod="8690001")
        u3 = Urun(dis_kimlik="S3", ad="Kulaklık Satıcı C", barkod="8690001")
        s.add_all([u1, u2, u3])
        s.flush()
        for i in range(15):
            t = BUGUN - timedelta(days=14 - i)
            s.add(FiyatNoktasi(urun_id=u1.id, tarih=t, fiyat=950.0, liste_fiyati=(1800.0 if i == 14 else None)))
            s.add(FiyatNoktasi(urun_id=u2.id, tarih=t, fiyat=1000.0))
            s.add(FiyatNoktasi(urun_id=u3.id, tarih=t, fiyat=1000.0))
        u1_id = u1.id

    TrendAnalysisAgent(gunluk=lambda *_: None).tumunu_analiz_et()
    with oturum() as s:
        son = s.scalars(
            select(DegerlendirmeKaydi).where(DegerlendirmeKaydi.urun_id == u1_id)
            .order_by(DegerlendirmeKaydi.tarih)
        ).all()[-1]
        assert "K5" in son.kurallar_json
    database._motor = None


def test_zaman_serisi_ml_ve_ablation(tmp_path, monkeypatch):
    from dedektif import config
    from dedektif.agents.orchestrator import tam_calistir
    from dedektif.data.ornek_veri import ornek_csv_uret
    from dedektif.db import database
    from dedektif.workflow.ablation import ablation_calistir
    from dedektif.workflow.anomaly import zaman_serisi_aykirilik

    seriler = {
        1: seri_yap([1000] * 30, [(700, 1000)] * 3),
        2: seri_yap([1000] * 30, [(750, 1000)] * 3),
        3: seri_yap([1000] * 30, [(800, 1000)] * 3),
        4: seri_yap([], [(300, 1500)] * 33),
    }
    skorlar = zaman_serisi_aykirilik(seriler)
    assert set(skorlar) == {1, 2, 3, 4} and all(0.0 <= v <= 1.0 for v in skorlar.values())

    monkeypatch.setattr(config, "VERITABANI_URL", f"sqlite:///{tmp_path / 'ab.db'}")
    monkeypatch.setattr(config, "RAPOR_DIZINI", tmp_path)
    monkeypatch.setattr(config, "GIDEN_KUTUSU", tmp_path / "giden")
    database._motor = None

    csv = ornek_csv_uret(tmp_path / "ornek.csv", urun_sayisi=35)
    tam_calistir(csv, bitis=BUGUN, gunluk=lambda *_: None)
    ab = ablation_calistir(zam_esikleri=[0.10, 0.15], surekli_oranlari=[0.80], sahte_esikleri=[60], yaz=True)
    assert len(ab["sonuclar"]) == 2 and ab["rapor"] is not None
    database._motor = None


def test_web_gelismis_arayuz_ozellikleri(tmp_path, monkeypatch):
    from dedektif import config
    from dedektif.agents.trend_analysis import TrendAnalysisAgent
    from dedektif.db import database
    from dedektif.db.database import oturum, tablolari_olustur
    from dedektif.db.models import FiyatNoktasi, Satici, Urun
    from web.app import uygulama_olustur

    monkeypatch.setattr(config, "VERITABANI_URL", f"sqlite:///{tmp_path / 'ui.db'}")
    monkeypatch.setattr(config, "RAPOR_DIZINI", tmp_path / "raporlar")
    monkeypatch.setattr(config, "GIDEN_KUTUSU", tmp_path / "giden")
    database._motor = None
    tablolari_olustur(sifirla=True)

    with oturum() as s:
        s1 = Satici(ad="Satıcı Bir", platform="TR")
        s2 = Satici(ad="Satıcı İki", platform="TR")
        s.add_all([s1, s2])
        s.flush()
        u1 = Urun(dis_kimlik="UI1", ad="Kamera A", kategori="Elektronik", barkod="869999", satici_id=s1.id)
        u2 = Urun(dis_kimlik="UI2", ad="Kamera B", kategori="Elektronik", barkod="869999", satici_id=s2.id)
        s.add_all([u1, u2])
        s.flush()
        for i in range(15):
            t = BUGUN - timedelta(days=14 - i)
            f1 = 100.0 if i == 14 else 1000.0
            s.add(FiyatNoktasi(urun_id=u1.id, tarih=t, fiyat=f1, liste_fiyati=None))
            s.add(FiyatNoktasi(urun_id=u2.id, tarih=t, fiyat=950.0, liste_fiyati=(1800.0 if i == 14 else None)))
        u1_id, u2_id = u1.id, u2.id

    TrendAnalysisAgent(gunluk=lambda *_: None).tumunu_analiz_et()
    c = uygulama_olustur().test_client()

    assert c.get("/?sirala=fiyat_asc").status_code == 200
    csv_resp = c.get("/?indir=csv")
    assert csv_resp.status_code == 200 and "text/csv" in csv_resp.content_type
    assert "Kamera A" in csv_resp.get_data(as_text=True)

    detay1 = c.get(f"/urun/{u1_id}").get_data(as_text=True)
    assert "Fiyat sıçraması algılandı" in detay1
    assert "Satıcı İki" in detay1

    detay2 = c.get(f"/urun/{u2_id}").get_data(as_text=True)
    assert "skor-bar-ic" in detay2

    manuel = c.post("/kontrol", data={
        "tur": "manuel", "gecmis": "500\n500\n1000", "fiyat": "500", "liste": "1000", "tarih": "2026-12-09",
    })
    assert manuel.status_code == 200 and "miniGrafik" in manuel.get_data(as_text=True)

    assert c.post("/raporlar/olustur").status_code == 302
    rapor_html = c.get("/raporlar").get_data(as_text=True)
    assert "<table>" in rapor_html

    assert c.post("/uyarilar/tara").status_code == 302
    assert c.get("/uyarilar?tur=fiyat_hatasi").status_code == 200
    database._motor = None
