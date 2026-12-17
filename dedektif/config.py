"""
Projenin tüm ayarları tek bir yerde.

Neden ayrı bir dosya? Eşik değerleri (ör. %15 zam eşiği) akademik olarak
tartışılabilir parametrelerdir. Hepsini burada toplamak, raporda
"hangi parametreleri kullandık?" sorusuna tek bakışta cevap verir.
"""
import os
from datetime import date
from pathlib import Path


def _env_dosyasi_yukle(env_dosyasi: Path | None = None):
    """Calistirma icin .env kullan. Ortam degiskenleri .env'deki degerlerden onceliklidir."""
    env_dosyasi = env_dosyasi or Path(__file__).resolve().parent.parent / ".env"
    if not env_dosyasi.is_file():
        return
    for satir in env_dosyasi.read_text(encoding="utf-8-sig").splitlines():
        satir = satir.strip()
        if not satir or satir.startswith("#") or "=" not in satir:
            continue
        ad, deger = satir.split("=", 1)
        ad = ad.strip()
        if ad and not os.environ.get(ad):
            os.environ[ad] = deger.strip().strip("\"").strip("'")


_env_dosyasi_yukle()

# --- Dizinler -------------------------------------------------------------
PROJE_DIZINI = Path(__file__).resolve().parent.parent
VERI_DIZINI = PROJE_DIZINI / "data"
RAPOR_DIZINI = PROJE_DIZINI / "raporlar"
GIDEN_KUTUSU = VERI_DIZINI / "giden_kutusu"  # e-posta ayarlı değilse bildirimler buraya yazılır

VERI_DIZINI.mkdir(exist_ok=True)
RAPOR_DIZINI.mkdir(exist_ok=True)

# --- Veritabanı (Data Layer) ---------------------------------------------
VERITABANI_URL = os.getenv("DEDEKTIF_DB", f"sqlite:///{VERI_DIZINI / 'dedektif.db'}")

# --- Yasal referans fiyat kuralı (Türkiye) --------------------------------
# Ticari Reklam ve Haksız Ticari Uygulamalar Yönetmeliği:
#   * 1 Ağustos 2026 öncesi: indirimden önceki son 30 günün en düşük fiyatı
#   * 1 Ağustos 2026 ve sonrası: indirimden önceki son 10 günün en düşük fiyatı
#     (RG 01.07.2026, sayı 33297)
#   * Meyve-sebze gibi çabuk bozulan mallar: bir önceki fiyat
KURAL_DEGISIM_TARIHI = date(2026, 8, 1)
ESKI_REFERANS_PENCERESI_GUN = 30
YENI_REFERANS_PENCERESI_GUN = 10

# --- Tespit eşikleri (Anomali Tespiti Modülü) -----------------------------
INDIRIM_TOLERANSI_PUAN = 2.0      # iddia edilen ile gerçek indirim arasında kabul edilen fark (yüzde puan)
ZAM_ESIGI = 0.15                  # "önce zam sonra indirim": kampanya öncesi %15+ zam
ZAM_ARAMA_PENCERESI_GUN = 45      # davranışsal kural için geriye bakış süresi (yasal pencereden uzun)
SUREKLI_INDIRIM_ORANI = 0.80      # son 60 günün %80'inden fazlasında "indirim" gösterilmişse
SUREKLI_INDIRIM_PENCERESI_GUN = 60
Z_SKOR_ESIGI = 3.0                # fiyat hatası/aykırı değer için
ISOLATION_FOREST_KIRLILIK = 0.05  # Kaggle anlık verisinde aykırı kabul edilen oran

# Karar eşikleri (0-100 şüphe skoru)
SAHTE_ESIGI = 60
SUPHELI_ESIGI = 30

# --- Web kazıma (Tool Layer) ---------------------------------------------
KAZIMA_USER_AGENT = "IndirimDedektifi/1.0 (akademik proje; iletisim: ogrenci@example.edu)"
KAZIMA_BEKLEME_SN = 2.0           # aynı siteye ardışık istekler arası bekleme (nezaket)
KAZIMA_ZAMAN_ASIMI_SN = 15

# --- Bildirim (Tool Layer) -----------------------------------------------
SMTP_SUNUCU = os.getenv("SMTP_SUNUCU")          # ör. smtp.gmail.com
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_KULLANICI = os.getenv("SMTP_KULLANICI")
SMTP_SIFRE = os.getenv("SMTP_SIFRE")             # Gmail için "uygulama şifresi"
SMTP_GONDEREN = os.getenv("SMTP_GONDEREN", SMTP_KULLANICI or "dedektif@localhost")
SMTP_ZAMAN_ASIMI_SN = int(os.getenv("SMTP_ZAMAN_ASIMI_SN", "20"))
DEDEKTIF_PUBLIC_URL = os.getenv("DEDEKTIF_PUBLIC_URL", "").rstrip("/")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL")

# --- Para birimi dönüşümü -------------------------------------------------
# Gerçek Kaggle (Amazon India) verisindeki ₹ tutarlarını ₺'ye çevirmek için
# pozitif bir kur girilebilir (ör. INR_TRY_KURU=0.45); 0 ise olduğu gibi kalır.
INR_TRY_KURU = float(os.getenv("INR_TRY_KURU", "0"))

# --- Simülasyon ----------------------------------------------------------
SIMULASYON_GUN_SAYISI = 90
RASTGELE_TOHUM = 42


def smtp_dogrula() -> tuple[bool, str]:
    """SMTP ayarlarının çalışma biçimini kontrol eder; sırları döndürmez."""
    eksikler = [ad for ad, deger in (
        ("SMTP_SUNUCU", SMTP_SUNUCU),
        ("SMTP_KULLANICI", SMTP_KULLANICI),
        ("SMTP_SIFRE", SMTP_SIFRE),
    ) if not deger]
    if eksikler:
        return False, "Eksik: " + ", ".join(eksikler)
    if SMTP_PORT not in (465, 587):
        return False, "Desteklenen SMTP portu 465 veya 587 olmalı"
    return True, "SMTP ayarları tamam"
