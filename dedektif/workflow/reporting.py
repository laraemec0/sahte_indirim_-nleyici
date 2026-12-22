"""
WORKFLOW LAYER — Raporlama Modülü ("özet oluşturur")

  * ozet()        : Panelde ve API'de gösterilen genel durum
  * performans()  : Simülasyon etiketleriyle tespit başarısı (precision/recall/F1)
  * rapor_yaz()   : Ödev raporuna eklenebilecek Markdown rapor dosyası
"""
import json
from collections import Counter
from datetime import datetime

import pandas as pd
from sqlalchemy import func, select

from dedektif import config
from dedektif.db.database import oturum
from dedektif.db.models import Degerlendirme, FiyatNoktasi, Urun, Uyari
from dedektif.workflow.anomaly import KARAR_ETIKETLERI


def son_degerlendirmeler() -> pd.DataFrame:
    """Her ürünün en son günkü değerlendirmesi + ürün bilgileri."""
    with oturum() as s:
        son = (select(Degerlendirme.urun_id, func.max(Degerlendirme.tarih).label("t"))
               .group_by(Degerlendirme.urun_id).subquery())
        q = (select(Urun.id, Urun.ad, Urun.kategori, Urun.para_birimi, Urun.senaryo,
                    Urun.ml_aykirilik, Urun.ts_ml_aykirilik,
                    Degerlendirme.tarih, Degerlendirme.fiyat, Degerlendirme.liste_fiyati,
                    Degerlendirme.referans_fiyat, Degerlendirme.iddia_oran, Degerlendirme.gercek_oran,
                    Degerlendirme.skor, Degerlendirme.karar, Degerlendirme.kurallar_json, Degerlendirme.sicrama)
             .join(son, (Degerlendirme.urun_id == son.c.urun_id) & (Degerlendirme.tarih == son.c.t))
             .join(Urun, Urun.id == Degerlendirme.urun_id))
        return pd.DataFrame(s.execute(q).mappings().all())


def ozet() -> dict:
    df = son_degerlendirmeler()
    if df.empty:
        return {"urun_sayisi": 0}
    kural_sayac = Counter()
    for js in df["kurallar_json"]:
        for k in json.loads(js):
            kural_sayac[f"{k['kod']} {k['ad']}"] += 1
    indirimli = df[df["karar"] != "indirim_yok"]
    kategori = (indirimli.assign(sahte=indirimli["karar"].isin(["sahte", "supheli"]))
                .groupby("kategori").agg(urun=("id", "count"), supheli_veya_sahte=("sahte", "sum"))
                .assign(oran=lambda x: (x.supheli_veya_sahte / x.urun * 100).round(1))
                .sort_values("oran", ascending=False).reset_index())
    with oturum() as s:
        uyari_sayisi = s.scalar(select(func.count(Uyari.id))) or 0
    return {
        "urun_sayisi": int(len(df)),
        "indirimli_urun": int(len(indirimli)),
        "karar_dagilimi": {KARAR_ETIKETLERI[k]: int(v) for k, v in df["karar"].value_counts().items()},
        "karar_kod": {k: int(v) for k, v in df["karar"].value_counts().items()},
        "kural_tetiklenme": dict(kural_sayac.most_common()),
        "kategori": kategori.to_dict("records"),
        "en_supheli": df.sort_values(["skor", "iddia_oran"], ascending=False).head(10)[
            ["id", "ad", "kategori", "iddia_oran", "gercek_oran", "skor", "karar"]].to_dict("records"),
        "ml_en_aykiri": df.sort_values("ml_aykirilik", ascending=False).head(10)[
            ["id", "ad", "kategori", "iddia_oran", "ml_aykirilik"]].to_dict("records"),
        "ts_ml_en_aykiri": df.sort_values("ts_ml_aykirilik", ascending=False).head(10)[
            ["id", "ad", "kategori", "iddia_oran", "ts_ml_aykirilik"]].to_dict("records"),
        "uyari_sayisi": int(uyari_sayisi),
    }


