"""
CHANNELS — Web tarayıcı arayüzü + JSON API

Mimarideki "Channels" katmanı:
  * Web browser interface      -> HTML sayfaları (/, /urun/<id>, /kontrol, /uyarilar)
  * Mobile application / Price comparison website API -> /api/... uç noktaları (JSON)
Mobil uygulama veya başka bir site aynı API'yi kullanabilir.

Çalıştırma:  python -m dedektif web   (önce: python -m dedektif kur)
"""
import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path

from flask import (Flask, Response, abort, flash, jsonify, redirect,
                   render_template, request, url_for)
from sqlalchemy import func, or_, select

from dedektif import config
from dedektif.agents.notification import NotificationAgent
from dedektif.agents.price_tracker import PriceTrackerAgent
from dedektif.agents.trend_analysis import TrendAnalysisAgent, trend_hesapla
from dedektif.db.database import oturum, tablolari_olustur
from dedektif.db.models import Abonelik, Degerlendirme, FiyatNoktasi, Urun, Uyari
from dedektif.workflow import reporting
from dedektif.workflow.anomaly import KARAR_ETIKETLERI, Gozlem, degerlendir

SAYFA_BOYUTU = 50


def _urun_listesi(karar=None, kategori=None, arama=None, sayfa=1):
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
        toplam = s.scalar(select(func.count()).select_from(q.subquery()))
        satirlar = s.execute(q.order_by(Degerlendirme.skor.desc(), Degerlendirme.iddia_oran.desc())
                             .offset((sayfa - 1) * SAYFA_BOYUTU).limit(SAYFA_BOYUTU)).all()
        kategoriler = s.scalars(select(Urun.kategori).distinct().order_by(Urun.kategori)).all()
    return satirlar, toplam, kategoriler


def _urun_json(u: Urun, d: Degerlendirme) -> dict:
    return {"id": u.id, "ad": u.ad, "kategori": u.kategori, "para_birimi": u.para_birimi, "url": u.url,
            "tarih": d.tarih.isoformat(), "fiyat": d.fiyat, "liste_fiyati": d.liste_fiyati,
            "referans_fiyat": d.referans_fiyat, "iddia_oran": d.iddia_oran, "gercek_oran": d.gercek_oran,
            "skor": d.skor, "karar": d.karar, "karar_etiketi": KARAR_ETIKETLERI[d.karar],
            "kurallar": json.loads(d.kurallar_json), "ml_aykirilik": u.ml_aykirilik}


def _fiyat_listesi_coz(metin: str) -> list[float]:
    parcalar = metin.replace(";", "\n").replace(",", "\n").split()
    return [float(p.replace("₺", "").strip()) for p in parcalar if p.strip()]


