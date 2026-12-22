# İndirim Dedektifi — E-Ticarette Sahte İndirimi Önlemek

Python Programlama Dersi projesi · Lara Emeç (2526006051) & Nuray Naz Savaş (2526006039)

Bir ürünün sitede gösterdiği "üstü çizili" fiyatın gerçekten uygulanmış bir fiyat olup olmadığını
fiyat geçmişine bakarak denetleyen, sahte indirimleri gerekçesiyle birlikte işaretleyen ve
kullanıcıya bildirim gönderen çok katmanlı (ajan tabanlı) bir sistem.

---

## 1. Hızlı başlangıç

```bash
pip install -r requirements.txt
python -m dedektif kur        # veriyi yükle, analiz et, rapor üret (~5 sn)
python -m dedektif web        # http://127.0.0.1:5000 adresini tarayıcıda açın
python -m pytest -q           # otomatik testler
```

**Gerçek Kaggle verisiyle çalıştırmak için:** kaggle.com'da *Amazon Sales Dataset*
(`karkavelrajaj/amazon-sales-dataset`) sayfasından `amazon.csv` dosyasını indirip projedeki
`data/` klasörüne koyun ve `python -m dedektif kur` komutunu tekrar çalıştırın.
Dosya bulunmazsa sistem **aynı biçimde sentetik örnek veri** üretir (`data/ornek_amazon.csv`).
Raporda hangi verinin kullanıldığını mutlaka belirtin.

Diğer komutlar:

