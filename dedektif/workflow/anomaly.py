"""
WORKFLOW LAYER — Anomali Tespiti Modülü ("şüpheli fiyatı bulur")

Projenin kalbi. İki tamamlayıcı yaklaşım kullanır:

A) KURAL TABANLI + İSTATİSTİKSEL (fiyat geçmişi olan ürünler için)
   Her kural, açıklanabilir bir gerekçe ve bir puan üretir. Puanlar toplanır
   ve 0-100 arası bir "şüphe skoru" elde edilir. Ramakrishnan vd. (2019)'daki
   "kural tabanlı hata açıklama mekanizması" fikrinden esinlenilmiştir: kullanıcı
   neden uyarıldığını görmelidir.

   K1 Yasal referans ihlali   : Üstü çizili fiyat, yönetmelikteki referans fiyattan
                                (son 10/30 günün en düşüğü) yüksekse.
   K2 Önce zam sonra indirim  : Kampanyadan önceki 3 haftada fiyat, daha önceki
                                döneme göre %15+ şişirilmişse (yasal pencereyi aşan
                                manipülasyonları da yakalar).
   K3 Sürekli indirim         : Son 60 günün %80'inden fazlasında "indirim" gösterilmişse.
   K4 Hayali liste fiyatı     : Gözlenen süre boyunca ürün üstü çizili fiyattan hiç satılmamışsa.
   Ek: Fiyat sıçraması (robust z-skor): İndirim etiketi olmadan ani düşüş/artış
       (ör. fiyat hatası). Bu, sahte indirim skoruna eklenmez; ayrı bir uyarıdır.

B) MAKİNE ÖĞRENMESİ (yalnızca anlık veri olan ürünler için — Kaggle snapshot)
   Isolation Forest ile kategorisine göre sıra dışı indirim oranları bulunur.
   Rehman vd. (2024) ve Ramakrishnan vd. (2019) Isolation Forest'ı fiyat
   anomalisi için kullanmıştır. Bu skor bir KANIT değil, "incelenmeye değer" sinyalidir.
"""
import json
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from statistics import median

import numpy as np
import pandas as pd

from dedektif import config


@dataclass
class Gozlem:
    tarih: date
    fiyat: float
    liste_fiyati: float | None = None


@dataclass
class KuralSonucu:
    kod: str
    ad: str
    puan: float
    aciklama: str


@dataclass
class Degerlendirme:
    tarih: date
    fiyat: float
    liste_fiyati: float | None
    referans_fiyat: float | None = None
    iddia_oran: float | None = None
    gercek_oran: float | None = None
    pencere_gun: int | None = None
    kampanya_baslangici: date | None = None
    kurallar: list[KuralSonucu] = field(default_factory=list)
    skor: float = 0.0
    karar: str = "indirim_yok"
    fiyat_sicramasi: str | None = None  # "ani_dusus" | "ani_artis" | None

    def kurallar_json(self) -> str:
        return json.dumps([asdict(k) for k in self.kurallar], ensure_ascii=False)


KARAR_ETIKETLERI = {
    "sahte": "Sahte indirim",
    "supheli": "Şüpheli",
    "gercek": "Gerçek indirim",
    "indirim_yok": "İndirim yok",
    "veri_yetersiz": "Veri yetersiz",
}


# --------------------------------------------------------------------------
# Yardımcılar
# --------------------------------------------------------------------------
def yasal_pencere(kampanya_baslangici: date, cabuk_bozulur: bool = False) -> int | None:
    """İndirimin başladığı tarihe göre geçerli yasal referans penceresi (gün).
    Çabuk bozulan mallarda pencere yoktur (bir önceki fiyat esas alınır) -> None."""
    if cabuk_bozulur:
        return None
    if kampanya_baslangici >= config.KURAL_DEGISIM_TARIHI:
        return config.YENI_REFERANS_PENCERESI_GUN
    return config.ESKI_REFERANS_PENCERESI_GUN