def uygulama_olustur() -> Flask:
    tablolari_olustur()
    app = Flask(__name__)
    app.secret_key = os.getenv("DEDEKTIF_SECRET_KEY", "dev-degistirin-indirim-dedektifi")
    app.jinja_env.globals.update(KARAR=KARAR_ETIKETLERI)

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

    # ------------------------------------------------------------------ HTML
    @app.get("/")
    def anasayfa():
        sayfa = max(1, request.args.get("sayfa", 1, type=int))
        karar, kategori, arama = request.args.get("karar"), request.args.get("kategori"), request.args.get("q")
        satirlar, toplam, kategoriler = _urun_listesi(karar, kategori, arama, sayfa)
        return render_template("index.html", ozet=reporting.ozet(), satirlar=satirlar, toplam=toplam,
                               sayfa=sayfa, sayfa_sayisi=max(1, -(-toplam // SAYFA_BOYUTU)),
                               kategoriler=kategoriler, secili=dict(karar=karar, kategori=kategori, q=arama),
                               performans=reporting.performans())

    @app.get("/urun/<int:urun_id>")
    def urun_detay(urun_id):
        with oturum() as s:
            u = s.get(Urun, urun_id) or abort(404)
            fiyatlar = s.scalars(select(FiyatNoktasi).where(FiyatNoktasi.urun_id == urun_id)
                                 .order_by(FiyatNoktasi.tarih)).all()
            degerler = s.scalars(select(Degerlendirme).where(Degerlendirme.urun_id == urun_id)
                                 .order_by(Degerlendirme.tarih)).all()
            uyarilar = s.scalars(select(Uyari).where(Uyari.urun_id == urun_id).order_by(Uyari.tarih.desc())).all()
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
                               uyarilar=uyarilar, sahte_gun=sum(d.karar == "sahte" for d in degerler),
                               indirim_gun=sum(d.liste_fiyati is not None for d in degerler))

    @app.route("/kontrol", methods=["GET", "POST"])
    def kontrol():
        sonuc = None
        form = request.form
        if request.method == "POST" and form.get("tur") == "url":
            r = PriceTrackerAgent(gunluk=lambda *_: None).url_takip_et(form["url"].strip())
            if r.get("basarili"):
                TrendAnalysisAgent(gunluk=lambda *_: None).tek_urun(r["urun_id"])
                flash("Ürün takibe alındı. Her gün tekrar kazıyarak geçmiş biriktirin.")
                return redirect(url_for("urun_detay", urun_id=r["urun_id"]))
            flash(f"Kazıma başarısız: {r.get('hata')}")
        elif request.method == "POST" and form.get("tur") == "manuel":
            try:
                gecmis = _fiyat_listesi_coz(form.get("gecmis", ""))
                fiyat, liste = float(form["fiyat"]), float(form["liste"])
                bugun = date.fromisoformat(form.get("tarih") or date.today().isoformat())
                seri = [Gozlem(bugun - timedelta(days=len(gecmis) - i), f) for i, f in enumerate(gecmis)]
                seri.append(Gozlem(bugun, fiyat, liste))
                sonuc = degerlendir(seri, -1, cabuk_bozulur=bool(form.get("cabuk")))
            except (ValueError, KeyError) as e:
                flash(f"Girdi okunamadı: {e}")
        elif request.method == "POST" and form.get("tur") == "csv":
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
        return render_template("kontrol.html", sonuc=sonuc, form=form)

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
        return render_template("raporlar.html", raporlar=liste, secili=secili, icerik=icerik)

    @app.post("/raporlar/olustur")
    def rapor_olustur():
        yol = Path(reporting.rapor_yaz())
        flash(f"Yeni rapor oluşturuldu: {yol.name}")
        return redirect(url_for("raporlar", dosya=yol.name))

    @app.route("/uyarilar", methods=["GET", "POST"])
    def uyarilar():
        if request.method == "POST":
            eposta = request.form.get("eposta", "").strip()
            if "@" not in eposta:
                flash("Geçerli bir e-posta girin.")
            else:
                with oturum() as s:
                    s.add(Abonelik(eposta=eposta, urun_id=request.form.get("urun_id", type=int),
                                   min_skor=request.form.get("min_skor", 60, type=float),
                                   hedef_fiyat=request.form.get("hedef_fiyat", type=float)))
                ajan = NotificationAgent(gunluk=lambda *_: None)
                ajan.uyarilari_uret()
                flash(f"Abonelik kaydedildi. Yeni uyarılar bundan sonra iletilecek "
                      f"(bildirim aracı: {ajan.bildirici.ad}).")
            return redirect(request.referrer or url_for("uyarilar"))
        with oturum() as s:
            liste = s.execute(select(Uyari, Urun).join(Urun, Urun.id == Uyari.urun_id)
                              .order_by(Uyari.tarih.desc(), Uyari.skor.desc()).limit(200)).all()
            aboneler = s.scalars(select(Abonelik)).all()
        return render_template("uyarilar.html", liste=liste, aboneler=aboneler)

    @app.post("/uyarilar/<int:abonelik_id>/sil")
    def abonelik_sil(abonelik_id):
        with oturum() as s:
            abone = s.get(Abonelik, abonelik_id)
            if not abone:
                abort(404)
            s.delete(abone)
        flash("Abonelik silindi.")
        return redirect(url_for("uyarilar"))

    # ------------------------------------------------------------------ API
    @app.get("/api/ozet")
    def api_ozet():
        return jsonify({"ozet": reporting.ozet(), "performans": reporting.performans()})

    @app.get("/api/urunler")
    def api_urunler():
        satirlar, toplam, _ = _urun_listesi(request.args.get("karar"), request.args.get("kategori"),
                                            request.args.get("q"), request.args.get("sayfa", 1, type=int))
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
    uygulama_olustur().run(debug=True)
