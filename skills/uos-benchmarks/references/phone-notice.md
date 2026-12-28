# Phone notices

UOS notices stay on this computer by default. Run `uos phone` for setup steps and a random ntfy topic. Subscribe to that topic in the ntfy app, then run the command it prints.

```sh
uos phone
uos phone --url https://ntfy.sh/REPLACE-WITH-A-LONG-RANDOM-TOPIC
uos phone --test
uos phone --off
```

Use a long random topic. Messages go through that server, and anyone who knows the topic can read them. Keep the address private. You can use any compatible HTTPS address. Plain HTTP is allowed on this computer.

The phone can receive panel counts and scheduled check counts. Only known message formats are sent. New wording and detailed panel notices stay on this computer. The title and text together are limited to 200 characters. Automatic delivery runs in the background and stops after five seconds.

# Telefon bildirimleri

UOS bildirimleri varsayılan olarak bu bilgisayarda kalır. Kurulum adımları ve rastgele bir ntfy konusu için `uos phone` komutunu çalıştır. ntfy uygulamasında o konuya abone ol, sonra ekrandaki komutu çalıştır.

```sh
uos phone
uos phone --url https://ntfy.sh/UZUN-RASTGELE-BIR-KONU-YAZ
uos phone --test
uos phone --off
```

Uzun ve rastgele bir konu kullan. Mesajlar o sunucudan geçer ve konuyu bilen herkes okuyabilir. Adresi gizli tut. Uyumlu bir HTTPS adresi kullanabilirsin. Düz HTTP yalnızca bu bilgisayarda kullanılabilir.

Panel ve zamanlanmış denetim sayıları telefona ulaşabilir. Yalnızca tanınan mesaj biçimleri gönderilir. Yeni mesaj metinleri ve ayrıntılı panel bildirimleri bu bilgisayarda kalır. Başlık ve metin toplamda en fazla 200 karakterdir. Otomatik gönderim arka planda çalışır ve beş saniye sonra durur.
