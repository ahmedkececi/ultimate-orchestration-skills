# UOS
<sub>Ultimate Orchestration Skills</sub>

[**Simülasyonu dene**](https://ahmedkececi.github.io/ultimate-orchestration-skills/?lang=tr) · [Kurulum](#hızlı-kurulum) · [Ne kazanırsın](#ne-kazanırsın) · [48 özelliğin tamamı](docs/features.tr.md) · [English](README.md)

## Kotan biter, işin sürer.

**Yapay zekâ hesaplarından bir ekip kur.** Yöneticiyi sen seç. O işi dağıtır, ekip aynı anda çalışır, riskli kodu ikinci bir göz kontrol eder. Kaç hesabın varsa ekibin o kadar büyük.

Örneğin Codex yönetir, Claude ödeme sayfasını yapar, ikinci Codex hesabın aramayla uğraşır, DeepSeek çevirileri hazırlar. Kimin ne yapacağı sana kalmış. Claude Code, Codex ve Antigravity’nin her biri diğerlerini yönetebilir. API anahtarıyla bağladığın bir hesap veya kendi bilgisayarındaki bir model de yönetebilir.

Çalışanlardan birinin kotası yarı yolda biterse izin verdiğin başka biri aynı dosyalardan devam eder. Uygun kimse yoksa iş bekler.

**Birlikte çalışır** · Claude Code · Codex · Antigravity (Gemini) · DeepSeek · Kimi · GLM · MiniMax · Qwen · OpenRouter · Mistral · xAI · EVREN · uyumlu her adres · yerel modeller. [API hesapları ve yerel modeller Claude Code veya Codex üzerinden çalışır.](skills/uos-benchmarks/references/connect-ai.md#model-bağlama)

<p><a href="https://ahmedkececi.github.io/ultimate-orchestration-skills/?lang=tr"><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/phone-chat-dark.tr.webp">
  <source media="(max-width: 600px)" srcset="docs/phone-chat-light.tr.webp">
  <source media="(prefers-color-scheme: dark)" srcset="docs/panel-general-dark.tr.webp">
  <img src="docs/panel-general-light.tr.webp" width="1000" alt="Simülasyonu dene. UOS panelinde üç iş sürüyor, GitHub’a yüklemek için onayın bekleniyor.">
</picture></a></p>

*Örnek verilerle UOS paneli. Codex yönetiyor, Claude, Codex ve DeepSeek birer işte çalışıyor, yönetici yüklemeden önce sana soruyor. [Simülasyonda kendin dene](https://ahmedkececi.github.io/ultimate-orchestration-skills/?lang=tr).*

## Ne kazanırsın

| UOS olmadan | UOS ile |
| --- | --- |
| Kotan biter, iş yarıda kalır. | **Başka bir hesap** aynı dosyalardan **devam eder.** |
| Tek sohbet, aynı anda tek iş. | **Tek yönetici, aynı anda birçok iş.** |
| En iyi hesabının kotası kod yazmaya gider. | Kodu diğerleri yazar. O yönetir ve karar verir. |
| Bir aboneliğin biter, diğerleri boş durur. | Örneğin üç eşit abonelik, tek aboneliğin **3 katına yakın kota** verir ([tahmin](skills/uos-benchmarks/references/quota-routing.md#use-current-readings), her biri işi yapabiliyorsa 2,7 ile 2,85 kat). |
| Yapay zekâ “bitti” der, sen inanmak zorunda kalırsın. | İşten önce de sonra da **senin testin karar verir.** |
| Ödeme kodunu yazan, kendini kontrol eder. | Başka aileden bir model kontrol eder. |
| Kötü bir değişikliği elle ayıklarsın. | **Tek komut** yalnızca o işi geri alır. |
| API faturası seni şaşırtır. | Dolar veya token olarak sınırı sen koyarsın. |
| Uzun sohbet kotanı yer. | Tazelenen Codex sohbeti, sonraki cevabına kadar **yaklaşık %90 daha az token** harcadı ve 20 kararın 20’sini korudu ([ayrıntılar](evals/refresh/README.md)). |
| Bir soru seni masaya bağlar. | Telefondan cevaplarsın, listen de gece boyunca yapılır. |

UOS yöneticiye proje kurallarını da öğretir. [Yazılı 28 durumda](evals/README.md#27-aralık-2026-sonucu) Sol, UOS ile **84 cevabın 80’inde**, UOS olmadan 72’sinde beklenen kararı verdi. UOS’un kendi yönergeleri de biraz kota harcar.

## Filmi izle

https://github.com/user-attachments/assets/f7f67a7c-6658-47b4-a35f-8ff25e0b0485

<sub>İngilizce seslendirme ve örnek veriler. [Türkçe altyazıyla izle](https://ahmedkececi.github.io/ultimate-orchestration-skills/?lang=tr#film).</sub>

10 ₺’lik kupa, 20 ₺’lik kitap ve 30 ₺’lik lamba toplam **60 ₺** tutuyor. Claude ödeme sayfasını yaparken kotası bitiyor. İşi devralan Codex kupayı atlayınca toplam **50 ₺** çıkıyor ve testin hatayı yakalıyor. Tek düzeltmeyle tutar **60 ₺** oluyor. Gemini kodu inceliyor, GitHub’a yükleyip yüklememeye sen karar veriyorsun.

## Hızlı kurulum

Python 3.9 veya üstü, en az bir commit’i olan bir Git projesi ve oturum açtığın bir uygulama yeterli. Terminal komutlarını proje klasöründe çalıştır (Windows’ta Git Bash kullan).

**Claude Code** · Sohbete yapıştır.
```text
/plugin install ultimate-orchestration-skills --marketplace ahmedkececi/ultimate-orchestration-skills
```
**Codex** · Terminalde çalıştır.
```sh
curl -fsSL https://raw.githubusercontent.com/ahmedkececi/ultimate-orchestration-skills/main/install.sh | sh -s -- --client codex
```
**Antigravity** · Terminalde çalıştır.
```sh
curl -fsSL https://raw.githubusercontent.com/ahmedkececi/ultimate-orchestration-skills/main/install.sh | sh -s -- --client antigravity
```

Önce [kurulum betiğini incele](install.sh). Betik son sürümün arşivini SHA-256 ile doğrular, becerileri kopyalar ve `uos` komutunu eklemeyi dener. `--no-hooks` eklemezsen işlemleri denetleyen ve sohbetini panele bağlayan [kancaları](examples/autonomous-and-hooks.md#türkçe) da kurar. Claude eklentisi kendi kancalarıyla gelir. **Codex’te bir kez `/hooks` yazıp UOS kancalarına izin ver.**

<details><summary>Diğer seçenekler ve Codex için npx</summary>

Node.js ve Skills CLI kullanıyorsan bu komutu çalıştır.
```sh
npx skills add ahmedkececi/ultimate-orchestration-skills --agent codex --copy \
  --skill uos-sol --skill uos-astra --skill uos-overnight \
  --skill uos-memory --skill uos-benchmarks --skill uos-update --skill uos-protect --skill uos-close --skill uos-panel --skill uos-awake
```

Eklenti ve Skills CLI dosyaları depodan alır. Claude Code’a doğrulanmış sürümü kurmak için Codex’in terminal komutunda `--client codex` yerine `--client claude` yaz. Betiğin ne yapacağını önceden görmek için `--dry-run` ekle. Geliştirme sürümünü kuran `--ref main` seçeneği sürüm doğrulamasını atlar.

[Uygulama kurulumu ve oturum açma](examples/workspace-and-faq.md#cli-kurulum-ve-oturum-açma-başvurusu) · [Yerel kopyayla kurulum](examples/start-remove-safety.md#türkçe)

</details>

## İlk çalıştırma

Projede yeni bir sohbet açıp uygulamana uygun mesajı gönder.

| Uygulama | Mesaj |
| --- | --- |
| Claude Code | `/uos-opus UOS’u ayarla. Hesapları, izin verilen dosyaları ve kontrolleri göster. Kaydetmeden önce onayımı bekle.` |
| Codex | `$uos-sol UOS’u ayarla. Hesapları, izin verilen dosyaları ve kontrolleri göster. Kaydetmeden önce onayımı bekle.` |
| Antigravity | `/uos-neon UOS’u ayarla. Hesapları, izin verilen dosyaları ve kontrolleri göster. Kaydetmeden önce onayımı bekle.` |

Oturumu kendin aç. Proje profilini onaylamadan önce özel dosyalarını işaretle. UOS onları kendiliğinden tanımaz. Eklenti veya `npx` ile kurduysan [komutu kullanıma hazırlamak](examples/live-panel.md#paneli-açma) için sohbette bir kez `/uos-panel` yaz (Codex’te `$uos-panel`).

**İlk kontrol** · Terminalde çalıştır.

```sh
uos why --role coding --unit-size m
```

Orta büyüklükte bir kodlama işini hangi modelin alabileceğini, izninin ve kotasının yeterli olup olmadığını ya da işin neden beklediğini görürsün.

**İlk iş** · Geçmeyen bir test seç ve sohbete yaz.

> Geçmeyen testi ve değiştireceğin dosyaları göster. Onay verirsem düzeltmeyi ayrı bir kopyada bir işçiye yaptır. Teste dokunma. İki test sonucunu ve değişen satırları göster.

Kimin hangi satırları değiştirdiğini ve testin artık geçip geçmediğini görürsün. API üzerinden çalışan işçiler ayrı kopya kullanamaz ve kod inceleyemez.

<a id="koordinatör-seçimi"></a>
<details><summary>Yönetici seçmek için beş yerleşik sohbet komutu</summary>

| Uygulama | Seçtiğin modele göre komut |
| --- | --- |
| Claude Code | Opus 5.6 için [`/uos-opus`](skills/uos-opus/SKILL.md) · Mythos veya Fable için [`/uos-fable`](skills/uos-fable/SKILL.md) |
| Codex | Sol 6.2 için [`$uos-sol`](skills/uos-sol/SKILL.md) · Astra 6.3 için [`$uos-astra`](skills/uos-astra/SKILL.md) |
| Antigravity | Gemini 4 Neon için [`/uos-neon`](skills/uos-neon/SKILL.md) |

Bir API hesabının yönetici olabilmesi için bilgisayarında [Yöneticiler](skills/uos-benchmarks/references/relay.md#devir-sırası) sayfasından hesabı ekle ve aç.

</details>

## Panel

[Paneli](examples/live-panel.md#canlı-panel) açmak için `uos` yaz. Sol üstteki proje adına basarak projeler arasında geçiş yapabilirsin.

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

1. **Seç.** Modeli sen seç ya da izinlere, puanlara ve kotaya göre UOS seçsin. Gerçek veya tahmini kullanım %90’a gelince UOS işi başka hesaba yönlendirir, %95’te o hesaba yeni iş vermez.
2. **Başlat.** UOS geri alma noktası oluşturur ve dosyalar değişmeden önce testini çalıştırır.
3. **Kontrol et.** UOS aynı testi yeniden çalıştırır. Test geçmezse işçiye bir düzeltme hakkı verebilir. Adından riski anlaşılmayan dosyalar için `--high-stakes` kullan.
4. **Karar ver.** İşi kabul et, reddet veya geri al. Geri alma Git’in yok saydığı dosyaları kapsamaz.

**Yönetici ne zaman sorar?** Varsayılan **Bana sor** ayarında karar vermeden ve commit etmeden önce sana sorar. **Benim yerime onayla** ile kararları kendisi verir ve commit eder. Uzak depoya göndermeden veya yayımlamadan önce izin ister. **Tam yetki** ile bunları da sekiz saat boyunca sormadan yapabilir. Bu yetki yalnızca uzak depoya bağlı mevcut dal için geçerlidir.

**Devir** · İşçi yarım kalan işi, yönetici ise devir notuyla birlikte projeyi devreder. Hemen devredebilir ya da otomatik devri açabilirsin. Sırayı sen belirle veya UOS kalan kotaya ve yenilenme saatine göre seçsin.

**Bilgisayar başında değilken** · Telefonunu Tailscale üzerinden eşleştir ve bilgisayarını açık tut. Gece `uos queue work --until 07:00` ile kuyruğu başlatırsan sabah yediden sonra yeni iş başlamaz.

[Başlatma, sürdürme, ayrı kopya ve geri alma](skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün) · [Birden çok işi planlama](skills/uos-benchmarks/references/planning.md) · [Devir ve telefon](skills/uos-benchmarks/references/relay.md#yönetici-devri-ve-telefon) · [Gece çalışması](skills/uos-overnight/SKILL.md)

## Günlük komutlar

| Proje klasöründe terminale yaz | Ne yaparsın? |
| --- | --- |
| `uos` · `uos t` | Paneli tarayıcıda veya terminalde açarsın |
| `uos todo` · `uos todo "Toplamları kontrol et"` | [Yapılacakları](skills/uos-benchmarks/references/todo.md#yapılacaklar) görür veya listeye iş eklersin |
| `uos run start --help` · `uos undo --unit AD` | [İş başlatmak](skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün) için gerekenleri görür veya adını verdiğin işi geri alırsın |
| `uos queue add --help` · `uos queue work` | Kuyruğa iş eklemek için gerekenleri görür veya kuyruğu başlatırsın |
| `uos relay on` | Yönetici devrini açarsın |
| `uos why` · `uos status` | Son seçimin nedenini öğrenir veya işleri listelersin |
| `uos doctor` · `uos review` | Kurulumu kontrol eder veya inceleme ayarını görürsün |

Sohbette `/uos-protect claude` ile Claude’u başkasının yapamayacağı işlere saklarsın. `/uos-close claude` ile yeni iş almasını durdurursun. Geri almak için sırasıyla `/uos-protect off claude` veya `/uos-close off claude` yaz. Codex’te `/` yerine `$` kullan.

**Oturum açmadan dene** · [Örnek bir model seçimini incele](examples/first-run.md#türkçe-kısa-başlangıç), [simülatörü](docs/index.html) indir veya deponun bir kopyasında `python3 -I -B skills/uos-benchmarks/scripts/web_panel.py --demo` çalıştır. Ctrl+C ile durdur.

## Sana göre mi?

Kotan sık sık bitiyorsa ya da kodu başka bir modelin de incelemesini istiyorsan UOS işine yarar. Küçük düzeltmelerde kurulum işin kendisinden uzun sürebilir.

## Güvenlik

Sağlayıcılar gönderdiğin işi görür. Mesajlara ve testlere gizli bilgi yazma. Panel bağlantını paylaşma. [Yerel kayıtları](examples/workspace-and-faq.md#çalışma-alanı-dosyaları) [Git’in dışında tut](examples/workspace-and-faq.md#gitignore-dosyana-eklenecek-satırlar). API üzerinden çalışan bir yönetici işçiden daha çok token harcayabilir. Kesin sınırı sağlayıcıda belirle. Kancalar bazı komutları kaçırabilir, uygulamanın izin denetimlerini açık tut. [Güvenlik politikası](SECURITY.md)

## Güncelleme

Claude Code’un eklenti yöneticisini kullan. Becerileri kopyaladıysan sohbette `/uos-update` yaz (Codex’te `$uos-update`). [Otomatik güncellemeyi yönetme ve yedekten dönme](examples/workspace-and-faq.md#güncelleme-ve-v3-geçişi)

## Kaldırma

İşleri durdur ve `.orchestration/` klasörünü yedekle. Eklentiyi kaldır. Becerileri kopyaladıysan UOS klasörlerini silmeden önce [kancaları çıkar](examples/autonomous-and-hooks.md#i̇stemciye-göre-etkinleştirme). [Kaldırma listesi](examples/start-remove-safety.md#3-uosu-kaldır)

## Lisans

[MIT](LICENSE) · [Sürüm notları](CHANGELOG.md) · [Katkıda bulun](CONTRIBUTING.md) · [English](README.md)