def kampanya_baslangici_bul(seri: list[Gozlem], i: int) -> int:
    """i. günden geriye doğru, üstü çizili fiyatın kesintisiz gösterildiği ilk günü bulur.
    Önemli: Yönetmelik, referansı İNDİRİMİN BAŞLADIĞI günden geriye hesaplar.
    Kampanyanın 5. gününde değerlendirme yapıyorsak, kampanyanın ilk 4 günü
    referansa dahil edilmemelidir."""
    j = i
    while j > 0 and seri[j - 1].liste_fiyati is not None:
        j -= 1
    return j


def _aralik(seri: list[Gozlem], bas: date, son: date) -> list[Gozlem]:
    """[bas, son) tarih aralığındaki gözlemler."""
    return [g for g in seri if bas <= g.tarih < son]


def tr_sayi(x: float) -> str:
    """1521.97 -> '1.521,97' (Türkçe sayı biçimi)"""
    return f"{x:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def oran(eski: float, yeni: float) -> float:
    return (eski - yeni) / eski * 100 if eski else 0.0


# --------------------------------------------------------------------------
# A) Kural tabanlı değerlendirme
# --------------------------------------------------------------------------
def degerlendir(
    seri: list[Gozlem],
    i: int = -1,
    cabuk_bozulur: bool = False,
    piyasa_fiyati: float | None = None,
    kategori_esigi: float | None = None,
) -> Degerlendirme:
    """Tarihe göre sıralı `seri` içindeki i. gözlemi değerlendirir."""
    if i < 0:
        i += len(seri)
    g = seri[i]
    d = Degerlendirme(tarih=g.tarih, fiyat=g.fiyat, liste_fiyati=g.liste_fiyati)
    d.fiyat_sicramasi = fiyat_sicramasi(seri, i)

    if g.liste_fiyati is None or g.liste_fiyati <= g.fiyat:
        d.karar = "indirim_yok"
        return d

    d.iddia_oran = round(oran(g.liste_fiyati, g.fiyat), 2)
    j0 = kampanya_baslangici_bul(seri, i)
    baslangic = seri[j0].tarih
    d.kampanya_baslangici = baslangic
    d.pencere_gun = yasal_pencere(baslangic, cabuk_bozulur)

    # --- Referans fiyat ---------------------------------------------------
    if cabuk_bozulur:
        d.referans_fiyat = seri[j0 - 1].fiyat if j0 > 0 else None
    else:
        onceki = _aralik(seri, baslangic - timedelta(days=d.pencere_gun), baslangic)
        d.referans_fiyat = min(x.fiyat for x in onceki) if onceki else None

    # --- K1: Yasal referans ihlali -----------------------------------------
    if d.referans_fiyat is not None:
        d.gercek_oran = round(oran(d.referans_fiyat, g.fiyat), 2)
        fark = d.iddia_oran - d.gercek_oran
        if fark > config.INDIRIM_TOLERANSI_PUAN:
            pencere_metni = "bir önceki fiyat" if cabuk_bozulur else f"son {d.pencere_gun} günün en düşük fiyatı"
            if d.gercek_oran <= 0.5:
                d.kurallar.append(KuralSonucu(
                    "K1", "Yasal referans ihlali", 75,
                    f"%{d.iddia_oran:.0f} indirim iddia ediliyor; ancak {pencere_metni} "
                    f"{tr_sayi(d.referans_fiyat)} ve bugünkü fiyat bundan düşük değil. Gerçekte indirim yok."))
            else:
                d.kurallar.append(KuralSonucu(
                    "K1", "Yasal referans ihlali", 60,
                    f"İddia edilen indirim %{d.iddia_oran:.0f}, {pencere_metni} ({tr_sayi(d.referans_fiyat)}) "
                    f"esas alındığında gerçek indirim %{d.gercek_oran:.0f}."))

    # --- K2: Önce zam sonra indirim (davranışsal) ---------------------------
    yakin = _aralik(seri, baslangic - timedelta(days=21), baslangic)
    uzak = _aralik(seri, baslangic - timedelta(days=config.ZAM_ARAMA_PENCERESI_GUN),
                   baslangic - timedelta(days=21))
    if len(yakin) >= 3 and len(uzak) >= 5:
        normal = median(x.fiyat for x in uzak)
        tepe = max(x.fiyat for x in yakin)
        artis = tepe / normal - 1
        if artis >= config.ZAM_ESIGI and g.liste_fiyati >= tepe * 0.98:
            yuksek = [x for x in yakin if x.fiyat >= normal * (1 + config.ZAM_ESIGI)]
            zam_kalici = bool(yuksek) and (
                (yakin[-1].tarih - yuksek[0].tarih).days >= 21
                or (g.tarih - yuksek[0].tarih).days >= 21
            )
            if zam_kalici:
                d.kurallar.append(KuralSonucu(
                    "K2-BILGI", "Kalıcı fiyat artışı ayrı değerlendirme", 0,
                    f"Fiyat en az 21 gün yüksek kalmış ({tr_sayi(normal)} -> "
                    f"{tr_sayi(tepe)}). Kampanya fiyatı ({tr_sayi(g.fiyat)}) "
                    "kalıcı zam taktiğinin kısa süreli manipülasyonu olarak işaretlenmedi."))
            else:
                d.kurallar.append(KuralSonucu(
                    "K2", "Önce zam sonra indirim", 40,
                    f"Kampanyadan önceki 3 haftada fiyat {tr_sayi(normal)} seviyesinden {tr_sayi(tepe)} seviyesine "
                    f"(%{artis * 100:.0f}) çıkarılmış ve bu şişirilmiş fiyat üstü çizili fiyat olarak gösterilmiş."))

    # --- K3: Sürekli indirim ------------------------------------------------
    son60 = _aralik(seri, g.tarih - timedelta(days=config.SUREKLI_INDIRIM_PENCERESI_GUN - 1),
                    g.tarih + timedelta(days=1))
    if son60:
        gozlenen_gun = len({x.tarih for x in son60})
        beklenen_gun = config.SUREKLI_INDIRIM_PENCERESI_GUN
        gozlem_orani = gozlenen_gun / beklenen_gun
        indirimli_gun = sum(1 for x in son60 if x.liste_fiyati is not None)
        indirim_pay = indirimli_gun / gozlenen_gun if gozlenen_gun else 0
        if gozlem_orani < 0.50:
            d.kurallar.append(KuralSonucu(
                "K3-DATA", "Veri yetersizliği uyarısı", 0,
                f"Son 60 günlük pencerenin yalnızca %{gozlem_orani * 100:.0f}'ında gözlem "
                "bulunuyor; sürekli indirim kararı güvenilir değil."))
        elif indirim_pay >= config.SUREKLI_INDIRIM_ORANI:
            d.kurallar.append(KuralSonucu(
                "K3", "Sürekli indirim", 30,
                f"Gözlenen {gozlenen_gun} günün {indirimli_gun}'ünde (%{indirim_pay * 100:.0f}) indirim gösterilmiş. "
                f"Sürekli 'indirimde' olan bir ürünün asıl fiyatı indirimli fiyattır."))

    # --- K4: Hayali liste fiyatı -------------------------------------------
    gozlenen = seri[: i + 1]
    gozlem_gun = (gozlenen[-1].tarih - gozlenen[0].tarih).days + 1
    if (gozlenen[-1].tarih - gozlenen[0].tarih).days >= 29:
        en_yuksek = max(x.fiyat for x in gozlenen)
        if en_yuksek < g.liste_fiyati * 0.98:
            d.kurallar.append(KuralSonucu(
                "K4", "Hayali liste fiyatı", 35,
                f"{gozlem_gun} günlük gözlemde ürün hiçbir gün "
                f"üstü çizili fiyattan ({tr_sayi(g.liste_fiyati)}) satılmamış; en yüksek fiyat {tr_sayi(en_yuksek)}."))

    # --- K0: Soğuk başlangıç (ilk 30 gün için erken uyarı) ----------------
    if gozlem_gun < 30:
        if len(gozlenen) >= 10:
            indirim_orani_gun = sum(1 for x in gozlenen if x.liste_fiyati is not None) / len(gozlenen)
            en_yuksek = max(x.fiyat for x in gozlenen)
            if indirim_orani_gun >= 0.90 and en_yuksek < g.liste_fiyati * 0.98:
                d.kurallar.append(KuralSonucu(
                    "K0", "Soğuk başlangıç erken uyarı", 35,
                    f"İlk {gozlem_gun} günlük gözlemin %{indirim_orani_gun * 100:.0f}'ında ürün üstü çizili fiyattan "
                    f"({tr_sayi(g.liste_fiyati)}) hiç satılmadan sürekli indirimde gösterilmiş."))
        elif kategori_esigi is not None and d.iddia_oran is not None and d.iddia_oran > kategori_esigi:
            d.kurallar.append(KuralSonucu(
                "K0", "Soğuk başlangıç kategori aykırılığı", 30,
                f"Yeterli geçmiş yok ({gozlem_gun} gün); ancak iddia edilen %{d.iddia_oran:.0f} indirim "
                f"kategori üst sınırının (%{kategori_esigi:.0f}) belirgin biçimde üzerinde."))

    # --- K5: Çoklu satıcı / piyasa ortalaması sapması ----------------------
    if piyasa_fiyati is not None and piyasa_fiyati > 0:
        if g.liste_fiyati >= piyasa_fiyati * 1.25 and g.fiyat >= piyasa_fiyati * 0.90:
            fark_yuzde = (g.liste_fiyati / piyasa_fiyati - 1) * 100
            d.kurallar.append(KuralSonucu(
                "K5", "Piyasa ortalaması sapması", 35,
                f"Üstü çizili fiyat ({tr_sayi(g.liste_fiyati)}), aynı ürünün diğer satıcılardaki piyasa "
                f"fiyatından ({tr_sayi(piyasa_fiyati)}) %{fark_yuzde:.0f} daha yüksek."))

    # --- Karar --------------------------------------------------------------
    d.skor = float(min(100, sum(k.puan for k in d.kurallar)))
    if d.skor >= config.SAHTE_ESIGI:
        d.karar = "sahte"
    elif d.skor >= config.SUPHELI_ESIGI:
        d.karar = "supheli"
    elif d.referans_fiyat is None:
        d.karar = "veri_yetersiz"
    else:
        d.karar = "gercek"
    return d


