# 🤖 RAVN Official

RAVN'ın resmi Discord botu. Tek süreçte çalışan **discord.py** botu + küçük **aiohttp** HTTP sağlık sunucusu; Render'da **Web Service** olarak 7/24 çalışacak şekilde tasarlandı.

- **Uygulama / Bot ID:** `1586020247750840402`
- **Bot:** `RAVN Official#7772`
- **Davet linki:** https://discord.com/oauth2/authorize?client_id=1586020247750840402&permissions=328565124164&integration_type=0&scope=bot+applications.commands
- **Sağlık URL'si (Render):** https://ravn-official-bot.onrender.com/health

> Token bu repoda **tutulmaz**. `DISCORD_TOKEN` yalnızca Render Dashboard → Environment üzerinden verilir. Token yoksa/geçersizse HTTP sunucusu yine de 200 döner, bot çevrimdışı kalır ve logda nedeni yazar.

## Özellikler

- Discord gateway bağlantısı (discord.py 2.7.1) + otomatik yeniden bağlanma.
- `0.0.0.0:$PORT` üzerinde HTTP sağlık sunucusu (`/`, `/health`, `/ping`).
- Render Web Service uyumlu (`PORT` ve `RENDER_EXTERNAL_URL` desteği).
- 5 dakikada bir dışarıdan HTTP ping (UptimeRobot / GitHub Actions) + isteğe bağlı iç self-ping.
- Token eksik veya geçersizse bile sağlık endpoint'i çalışmaya devam eder; kolayca teşhis edilir.
- Slash komutları:
  - `/ping` — Gateway gecikmesi, HTTP ve çalışma süresi.
  - `/durum` — Bot, kanal ve yapılandırma durumu.
  - `/yardim` — Komut listesi.
  - `/basvuru onayla <kullanici> <sebep>` — Ban appeal onayı; `✅・approved` kanalına kayıt, başvuru konusunu arşivleme, DM ve ana RAVN sunucusunda ban kaldırmayı dene.
  - `/basvuru reddet <kullanici> <sebep>` — Ban appeal reddi; `❌・denied` kanalına kayıt, DM ve başvuru konusunu arşivleme.

`/basvuru` komutları yalnızca **Appeals Manager**, **Appeals Staff** rolleri veya sunucu yöneticileri tarafından kullanılabilir. Yeni bir `📝・submit-appeal` forum konusu açıldığında bot otomatik bir karşılama/şablon mesajı gönderir.

## Render'da Web Service

1. Render Dashboard → **New → Web Service** → GitHub reposunu bağla.
2. Ayarlar:
   - **Runtime:** Python
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `python app.py`
   - **Health Check Path:** `/health`
   - **Instance Type:** Free
3. **Environment** sekmesinde `DISCORD_TOKEN` değerini gerçek bot token'ı ile ekle. Diğer değişkenlerin varsayılanları RAVN'a göre ayarlıdır (aşağıdaki tablo).
4. Deploy sonrası `https://<servis-adin>.onrender.com/health` adresini aç. `"http": "online"` ve `"bot": {"state": "online", ...}` görünmelidir.

