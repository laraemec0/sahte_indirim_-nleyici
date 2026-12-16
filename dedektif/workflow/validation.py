"""
WORKFLOW LAYER — Veri Doğrulama Modülü ("hatalı veriyi eler")

İki seviyede çalışır:
  1) Toplu doğrulama: Kaggle/CSV'den gelen ürün tablosu (pandas DataFrame)
  2) Tekil doğrulama: kazıyıcıdan (scraper) gelen tek bir fiyat gözlemi

Her elenen satır için NEDEN elendiği kaydedilir. Bu, raporlama ve
akademik şeffaflık için önemlidir ("verinin %X'i şu sebeple çıkarıldı").
"""
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

MAKUL_UST_FIYAT = 10_000_000  # 10 milyon üstü fiyat büyük olasılıkla veri hatasıdır


@dataclass
class DogrulamaRaporu:
    giris_satir: int = 0
    gecerli_satir: int = 0
    elenenler: dict = field(default_factory=dict)   # neden -> adet
    duzeltilenler: dict = field(default_factory=dict)

    def ekle(self, sozluk, neden, adet):
        if adet:
            sozluk[neden] = sozluk.get(neden, 0) + int(adet)

    def ozet(self) -> str:
        satirlar = [f"Giriş: {self.giris_satir} satır -> Geçerli: {self.gecerli_satir} satır"]
        for n, a in self.elenenler.items():
            satirlar.append(f"  - Elendi ({n}): {a}")
        for n, a in self.duzeltilenler.items():
            satirlar.append(f"  - Düzeltildi ({n}): {a}")
        return "\n".join(satirlar)


def tablo_dogrula(df: pd.DataFrame) -> tuple[pd.DataFrame, DogrulamaRaporu]:
    r = DogrulamaRaporu(giris_satir=len(df))
    df = df.copy()

    # 1) Kimlik veya ad eksik
    maske = df["dis_kimlik"].isna() | (df["dis_kimlik"] == "") | df["ad"].isna() | (df["ad"] == "")
    r.ekle(r.elenenler, "kimlik/ad eksik", maske.sum()); df = df[~maske]

    # 2) Tekrar eden ürün (Kaggle veri setinde aynı ürün birden çok yorumla tekrar edebiliyor)
    maske = df.duplicated("dis_kimlik", keep="first")
    r.ekle(r.elenenler, "tekrar eden ürün", maske.sum()); df = df[~maske]

    # 3) Fiyat okunamadı
    maske = df["fiyat"].isna() | df["liste_fiyati"].isna()
    r.ekle(r.elenenler, "fiyat okunamadı/eksik", maske.sum()); df = df[~maske]

    # 4) Sıfır/negatif ya da absürt büyük fiyat
    maske = (df["fiyat"] <= 0) | (df["liste_fiyati"] <= 0) | (df["liste_fiyati"] > MAKUL_UST_FIYAT)
    r.ekle(r.elenenler, "sıfır/negatif/absürt fiyat", maske.sum()); df = df[~maske]

    # 5) Satış fiyatı liste fiyatından büyük: "indirim" mantıksal olarak imkânsız
    maske = df["fiyat"] > df["liste_fiyati"] * 1.001
    r.ekle(r.elenenler, "satış fiyatı > liste fiyatı", maske.sum()); df = df[~maske]

    # 6) Düzeltmeler (satırı atmak yerine onar)
    bozuk_puan = df["puan"].isna() | (df["puan"] < 0) | (df["puan"] > 5)
    r.ekle(r.duzeltilenler, "bozuk puan -> boş", bozuk_puan.sum())
    df.loc[bozuk_puan, "puan"] = np.nan

    hesaplanan = ((1 - df["fiyat"] / df["liste_fiyati"]) * 100).round(0)
    tutarsiz = df["iddia_oran"].isna() | ((df["iddia_oran"] - hesaplanan).abs() > 1.5)
    r.ekle(r.duzeltilenler, "indirim oranı fiyatlardan yeniden hesaplandı", tutarsiz.sum())
    df.loc[tutarsiz, "iddia_oran"] = hesaplanan[tutarsiz]

    df["kategori"] = df["kategori"].fillna("Diğer")
    r.gecerli_satir = len(df)
    return df.reset_index(drop=True), r


@dataclass
class GozlemSonucu:
    gecerli: bool
    neden: str = ""


def gozlem_dogrula(fiyat: float | None, liste_fiyati: float | None,
                   onceki_fiyat: float | None = None) -> GozlemSonucu:
    """Kazıyıcıdan gelen tek bir gözlemi kontrol eder."""
    if fiyat is None or not np.isfinite(fiyat):
        return GozlemSonucu(False, "fiyat bulunamadı")
    if fiyat <= 0 or fiyat > MAKUL_UST_FIYAT:
        return GozlemSonucu(False, "fiyat makul aralıkta değil")
    if liste_fiyati is not None and liste_fiyati < fiyat:
        return GozlemSonucu(False, "üstü çizili fiyat satış fiyatından düşük")
    if onceki_fiyat and (fiyat / onceki_fiyat > 10 or fiyat / onceki_fiyat < 0.05):
        # Silmiyoruz ama işaretliyoruz: gerçek bir fiyat hatası da olabilir (Anomali modülü bakar)
        return GozlemSonucu(True, "uyarı: önceki güne göre 10 kattan fazla değişim")
    return GozlemSonucu(True)
