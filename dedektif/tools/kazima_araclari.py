"""
TOOL LAYER — Web kazıma kütüphaneleri

requests + BeautifulSoup ile çalışan, sitelerden bağımsız bir fiyat çıkarıcı.
Literatürdeki Chen (2024) karşılaştırmasına göre:
  * Statik HTML için BeautifulSoup hızlı ve yeterlidir  -> burada kullanılan
  * Çok sayıda sayfa için Scrapy                          -> ileride genişletme
  * JavaScript ile yüklenen sayfalar için Selenium        -> `selenium_ile_html_al` (opsiyonel)

Fiyatı nereden okuyoruz? Siteye özel CSS seçicileri yerine, çoğu e-ticaret
sitesinin arama motorları için sayfaya gömdüğü standart verileri okuyoruz:
  1) JSON-LD (schema.org/Product -> offers.price)
  2) Open Graph / meta etiketleri (product:price:amount)
  3) Son çare: site için tanımlanmış CSS seçicileri (SITE_SECICILERI)
Böylece site tasarımı değiştiğinde kod daha az bozulur.

ETİK VE HUKUKİ NOT: Kazıma yapmadan önce sitenin robots.txt dosyası ve
kullanım koşulları kontrol edilmelidir. Bu modül robots.txt'ye uyar ve
istekler arasında bekler. Akademik amaçla, düşük hızda kullanın.
"""
import json
import time
from dataclasses import dataclass
from urllib import robotparser
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from dedektif import config
from dedektif.data.kaggle_loader import para_cevir

# Siteye özel yedek seçiciler. Sitelerin HTML yapısı sık değişir; çalışmazsa
# tarayıcıda "İncele" ile güncel sınıf adlarını bulup buraya yazın.
SITE_SECICILERI: dict[str, dict[str, str]] = {
    "www.trendyol.com": {
        "fiyat": ".prc-dsc, .price-view .discounted, [data-testid='price-current-price']",
        "liste": ".prc-org, .price-view .original, [data-testid='price-original-price']",
        "ad": "h1.pr-new-br, h1",
    },
    "www.hepsiburada.com": {
        "fiyat": "[data-test-id='price-current-price'], span[itemprop='price']",
        "liste": "[data-test-id='price-prev-price'], del.price-old",
        "ad": "h1#product-name, h1",
    },
    "www.n11.com": {
        "fiyat": ".newPrice ins, .priceDetail .newPrice",
        "liste": ".oldPrice del, .priceDetail .oldPrice",
        "ad": "h1.proName, h1",
    },
    "www.amazon.com.tr": {
        "fiyat": ".priceToPay .a-offscreen, #corePrice_feature_div .a-offscreen",
        "liste": ".basisPrice .a-offscreen, span.a-text-price .a-offscreen",
        "ad": "#productTitle, h1",
    },
}


@dataclass
class KazimaSonucu:
    url: str
    ad: str | None = None
    fiyat: float | None = None
    liste_fiyati: float | None = None
    para_birimi: str | None = None
    image_url: str | None = None
    yontem: str | None = None       # jsonld | meta | css
    hata: str | None = None


_son_istek: dict[str, float] = {}
_robots_onbellek: dict[str, robotparser.RobotFileParser] = {}


def robots_izin_veriyor_mu(url: str) -> bool:
    import requests
    p = urlparse(url)
    kok = f"{p.scheme}://{p.netloc}"
    if kok not in _robots_onbellek:
        rp = robotparser.RobotFileParser()
        try:
            r = requests.get(kok + "/robots.txt", timeout=config.KAZIMA_ZAMAN_ASIMI_SN,
                             headers={"User-Agent": config.KAZIMA_USER_AGENT})
            rp.parse(r.text.splitlines() if r.ok else [])
        except Exception:
            rp.parse([])
        _robots_onbellek[kok] = rp
    return _robots_onbellek[kok].can_fetch(config.KAZIMA_USER_AGENT, url)


def html_al(url: str) -> str:
    """Nazik HTTP isteği: robots.txt kontrolü + aynı siteye istekler arası bekleme."""
    import requests
    if not robots_izin_veriyor_mu(url):
        raise PermissionError("robots.txt bu sayfanın kazınmasına izin vermiyor")
    alan = urlparse(url).netloc
    gecen = time.time() - _son_istek.get(alan, 0)
    if gecen < config.KAZIMA_BEKLEME_SN:
        time.sleep(config.KAZIMA_BEKLEME_SN - gecen)
    r = requests.get(url, timeout=config.KAZIMA_ZAMAN_ASIMI_SN,
                     headers={"User-Agent": config.KAZIMA_USER_AGENT, "Accept-Language": "tr-TR,tr;q=0.9"})
    _son_istek[alan] = time.time()
    r.raise_for_status()
    return r.text


