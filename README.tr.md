# Quebee
<sub>Kyubi diye okunur</sub>

[**Simülasyonu dene**](https://ahmedkececi.github.io/quebee/?lang=tr) · [Kurulum](#hızlı-kurulum) · [Ne kazanırsın](#ne-kazanırsın) · [48 özelliğin tamamı](docs/features.tr.md) · [English](README.md)

## Kotan biter, işin sürer.

**Yapay zekâların aynı anda ve sırayla çalışır. Birinin kotası bitince diğeri devam eder.** Yöneticiyi sen seç. O işi dağıtır, ekip aynı anda çalışır, riskli kodu ikinci bir göz kontrol eder.

Örneğin Codex yönetir, Claude ödeme sayfasını yapar, Gemini aramayla uğraşır, DeepSeek çevirileri hazırlar. Kimin ne yapacağı sana kalmış. Claude Code, Codex ve Antigravity’nin her biri diğerlerini yönetebilir. API anahtarıyla bağladığın bir hesap veya kendi bilgisayarındaki bir model de yönetebilir.

Çalışanlardan birinin kotası yarı yolda biterse izin verdiğin başka biri aynı dosyalardan devam eder. Uygun kimse yoksa iş bekler.

**Birlikte çalışır** · Claude Code · Codex · Antigravity (Gemini) · DeepSeek · Kimi · GLM · MiniMax · Qwen · OpenRouter · Mistral · xAI · EVREN · uyumlu her adres · yerel modeller. [API hesapları ve yerel modeller Claude Code veya Codex üzerinden çalışır.](skills/qb-benchmarks/references/connect-ai.md#model-bağlama)

<p><a href="https://ahmedkececi.github.io/quebee/?lang=tr"><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/phone-chat-dark.tr.webp">
  <source media="(max-width: 600px)" srcset="docs/phone-chat-light.tr.webp">
  <source media="(prefers-color-scheme: dark)" srcset="docs/panel-general-dark.tr.webp">
  <img src="docs/panel-general-light.tr.webp" width="1000" alt="Simülasyonu dene. Quebee panelinde üç iş sürüyor, GitHub’a yüklemek için onayın bekleniyor.">
</picture></a></p>

*Örnek verilerle Quebee paneli. Codex yönetiyor, Claude, Codex ve DeepSeek birer işte çalışıyor, yönetici yüklemeden önce sana soruyor. [Simülasyonda kendin dene](https://ahmedkececi.github.io/quebee/?lang=tr).*

## Ne kazanırsın

| Quebee olmadan | Quebee ile |
| --- | --- |
| Kotan biter, iş yarıda kalır. | **Sıradaki yapay zekâ** aynı dosyalardan **devam eder.** |
| Tek sohbet, aynı anda tek iş. | **Tek yönetici, aynı anda birçok iş.** |
| En iyi hesabının kotası kod yazmaya gider. | Kodu diğerleri yazar. O yönetir ve karar verir. |
| Bir yapay zekâ çalışır, diğerleri boş durur. | İş, becerilerine ve kotalarına göre paylaşılır. |
| Yapay zekâ “bitti” der, sen inanmak zorunda kalırsın. | İşten önce de sonra da **senin testin karar verir.** |
| Ödeme kodunu yazan, kendini kontrol eder. | Başka aileden bir model kontrol eder. |
| Kötü bir değişikliği elle ayıklarsın. | **Tek komut** yalnızca o işi geri alır. |
| API faturası seni şaşırtır. | Dolar veya token olarak sınırı sen koyarsın. |
| Uzun sohbet kotanı yer. | Tazelenen Codex sohbeti, sonraki cevabına kadar **yaklaşık %90 daha az token** harcadı ve 20 kararın 20’sini korudu ([ayrıntılar](evals/refresh/README.md)). |
| Bir soru seni masaya bağlar. | Telefondan cevaplarsın, listen de gece boyunca yapılır. |

Quebee yöneticiye proje kurallarını da öğretir. [Yazılı 28 durumda](evals/README.md#27-aralık-2026-sonucu) Sol, Quebee ile **84 cevabın 80’inde**, Quebee olmadan 72’sinde beklenen kararı verdi. Quebee'nin kendi yönergeleri de biraz kota harcar.

## Filmi izle

https://github.com/user-attachments/assets/17579ebb-13d9-4b55-95ea-e1ef612717e8

<sub>İngilizce seslendirme ve örnek veriler. [Türkçe altyazıyla izle](https://ahmedkececi.github.io/quebee/?lang=tr#film).</sub>

10 ₺’lik kupa, 20 ₺’lik kitap ve 30 ₺’lik lamba toplam **60 ₺** tutuyor. Claude ödeme sayfasını yaparken kotası bitiyor. İşi devralan Codex kupayı atlayınca toplam **50 ₺** çıkıyor ve testin hatayı yakalıyor. Tek düzeltmeyle tutar **60 ₺** oluyor. Gemini kodu inceliyor, GitHub’a yükleyip yüklememeye sen karar veriyorsun.

## Hızlı kurulum

Python 3.9 veya üstü, en az bir commit’i olan bir Git projesi ve oturum açtığın bir uygulama yeterli. Terminal komutlarını proje klasöründe çalıştır (Windows’ta Git Bash kullan).

**Claude Code** · Sohbete yapıştır.
```text
/plugin install quebee --marketplace ahmedkececi/quebee
```
**Codex** · Terminalde çalıştır.
```sh
curl -fsSL https://raw.githubusercontent.com/ahmedkececi/quebee/main/install.sh | sh -s -- --client codex
```
**Antigravity** · Terminalde çalıştır.
```sh
curl -fsSL https://raw.githubusercontent.com/ahmedkececi/quebee/main/install.sh | sh -s -- --client antigravity
```

Önce [kurulum betiğini incele](install.sh). Betik son sürümün arşivini SHA-256 ile doğrular, becerileri kopyalar ve `qb` komutunu eklemeyi dener. `--no-hooks` eklemezsen işlemleri denetleyen ve sohbetini panele bağlayan [kancaları](examples/autonomous-and-hooks.md#türkçe) da kurar. Claude eklentisi kendi kancalarıyla gelir. **Codex’te bir kez `/hooks` yazıp Quebee kancalarına izin ver.**

<details><summary>Diğer seçenekler ve Codex için npx</summary>

Node.js ve Skills CLI kullanıyorsan bu komutu çalıştır.
```sh
npx skills add ahmedkececi/quebee --agent codex --copy \
  --skill qb-sol --skill qb-astra --skill qb-overnight \
  --skill qb-memory --skill qb-benchmarks --skill qb-update --skill qb-protect --skill qb-close --skill qb-panel --skill qb-awake
```

Eklenti ve Skills CLI dosyaları depodan alır. Claude Code’a doğrulanmış sürümü kurmak için Codex’in terminal komutunda `--client codex` yerine `--client claude` yaz. Betiğin ne yapacağını önceden görmek için `--dry-run` ekle. Geliştirme sürümünü kuran `--ref main` seçeneği sürüm doğrulamasını atlar.

[Uygulama kurulumu ve oturum açma](examples/workspace-and-faq.md#cli-kurulum-ve-oturum-açma-başvurusu) · [Yerel kopyayla kurulum](examples/start-remove-safety.md#türkçe)

</details>

## İlk çalıştırma

Projede yeni bir sohbet açıp uygulamana uygun mesajı gönder.

| Uygulama | Mesaj |
| --- | --- |
| Claude Code | `/qb-opus Quebee'yi ayarla. Hesapları, izin verilen dosyaları ve kontrolleri göster. Kaydetmeden önce onayımı bekle.` |
| Codex | `$qb-sol Quebee'yi ayarla. Hesapları, izin verilen dosyaları ve kontrolleri göster. Kaydetmeden önce onayımı bekle.` |
| Antigravity | `/qb-neon Quebee'yi ayarla. Hesapları, izin verilen dosyaları ve kontrolleri göster. Kaydetmeden önce onayımı bekle.` |

Oturumu kendin aç. Proje profilini onaylamadan önce özel dosyalarını işaretle. Quebee onları kendiliğinden tanımaz. Eklenti veya `npx` ile kurduysan [komutu kullanıma hazırlamak](examples/live-panel.md#paneli-açma) için sohbette bir kez `/qb-panel` yaz (Codex’te `$qb-panel`).

**İlk kontrol** · Terminalde çalıştır.

```sh
qb why --role coding --unit-size m
```

Orta büyüklükte bir kodlama işini hangi modelin alabileceğini, izninin ve kotasının yeterli olup olmadığını ya da işin neden beklediğini görürsün.

**İlk iş** · Geçmeyen bir test seç ve sohbete yaz.

> Geçmeyen testi ve değiştireceğin dosyaları göster. Onay verirsem düzeltmeyi ayrı bir kopyada bir işçiye yaptır. Teste dokunma. İki test sonucunu ve değişen satırları göster.

Kimin hangi satırları değiştirdiğini ve testin artık geçip geçmediğini görürsün. API üzerinden çalışan işçiler ayrı kopya kullanamaz ve kod inceleyemez.

<a id="koordinatör-seçimi"></a>
<details><summary>Yönetici seçmek için beş yerleşik sohbet komutu</summary>

| Uygulama | Seçtiğin modele göre komut |
| --- | --- |
| Claude Code | Opus 5.6 için [`/qb-opus`](skills/qb-opus/SKILL.md) · Mythos veya Fable için [`/qb-fable`](skills/qb-fable/SKILL.md) |
| Codex | Sol 6.2 için [`$qb-sol`](skills/qb-sol/SKILL.md) · Astra 6.3 için [`$qb-astra`](skills/qb-astra/SKILL.md) |
| Antigravity | Gemini 4 Neon için [`/qb-neon`](skills/qb-neon/SKILL.md) |

Bir API hesabının yönetici olabilmesi için bilgisayarında [Yöneticiler](skills/qb-benchmarks/references/relay.md#devir-sırası) sayfasından hesabı ekle ve aç.

</details>

## Panel

[Paneli](examples/live-panel.md#canlı-panel) açmak için `qb` yaz. Sol üstteki proje adına basarak projeler arasında geçiş yapabilirsin.

- **Genel** sayfasında hesaplarının kalan kotasını ve API bütçelerini görürsün.
- **Sohbet** sayfasında yöneticiye yanıt verir, uzayan Claude Code veya Codex sohbetini tazelersin.
- **Yöneticiler** sayfasında kimin ne zaman devralacağını seçersin.
- **İşler** sayfasında süren, geciken ve bekleyen işlerin dosyalarını ve kontrollerini görürsün.
- **Harcama**, aynı kullanımın API fiyatlarıyla kaça mal olacağını hesaplar.
- **Ayarlar** bölümünde telefonunu eşleştirebilir ve rehberi açabilirsin.

<p><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/panel-managers-dark.tr.webp">
  <img src="docs/panel-managers-light.tr.webp" width="1000" alt="Yöneticiler sayfasında şu anki yönetici, sıradaki hesap ve devir sırası görünüyor.">
</picture></p>

*Şu an “Work” (Codex) yönetiyor. Sırada “Second account” (Claude) var. API hesaplarını da sıraya ekleyebilirsin.*

<p><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/panel-chat-dark.tr.webp">
  <img src="docs/panel-chat-light.tr.webp" width="600" alt="Bilgisayardaki sohbet GitHub’a yüklemek için izin istiyor.">
</picture> <picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/phone-chat-dark.tr.webp">
  <img src="docs/phone-chat-light.tr.webp" width="196" alt="Aynı soru telefonda, reddet ve izin ver düğmeleriyle.">
</picture></p>

*Aynı yükleme isteğini bilgisayarından da telefonundan da onaylayabilir veya reddedebilirsin.*

## Nasıl çalışır?

1. **Seç.** Modeli sen seç ya da izinlere, puanlara ve kotaya göre Quebee seçsin. Gerçek veya tahmini kullanım %90’a gelince Quebee izin verdiğin başka bir model arar. %95’te mevcut modele yeni iş vermez.
2. **Başlat.** Quebee geri alma noktası oluşturur ve dosyalar değişmeden önce testini çalıştırır.
3. **Kontrol et.** Quebee aynı testi yeniden çalıştırır. Test geçmezse işçiye bir düzeltme hakkı verebilir. Adından riski anlaşılmayan dosyalar için `--high-stakes` kullan.
4. **Karar ver.** İşi kabul et, reddet veya geri al. Geri alma Git’in yok saydığı dosyaları kapsamaz.

**Yönetici ne zaman sorar?** Varsayılan **Bana sor** ayarında karar vermeden ve commit etmeden önce sana sorar. **Benim yerime onayla** ile kararları kendisi verir ve commit eder. Uzak depoya göndermeden veya yayımlamadan önce izin ister. **Tam yetki** ile bunları da sekiz saat boyunca sormadan yapabilir. Bu yetki yalnızca uzak depoya bağlı mevcut dal için geçerlidir.

**Devir** · İşçi yarım kalan işi, yönetici ise devir notuyla birlikte projeyi devreder. Hemen devredebilir ya da otomatik devri açabilirsin. Sırayı sen belirle veya Quebee kalan kotaya ve yenilenme saatine göre seçsin.

**Bilgisayar başında değilken** · Telefonunu Tailscale üzerinden eşleştir ve bilgisayarını açık tut. Gece `qb queue work --until 07:00` ile kuyruğu başlatırsan sabah yediden sonra yeni iş başlamaz.

[Başlatma, sürdürme, ayrı kopya ve geri alma](skills/qb-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün) · [Birden çok işi planlama](skills/qb-benchmarks/references/planning.md) · [Devir ve telefon](skills/qb-benchmarks/references/relay.md#yönetici-devri-ve-telefon) · [Gece çalışması](skills/qb-overnight/SKILL.md)

## Günlük komutlar

| Proje klasöründe terminale yaz | Ne yaparsın? |
| --- | --- |
| `qb` · `qb t` | Paneli tarayıcıda veya terminalde açarsın |
| `qb todo` · `qb todo "Toplamları kontrol et"` | [Yapılacakları](skills/qb-benchmarks/references/todo.md#yapılacaklar) görür veya listeye iş eklersin |
| `qb run start --help` · `qb undo --unit AD` | [İş başlatmak](skills/qb-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün) için gerekenleri görür veya adını verdiğin işi geri alırsın |
| `qb queue add --help` · `qb queue work` | Kuyruğa iş eklemek için gerekenleri görür veya kuyruğu başlatırsın |
| `qb relay on` | Yönetici devrini açarsın |
| `qb why` · `qb status` | Son seçimin nedenini öğrenir veya işleri listelersin |
| `qb doctor` · `qb review` | Kurulumu kontrol eder veya inceleme ayarını görürsün |

Sohbette `/qb-protect claude` ile Claude’u başkasının yapamayacağı işlere saklarsın. `/qb-close claude` ile yeni iş almasını durdurursun. Geri almak için sırasıyla `/qb-protect off claude` veya `/qb-close off claude` yaz. Codex’te `/` yerine `$` kullan.

**Oturum açmadan dene** · [Örnek bir model seçimini incele](examples/first-run.md#türkçe-kısa-başlangıç), [simülatörü](docs/index.html) indir veya deponun bir kopyasında `python3 -I -B skills/qb-benchmarks/scripts/web_panel.py --demo` çalıştır. Ctrl+C ile durdur.

## Sana göre mi?

Kotan sık sık bitiyorsa ya da kodu başka bir modelin de incelemesini istiyorsan Quebee işine yarar. Küçük düzeltmelerde kurulum işin kendisinden uzun sürebilir.

## Güvenlik

Sağlayıcılar gönderdiğin işi görür. Mesajlara ve testlere gizli bilgi yazma. Panel bağlantını paylaşma. [Yerel kayıtları](examples/workspace-and-faq.md#çalışma-alanı-dosyaları) [Git’in dışında tut](examples/workspace-and-faq.md#gitignore-dosyana-eklenecek-satırlar). API üzerinden çalışan bir yönetici işçiden daha çok token harcayabilir. Kesin sınırı sağlayıcıda belirle. Kancalar bazı komutları kaçırabilir, uygulamanın izin denetimlerini açık tut. [Güvenlik politikası](SECURITY.md)

## Güncelleme

Claude Code’un eklenti yöneticisini kullan. Becerileri kopyaladıysan sohbette `/qb-update` yaz (Codex’te `$qb-update`). [Otomatik güncellemeyi yönetme ve yedekten dönme](examples/workspace-and-faq.md#güncelleme-ve-v3-geçişi)

## Kaldırma

İşleri durdur ve `.orchestration/` klasörünü yedekle. Eklentiyi kaldır. Becerileri kopyaladıysan Quebee klasörlerini silmeden önce [kancaları çıkar](examples/autonomous-and-hooks.md#i̇stemciye-göre-etkinleştirme). [Kaldırma listesi](examples/start-remove-safety.md#3-quebeeyi-kaldır)

## Lisans

[MIT](LICENSE) · [Sürüm notları](CHANGELOG.md) · [Katkıda bulun](CONTRIBUTING.md) · [English](README.md)
