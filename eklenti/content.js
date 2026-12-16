(function () {
  function paraCevir(metin) {
    if (!metin) return null;
    let temiz = String(metin).replace(/[^\d.,]/g, "");
    if (!temiz) return null;
    if (temiz.includes(",") && temiz.includes(".")) {
      temiz = temiz.lastIndexOf(",") > temiz.lastIndexOf(".")
        ? temiz.replace(/\./g, "").replace(",", ".")
        : temiz.replace(/,/g, "");
    } else if (temiz.includes(",")) {
      const p = temiz.split(",");
      temiz = p[p.length - 1].length === 3 ? temiz.replace(/,/g, "") : temiz.replace(",", ".");
    } else if (temiz.includes(".")) {
      const p = temiz.split(".");
      if (p.length > 2 || (p[p.length - 1].length === 3 && p[0] !== "0")) {
        temiz = temiz.replace(/\./g, "");
      }
    }
    const n = parseFloat(temiz);
    return Number.isFinite(n) ? n : null;
  }

  function sayfaFiyatiOku() {
    let ad = document.querySelector("h1")?.innerText?.trim() || document.title || "";
    let fiyat = null;
    let liste = null;

    // 1) JSON-LD
    for (const s of document.querySelectorAll('script[type="application/ld+json"]')) {
      try {
        const veri = JSON.parse(s.textContent || "");
        const listeJson = Array.isArray(veri) ? veri : veri["@graph"] || [veri];
        for (const item of listeJson) {
          if (item && (item["@type"] === "Product" || (Array.isArray(item["@type"]) && item["@type"].includes("Product")))) {
            ad = item.name || ad;
            const teklif = Array.isArray(item.offers) ? item.offers[0] : item.offers;
            if (teklif) {
              fiyat = paraCevir(teklif.price || teklif.lowPrice);
            }
          }
        }
      } catch (_) {}
    }

    // 2) Populer TR secicileri + genel yedekler
    const fiyatSeciciler = [
      ".prc-dsc", "[data-testid='price-current-price']",
      "[data-test-id='price-current-price']", ".newPrice ins",
      ".priceToPay .a-offscreen"
    ];
    const listeSeciciler = [
      ".prc-org", "[data-testid='price-original-price']",
      "[data-test-id='price-prev-price']", ".oldPrice del",
      ".basisPrice .a-offscreen", "del", "s", ".old-price", ".price-old"
    ];

    if (fiyat === null) {
      for (const sel of fiyatSeciciler) {
        const el = document.querySelector(sel);
        if (el) {
          const v = paraCevir(el.innerText);
          if (v && v > 0) { fiyat = v; break; }
        }
      }
    }
    for (const sel of listeSeciciler) {
      const el = document.querySelector(sel);
      if (el) {
        const v = paraCevir(el.innerText);
        if (v && (!fiyat || v > fiyat)) { liste = v; break; }
      }
    }
    return { url: window.location.href, ad, fiyat, liste_fiyati: liste };
  }

  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (msg && msg.tur === "FIYAT_OKU") {
      sendResponse(sayfaFiyatiOku());
    }
  });
})();
