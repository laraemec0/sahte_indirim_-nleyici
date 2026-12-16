const API = "http://127.0.0.1:5000";
let sayfaVerisi = null;

function gosterSonuc(veri) {
  const kutu = document.getElementById("sonucKutu");
  kutu.classList.remove("gizli");
  const rozet = document.getElementById("rozet");
  rozet.className = "rozet " + (veri.karar || "veri_yetersiz");
  rozet.textContent = veri.karar_etiketi || veri.karar || "Bilgi";
  document.getElementById("skor").textContent = Math.round(veri.skor || 0);
  const ul = document.getElementById("kurallar");
  ul.innerHTML = "";
  for (const k of veri.kurallar || []) {
    const li = document.createElement("li");
    li.textContent = `${k.kod}: ${k.aciklama}`;
    ul.appendChild(li);
  }
}

async function baslat() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab || !tab.id) return;
  try {
    sayfaVerisi = await chrome.tabs.sendMessage(tab.id, { tur: "FIYAT_OKU" });
  } catch (_) {
    sayfaVerisi = { url: tab.url, ad: tab.title, fiyat: null, liste_fiyati: null };
  }
  document.getElementById("urunAd").textContent = sayfaVerisi?.ad || tab.url;
  document.getElementById("fiyat").textContent = sayfaVerisi?.fiyat ? `₺${sayfaVerisi.fiyat}` : "Okunamadı";
  document.getElementById("liste").textContent = sayfaVerisi?.liste_fiyati ? `₺${sayfaVerisi.liste_fiyati}` : "-";

  document.getElementById("takipBtn").onclick = async () => {
    const durum = document.getElementById("durum");
    durum.textContent = "Gönderiliyor…";
    try {
      const r = await fetch(`${API}/api/takip`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: sayfaVerisi.url })
      });
      const j = await r.json();
      if (!r.ok) {
        durum.textContent = j.hata || "Takip hatası";
        return;
      }
      const detay = await (await fetch(`${API}/api/urun/${j.urun_id}`)).json();
      durum.textContent = "Takibe alındı";
      gosterSonuc(detay);
    } catch (_) {
      durum.textContent = "Sunucuya bağlanılamadı (dedektif web çalışıyor mu?)";
    }
  };

  document.getElementById("kontrolBtn").onclick = async () => {
    const durum = document.getElementById("durum");
    if (!sayfaVerisi?.fiyat || !sayfaVerisi?.liste_fiyati) {
      durum.textContent = "Anlık kontrol için hem satış hem üstü çizili fiyat gerekli";
      return;
    }
    durum.textContent = "Kontrol ediliyor…";
    try {
      const r = await fetch(`${API}/api/kontrol`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ gecmis: [], fiyat: sayfaVerisi.fiyat, liste_fiyati: sayfaVerisi.liste_fiyati })
      });
      const j = await r.json();
      durum.textContent = "Tamamlandı";
      gosterSonuc(j);
    } catch (_) {
      durum.textContent = "Sunucuya bağlanılamadı";
    }
  };
}

document.addEventListener("DOMContentLoaded", baslat);
