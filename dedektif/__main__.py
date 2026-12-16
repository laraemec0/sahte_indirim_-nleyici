"""
Komut satırı kullanımı:

  python -m dedektif kur                      # veriyi yükle, analiz et, rapor üret
  python -m dedektif kur --kaggle yol/amazon.csv
  python -m dedektif kur --simulasyonsuz      # sadece Kaggle anlık verisi + ML
  python -m dedektif takip [URL ...]            # canlı ürün sayfalarını kazı (boşsa kayıtlı URL'ler)
  python -m dedektif otomatik-takip           # kayıtlı URL'leri belirli aralıklarla otomatik kazı
  python -m dedektif rapor                    # mevcut veritabanından yeni rapor
  python -m dedektif ablation                 # parametre duyarlılık (ablation) raporu üret
  python -m dedektif web                      # web arayüzünü başlat (http://127.0.0.1:5000)
"""
import argparse

from dedektif.agents.orchestrator import gunluk_takip, tam_calistir, zamanlanmis_takip
from dedektif.workflow import ablation, reporting


def main():
    p = argparse.ArgumentParser(prog="dedektif", description="E-ticarette sahte indirim dedektifi")
    alt = p.add_subparsers(dest="komut", required=True)
    k = alt.add_parser("kur", help="Veriyi yükle, analiz et, rapor üret")
    k.add_argument("--kaggle", help="amazon.csv yolu (varsayılan: data/amazon.csv, yoksa örnek veri)")
    k.add_argument("--simulasyonsuz", action="store_true", help="Fiyat geçmişi simüle etme")
    t = alt.add_parser("takip", help="Ürün URL'lerini kazı (boş bırakılırsa kayıtlı URL'ler)")
    t.add_argument("url", nargs="*")
    ot = alt.add_parser("otomatik-takip", help="Kayıtlı URL'leri belirli aralıklarla otomatik kazı")
    ot.add_argument("--aralik-saat", type=float, default=24.0, help="İki tarama arası saat (varsayılan: 24)")
    ot.add_argument("--bir-kez", action="store_true", help="Tek sefer çalıştırıp çık")
    alt.add_parser("rapor", help="Yeni rapor üret")
    alt.add_parser("ablation", help="Parametre duyarlılık (ablation) analizi çalıştır")
    w = alt.add_parser("web", help="Web arayüzünü başlat")
    w.add_argument("--port", type=int, default=5000)
    a = p.parse_args()

    if a.komut == "kur":
        tam_calistir(a.kaggle, simule_et=not a.simulasyonsuz)
    elif a.komut == "takip":
        gunluk_takip(a.url)
    elif a.komut == "otomatik-takip":
        zamanlanmis_takip(aralik_saat=a.aralik_saat, bir_kez=a.bir_kez)
    elif a.komut == "rapor":
        print(reporting.rapor_yaz())
    elif a.komut == "ablation":
        res = ablation.ablation_calistir()
        print(res["rapor"] or "Etiketli veri bulunamadı.")
    elif a.komut == "web":
        from web.app import uygulama_olustur
        uygulama_olustur().run(port=a.port, debug=False)


if __name__ == "__main__":
    main()
