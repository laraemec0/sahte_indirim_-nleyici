"""
CHANNELS — Web tarayıcı arayüzü + JSON API

Mimarideki "Channels" katmanı:
  * Web browser interface      -> HTML sayfaları (/, /urun/<id>, /kontrol, /uyarilar)
  * Mobile application / Price comparison website API -> /api/... uç noktaları (JSON)
Mobil uygulama veya başka bir site aynı API'yi kullanabilir.

Çalıştırma:  python -m dedektif web   (önce: python -m dedektif kur)
"""
import csv
import html
import io
import json
import os
import re
import secrets
from datetime import date, datetime, timedelta
from pathlib import Path

from flask import (Flask, Response, abort, flash, jsonify, redirect,
                   render_template, request, url_for)
from markupsafe import Markup
from sqlalchemy import func, or_, select, update

from dedektif import config
from dedektif.agents.notification import NotificationAgent
from dedektif.agents.price_tracker import PriceTrackerAgent
from dedektif.agents.trend_analysis import TrendAnalysisAgent, trend_hesapla
from dedektif.db.database import oturum, tablolari_olustur
from dedektif.db.models import (Abonelik, Bildirim, Degerlendirme, FiyatNoktasi, Satici,
                                Urun, Uyari)
from dedektif.tools.bildirim_araclari import EpostaBildirici, varsayilan_bildirici
from dedektif.services import BasitAsistanServisi, FavoriServisi
from dedektif.workflow import reporting
from dedektif.workflow.anomaly import KARAR_ETIKETLERI, Gozlem, degerlendir

SAYFA_BOYUTU = 50


def _urun_listesi(karar=None, kategori=None, arama=None, sayfa=1, sirala="skor_desc", limit: int | None = SAYFA_BOYUTU):
    with oturum() as s:
        son = (select(Degerlendirme.urun_id, func.max(Degerlendirme.tarih).label("t"))
               .group_by(Degerlendirme.urun_id).subquery())
        q = (select(Urun, Degerlendirme)
             .join(son, son.c.urun_id == Urun.id)
             .join(Degerlendirme, (Degerlendirme.urun_id == Urun.id) & (Degerlendirme.tarih == son.c.t)))
        if karar:
            q = q.where(Degerlendirme.karar == karar)
        if kategori:
            q = q.where(Urun.kategori == kategori)
        if arama:
            q = q.where(or_(Urun.ad.ilike(f"%{arama}%"), Urun.dis_kimlik.ilike(f"%{arama}%")))
        siralama_map = {
            "skor_desc": (Degerlendirme.skor.desc(), Degerlendirme.iddia_oran.desc()),
            "iddia_desc": (Degerlendirme.iddia_oran.desc(), Degerlendirme.skor.desc()),
            "fiyat_asc": (Degerlendirme.fiyat.asc(), Degerlendirme.skor.desc()),
            "fiyat_desc": (Degerlendirme.fiyat.desc(), Degerlendirme.skor.desc()),
            "ts_ml_desc": (Urun.ts_ml_aykirilik.desc(), Degerlendirme.skor.desc()),
        }
        duzen = siralama_map.get(sirala, siralama_map["skor_desc"])
        toplam = s.scalar(select(func.count()).select_from(q.subquery()))
        sorgu = q.order_by(*duzen)
        if limit is not None:
            sorgu = sorgu.offset((sayfa - 1) * limit).limit(limit)
        satirlar = s.execute(sorgu).all()
        kategoriler = s.scalars(select(Urun.kategori).distinct().order_by(Urun.kategori)).all()
    return satirlar, toplam, kategoriler


def _urun_json(u: Urun, d: Degerlendirme) -> dict:
    return {"id": u.id, "ad": u.ad, "kategori": u.kategori, "barkod": u.barkod, "para_birimi": u.para_birimi,
            "url": u.url, "image_url": u.image_url, "tarih": d.tarih.isoformat(), "fiyat": d.fiyat, "liste_fiyati": d.liste_fiyati,
            "referans_fiyat": d.referans_fiyat, "iddia_oran": d.iddia_oran, "gercek_oran": d.gercek_oran,
            "skor": d.skor, "karar": d.karar, "karar_etiketi": KARAR_ETIKETLERI[d.karar],
            "kurallar": json.loads(d.kurallar_json), "ml_aykirilik": u.ml_aykirilik,
            "ts_ml_aykirilik": u.ts_ml_aykirilik}


