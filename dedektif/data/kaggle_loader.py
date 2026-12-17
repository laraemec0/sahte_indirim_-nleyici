"""
Kaggle veri yükleyici.

Hedef veri seti: Kaggle "Amazon Sales Dataset" (karkavelrajaj/amazon-sales-dataset),
dosya adı: amazon.csv (~1.465 satır). Bu veri setinde her ürün için
  discounted_price  -> satış fiyatı           ("₹399")
  actual_price      -> üstü çizili liste fiyatı ("₹1,099")
  discount_percentage -> iddia edilen indirim ("64%")
bulunur. Yani bir "anlık görüntü" (snapshot) veridir, fiyat geçmişi içermez.

İndirme seçenekleri (kendi bilgisayarınızda):
  1) Tarayıcıdan: kaggle.com/datasets/karkavelrajaj/amazon-sales-dataset -> Download
     -> amazon.csv dosyasını projedeki data/ klasörüne koyun.
  2) Kod ile:  pip install kagglehub
               import kagglehub; yol = kagglehub.dataset_download("karkavelrajaj/amazon-sales-dataset")

Bu modül sadece OKUR ve SAYIYA ÇEVİRİR. Hatalı satırları elemek
Veri Doğrulama Modülü'nün (workflow/validation.py) işidir.
"""
import re
from pathlib import Path

import numpy as np
import pandas as pd

from dedektif import config

# Kaggle'daki İngilizce ana kategoriler -> Türkçe
KATEGORI_CEVIRI = {
    "Computers&Accessories": "Bilgisayar & Aksesuar",
    "Electronics": "Elektronik",
    "Home&Kitchen": "Ev & Mutfak",
    "OfficeProducts": "Ofis Ürünleri",
    "MusicalInstruments": "Müzik Aletleri",
    "HomeImprovement": "Yapı Market",
    "Toys&Games": "Oyuncak & Oyun",
    "Car&Motorbike": "Oto & Motosiklet",
    "Health&PersonalCare": "Sağlık & Kişisel Bakım",
}


def para_cevir(deger) -> float:
    """'₹1,099' -> 1099.0 ; '1.299,90 TL' -> 1299.9 ; okunamazsa NaN."""
    if deger is None or (isinstance(deger, float) and np.isnan(deger)):
        return np.nan
    if isinstance(deger, (int, float)):
        return float(deger)
    metin = re.sub(r"[^\d.,]", "", str(deger))
    if not metin:
        return np.nan
    # Türkçe biçim (1.299,90) mı, İngilizce biçim (1,299.90) mı?
    if "," in metin and "." in metin:
        if metin.rfind(",") > metin.rfind("."):
            metin = metin.replace(".", "").replace(",", ".")
        else:
            metin = metin.replace(",", "")
    elif "," in metin:
        # "1,099" (binlik) mi "12,5" (ondalık) mı? Virgülden sonra 3 hane varsa binlik.
        parca = metin.split(",")
        metin = metin.replace(",", "") if len(parca[-1]) == 3 else metin.replace(",", ".")
    elif "." in metin:
        # "1.099 TL" veya "1.250.000" gibi Türkçe binlik ayraçları temizle ("0.250" hariç).
        parca = metin.split(".")
        if metin.count(".") > 1 or (len(parca[-1]) == 3 and parca[0] != "0"):
            metin = metin.replace(".", "")
    try:
        return float(metin)
    except ValueError:
        return np.nan


def yuzde_cevir(deger) -> float:
    try:
        return float(str(deger).replace("%", "").strip())
    except ValueError:
        return np.nan


def sayi_cevir(deger) -> float:
    try:
        return float(str(deger).replace(",", "").strip())
    except ValueError:
        return np.nan


def ana_kategori(kategori_yolu) -> str:
    if not isinstance(kategori_yolu, str) or not kategori_yolu:
        return "Diğer"
    ilk = kategori_yolu.split("|")[0]
    return KATEGORI_CEVIRI.get(ilk, ilk)


def kaggle_amazon_yukle(yol: str | Path, inr_try_kuru: float | None = None) -> pd.DataFrame:
    """amazon.csv'yi okuyup sistemin standart sütun adlarına çevirir."""
    ham = pd.read_csv(yol, dtype=str, keep_default_na=False)
    beklenen = {"product_id", "product_name", "category", "discounted_price", "actual_price"}
    eksik = beklenen - set(ham.columns)
    if eksik:
        raise ValueError(f"Bu dosya Amazon Sales Dataset biçiminde değil. Eksik sütunlar: {eksik}")

    df = pd.DataFrame({
        "dis_kimlik": ham["product_id"].str.strip(),
        "ad": ham["product_name"].str.strip(),
        "kategori": ham["category"].map(ana_kategori),
        "fiyat": ham["discounted_price"].map(para_cevir),
        "liste_fiyati": ham["actual_price"].map(para_cevir),
        "iddia_oran": ham["discount_percentage"].map(yuzde_cevir) if "discount_percentage" in ham else np.nan,
        "puan": ham["rating"].map(sayi_cevir) if "rating" in ham else np.nan,
        "puan_sayisi": ham["rating_count"].map(sayi_cevir) if "rating_count" in ham else np.nan,
        "url": ham["product_link"] if "product_link" in ham else "",
        "image_url": (
            ham["image_link"] if "image_link" in ham
            else ham["imgLink"] if "imgLink" in ham
            else ham["image_url"] if "image_url" in ham
            else ""
        ),
    })
    kur = config.INR_TRY_KURU if inr_try_kuru is None else inr_try_kuru
    if kur and kur > 0:
        rupi_satir = (ham["discounted_price"].str.contains("₹", regex=False)
                      | ham["actual_price"].str.contains("₹", regex=False))
        if rupi_satir.any():
            df.loc[rupi_satir, "fiyat"] = (df.loc[rupi_satir, "fiyat"] * kur).round(2)
            df.loc[rupi_satir, "liste_fiyati"] = (df.loc[rupi_satir, "liste_fiyati"] * kur).round(2)
    df["para_birimi"] = "₺"  # Türkiye pazarı için Türk Lirası (₺)
    return df
