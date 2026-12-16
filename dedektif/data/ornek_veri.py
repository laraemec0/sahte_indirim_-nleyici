"""
ÖRNEK (SENTETİK) veri üretici.

Gerçek Kaggle dosyası (data/amazon.csv) henüz indirilmemişse sistemin
çalışabilmesi için AYNI SÜTUN BİÇİMİNDE sentetik bir dosya üretir.
Bilerek birkaç "kirli" satır ekliyoruz (eksik fiyat, '|' puan, tekrar eden
ürün, satış fiyatı > liste fiyatı) ki Veri Doğrulama Modülü'nün işe
yaradığını gösterebilelim.

ÖNEMLİ: Bu dosyadaki ürünler gerçek değildir; raporda bunu belirtin.
"""
import csv
import random
from pathlib import Path

URUN_KALIPLARI = {
    "Electronics": ["Kablosuz Kulaklık", "Akıllı Saat", "Bluetooth Hoparlör", "Powerbank 20000 mAh",
                    "Akıllı Telefon Kılıfı", "4K Smart TV 55\"", "Tablet 10\""],
    "Computers&Accessories": ["Mekanik Klavye", "Kablosuz Mouse", "USB-C Kablo", "Harici SSD 1 TB",
                              "Laptop Standı", "Webcam 1080p", "USB Hub"],
    "Home&Kitchen": ["Airfryer 5L", "Kahve Makinesi", "Tost Makinesi", "Elektrikli Süpürge",
                     "Blender Seti", "Su Isıtıcı", "Ütü"],
    "OfficeProducts": ["Defter Seti", "Kalem Seti", "Masa Lambası", "Not Kağıdı"],
    "Health&PersonalCare": ["Saç Kurutma Makinesi", "Tıraş Makinesi", "Diş Fırçası (Şarjlı)"],
    "Toys&Games": ["Lego Uyumlu Set", "Kutu Oyunu", "Puzzle 1000 Parça"],
}
FIYAT_ARALIGI = {
    "Electronics": (800, 40000), "Computers&Accessories": (150, 6000),
    "Home&Kitchen": (400, 12000), "OfficeProducts": (50, 800),
    "Health&PersonalCare": (300, 4000), "Toys&Games": (200, 3000),
}
SUTUNLAR = ["product_id", "product_name", "category", "discounted_price", "actual_price",
            "discount_percentage", "rating", "rating_count", "about_product", "product_link"]


def tl(x: float) -> str:
    return f"₺{x:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def ornek_csv_uret(yol: Path, urun_sayisi: int = 150, tohum: int = 42) -> Path:
    rnd = random.Random(tohum)
    satirlar = []
    for i in range(urun_sayisi):
        kat = rnd.choice(list(URUN_KALIPLARI))
        ad = f"{rnd.choice(URUN_KALIPLARI[kat])} Model {rnd.randint(100, 999)}"
        alt, ust = FIYAT_ARALIGI[kat]
        liste = round(rnd.uniform(alt, ust), -1)
        oran = rnd.choice([10, 15, 20, 25, 30, 40, 50, 60, 70])
        satis = round(liste * (1 - oran / 100), -1)
        satirlar.append({
            "product_id": f"B0ORNEK{i:04d}",
            "product_name": ad,
            "category": f"{kat}|Alt Kategori",
            "discounted_price": tl(satis),
            "actual_price": tl(liste),
            "discount_percentage": f"{oran}%",
            "rating": f"{rnd.uniform(3.2, 4.8):.1f}",
            "rating_count": f"{rnd.randint(5, 60000):,}",
            "about_product": "Örnek (sentetik) ürün açıklaması",
            "product_link": f"https://www.example.com/urun/B0ORNEK{i:04d}",
        })
    # --- Bilerek eklenen kirli satırlar -----------------------------------
    satirlar.append({**satirlar[0]})                                   # tekrar eden ürün
    satirlar.append({**satirlar[1], "product_id": "B0HATA0001", "discounted_price": ""})  # eksik fiyat
    satirlar.append({**satirlar[2], "product_id": "B0HATA0002", "rating": "|"})           # bozuk puan
    satirlar.append({**satirlar[3], "product_id": "B0HATA0003",                           # satış > liste
                     "discounted_price": "₺9.999,00", "actual_price": "₺999,00"})
    satirlar.append({**satirlar[4], "product_id": "B0HATA0004", "actual_price": "₺0,00"})  # sıfır fiyat

    with open(yol, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=SUTUNLAR)
        w.writeheader()
        w.writerows(satirlar)
    return yol
