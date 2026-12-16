"""
TOOL LAYER — E-posta / SMS / Telegram / Discord API

Ortak bir arayüz (Bildirici) ve uygulamalar:
  * EpostaBildirici   : SMTP ile gerçek e-posta (ortam değişkenleri ayarlıysa)
  * TelegramBildirici : Telegram Bot API (TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID)
  * DiscordBildirici  : Discord Webhook API (DISCORD_WEBHOOK_URL)
  * SmsBildirici      : SMS sağlayıcısı için iskelet (ör. Netgsm, Twilio). Varsayılan olarak sadece kaydeder.
  * DosyaBildirici    : Hiçbir ayar yoksa mesajları data/giden_kutusu/ klasörüne yazar.
Notification Agent hangi aracın kullanıldığını bilmek zorunda değildir.
"""
import smtplib
from datetime import datetime
from email.message import EmailMessage

from dedektif import config


class Bildirici:
    ad = "temel"

    def gonder(self, alici: str, konu: str, metin: str) -> bool:
        raise NotImplementedError


class EpostaBildirici(Bildirici):
    ad = "eposta"

    def gonder(self, alici, konu, metin):
        mesaj = EmailMessage()
        mesaj["From"] = config.SMTP_GONDEREN
        mesaj["To"] = alici
        mesaj["Subject"] = konu
        mesaj.set_content(metin)
        with smtplib.SMTP(config.SMTP_SUNUCU, config.SMTP_PORT, timeout=20) as s:
            s.starttls()
            s.login(config.SMTP_KULLANICI, config.SMTP_SIFRE)
            s.send_message(mesaj)
        return True


class SmsBildirici(Bildirici):
    """Gerçek SMS için sağlayıcınızın HTTP API'sini `gonder` içinde çağırın."""
    ad = "sms"

    def gonder(self, alici, konu, metin):
        return DosyaBildirici().gonder(f"SMS:{alici}", konu, metin[:160])


class DosyaBildirici(Bildirici):
    ad = "dosya"

    def gonder(self, alici, konu, metin):
        config.GIDEN_KUTUSU.mkdir(parents=True, exist_ok=True)
        zaman = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        guvenli = "".join(c if c.isalnum() else "_" for c in alici)[:40]
        (config.GIDEN_KUTUSU / f"{zaman}_{guvenli}.txt").write_text(
            f"Kime: {alici}\nKonu: {konu}\n\n{metin}\n", encoding="utf-8")
        return True


class DiscordBildirici(Bildirici):
    ad = "discord"

    def __init__(self, webhook_url: str | None = None):
        self.webhook_url = webhook_url or config.DISCORD_WEBHOOK_URL

    def gonder(self, alici, konu, metin):
        import requests
        r = requests.post(
            self.webhook_url,
            json={"content": f"**{konu}** ({alici})\n{metin}"[:2000]},
            timeout=15,
        )
        r.raise_for_status()
        return True


class TelegramBildirici(Bildirici):
    ad = "telegram"

    def __init__(self, token: str | None = None, chat_id: str | None = None):
        self.token = token or config.TELEGRAM_BOT_TOKEN
        self.chat_id = chat_id or config.TELEGRAM_CHAT_ID

    def gonder(self, alici, konu, metin):
        import requests
        hedef = alici if str(alici).lstrip("-").isdigit() else self.chat_id
        r = requests.post(
            f"https://api.telegram.org/bot{self.token}/sendMessage",
            json={"chat_id": hedef, "text": f"{konu}\n\n{metin}"[:4096]},
            timeout=15,
        )
        r.raise_for_status()
        return True


def varsayilan_bildirici() -> Bildirici:
    if config.SMTP_SUNUCU and config.SMTP_KULLANICI and config.SMTP_SIFRE:
        return EpostaBildirici()
    if config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID:
        return TelegramBildirici()
    if config.DISCORD_WEBHOOK_URL:
        return DiscordBildirici()
    return DosyaBildirici()
