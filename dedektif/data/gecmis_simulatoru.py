"""
Tarihsel fiyat serisi simülatörü.

NEDEN GEREKLİ? Kaggle Amazon veri seti tek bir gün için fiyat içerir.
Sahte indirimi kanıtlamanın tek yolu ise ürünün GEÇMİŞ fiyatlarına bakmaktır
(yönetmelik de "indirimden önceki X günün en düşük fiyatı" der).
Bu yüzden her Kaggle ürünü için, son günü Kaggle'daki gerçek değerlerle
biten 90 günlük bir geçmiş üretiyoruz.

Her ürüne bir SENARYO atanır ve bu senaryo "gerçek etiket" olarak saklanır.
Böylece tespit modülümüzün doğruluğunu (precision / recall / F1) ölçebiliriz.
Bu, literatürdeki Rehman vd. (2024) ve Ramakrishnan vd. (2019) çalışmalarında
olduğu gibi etiketli veriyle model değerlendirme yaklaşımıdır.

Senaryolar:
  durust          : Ürün uzun süre liste fiyatından satılmış, sonra gerçekten indirime girmiş.
  kisa_once_zam   : Ürün ucuza satılıyormuş; kampanyadan 4-8 gün önce fiyat şişirilmiş,
                    ardından "büyük indirim" ilan edilmiş. (Yasal 10 gün kuralını ihlal eder.)
  uzun_once_zam   : Fiyat kampanyadan 14-20 gün önce şişirilmiş. 10 günlük yasal pencereye
                    takılmaz ama davranış olarak yine manipülatiftir. (Yasal boşluk örneği.)
  hayali_liste    : Üstü çizili fiyattan ürün HİÇ satılmamış; "indirim" sürekli gösterilmiş.
  fiyat_hatasi    : Dürüst ürün; ama bir gün sistem hatasıyla fiyat %90 düşük girilmiş.
"""
import random
from datetime import date, timedelta

SENARYO_AGIRLIKLARI = {
    "durust": 0.45,
    "kisa_once_zam": 0.20,
    "uzun_once_zam": 0.10,
    "hayali_liste": 0.17,
    "fiyat_hatasi": 0.08,
}
SAHTE_SENARYOLAR = {"kisa_once_zam", "uzun_once_zam", "hayali_liste"}


def _gurultu(rnd: random.Random, fiyat: float, olasilik=0.08, genlik=0.01) -> float:
    """Gerçek hayattaki küçük fiyat oynamalarını taklit eder."""
    if rnd.random() < olasilik:
        fiyat *= 1 + rnd.uniform(-genlik, genlik)
    return round(fiyat, 2)


def senaryo_sec(rnd: random.Random, indirimli: float, liste: float) -> str:
    oran = 1 - indirimli / liste if liste else 0
    if oran <= 0.01:
        return "indirimsiz"
    s = rnd.choices(list(SENARYO_AGIRLIKLARI), weights=list(SENARYO_AGIRLIKLARI.values()))[0]
    # Önce zam senaryosu için liste fiyatı, "normal" fiyattan en az %20 yüksek olmalı
    if s in {"kisa_once_zam", "uzun_once_zam"} and oran < 0.2:
        s = "durust"
    return s


def gecmis_uret(indirimli: float, liste: float, bitis: date, gun_sayisi: int,
                rnd: random.Random, senaryo: str | None = None) -> tuple[str, list[dict]]:
    """Bir ürün için [{'tarih','fiyat','liste_fiyati','sahte_etiketi'}, ...] üretir.

    Son gün her zaman Kaggle'daki değerlere eşittir (fiyat=indirimli, liste=liste).
    """
    senaryo = senaryo or senaryo_sec(rnd, indirimli, liste)
    gunler = [bitis - timedelta(days=gun_sayisi - 1 - i) for i in range(gun_sayisi)]
    satirlar = []

    if senaryo == "indirimsiz":
        for g in gunler:
            satirlar.append(dict(tarih=g, fiyat=_gurultu(rnd, indirimli), liste_fiyati=None, sahte_etiketi=False))
        satirlar[-1]["fiyat"] = indirimli
        return senaryo, satirlar

    kampanya = rnd.randint(1, 21) if senaryo in {"durust", "fiyat_hatasi"} else rnd.randint(1, 30)
    taban = indirimli * rnd.uniform(1.0, 1.12)
    zam_suresi = rnd.randint(1, 40)
    hata_gunu = rnd.randint(10, gun_sayisi - kampanya - 5)

    for i, g in enumerate(gunler):
        kalan = gun_sayisi - i  # kampanyanın bitişine kalan gün (son gün = 1)
        kampanyada = kalan <= kampanya
        if senaryo in {"durust", "fiyat_hatasi"}:
            if kampanyada:
                satirlar.append(dict(tarih=g, fiyat=indirimli, liste_fiyati=liste, sahte_etiketi=False))
            else:
                f = liste * 0.10 if (senaryo == "fiyat_hatasi" and i == hata_gunu) else _gurultu(rnd, liste)
                satirlar.append(dict(tarih=g, fiyat=round(f, 2), liste_fiyati=None, sahte_etiketi=False))
        elif senaryo in {"kisa_once_zam", "uzun_once_zam"}:
            if kampanyada:
                satirlar.append(dict(tarih=g, fiyat=indirimli, liste_fiyati=liste, sahte_etiketi=True))
            elif kalan <= kampanya + zam_suresi:
                zam_orani = rnd.uniform(0.05, 0.40)
                yuksek_fiyat = taban * (1 + zam_orani)
                satirlar.append(dict(tarih=g, fiyat=_gurultu(rnd, yuksek_fiyat, 0.20, 0.05),
                                     liste_fiyati=None, sahte_etiketi=False))
            else:
                satirlar.append(dict(tarih=g, fiyat=_gurultu(rnd, taban, 0.20, 0.05),
                                     liste_fiyati=None, sahte_etiketi=False))
        elif senaryo == "hayali_liste":
            satirlar.append(dict(tarih=g, fiyat=_gurultu(rnd, indirimli, 0.1, 0.03),
                                 liste_fiyati=liste, sahte_etiketi=True))
    satirlar[-1]["fiyat"] = indirimli  # son gün = Kaggle'daki anlık değer
    if rnd.random() < 0.25:
        silinecekler = set(rnd.sample(range(max(0, gun_sayisi - 60), gun_sayisi), k=rnd.randint(1, 8)))
        satirlar = [x for i, x in enumerate(satirlar) if i not in silinecekler]
    return senaryo, satirlar