def _satir_ici_md(metin: str) -> str:
    s = html.escape(metin)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<!\w)_([^_]+)_(?!\w)", r"<em>\1</em>", s)
    return s


def _markdown_to_html(md_metin: str) -> Markup:
    """Raporlardaki başlık, tablo, liste ve kod bloklarını güvenli HTML'ye çevirir."""
    satirlar = md_metin.splitlines()
    cikti: list[str] = []
    i = 0
    while i < len(satirlar):
        s = satirlar[i]
        if s.startswith("```"):
            i += 1
            kod = []
            while i < len(satirlar) and not satirlar[i].startswith("```"):
                kod.append(html.escape(satirlar[i]))
                i += 1
            cikti.append("<pre>" + "\n".join(kod) + "</pre>")
            i += 1
            continue
        if s.startswith("|") and i + 1 < len(satirlar) and satirlar[i + 1].startswith("|---"):
            basliklar = [h.strip() for h in s.strip("|").split("|")]
            cikti.append("<table><thead><tr>" + "".join(f"<th>{_satir_ici_md(h)}</th>" for h in basliklar) + "</tr></thead><tbody>")
            i += 2
            while i < len(satirlar) and satirlar[i].startswith("|"):
                hucreler = [h.strip() for h in satirlar[i].strip("|").split("|")]
                cikti.append("<tr>" + "".join(f"<td>{_satir_ici_md(h)}</td>" for h in hucreler) + "</tr>")
                i += 1
            cikti.append("</tbody></table>")
            continue
        if s.startswith("### "):
            cikti.append(f"<h3>{_satir_ici_md(s[4:])}</h3>")
        elif s.startswith("## "):
            cikti.append(f"<h2>{_satir_ici_md(s[3:])}</h2>")
        elif s.startswith("# "):
            cikti.append(f"<h1>{_satir_ici_md(s[2:])}</h1>")
        elif s.startswith("- "):
            cikti.append("<ul>")
            while i < len(satirlar) and satirlar[i].startswith("- "):
                cikti.append(f"<li>{_satir_ici_md(satirlar[i][2:])}</li>")
                i += 1
            cikti.append("</ul>")
            continue
        elif s.strip():
            cikti.append(f"<p>{_satir_ici_md(s)}</p>")
        i += 1
    return Markup("\n".join(cikti))


def _fiyat_listesi_coz(metin: str) -> list[float]:
    parcalar = metin.replace(";", "\n").replace(",", "\n").split()
    return [float(p.replace("₺", "").strip()) for p in parcalar if p.strip()]