def fiyat_sicramasi(seri: list[Gozlem], i: int, pencere: int = 60) -> str | None:
    """İndirim etiketi OLMADAN gerçekleşen ani fiyat değişimini bulur (robust z-skor).

    Ortalama/standart sapma yerine medyan/MAD kullanıyoruz; çünkü tek bir hatalı
    fiyat ortalamayı ve standart sapmayı bozar, medyanı bozmaz.
    """
    g = seri[i]
    if g.liste_fiyati is not None:
        return None  # indirim etiketi varsa düşüş "açıklanmış"tır
    gecmis = [x.fiyat for x in seri[max(0, i - pencere): i]]
    if len(gecmis) < 7:
        return None
    med = float(np.median(gecmis))
    mad = float(np.median(np.abs(np.array(gecmis) - med)))
    if mad > 0:
        z = 0.6745 * (g.fiyat - med) / mad
        anormal = abs(z) > config.Z_SKOR_ESIGI and abs(g.fiyat - med) / med > 0.10
    else:  # fiyat hep aynıysa MAD=0 olur; göreli sapmaya bak
        anormal = abs(g.fiyat - med) / med > 0.5
    if not anormal:
        return None
    return "ani_dusus" if g.fiyat < med else "ani_artis"


def seri_degerlendir(seri: list[Gozlem], cabuk_bozulur: bool = False) -> list[Degerlendirme]:
    return [degerlendir(seri, i, cabuk_bozulur) for i in range(len(seri))]


