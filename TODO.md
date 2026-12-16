# İndirim Dedektifi — Geliştirme To-Do Listesi

Bu liste projenin teknik sağlamlığını, gerçek dünya (TR e-ticaret) uyumluluğunu ve akademik derinliğini artırmak için hazırlanmış yol haritasıdır.

---

## 1. Yüksek Öncelik (Hızlı Kazanımlar ve Teknik Borç)

- [x] **`para_cevir()` Türkçe binlik ayrıştırmasını düzelt** (`dedektif/data/kaggle_loader.py`)
  - Virgülsüz Türkçe binlik yazımları (`"1.099 TL"`) ondalık (`1.099`) olarak okumaması için `elif "." in metin:` kontrolü ekle.
  - Gerçek Kaggle `amazon.csv` (`₹`) dosyası yüklendiğinde isteğe bağlı kur çarpanıyla (`INR -> TRY`) dönüştürme seçeneği ekle.
- [x] **Web arayüzünde abonelik yönetimi ve güvenlik** (`web/app.py`, `web/templates/uyarilar.html`)
  - Mevcut abonelikleri arayüzden silebilme (`POST /uyarilar/<id>/sil`) desteği ekle.
  - `app.secret_key` değerini sabit metin yerine `os.getenv("DEDEKTIF_SECRET_KEY", ...)` üzerinden oku.
- [x] **Test kapsamını genişlet** (`tests/test_dedektif.py`)
  - `NotificationAgent` için hedef fiyat uyarısı, sahte indirim uyarısı ve aynı gün tekil uyarı kısıtı testleri yaz.
  - `TrendAnalysisAgent` (`trend_hesapla`) ve `POST /api/kontrol` / `POST /api/takip` hata senaryoları için testler ekle.

---

## 2. Orta Öncelik (Gerçek TR Verisi, Bildirim ve Performans)

- [x] **TR e-ticaret siteleri için kazıma adaptörleri** (`dedektif/tools/kazima_araclari.py`)
  - `SITE_SECICILERI` sözlüğünü popüler TR siteleri için doldur.
  - Sayfa içine gömülü `<script>` JSON nesnelerinden (`__NEXT_DATA__`, uygulama state JSON'ları) fiyat ve üstü çizili fiyat okuyan çıkarıcı ekle.
- [x] **Otomatik günlük takip zamanlayıcısı** (`dedektif/agents/orchestrator.py`, `dedektif/__main__.py`)
  - Veritabanındaki `url:` ön ekli tüm takip edilen ürünleri otomatik tarayıp güncelleyen zamanlanmış görev komutu/servisi ekle.
- [x] **Yeni bildirim kanalları** (`dedektif/tools/bildirim_araclari.py`)
  - `Bildirici` temel sınıfından türeyen `TelegramBildirici` veya `DiscordBildirici` (webhook) sınıfı ekle.
- [x] **Artımlı (Incremental) analiz optimizasyonu** (`dedektif/agents/trend_analysis.py`, `dedektif/workflow/anomaly.py`)
  - `urun_analiz_et()` içinde her seferinde tüm `Degerlendirme` satırlarını silip baştan hesaplamak yerine yalnızca yeni eklenen günleri değerlendirecek yapı kur.
- [x] **Web paneli iyileştirmeleri** (`web/app.py`, `web/templates/`)
  - Üretilen Markdown raporları tarayıcıdan görüntüleme/indirme (`/raporlar`) ve CSV yükleme ekranı ekle.

---

## 3. İleri Seviye (Algoritma, ML, Akademik Değerlendirme ve Ürünleştirme)

- [x] **Soğuk başlangıç (Cold Start) çözümü** (`dedektif/workflow/anomaly.py`)
  - 30 günden az geçmişi olan yeni ürünlerde K3/K4 devreye giremediği için kategori fiyat/indirim dağılımına dayalı erken uyarı sinyali ekle.
- [x] **Çoklu satıcı / Piyasa karşılaştırma kuralı (K5)** (`dedektif/workflow/anomaly.py`, `dedektif/db/models.py`)
  - `Satici` tablosunu aktif kullanarak aynı ürünün farklı satıcılardaki güncel fiyatlarını kıyasla ve piyasa ortalamasından sapan şişirilmiş liste fiyatlarını işaretle.
- [x] **Zaman serisi tabanlı makine öğrenmesi** (`dedektif/workflow/anomaly.py`)
  - Tek günlük `IsolationForest` modeline ek olarak, fiyat serisinden türetilen özniteliklerle (son 14 gün oynaklık, kampanya öncesi artış hızı, indirimde geçen gün yüzdesi) çalışan zaman serisi modeli geliştir.
- [x] **Parametre duyarlılık (Ablation) analizi** (`dedektif/config.py`, `raporlar/`)
  - `ZAM_ESIGI`, `SUREKLI_INDIRIM_ORANI` ve `SAHTE_ESIGI` parametrelerinin farklı kombinasyonlarının Precision/Recall/F1 üzerindeki etkisini ölçen deney betiği hazırla.
- [ ] **Gerçek veri vaka çalışması (Case Study)**
  - `takip` / `otomatik-takip` komutuyla 1–2 hafta boyunca gerçek TR ürünlerinden canlı fiyat geçmişi toplayıp simülasyon dışı gerçek sonuçları rapora ekle (`rapor_yaz()` canlı kazıma bölümünü otomatik üretmeye hazır).
- [x] **Tarayıcı eklentisi (Chrome Extension)**
  - E-ticaret ürün sayfalarında çalışıp mevcut `/api/kontrol` ve `/api/takip` uç noktalarına bağlanarak sayfa üzerinde anlık sahte/gerçek indirim rozeti göster.