Alternatif olarak `render.yaml` dosyası Render Blueprint ile de kullanılabilir (`DISCORD_TOKEN` için `sync: false` tanımlıdır; Dashboard'da doldurulur).

### Ortam değişkenleri

| Değişken | Varsayılan | Açıklama |
|---|---|---|
| `DISCORD_TOKEN` | — | **Zorunlu (bot için).** Bot token'ı; yalnızca Render Environment'a eklenir. |
| `PORT` | `10000` | Render tarafından atanır; HTTP portu. |
| `MAIN_GUILD_ID` | `1585429173500121174` | RAVN ana sunucusu (ban kaldırma için). |
| `APPEALS_GUILD_ID` | `1586018653420134474` | RAVN Ban Appeals sunucusu. |
| `SUBMIT_APPEAL_CHANNEL_ID` | `1586018993490362378` | `📝・submit-appeal` forum kanalı. |
| `APPROVED_CHANNEL_ID` | `1586018654536073218` | `✅・approved` özel kayıt kanalı. |
| `DENIED_CHANNEL_ID` | `1586019004563333235` | `❌・denied` özel kayıt kanalı. |
| `APPEALS_STAFF_ROLE_ID` | `1586019074297561118` | Appeals Staff rolü. |
| `APPEALS_MANAGER_ROLE_ID` | `1586019055184248952` | Appeals Manager rolü. |
| `UNBAN_ON_APPROVE` | `true` | Onayda ana RAVN sunucusunda ban kaldırmayı dener. |
| `SELF_PING_ENABLED` | Render URL varsa `true` | Süreç içi ek keepalive pingi. |
| `SELF_PING_INTERVAL_SECONDS` | `300` | İç ping aralığı (saniye, en az 60). |
| `LOG_LEVEL` | `INFO` | Log seviyesi. |

## HTTP endpoint'leri

| Endpoint | Metot | Yanıt |
|---|---|---|
| `/` | GET / HEAD | JSON sağlık durumu (200) |
| `/health` | GET / HEAD / POST | JSON sağlık durumu (200) |
| `/ping` | GET / HEAD / POST | `pong` (200) |

Örnek `/health` yanıtı:

```json
{
  "status": "ok",
  "service": "ravn-official-bot",
  "time": "2026-12-25T14:00:00+00:00",
  "uptime_seconds": 1234.5,
  "http": "online",
  "bot": {
    "state": "online",
    "ready": true,
    "user": "RAVN Official#7772",
    "id": 1586020247750840402,
    "latency_ms": 42.0,
    "guilds": 2
  },
  "keepalive": {
    "self_ping_enabled": true,
    "interval_seconds": 300,
    "external_hint": "UptimeRobot / GitHub Actions (5 min)"
  }
}
```

## 7/24 keepalive (5 dakikada bir HTTP)

Render'ın ücretsiz Web Service planı **15 dakika** trafik almazsa uyku moduna geçebilir. Bu yüzden dışarıdan 5 dakikada bir `/health` adresine istek atılmalıdır:

1. **UptimeRobot (önerilen):** HTTP(s) monitörü oluştur:
   - URL: `https://ravn-official-bot.onrender.com/health`
   - Monitoring Interval: **5 minutes**
   - Alert Contacts: kendi e-postan / Discord webhook'un.
2. **GitHub Actions (yedek, repoda hazır):** `.github/workflows/keepalive.yml` her 5 dakikada bir `/health` adresine `curl` atar. Repo **public** ise ücretsizdir. URL farklıysa repo **Settings → Secrets and variables → Actions → Variables** altında `RAVN_HEALTHCHECK_URL` değişkenini servis URL'inle güncelle.
3. **İç self-ping:** `RENDER_EXTERNAL_URL/health` adresine 300 saniyede bir istek atar (`SELF_PING_ENABLED=true`). Bu yalnızca ek güvencedir; uyuyan bir servisi kendi kendine uyandıramaz. Bu yüzden dış monitör (UptimeRobot / GitHub Actions) şarttır.

> Not: GitHub Actions zamanlanmış işleri yoğunlukta birkaç dakika gecikebilir. Render'ın 15 dakikalık uyku eşiğine karşı UptimeRobot 5 dakikalık monitör birincil yöntemdir.

## Botu sunuculara ekleme ve izinler

1. Yukarıdaki davet linkiyle botu **RAVN** ve **RAVN Ban Appeals** sunucularına ekle.
2. **RAVN Ban Appeals** üzerinde botun oluşturduğu `RAVN Official` rolüne:
   - `✅・approved` ve `❌・denied` özel kanallarında **Kanalları Görüntüle** + **Mesaj Gönder** izni ver (aksi halde `/basvuru` kararı kaydedemez).
   - `📝・submit-appeal` forumunda **Kanalları Görüntüle**, **Mesaj Gönder**, **Alt Başlıklarda Mesajlar Gönder**, **Alt Başlıkları Yönet** izinleri bulunmalı (davet linkindeki izinler bunları içerir).
3. `Appeals Manager` / `Appeals Staff` rollerini ilgili yetkililere ata.
4. Botu ana **RAVN** sunucusuna eklerken `Üyeleri Yasakla` izni gerekir (onayda ban kaldırma için). Davet linki bu izni içerir.

## Yerel çalıştırma

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
# DISCORD_TOKEN'i ortam değişkeni olarak ver (veya boş bırakıp sadece HTTP'yi test et)
python app.py
# http://127.0.0.1:10000/health
```

Token yoksa/placeholder ise bot bağlanmaz ama HTTP sunucusu çalışır ve `/health` 200 döner. Render'da token eklendikten sonra servis yeniden başlatıldığında bot otomatik çevrimiçi olur.

## Güvenlik

- Gerçek token'ı repoya, workflow dosyalarına veya ekran görüntülerine **koymayın**.
- Token sızıntısı şüphesinde Discord Developer Portal → **Bot → Tokeni Sıfırla** ile eski token'ı iptal edip Render'daki `DISCORD_TOKEN` değerini güncelleyin.
- Bot yönetici izni istemez; davet linki yalnızca gerekli izinleri içerir.