# --------------------------------------------------------------------------
# B) Makine öğrenmesi: kesitsel (anlık) aykırılık tespiti
# --------------------------------------------------------------------------
def kesitsel_aykirilik(df: pd.DataFrame) -> pd.Series:
    """Isolation Forest ile her ürüne 0-1 arası aykırılık skoru verir (1 = en sıra dışı).

    Özellikler:
      - log(liste fiyatı)
      - iddia edilen indirim oranı
      - indirimin kendi kategorisine göre z-skoru (kategori ortalamasından ne kadar sapıyor?)
      - müşteri puanı ve log(puan sayısı)
    """
    from sklearn.ensemble import IsolationForest

    X = pd.DataFrame(index=df.index)
    X["log_liste"] = np.log1p(df["liste_fiyati"])
    X["oran"] = df["iddia_oran"]
    grup = df.groupby("kategori")["iddia_oran"]
    std = grup.transform("std").replace(0, np.nan).fillna(1)
    X["kategori_z"] = (df["iddia_oran"] - grup.transform("mean")) / std
    X["puan"] = df["puan"].fillna(df["puan"].median()).fillna(4.0)
    X["log_puan_sayisi"] = np.log1p(df["puan_sayisi"].fillna(df["puan_sayisi"].median()).fillna(0))

    model = IsolationForest(n_estimators=200, contamination=config.ISOLATION_FOREST_KIRLILIK,
                            random_state=config.RASTGELE_TOHUM)
    model.fit(X)
    ham = -model.score_samples(X)  # büyük = daha aykırı
    return pd.Series((ham - ham.min()) / (ham.max() - ham.min() + 1e-12), index=df.index).round(4)


