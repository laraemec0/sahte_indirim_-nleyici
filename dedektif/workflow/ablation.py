"""
Parametre duyarlılık (Ablation) analizi.

Farklı kural eşiklerinin (ZAM_ESIGI, SUREKLI_INDIRIM_ORANI, SAHTE_ESIGI)
simülasyon etiketleri üzerindeki Precision / Recall / F1 etkisini ölçer ve
raporlar/ klasörüne Markdown tablosu olarak yazar.
"""
from datetime import datetime
from itertools import product

from sqlalchemy import select

from dedektif import config
from dedektif.db.database import oturum
from dedektif.db.models import FiyatNoktasi, Urun
from dedektif.workflow.anomaly import Gozlem, seri_degerlendir


def _metrik_hesapla(ciftler: list[tuple[bool, bool]]) -> dict:
    tp = sum(1 for tahmin, gercek in ciftler if tahmin and gercek)
    fp = sum(1 for tahmin, gercek in ciftler if tahmin and not gercek)
    fn = sum(1 for tahmin, gercek in ciftler if not tahmin and gercek)
    p = tp / (tp + fp) if (tp + fp) else 0.0
    r = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * p * r / (p + r) if (p + r) else 0.0
    return {"precision": round(p, 4), "recall": round(r, 4), "f1": round(f1, 4), "tp": tp, "fp": fp, "fn": fn}


def ablation_calistir(
    zam_esikleri: list[float] | None = None,
    surekli_oranlari: list[float] | None = None,
    sahte_esikleri: list[int] | None = None,
    yaz: bool = True,
) -> dict:
    """Veritabanındaki etiketli seriler üzerinde parametre taraması yapar."""
    zam_esikleri = zam_esikleri or [0.10, 0.15, 0.25]
    surekli_oranlari = surekli_oranlari or [0.70, 0.80, 0.90]
    sahte_esikleri = sahte_esikleri or [50, 60, 70]

    with oturum() as s:
        urunler = s.scalars(select(Urun)).all()
        veriler = []
        for u in urunler:
            noktalar = s.scalars(
                select(FiyatNoktasi).where(FiyatNoktasi.urun_id == u.id).order_by(FiyatNoktasi.tarih)
            ).all()
            if any(n.sahte_etiketi is not None for n in noktalar):
                seri = [Gozlem(n.tarih, n.fiyat, n.liste_fiyati) for n in noktalar]
                etiketler = [n.sahte_etiketi for n in noktalar]
                veriler.append((u.cabuk_bozulur, seri, etiketler))

    if not veriler:
        return {"sonuclar": [], "rapor": None}

    min_tarih = min(g.tarih for _, seri, _ in veriler for g in seri)
    eski_degerler = (config.ZAM_ESIGI, config.SUREKLI_INDIRIM_ORANI, config.SAHTE_ESIGI)
    sonuclar = []
    try:
        for zam, surekli, sahte in product(zam_esikleri, surekli_oranlari, sahte_esikleri):
            config.ZAM_ESIGI = zam
            config.SUREKLI_INDIRIM_ORANI = surekli
            config.SAHTE_ESIGI = sahte
            tum_ciftler = []
            olgun_ciftler = []
            for cabuk, seri, etiketler in veriler:
                degerler = seri_degerlendir(seri, cabuk)
                for d, gercek in zip(degerler, etiketler):
                    if gercek is None or d.liste_fiyati is None:
                        continue
                    tahmin = d.karar in ("sahte", "supheli")
                    tum_ciftler.append((tahmin, bool(gercek)))
                    if (d.tarih - min_tarih).days >= 30:
                        olgun_ciftler.append((tahmin, bool(gercek)))
            m_tum = _metrik_hesapla(tum_ciftler)
            m_olgun = _metrik_hesapla(olgun_ciftler)
            sonuclar.append({
                "zam_esigi": zam,
                "surekli_orani": surekli,
                "sahte_esigi": sahte,
                "precision": m_tum["precision"],
                "recall": m_tum["recall"],
                "f1": m_tum["f1"],
                "olgun_f1": m_olgun["f1"],
            })
    finally:
        config.ZAM_ESIGI, config.SUREKLI_INDIRIM_ORANI, config.SAHTE_ESIGI = eski_degerler

    sonuclar.sort(key=lambda x: (x["f1"], x["olgun_f1"]), reverse=True)
    rapor_yolu = None
    if yaz:
        zaman = datetime.now()
        config.RAPOR_DIZINI.mkdir(parents=True, exist_ok=True)
        satirlar = [
            "# İndirim Dedektifi — Parametre Duyarlılık (Ablation) Analizi",
            f"_Oluşturulma: {zaman:%d.%m.%Y %H:%M}_",
            "",
            "**Veri türü:** Veritabanındaki etkin fiyat serileri",
            f"**Rastgele tohum:** {config.RASTGELE_TOHUM}",
            f"**Ürün sayısı:** {len(veriler)}",
            f"**Ürün-gözlem sayısı:** {sum(len(seri) for _, seri, _ in veriler)}",
            "",
            "| ZAM_ESIGI | SUREKLI_INDIRIM_ORANI | SAHTE_ESIGI | Precision | Recall | F1 | Olgun F1 (30+ gün) |",
            "|---|---|---|---|---|---|---|",
        ]
        for r in sonuclar:
            satirlar.append(
                f"| %{r['zam_esigi'] * 100:.0f} | %{r['surekli_orani'] * 100:.0f} | {r['sahte_esigi']} | "
                f"{r['precision']:.3f} | {r['recall']:.3f} | {r['f1']:.3f} | {r['olgun_f1']:.3f} |"
            )
        yol = config.RAPOR_DIZINI / f"ablation_{zaman:%Y%m%d_%H%M%S}.md"
        yol.write_text("\n".join(satirlar), encoding="utf-8")
        rapor_yolu = str(yol)
    return {"sonuclar": sonuclar, "rapor": rapor_yolu}
