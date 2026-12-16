"""
WORKFLOW LAYER — Web Scraping Modülü ("veriyi çeker")

Tool Layer'daki kazıma araçlarını ve Kaggle yükleyiciyi kullanarak veriyi
sisteme getirir. İki kaynak:
  1) Toplu kaynak: Kaggle CSV (data/amazon.csv; yoksa örnek veri üretilir)
  2) Canlı kaynak: Bir ürün URL'si (kendi bilgisayarınızda, internet erişimiyle)
"""
from pathlib import Path

import pandas as pd

from dedektif import config
from dedektif.data.kaggle_loader import kaggle_amazon_yukle
from dedektif.data.ornek_veri import ornek_csv_uret
from dedektif.tools.kazima_araclari import KazimaSonucu, urun_kaz

KAGGLE_DOSYASI = config.VERI_DIZINI / "amazon.csv"
ORNEK_DOSYASI = config.VERI_DIZINI / "ornek_amazon.csv"


def toplu_veri_cek(yol: str | Path | None = None) -> tuple[pd.DataFrame, str]:
    """(DataFrame, kaynak_aciklamasi) döndürür."""
    if yol:
        return kaggle_amazon_yukle(yol), f"Kaggle dosyası: {Path(yol).name}"
    if KAGGLE_DOSYASI.exists():
        return kaggle_amazon_yukle(KAGGLE_DOSYASI), "Kaggle Amazon Sales Dataset (amazon.csv)"
    if not ORNEK_DOSYASI.exists():
        ornek_csv_uret(ORNEK_DOSYASI)
    return kaggle_amazon_yukle(ORNEK_DOSYASI), "ÖRNEK sentetik veri (Kaggle biçiminde) — gerçek amazon.csv bulunamadı"


def canli_veri_cek(url: str, selenium_kullan: bool = False) -> KazimaSonucu:
    return urun_kaz(url, selenium_kullan=selenium_kullan)