# --------------------------------------------------------------------------
# C) Makine öğrenmesi: zaman serisi tabanlı anomali tespiti
# --------------------------------------------------------------------------
def zaman_serisi_ozellikleri(seri: list[Gozlem]) -> dict[str, float]:
    """Bir ürünün fiyat geçmişinden zaman serisi ML öznitelikleri çıkarır."""
    fiyatlar = np.array([g.fiyat for g in seri], dtype=float)
    ort = float(fiyatlar.mean()) if len(fiyatlar) else 0.0
    oynaklik = float(fiyatlar.std() / ort) if ort > 0 else 0.0
    indirim_gun_orani = sum(1 for g in seri if g.liste_fiyati is not None) / max(1, len(seri))

    son = seri[-1]
    son_indirim_orani = oran(son.liste_fiyati, son.fiyat) if (son.liste_fiyati and son.liste_fiyati > son.fiyat) else 0.0
    liste_gerceklesme = float(fiyatlar.max() / son.liste_fiyati) if (son.liste_fiyati and son.liste_fiyati > 0) else 1.0

    # Kampanya/son gün öncesi 14 günlük artış hızı
    if len(fiyatlar) >= 20:
        yakin_tepe = float(fiyatlar[-15:-1].max())
        erken_medyan = float(np.median(fiyatlar[:-15]))
        son_14_artis = (yakin_tepe / erken_medyan - 1.0) if erken_medyan > 0 else 0.0
    else:
        son_14_artis = 0.0

    return {
        "indirim_gun_orani": round(indirim_gun_orani, 4),
        "oynaklik": round(oynaklik, 4),
        "son_14_artis": round(son_14_artis, 4),
        "liste_gerceklesme": round(liste_gerceklesme, 4),
        "son_indirim_orani": round(son_indirim_orani, 2),
    }


def zaman_serisi_aykirilik(seriler: dict[int, list[Gozlem]]) -> dict[int, float]:
    """Fiyat geçmişi serileri üzerinde Isolation Forest ile 0-1 arası anomali skoru üretir."""
    from sklearn.ensemble import IsolationForest

    gecerli_idler = [uid for uid, seri in seriler.items() if len(seri) >= 2]
    if not gecerli_idler:
        return {}
    X = pd.DataFrame([zaman_serisi_ozellikleri(seriler[uid]) for uid in gecerli_idler], index=gecerli_idler)
    if len(X) < 3:
        return {uid: 0.0 for uid in gecerli_idler}
    model = IsolationForest(
        n_estimators=200,
        contamination=config.ISOLATION_FOREST_KIRLILIK,
        random_state=config.RASTGELE_TOHUM,
    )
    model.fit(X)
    ham = -model.score_samples(X)
    norm = (ham - ham.min()) / (ham.max() - ham.min() + 1e-12)
    return {uid: round(float(s), 4) for uid, s in zip(gecerli_idler, norm)}