def performans() -> dict | None:
    """Simülasyonla bilinen gerçek etiketlere göre tespit başarısı.
    Değerlendirme birimi: üstü çizili fiyatın gösterildiği her ürün-gün."""
    with oturum() as s:
        q = (select(Degerlendirme.karar, Degerlendirme.tarih, FiyatNoktasi.sahte_etiketi, Urun.senaryo)
             .join(FiyatNoktasi, (FiyatNoktasi.urun_id == Degerlendirme.urun_id)
                   & (FiyatNoktasi.tarih == Degerlendirme.tarih))
             .join(Urun, Urun.id == Degerlendirme.urun_id)
             .where(FiyatNoktasi.sahte_etiketi.is_not(None), Degerlendirme.liste_fiyati.is_not(None)))
        df = pd.DataFrame(s.execute(q).mappings().all())
    if df.empty:
        return None

    def olc(tahmin: pd.Series, maske: pd.Series | None = None) -> dict:
        y = df["sahte_etiketi"].astype(bool)
        if maske is not None:
            tahmin, y = tahmin[maske], y[maske]
        tp = int((tahmin & y).sum()); fp = int((tahmin & ~y).sum())
        fn = int((~tahmin & y).sum()); tn = int((~tahmin & ~y).sum())
        p = tp / (tp + fp) if tp + fp else 0.0
        r = tp / (tp + fn) if tp + fn else 0.0
        return {"TP": tp, "FP": fp, "FN": fn, "TN": tn,
                "precision": round(p, 4), "recall": round(r, 4),
                "f1": round(2 * p * r / (p + r), 4) if p + r else 0.0,
                "accuracy": round((tp + tn) / max(1, len(y)), 4)}

    sadece_sahte = olc(df["karar"] == "sahte")
    sahte_veya_supheli = olc(df["karar"].isin(["sahte", "supheli"]))
    # Soğuk başlangıç hariç: gözlemin ilk 30 günü, sürekli indirim/hayali liste kuralları
    # için yeterli geçmiş içermez. Sistem "olgunlaştıktan" sonraki başarıyı ayrıca ölçüyoruz.
    olgun = pd.to_datetime(df["tarih"]) >= pd.to_datetime(df["tarih"]).min() + pd.Timedelta(days=30)
    olgun_sonuc = olc(df["karar"].isin(["sahte", "supheli"]), olgun)
    senaryo = (df.assign(yakalandi=df["karar"].isin(["sahte", "supheli"]),
                         sahte=df["karar"] == "sahte")
               .groupby("senaryo").agg(gozlem=("karar", "count"),
                                       sahte_karari=("sahte", "mean"),
                                       sahte_veya_supheli=("yakalandi", "mean"))
               .round(3).reset_index().to_dict("records"))
    return {"gozlem": len(df), "esik_sahte": sadece_sahte,
            "esik_sahte_veya_supheli": sahte_veya_supheli, "olgun": olgun_sonuc, "senaryo": senaryo}