def uygulama_olustur() -> Flask:
    tablolari_olustur()
    app = Flask(__name__)
    app.secret_key = os.getenv("DEDEKTIF_SECRET_KEY")
    if not app.secret_key:
        app.secret_key = secrets.token_hex(32)
        print("UYARI: DEDEKTIF_SECRET_KEY tanimli degil; oturum icin rastgele anahtar uretildi.")
        print("Yayinda bu uygulamayi calistirmadan once DEDEKTIF_SECRET_KEY ortaml degiskenini ayarlayin.")
    app.jinja_env.globals.update(KARAR=KARAR_ETIKETLERI)
    favoriler = FavoriServisi()
    asistan_servisi = BasitAsistanServisi()

    @app.context_processor
    def bildirim_sayisi():
        with oturum() as s:
            okunmamis = s.scalar(
                select(func.count()).select_from(Bildirim).where(Bildirim.okunmadi.is_(True))
            ) or 0
        return {"okunmamis_bildirim_sayisi": okunmamis}

    @app.errorhandler(404)
    def sayfa_bulunamadi(hata):
        if request.path.startswith("/api/"):
            return jsonify({"hata": "Kaynak bulunamadı"}), 404
        return render_template("404.html"), 404

    @app.errorhandler(500)
    def sunucu_hatasi(hata):
        app.logger.exception("Beklenmeyen sunucu hatası")
        if request.path.startswith("/api/"):
            return jsonify({"hata": "Sunucu içinde beklenmeyen hata"}), 500
        return render_template("500.html"), 500

    @app.after_request
    def api_cors(resp):
        if request.path.startswith("/api/"):
            resp.headers["Access-Control-Allow-Origin"] = "*"
            resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
            resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        return resp

    @app.template_filter("para")
    def para(x, sembol=""):
        return "-" if x is None else f"{sembol}{x:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

    @app.template_filter("kurallar_coz")
    def kurallar_coz(js):
        try:
            return json.loads(js or "[]")
        except (TypeError, ValueError):
            return []

    # ------------------------------------------------------------------ HTML
    @app.get("/")
    def anasayfa():
        sayfa = max(1, request.args.get("sayfa", 1, type=int))
        karar = request.args.get("karar") or None
        kategori = request.args.get("kategori") or None
        arama = request.args.get("q") or None
        sirala = request.args.get("sirala") or "skor_desc"
        if request.args.get("indir") == "csv":
            satirlar, _, _ = _urun_listesi(karar, kategori, arama, 1, sirala, limit=None)
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(["ID", "Urun", "Kategori", "Fiyat", "Liste Fiyati", "Iddia %", "Gercek %", "Karar", "Skor", "ML", "TS ML"])
            for u, d in satirlar:
                w.writerow([u.id, u.ad, u.kategori, d.fiyat, d.liste_fiyati or "", d.iddia_oran or "",
                            d.gercek_oran or "", KARAR_ETIKETLERI[d.karar], d.skor,
                            u.ml_aykirilik or "", u.ts_ml_aykirilik or ""])
            return Response(
                "\ufeff" + buf.getvalue(),
                mimetype="text/csv; charset=utf-8",
                headers={"Content-Disposition": 'attachment; filename="indirim_dedektifi_urunler.csv"'},
            )
        satirlar, toplam, kategoriler = _urun_listesi(karar, kategori, arama, sayfa, sirala)
        favori_ids = favoriler.id_kumesi()
        favori_liste = favoriler.listesi()
        return render_template("index.html", ozet=reporting.ozet(), satirlar=satirlar, toplam=toplam,
                               sayfa=sayfa, sayfa_sayisi=max(1, -(-toplam // SAYFA_BOYUTU)),
                               kategoriler=kategoriler,
                               secili=dict(karar=karar, kategori=kategori, q=arama, sirala=sirala),
                               performans=reporting.performans(), favoriler=favori_liste,
                               favori_ids=favori_ids)

    @app.post("/urun/<int:urun_id>/favori")
    def urun_favori(urun_id):
        eklendi = favoriler.degistir(urun_id)
        if eklendi is None:
            abort(404)
        flash("Ürün favorilere eklendi." if eklendi else "Ürün favorilerden çıkarıldı.")
        return redirect(request.referrer or url_for("anasayfa"))

    @app.post("/favoriler/<int:urun_id>/sil")
    def favori_sil(urun_id):
        if not favoriler.sil(urun_id):
            abort(404)
        flash("Ürün favorilerden çıkarıldı.")
        return redirect(url_for("anasayfa"))

    @app.get("/bildirimler")
    def bildirimler():
        with oturum() as s:
            liste = s.scalars(
                select(Bildirim).order_by(Bildirim.olusturma.desc(), Bildirim.id.desc()).limit(200)
            ).all()
            urun_idleri = [b.urun_id for b in liste if b.urun_id]
            urunler = {u.id: u for u in s.scalars(
                select(Urun).where(Urun.id.in_(urun_idleri))
            ).all()} if urun_idleri else {}
        return render_template("bildirimler.html", liste=liste, urunler=urunler)

    @app.post("/bildirimler/<int:bildirim_id>/okundu")
    def bildirim_okundu(bildirim_id):
        with oturum() as s:
            bildirim = s.get(Bildirim, bildirim_id)
            if not bildirim:
                abort(404)
            bildirim.okunmadi = False
        return redirect(url_for("bildirimler"))

    @app.post("/bildirimler/hepsini-okundu")
    def bildirimleri_okundu():
        with oturum() as s:
            s.execute(
                update(Bildirim).where(Bildirim.okunmadi.is_(True)).values(okunmadi=False)
            )
        flash("Tüm bildirimler okundu olarak işaretlendi.")
        return redirect(url_for("bildirimler"))

    @app.post("/bildirimler/<int:bildirim_id>/sil")
    def bildirim_sil(bildirim_id):
        with oturum() as s:
            bildirim = s.get(Bildirim, bildirim_id)
            if not bildirim:
                abort(404)
            s.delete(bildirim)
        return redirect(url_for("bildirimler"))

    @app.route("/asistan", methods=["GET", "POST"])
    def asistan():
        soru = ""
        yanit = None
        if request.method == "POST":
            soru = request.form.get("soru", "").strip()
            yanit = asistan_servisi_yanitla(soru)
        return render_template(
            "asistan.html",
            soru=soru,
            yanit=yanit,
            kategoriler=asistan_servisi.kategoriler(),
        )

    def asistan_servisi_yanitla(soru):
        if not soru:
            return {"mesaj": "Bir kategori veya ürün adı yazın.", "kategoriler": asistan_servisi.kategoriler(), "urunler": []}
        return asistan_servisi.yanitla(soru)

    @app.post("/api/asistan")
    def api_asistan():
        veri = request.get_json(force=True, silent=True) or {}
        soru = str(veri.get("soru", "")).strip()
        try:
            adet = min(max(int(veri.get("adet", 3) or 3), 1), 10)
        except (TypeError, ValueError):
            adet = 3
        if not soru:
            return jsonify({"hata": "soru gerekli"}), 400
        return jsonify(asistan_servisi.yanitla(soru, adet))

    @app.get("/urun/<int:urun_id>")
    def urun_detay(urun_id):
        with oturum() as s:
            u = s.get(Urun, urun_id) or abort(404)
            fiyatlar = s.scalars(select(FiyatNoktasi).where(FiyatNoktasi.urun_id == urun_id)
                                 .order_by(FiyatNoktasi.tarih)).all()
            degerler = s.scalars(select(Degerlendirme).where(Degerlendirme.urun_id == urun_id)
                                 .order_by(Degerlendirme.tarih)).all()
            uyarilar = s.scalars(select(Uyari).where(Uyari.urun_id == urun_id).order_by(Uyari.tarih.desc())).all()
            diger_saticilar = []
            favori_mi = favoriler.mi(urun_id)
            if u.barkod:
                son_alt = (select(Degerlendirme.urun_id, func.max(Degerlendirme.tarih).label("t"))
                           .group_by(Degerlendirme.urun_id).subquery())
                diger_satirlar = s.execute(
                    select(Urun, Degerlendirme, Satici)
                    .outerjoin(Satici, Satici.id == Urun.satici_id)
                    .join(son_alt, son_alt.c.urun_id == Urun.id)
                    .join(Degerlendirme, (Degerlendirme.urun_id == Urun.id) & (Degerlendirme.tarih == son_alt.c.t))
                    .where(Urun.barkod == u.barkod, Urun.id != u.id)
                    .order_by(Degerlendirme.fiyat.asc())
                ).all()
                diger_saticilar = [{
                    "id": du.id,
                    "ad": du.ad,
                    "satici": ds.ad if ds else "-",
                    "fiyat": dd.fiyat,
                    "liste_fiyati": dd.liste_fiyati,
                    "karar": dd.karar,
                    "para_birimi": du.para_birimi,
                    "image_url": du.image_url,
                } for du, dd, ds in diger_satirlar]
        if not degerler:
            abort(404)
        son = degerler[-1]
        grafik = {
            "tarihler": [f.tarih.strftime("%d.%m") for f in fiyatlar],
            "fiyat": [f.fiyat for f in fiyatlar],
            "liste": [f.liste_fiyati for f in fiyatlar],
            "referans": [d.referans_fiyat for d in degerler],
            "karar": [d.karar for d in degerler],
        }
        return render_template("urun.html", u=u, son=son, kurallar=json.loads(son.kurallar_json),
                               trend=trend_hesapla([f.fiyat for f in fiyatlar]), grafik=grafik,
                               uyarilar=uyarilar, diger_saticilar=diger_saticilar,
                               sahte_gun=sum(d.karar == "sahte" for d in degerler),
                               indirim_gun=sum(d.liste_fiyati is not None for d in degerler),
                               favori_mi=favori_mi)

    @app.route("/kontrol", methods=["GET", "POST"])
    def kontrol():
        sonuc = None
        grafik_veri = None
        aktif_sekme = "manuel"
        form = request.form
        if request.method == "POST" and form.get("tur") == "url":
            aktif_sekme = "url"
            r = PriceTrackerAgent(gunluk=lambda *_: None).url_takip_et(form["url"].strip())
            if r.get("basarili"):
                TrendAnalysisAgent(gunluk=lambda *_: None).tek_urun(r["urun_id"])
                flash("Ürün takibe alındı. Her gün tekrar kazıyarak geçmiş biriktirin.")
                return redirect(url_for("urun_detay", urun_id=r["urun_id"]))
            flash(f"Kazıma başarısız: {r.get('hata')}")
        elif request.method == "POST" and form.get("tur") == "manuel":
            aktif_sekme = "manuel"
            try:
                gecmis = _fiyat_listesi_coz(form.get("gecmis", ""))
                fiyat, liste = float(form["fiyat"]), float(form["liste"])
                bugun = date.fromisoformat(form.get("tarih") or date.today().isoformat())
                seri = [Gozlem(bugun - timedelta(days=len(gecmis) - i), f) for i, f in enumerate(gecmis)]
                seri.append(Gozlem(bugun, fiyat, liste))
                sonuc = degerlendir(seri, -1, cabuk_bozulur=bool(form.get("cabuk")))
                grafik_veri = {
                    "tarihler": [g.tarih.strftime("%d.%m") for g in seri],
                    "fiyat": [g.fiyat for g in seri],
                    "liste": [g.liste_fiyati for g in seri],
                    "referans": [sonuc.referans_fiyat for _ in seri],
                }
            except (ValueError, KeyError) as e:
                flash(f"Girdi okunamadı: {e}")
        elif request.method == "POST" and form.get("tur") == "csv":
            aktif_sekme = "csv"
            dosya = request.files.get("dosya")
            if not dosya or not dosya.filename or not dosya.filename.lower().endswith(".csv"):
                flash("Lütfen geçerli bir .csv dosyası seçin.")
            else:
                hedef = config.VERI_DIZINI / "yuklenen.csv"
                config.VERI_DIZINI.mkdir(parents=True, exist_ok=True)
                dosya.save(hedef)
                try:
                    yuk = PriceTrackerAgent(gunluk=lambda *_: None).toplu_yukle(
                        hedef, simule_et=bool(form.get("simule_et"))
                    )
                    TrendAnalysisAgent(gunluk=lambda *_: None).tumunu_analiz_et()
                    bildirim = NotificationAgent(gunluk=lambda *_: None)
                    bildirim.uyarilari_uret()
                    bildirim.gonder()
                    flash(f"CSV yüklendi: {yuk['urun_sayisi']} geçerli ürün analiz edildi.")
                    return redirect(url_for("anasayfa"))
                except ValueError as e:
                    flash(f"CSV biçimi hatalı: {e}")
        return render_template("kontrol.html", sonuc=sonuc, grafik_veri=grafik_veri,
                               aktif_sekme=aktif_sekme, form=form)

    def _rapor_dosyalari() -> list[dict]:
        config.RAPOR_DIZINI.mkdir(parents=True, exist_ok=True)
        dosyalar = sorted(config.RAPOR_DIZINI.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
        return [{
            "ad": p.name,
            "boyut_kb": round(p.stat().st_size / 1024, 1),
            "tarih": datetime.fromtimestamp(p.stat().st_mtime).strftime("%d.%m.%Y %H:%M"),
        } for p in dosyalar]

    @app.get("/raporlar")
    @app.get("/raporlar/<dosya>")
    def raporlar(dosya=None):
        liste = _rapor_dosyalari()
        secili = None
        icerik = None
        if dosya:
            if Path(dosya).name != dosya or not dosya.endswith(".md"):
                abort(404)
            kok = config.RAPOR_DIZINI.resolve()
            yol = (kok / dosya).resolve()
            if yol.parent != kok or not yol.is_file():
                abort(404)
            icerik = yol.read_text(encoding="utf-8")
            secili = dosya
            if request.args.get("indir") == "1":
                return Response(
                    icerik,
                    mimetype="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{dosya}"'},
                )
        elif liste:
            secili = liste[0]["ad"]
            icerik = (config.RAPOR_DIZINI / secili).read_text(encoding="utf-8")
        html_icerik = _markdown_to_html(icerik) if icerik else None
        return render_template("raporlar.html", raporlar=liste, secili=secili, icerik=icerik, html_icerik=html_icerik)

    @app.post("/raporlar/olustur")
    def rapor_olustur():
        yol = Path(reporting.rapor_yaz())
        flash(f"Yeni rapor oluşturuldu: {yol.name}")
        return redirect(url_for("raporlar", dosya=yol.name))

    def _abonelik_kaydet() -> bool:
        eposta = request.form.get("eposta", "").strip()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", eposta):
            flash("Geçerli bir e-posta girin.")
            return False

        bildirim = varsayilan_bildirici()
        if not isinstance(bildirim, EpostaBildirici):
            flash("Gerçek e-posta gönderimi aktif değil. SMTP ayarlarını yapılandırın; "
                  "dosyaya veya Telegram/Discord'a düşen abonelik oluşturulmadı.")
            return False

        with oturum() as s:
            mevcut = s.scalar(select(Abonelik).where(func.lower(Abonelik.eposta) == eposta.lower()))
            if mevcut and mevcut.dogrulanmis:
                flash("Bu e-posta adresi zaten doğrulanmış aboneliğe sahip.")
                return False

            urun_id = request.form.get("urun_id", type=int)
            min_skor = request.form.get("min_skor", 60, type=float)
            hedef_fiyat = request.form.get("hedef_fiyat", type=float)
            if mevcut:
                mevcut.eposta = eposta
                mevcut.urun_id = urun_id
                mevcut.min_skor = min_skor
                mevcut.hedef_fiyat = hedef_fiyat
                mevcut.dogrulanmis = False
                token = secrets.token_urlsafe(32)
                mevcut.dogrulama_token = token
                kayit = mevcut
            else:
                token = secrets.token_urlsafe(32)
                kayit = Abonelik(
                    eposta=eposta,
                    urun_id=urun_id,
                    min_skor=min_skor,
                    hedef_fiyat=hedef_fiyat,
                    dogrulanmis=False,
                    dogrulama_token=token,
                )
                s.add(kayit)

            base_url = config.DEDEKTIF_PUBLIC_URL or request.url_root.rstrip("/")
            kabul_url = f"{base_url}{url_for('abonelik_dogrula', token=token, karar='evet')}"
            red_url = f"{base_url}{url_for('abonelik_dogrula', token=token, karar='hayir')}"
            html_icerik = (
                "<html><body>"
                "<p>İndirim Dedektifi aboneliğini gerçekten siz mi istediniz?</p>"
                f'<p><a href="{html.escape(kabul_url, quote=True)}" '
                'style="display:inline-block;padding:12px 20px;background:#15803d;'
                'color:#ffffff;text-decoration:none;border-radius:6px">'
                "Aboneliği Onayla</a></p>"
                f'<p><a href="{html.escape(red_url, quote=True)}" '
                'style="display:inline-block;padding:10px 16px;background:#6b7280;'
                'color:#ffffff;text-decoration:none;border-radius:6px">'
                "Bu isteği reddet</a></p>"
                "</body></html>"
            )
            try:
                bildirim.gonder(
                    eposta,
                    "Abonelik e-posta doğrulaması",
                    "İndirim Dedektifi aboneliğini gerçekten siz mi istediniz?\n\n"
                    f"Aboneliği kabul etmek için onaylayın: {kabul_url}\n"
                    f"Bu istek size ait değilse reddedin: {red_url}\n\n"
                    "Bu onay bağlantıları abonelik sizce onaylanana kadar devam eder.",
                    html_icerik=html_icerik,
                )
                flash("Doğrulama bildirimini gönderdik. Abonelik, e-postadaki onaydan sonra kabul edilir.")
                return True
            except Exception as e:
                s.delete(kayit)
                flash(f"Doğrulama bildirimi gönderilemedi: {e}")
                return False

    @app.get("/uyarilar")
    def uyarilar():
        secili_tur = request.args.get("tur") or ""
        with oturum() as s:
            q = select(Uyari, Urun).join(Urun, Urun.id == Uyari.urun_id)
            if secili_tur:
                q = q.where(Uyari.tur == secili_tur)
            liste = s.execute(q.order_by(Uyari.tarih.desc(), Uyari.skor.desc()).limit(200)).all()
        return render_template("uyarilar.html", liste=liste, secili_tur=secili_tur)

    @app.route("/abonelik", methods=["GET", "POST"])
    def abonelik_sayfasi():
        if request.method == "POST":
            _abonelik_kaydet()
            return redirect(url_for("abonelik_sayfasi"))
        with oturum() as s:
            aboneler = s.scalars(select(Abonelik).where(Abonelik.dogrulanmis.is_(True))).all()
            bekleyenler = s.scalars(select(Abonelik).where(Abonelik.dogrulanmis.is_(False))).all()
            urunler = s.scalars(select(Urun).order_by(Urun.ad)).all()
        smtp_aktif = bool(config.SMTP_SUNUCU and config.SMTP_KULLANICI and config.SMTP_SIFRE)
        return render_template("abonelik.html", aboneler=aboneler, bekleyenler=bekleyenler,
                               urunler=urunler, smtp_aktif=smtp_aktif)

    @app.route("/uyarilar/dogrula/<string:token>/<string:karar>", methods=["GET", "POST"])
    def abonelik_dogrula(token, karar):
        if karar not in ("evet", "hayir"):
            abort(404)
        with oturum() as s:
            abonelik = s.scalar(select(Abonelik).where(Abonelik.dogrulama_token == token))
            if not abonelik:
                flash("Doğrulama bağlantısı geçersiz veya daha önce kullanılmış.")
                return redirect(url_for("abonelik_sayfasi"))
            if karar == "evet":
                abonelik.dogrulanmis = True
                abonelik.dogrulama_token = None
                flash(f"{abonelik.eposta} aboneliği onaylandı.")
            else:
                s.delete(abonelik)
                flash("Abonelik reddedildi. İstekte bulunan adrese ekleme yapılmadı.")
        return redirect(url_for("abonelik_sayfasi"))

    @app.post("/uyarilar/tara")
    def uyarilari_tara():
        ajan = NotificationAgent(gunluk=lambda *_: None)
        yeni = ajan.uyarilari_uret()
        gonderilen = ajan.gonder()
        flash(f"Tarama tamamlandı: {yeni} yeni uyarı üretildi, {gonderilen} bildirim gönderildi ({ajan.bildirici.ad}).")
        return redirect(url_for("uyarilar"))

    @app.post("/abonelik/<int:abonelik_id>/sil")
    def abonelik_sil(abonelik_id):
        with oturum() as s:
            abone = s.get(Abonelik, abonelik_id)
            if not abone:
                abort(404)
            s.delete(abone)
        flash("Abonelik silindi.")
        return redirect(url_for("abonelik_sayfasi"))

    # ------------------------------------------------------------------ API
    @app.get("/api/ozet")
    def api_ozet():
        return jsonify({"ozet": reporting.ozet(), "performans": reporting.performans()})

    @app.get("/api/saglik")
    def api_saglik():
        with oturum() as s:
            s.execute(select(func.count()).select_from(Urun))
        return jsonify({"durum": "ok", "veritabani": "bagli"})

    @app.get("/api/urunler")
    def api_urunler():
        ham_limit = request.args.get("limit", SAYFA_BOYUTU, type=int)
        limit = min(max(ham_limit or SAYFA_BOYUTU, 1), 200)
        satirlar, toplam, _ = _urun_listesi(request.args.get("karar"), request.args.get("kategori"),
                                            request.args.get("q"), request.args.get("sayfa", 1, type=int),
                                            limit=limit)
        return jsonify({"toplam": toplam, "urunler": [_urun_json(u, d) for u, d in satirlar]})

    @app.get("/api/urun/<int:urun_id>")
    def api_urun(urun_id):
        with oturum() as s:
            u = s.get(Urun, urun_id) or abort(404)
            degerler = s.scalars(select(Degerlendirme).where(Degerlendirme.urun_id == urun_id)
                                 .order_by(Degerlendirme.tarih)).all()
        if not degerler:
            abort(404)
        veri = _urun_json(u, degerler[-1])
        veri["gecmis"] = [{"tarih": d.tarih.isoformat(), "fiyat": d.fiyat, "liste_fiyati": d.liste_fiyati,
                           "karar": d.karar, "skor": d.skor} for d in degerler]
        t = trend_hesapla([d.fiyat for d in degerler])
        veri["trend"] = {**t.__dict__, "yorum": t.yorum}
        return jsonify(veri)

    @app.get("/api/uyarilar")
    def api_uyarilar():
        with oturum() as s:
            liste = s.scalars(select(Uyari).order_by(Uyari.tarih.desc()).limit(200)).all()
        return jsonify([{"urun_id": u.urun_id, "tarih": u.tarih.isoformat(), "tur": u.tur,
                         "skor": u.skor, "mesaj": u.mesaj} for u in liste])

    @app.post("/api/kontrol")
    def api_kontrol():
        """Gövde: {"gecmis": [fiyat, ...], "fiyat": 799, "liste_fiyati": 1299, "tarih": "2026-12-09"}"""
        j = request.get_json(force=True, silent=True) or {}
        try:
            gecmis = [float(x) for x in j.get("gecmis", [])]
            bugun = date.fromisoformat(j.get("tarih") or date.today().isoformat())
            seri = [Gozlem(bugun - timedelta(days=len(gecmis) - i), f) for i, f in enumerate(gecmis)]
            seri.append(Gozlem(bugun, float(j["fiyat"]), float(j["liste_fiyati"])))
        except (KeyError, ValueError, TypeError) as e:
            return jsonify({"hata": f"Geçersiz girdi: {e}"}), 400
        d = degerlendir(seri, -1, bool(j.get("cabuk_bozulur")))
        return jsonify({"karar": d.karar, "karar_etiketi": KARAR_ETIKETLERI[d.karar], "skor": d.skor,
                        "referans_fiyat": d.referans_fiyat, "iddia_oran": d.iddia_oran,
                        "gercek_oran": d.gercek_oran, "pencere_gun": d.pencere_gun,
                        "kurallar": json.loads(d.kurallar_json())})

    @app.post("/api/takip")
    def api_takip():
        url = (request.get_json(force=True, silent=True) or {}).get("url")
        if not url:
            return jsonify({"hata": "url gerekli"}), 400
        r = PriceTrackerAgent(gunluk=lambda *_: None).url_takip_et(url)
        if r.get("basarili"):
            TrendAnalysisAgent(gunluk=lambda *_: None).tek_urun(r["urun_id"])
        return jsonify(r), (200 if r.get("basarili") else 422)

    return app


if __name__ == "__main__":
    uygulama_olustur().run(debug=False)