| Komut | Ne yapar |
|---|---|
| `python -m dedektif kur --kaggle yol/amazon.csv` | Belirli bir dosyayı kullanır |
| `python -m dedektif kur --simulasyonsuz` | Fiyat geçmişi üretmez; yalnızca Kaggle anlık verisi + makine öğrenmesi |
| `python -m dedektif takip [URL ...]` | Ürün sayfalarını kazır (boş bırakılırsa kayıtlı URL'ler taranır) |
| `python -m dedektif otomatik-takip` | Kayıtlı URL'leri belirli aralıklarla otomatik tarar (`--aralik-saat`, `--bir-kez`) |
| `python -m dedektif rapor` | `raporlar/` altına yeni Markdown rapor yazar |
| `python -m dedektif ablation` | Eşik parametreleri için duyarlılık (ablation) analizi üretir |

E-posta göndermek için ortam değişkenleri: `SMTP_SUNUCU`, `SMTP_PORT`, `SMTP_KULLANICI`,
`SMTP_SIFRE` (Gmail için "uygulama şifresi"). Ayarlı değilse bildirimler `data/giden_kutusu/`
klasörüne dosya olarak yazılır.

Gerçek doğrulama e-postası için proje kökündeki `.env.example` dosyasını `.env` olarak
kopyalayın, SMTP bilgilerini doldurun ve uygulamayı yeniden başlatın:

```powershell
Copy-Item .env.example .env
python -m dedektif web
```

Doğrulama e-postasındaki bağlantı, uygulamanın çalıştığı adresi kullanır. E-postayı
başka cihazdan açacaksanız `.env` içindeki `DEDEKTIF_PUBLIC_URL` değerini uygulamanın
erişilebilir HTTPS adresiyle ayarlayın (ör. `https://ornek.com`). Yerel kullanımda
uygulamayı çalışır durumda tutun ve bağlantıyı aynı bilgisayarda açın.

E-postadaki onay ve ret düğmeleri bağlantıya tıklanınca işlemi doğrudan tamamlar.
Bazı e-posta güvenlik tarayıcıları bağlantıları otomatik açarak bu işlemi tetikleyebilir.

---

## 2. Mimari şema ↔ kod eşleşmesi

| Katman | Şemadaki bileşen | Dosya |
|---|---|---|
| **Channels** | Web tarayıcı arayüzü | `web/app.py`, `web/templates/` |
| | Mobil uygulama / fiyat karşılaştırma API'si | `web/app.py` → `/api/...` uç noktaları |
| **Workflow/Agent Layer** | Price Tracker modülü (sıralı iş akışı adımı) | `dedektif/agents/price_tracker.py` |
| | Trend Analysis Agent'ı | `dedektif/agents/trend_analysis.py` |
| | Notification modülü (sıralı iş akışı adımı) | `dedektif/agents/notification.py` |
| | İş akışı adımlarını sırayla çağıran orkestratör | `dedektif/agents/orchestrator.py` |
| **Workflow Layer** | Web Scraping Modülü — *veriyi çeker* | `dedektif/workflow/scraping.py` |
| | Veri Doğrulama Modülü — *hatalı veriyi eler* | `dedektif/workflow/validation.py` |
| | Anomali Tespiti Modülü — *şüpheli fiyatı bulur* | `dedektif/workflow/anomaly.py` |
| | Raporlama Modülü — *özet oluşturur* | `dedektif/workflow/reporting.py` |
| **Tool Layer** | Web kazıma kütüphaneleri | `dedektif/tools/kazima_araclari.py` |
| | Veritabanı ORM | `dedektif/db/database.py` (SQLAlchemy) |
| | E-posta / SMS API | `dedektif/tools/bildirim_araclari.py` |
| **Data Layer** | Ürün fiyat verileri, tarihsel fiyat serileri, satıcı bilgileri, ürün metaverileri | `dedektif/db/models.py` |
| | Kaggle verisinin okunması | `dedektif/data/kaggle_loader.py` |

Veri akışı:
`Kaggle CSV / URL → Scraping → Doğrulama → Veritabanı → Anomali Tespiti → Uyarı → Bildirim → Rapor`

---

## 3. Sahte indirim nasıl tespit ediliyor?

### 3.1 Yasal dayanak
Ticari Reklam ve Haksız Ticari Uygulamalar Yönetmeliği'ne göre "indirimden önceki fiyat",
indirimin başladığı tarihten önceki belirli bir dönemin **en düşük** fiyatıdır:

- **1 Ağustos 2026 öncesi:** son **30 gün** (2022 düzenlemesi)
- **1 Ağustos 2026 ve sonrası:** son **10 gün** (RG 01.07.2026, sayı 33297)
- Meyve-sebze gibi çabuk bozulan mallar: **bir önceki fiyat**

Sistem, kampanyanın başladığı tarihe bakarak doğru pencereyi kendisi seçer (`yasal_pencere()`).

### 3.2 Kurallar (açıklanabilir şüphe skoru, 0–100)

| Kod | Kural | Puan | Ne zaman tetiklenir? |
|---|---|---|---|
| K1 | Yasal referans ihlali | 60 (gerçek indirim yoksa 75) | İddia edilen indirim, yasal referans fiyata göre hesaplanan gerçek indirimden 2 puandan fazla büyükse |
| K2 | Önce zam sonra indirim | 40 | Kampanyadan önceki 3 haftada fiyat, daha önceki döneme göre %15+ şişirilmiş ve bu fiyat üstü çizili gösterilmişse |
| K3 | Sürekli indirim | 30 | Son 60 günün %80'inden fazlasında indirim gösterilmişse |
| K4 | Hayali liste fiyatı | 35 | En az 30 günlük gözlemde ürün üstü çizili fiyattan hiç satılmamışsa |

Karar: **≥60 sahte**, **30–59 şüpheli**, altı **gerçek indirim**. Her karar, hangi kuralın neden
tetiklendiğini cümleyle açıklar (bkz. ürün sayfasındaki "Neden?" bölümü).

Ek olarak:
- **Fiyat sıçraması:** İndirim etiketi olmadan gelen ani düşüş/artış, medyan ve MAD tabanlı
  (aykırı değere dayanıklı) z-skor ile bulunur. Fiyat hatası olabileceği için ayrı uyarı üretir.
- **Makine öğrenmesi (Isolation Forest):** Fiyat geçmişi olmayan Kaggle anlık verisinde,
  kategorisine göre sıra dışı indirim oranlarını işaretler (tablodaki "ML" sütunu). Bu bir
  kanıt değil, "incelenmeye değer" sinyalidir. Kesitsel ve zaman serisi Isolation Forest
  sinyalleri raporda kural kararlarıyla birlikte ele alınır; tek başına sahte karar üretmez.

### 3.3 Önemli bulgu: yasal boşluk
`uzun_once_zam` senaryosunda fiyat kampanyadan **14–20 gün önce** şişirilir. 10 günlük yeni kurala
göre bu **yasaldır** (K1 tetiklenmez), ama davranışsal K2 kuralı bunu "şüpheli" olarak yakalar.
Aynı senaryo 30 günlük eski kurala göre ihlaldir (bkz. `test_ayni_senaryo_eski_kuralda_ihlal`).
Yani pencerenin 30 günden 10 güne kısalması, "önce zam sonra indirim" taktiğine daha geniş alan bırakır.
Bu, raporun tartışma bölümü için güçlü bir noktadır.

---

## 4. Veri ve değerlendirme

Kaggle Amazon Sales Dataset tek bir güne ait fiyatları içerir (satış fiyatı + üstü çizili fiyat).
Sahte indirimi kanıtlamak için fiyat geçmişi gerektiğinden, her ürün için son günü Kaggle'daki
gerçek değerlerle biten **90 günlük bir geçmiş simüle edilir** (`dedektif/data/gecmis_simulatoru.py`).
Her ürüne bilinen bir senaryo atanır; böylece tespitin doğruluğu ölçülebilir:

| Senaryo | Pay | Gerçek durum |
|---|---|---|
| `durust` | %45 | Gerçek indirim |
| `kisa_once_zam` | %20 | Sahte (yasal pencere içinde zam) |
| `uzun_once_zam` | %10 | Sahte / manipülatif (yasal pencere dışında zam) |
| `hayali_liste` | %17 | Sahte (üstü çizili fiyat hiç uygulanmamış) |
| `fiyat_hatasi` | %8 | Gerçek indirim + bir günlük fiyat hatası |

Örnek veriyle elde edilen sonuç (indirimli 3.241 ürün-gün):

| Pozitif sayılan karar | Precision | Recall | F1 |
|---|---|---|---|
| Sahte | 1,000 | 0,673 | 0,804 |
| Sahte + Şüpheli | 1,000 | 0,705 | 0,827 |
| Sahte + Şüpheli (ilk 30 gün hariç) | 1,000 | 1,000 | 1,000 |

**Dürüst yorum (raporda belirtin):**
- Kaçırılan vakaların neredeyse tamamı ilk 30 gündedir: sürekli/hayali indirim kurallarının
  hüküm verebilmesi için en az 30 günlük geçmiş gerekir ("soğuk başlangıç" sorunu).
- Simülasyon kuralları bilinen kalıplara göre ürettiği için bu skorlar **iyimser bir üst sınırdır**.
  Gerçek sitelerde gürültü, eksik günler ve farklı manipülasyon biçimleri başarıyı düşürecektir.
  Gerçek doğrulama için birkaç hafta boyunca `takip` komutuyla canlı veri toplanmalıdır.

---

## 5. Literatürle bağlantı

| Çalışma | Projede nerede? |
|---|---|
| Ramakrishnan vd. (2019) — Walmart fiyat anomalileri, kural tabanlı açıklama | Açıklanabilir kural motoru (K1–K4), iş etkisine göre skor |
| Rehman vd. (2024) — Isolation Forest, Z-skor | `kesitsel_aykirilik()` ve robust z-skor fiyat sıçraması |
| Chen (2024) — BeautifulSoup / Scrapy / Selenium karşılaştırması | `kazima_araclari.py`: BeautifulSoup + opsiyonel Selenium |
| Özakyıldız vd. (2024), Tejaswi vd. (2025) — fiyat karşılaştırma sistemleri | Web arayüzü + JSON API, geçmiş fiyat grafiği |
| Patel vd. (2024) — fiyat takibi + e-posta bildirimi | Notification Agent, hedef fiyat aboneliği |
| Mridu vd. (2025) — tüketicilerin şişirilmiş orijinal fiyatlara şüphesi | Projenin motivasyonu: K2 ve K4 kuralları |
| Baye vd. (2004), Mizuno & Watanabe (2013) — fiyat dağılımı | Kategori bazlı indirim dağılımı (ML özelliği `kategori_z`) |

---

## 6. Etik ve sınırlılıklar
- Kazıyıcı `robots.txt`'ye uyar, istekler arasında 2 sn bekler ve kendini tanıtan bir User-Agent kullanır.
  Kazımadan önce sitenin kullanım koşullarını okuyun; düşük hızda ve akademik amaçla kullanın.
- Birçok büyük site fiyatı JavaScript ile yükler; bu durumda `selenium` kurulmalı veya siteye
  özel seçiciler `SITE_SECICILERI` sözlüğüne eklenmelidir.
- Sistem hukuki bir karar vermez; "yönetmeliğe göre şüpheli" sinyali üretir.
- Sistemdeki tüm fiyatlar ve örnek veriler Türk Lirası (₺) cinsindendir (Kaggle veri seti yüklendiğinde de para birimi `₺` olarak gösterilir).

### Bilinen sınırlılıklar
- Başarı ölçümleri sentetik fiyat geçmişlerine dayanır; henüz bağımsız gerçek-vaka doğrulaması yoktur.
- Gerçek veri toplama minimum 20–30 ürün ve en az 2 hafta gerektirir; kullanım koşullarına izin vermeyen sitelerden veri toplanmaz.
- SMS bildirimi şu an yalnızca dosya çıktısı üreten iskelet sağlayıcıdır; canlı SMS sağlayıcısı için HTTP entegrasyonu gerekir.
- Mobil uygulama bulunmamaktadır; mobil istemciler JSON API uçlarını kullanabilir.
- Geleceğe yönelik tahmin henüz doğrusal eğim ve oynaklık analiziyle sınırlıdır; gerçek fiyat tahmin modeli değildir.
- "Ajan" terimleri, kendi başına karar veren bağımsız AI ajanlarını değil, orkestratörün sırayla çağırdığı modülleri ifade eder.

## 7. Proje yapısı
```
dedektif/
  config.py            tüm eşikler ve ayarlar
  agents/              Price Tracker, Trend Analysis, Notification, orkestratör
  workflow/            scraping, validation, anomaly, reporting
  tools/               kazıma ve bildirim araçları
  db/                  ORM modelleri ve bağlantı
  data/                Kaggle yükleyici, örnek veri, geçmiş simülatörü
web/                   Flask uygulaması, şablonlar, CSS
eklenti/               Chrome tarayıcı eklentisi (Manifest V3)
tests/                 pytest testleri
data/                  veritabanı, CSV'ler, giden kutusu (otomatik oluşur)
raporlar/              üretilen Markdown raporlar
LICENSE                MIT Lisansı
```

## 8. Lisans
Bu proje [MIT Lisansı](LICENSE) altında lisanslanmıştır.