def rapor_yaz(ek_bilgi: dict | None = None) -> str:
    o = ozet()
    p = performans()
    zaman = datetime.now()
    satir = [f"# İndirim Dedektifi — Analiz Raporu",
             f"_Oluşturulma: {zaman:%d.%m.%Y %H:%M}_", ""]
    if ek_bilgi:
        satir += [f"**Veri kaynağı:** {ek_bilgi.get('kaynak', '-')}", ""]
        satir += [f"**Ürün sayısı:** {ek_bilgi.get('urun_sayisi', '-')}",
                  f"**Rastgele tohum:** {ek_bilgi.get('tohum', '-')}",
                  f"**Simülasyon gün sayısı:** {ek_bilgi.get('simulasyon_gun_sayisi', 'Yok')}", ""]
        if ek_bilgi.get("dogrulama"):
            satir += ["## Veri doğrulama", "```", ek_bilgi["dogrulama"].ozet(), "```", ""]
    satir += ["## Genel durum (her ürünün son günü)",
              f"- Ürün sayısı: **{o.get('urun_sayisi', 0)}**, indirimli görünen: **{o.get('indirimli_urun', 0)}**"]
    for k, v in o.get("karar_dagilimi", {}).items():
        satir.append(f"- {k}: {v}")
    satir += ["", "## Kuralların tetiklenme sayısı"]
    for k, v in o.get("kural_tetiklenme", {}).items():
        satir.append(f"- {k}: {v}")
    satir += ["", "## Kategorilere göre şüpheli/sahte oranı", "| Kategori | İndirimli ürün | Şüpheli+Sahte | Oran |",
              "|---|---|---|---|"]
    for r in o.get("kategori", []):
        satir.append(f"| {r['kategori']} | {r['urun']} | {r['supheli_veya_sahte']} | %{r['oran']} |")
    satir += ["", "## En şüpheli 10 ürün", "| ID | Ürün | İddia % | Gerçek % | Skor | Karar |", "|---|---|---|---|---|---|"]
    for r in o.get("en_supheli", []):
        g = "-" if pd.isna(r["gercek_oran"]) else f"{r['gercek_oran']:.0f}"
        satir.append(f"| {r['id']} | {r['ad'][:60]} | {r['iddia_oran'] or 0:.0f} | {g} | {r['skor']:.0f} | "
                     f"{KARAR_ETIKETLERI[r['karar']]} |")
    if p:
        satir += ["", "## Tespit performansı (simülasyon etiketlerine göre)",
                  f"Değerlendirilen indirimli ürün-gün sayısı: {p['gozlem']}", "",
                  "| Pozitif sayılan karar | Precision | Recall | F1 | Accuracy | TP | FP | FN | TN |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for ad, m in [("Sadece 'sahte'", p["esik_sahte"]), ("'sahte' + 'şüpheli'", p["esik_sahte_veya_supheli"]),
                      ("'sahte' + 'şüpheli' (ilk 30 gün hariç)", p["olgun"])]:
            satir.append(f"| {ad} | {m['precision']:.3f} | {m['recall']:.3f} | {m['f1']:.3f} | {m['accuracy']:.3f} | "
                         f"{m['TP']} | {m['FP']} | {m['FN']} | {m['TN']} |")
        satir += ["", "| Senaryo | Gözlem | 'Sahte' kararı oranı | 'Sahte'+'Şüpheli' oranı |", "|---|---|---|---|"]
        for r in p["senaryo"]:
            satir.append(f"| {r['senaryo']} | {r['gozlem']} | %{r['sahte_karari'] * 100:.1f} | "
                         f"%{r['sahte_veya_supheli'] * 100:.1f} |")
    with oturum() as s:
        canli_idler = set(s.scalars(select(FiyatNoktasi.urun_id).where(FiyatNoktasi.kaynak == "kazima")).all())
    if canli_idler:
        canli_df = son_degerlendirmeler()
        canli_df = canli_df[canli_df["id"].isin(canli_idler)]
        satir += ["", "## Canlı takip vaka özeti (gerçek web kazıma)",
                  f"Canlı kazıma ile takip edilen ürün sayısı: **{len(canli_df)}**", "",
                  "| Ürün | İddia % | Gerçek % | Skor | Karar |", "|---|---|---|---|---|"]
        for _, r in canli_df.iterrows():
            g = "-" if pd.isna(r["gercek_oran"]) else f"{r['gercek_oran']:.0f}"
            satir.append(f"| {r['ad'][:60]} | {r['iddia_oran'] or 0:.0f} | {g} | {r['skor']:.0f} | "
                         f"{KARAR_ETIKETLERI[r['karar']]} |")
    satir += ["", "## Parametreler",
              f"- Yasal referans penceresi: {config.KURAL_DEGISIM_TARIHI:%d.%m.%Y} öncesi {config.ESKI_REFERANS_PENCERESI_GUN} gün, "
              f"sonrası {config.YENI_REFERANS_PENCERESI_GUN} gün",
              f"- İndirim toleransı: {config.INDIRIM_TOLERANSI_PUAN} yüzde puan; zam eşiği: %{config.ZAM_ESIGI * 100:.0f}; "
              f"sürekli indirim: %{config.SUREKLI_INDIRIM_ORANI * 100:.0f}/{config.SUREKLI_INDIRIM_PENCERESI_GUN} gün",
              f"- Karar eşikleri: sahte ≥ {config.SAHTE_ESIGI}, şüpheli ≥ {config.SUPHELI_ESIGI}"]
    config.RAPOR_DIZINI.mkdir(parents=True, exist_ok=True)
    yol = config.RAPOR_DIZINI / f"rapor_{zaman:%Y%m%d_%H%M%S}.md"
    yol.write_text("\n".join(satir), encoding="utf-8")
    return str(yol)