def selenium_ile_html_al(url: str, bekleme_sn: float = 3.0) -> str:
    """JavaScript ile fiyat yükleyen sayfalar için (pip install selenium; Chrome gerekir)."""
    from selenium import webdriver
    secenek = webdriver.ChromeOptions()
    secenek.add_argument("--headless=new")
    secenek.add_argument(f"--user-agent={config.KAZIMA_USER_AGENT}")
    surucu = webdriver.Chrome(options=secenek)
    try:
        surucu.get(url)
        time.sleep(bekleme_sn)
        return surucu.page_source
    finally:
        surucu.quit()


def _jsonld_urunleri(soup: BeautifulSoup):
    for etiket in soup.find_all("script", type="application/ld+json"):
        try:
            veri = json.loads(etiket.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        adaylar = veri if isinstance(veri, list) else veri.get("@graph", [veri])
        for a in adaylar:
            tur = a.get("@type") if isinstance(a, dict) else None
            if tur == "Product" or (isinstance(tur, list) and "Product" in tur):
                yield a


def _json_deger_coz(obj, derinlik: int = 0) -> tuple[str | None, float | None, float | None]:
    """Gömülü JSON state içinde ürün adı, satış fiyatı ve liste fiyatını arar."""
    if derinlik > 8:
        return None, None, None
    ad = None
    fiyat = None
    liste = None
    if isinstance(obj, dict):
        for k in ("productName", "name", "title"):
            if isinstance(obj.get(k), str) and obj[k].strip():
                ad = obj[k].strip()
                break
        for k in ("sellingPrice", "discountedPrice", "currentPrice", "salePrice", "price"):
            v = obj.get(k)
            if isinstance(v, dict):
                v = v.get("value") or v.get("amount") or v.get("price")
            p = para_cevir(v)
            if p is not None and p == p and p > 0:
                fiyat = p
                break
        for k in ("originalPrice", "marketPrice", "listPrice", "strikethroughPrice", "oldPrice"):
            v = obj.get(k)
            if isinstance(v, dict):
                v = v.get("value") or v.get("amount") or v.get("price")
            p = para_cevir(v)
            if p is not None and p == p and p > 0:
                liste = p
                break
        if fiyat is not None and (liste is None or liste > fiyat):
            return ad, fiyat, liste
        for alt in obj.values():
            if isinstance(alt, (dict, list)):
                a_ad, a_fiyat, a_liste = _json_deger_coz(alt, derinlik + 1)
                if a_fiyat is not None:
                    return a_ad or ad, a_fiyat, a_liste or liste
    elif isinstance(obj, list):
        for item in obj[:20]:
            if isinstance(item, (dict, list)):
                a_ad, a_fiyat, a_liste = _json_deger_coz(item, derinlik + 1)
                if a_fiyat is not None:
                    return a_ad, a_fiyat, a_liste
    return None, None, None


def _gomulu_json_coz(soup: BeautifulSoup) -> tuple[str | None, float | None, float | None]:
    """__NEXT_DATA__ veya script içindeki gömülü ürün/fiyat JSON'larını okur."""
    for script in soup.find_all("script"):
        if script.get("type") == "application/ld+json":
            continue
        metin = (script.string or "").strip()
        if not metin:
            continue
        adaylar = []
        if script.get("id") == "__NEXT_DATA__":
            adaylar.append(metin)
        elif any(anahtar in metin for anahtar in (
            "sellingPrice", "discountedPrice", "originalPrice", "__INITIAL_STATE__", "__PRODUCT_DETAIL"
        )):
            if "=" in metin and "{" in metin:
                adaylar.append(metin[metin.find("{"): metin.rfind("}") + 1])
            elif metin.startswith("{"):
                adaylar.append(metin)
        for ham in adaylar:
            try:
                veri = json.loads(ham)
            except (json.JSONDecodeError, TypeError):
                continue
            ad, fiyat, liste = _json_deger_coz(veri)
            if fiyat is not None:
                return ad, fiyat, liste
    return None, None, None


def html_coz(html: str, url: str = "") -> KazimaSonucu:
    """HTML'den ürün adı, fiyat ve (varsa) üstü çizili fiyatı çıkarır."""
    soup = BeautifulSoup(html, "html.parser")
    s = KazimaSonucu(url=url)

    for secici in (
        ('meta', {'property': 'og:image'}),
        ('meta', {'name': 'twitter:image'}),
    ):
        etiket = soup.find(secici[0], attrs=secici[1])
        if etiket and etiket.get("content"):
            s.image_url = urljoin(url, etiket["content"].strip())
            break

    # 1) JSON-LD
    for urun in _jsonld_urunleri(soup):
        s.ad = urun.get("name")
        resim = urun.get("image")
        if isinstance(resim, list):
            resim = next((r for r in resim if isinstance(r, str)), None)
        elif isinstance(resim, dict):
            resim = resim.get("url") or resim.get("contentUrl")
        if isinstance(resim, str) and resim.strip():
            s.image_url = urljoin(url, resim.strip())
        teklif = urun.get("offers") or {}
        if isinstance(teklif, list):
            teklif = teklif[0] if teklif else {}
        fiyat = teklif.get("price") or teklif.get("lowPrice")
        if fiyat is not None:
            s.fiyat = para_cevir(fiyat)
            s.para_birimi = teklif.get("priceCurrency")
            # Bazı siteler üstü çizili fiyatı priceSpecification içinde verir
            spek = teklif.get("priceSpecification")
            for p in (spek if isinstance(spek, list) else [spek] if spek else []):
                if isinstance(p, dict) and "StrikethroughPrice" in str(p.get("priceType", "")):
                    s.liste_fiyati = para_cevir(p.get("price"))
            s.yontem = "jsonld"
            break

    # 2) Meta etiketleri
    if s.fiyat is None:
        m = soup.find("meta", property="product:price:amount") or soup.find("meta", itemprop="price")
        if m and m.get("content"):
            s.fiyat = para_cevir(m["content"])
            s.yontem = "meta"
            pb = soup.find("meta", property="product:price:currency")
            s.para_birimi = pb.get("content") if pb else None

    # 3) Gömülü script JSON state (__NEXT_DATA__, window.__INITIAL_STATE__ vb.)
    if s.fiyat is None or s.liste_fiyati is None:
        j_ad, j_fiyat, j_liste = _gomulu_json_coz(soup)
        if s.fiyat is None and j_fiyat is not None:
            s.fiyat = j_fiyat
            s.yontem = "json_state"
        if s.liste_fiyati is None and j_liste is not None and (s.fiyat is None or j_liste > s.fiyat):
            s.liste_fiyati = j_liste
        if s.ad is None and j_ad:
            s.ad = j_ad

    if s.ad is None:
        og = soup.find("meta", property="og:title")
        s.ad = og.get("content") if og else (soup.title.string.strip() if soup.title and soup.title.string else None)

    # 4) Siteye özel CSS seçicileri (üstü çizili fiyat çoğunlukla sadece burada bulunur)
    secici = SITE_SECICILERI.get(urlparse(url).netloc, {})
    if secici:
        if s.ad is None and (e := soup.select_one(secici.get("ad", ""))):
            s.ad = e.get_text(strip=True)
        if s.fiyat is None and (e := soup.select_one(secici.get("fiyat", ""))):
            s.fiyat, s.yontem = para_cevir(e.get_text()), "css"
        if s.liste_fiyati is None and (e := soup.select_one(secici.get("liste", ""))):
            deger = para_cevir(e.get_text())
            if deger and (s.fiyat is None or deger > s.fiyat):
                s.liste_fiyati = deger
    if s.image_url is None:
        resim_etiketi = soup.select_one("img[src], img[data-src]")
        if resim_etiketi:
            resim_kaynagi = resim_etiketi.get("src") or resim_etiketi.get("data-src")
            if resim_kaynagi and not resim_kaynagi.startswith("data:"):
                s.image_url = urljoin(url, resim_kaynagi)
    # Genel yedek: <del>/<s> içindeki fiyat çoğu sitede üstü çizili fiyattır
    if s.liste_fiyati is None:
        e = soup.select_one("del, s, .old-price, .price-old, .original-price")
        if e:
            deger = para_cevir(e.get_text())
            if deger and s.fiyat and deger > s.fiyat:
                s.liste_fiyati = deger

    if s.fiyat is None:
        s.hata = "Fiyat bulunamadı (sayfa JavaScript ile yükleniyor olabilir; Selenium deneyin)"
    return s


def urun_kaz(url: str, selenium_kullan: bool = False) -> KazimaSonucu:
    try:
        html = selenium_ile_html_al(url) if selenium_kullan else html_al(url)
    except Exception as e:  # ağ hatası, robots.txt reddi, 403 vb.
        return KazimaSonucu(url=url, hata=f"{type(e).__name__}: {e}")
    return html_coz(html, url)
