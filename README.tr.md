# UOS
**Ultimate Orchestration Skills**

[**Simülasyonu dene**](https://ahmedkececi.github.io/ultimate-orchestration-skills/?lang=tr) · [Kurulum](#hızlı-kurulum) · [Komutlar](#günlük-komutlar) · [Neler denendi](#neler-ölçülüyor-neler-ölçülmüyor) · [English](README.md)

## Kotan biter, işin sürer.

UOS; **Claude Code, Codex ve Antigravity**’yi (Gemini) kendi hesaplarınla aynı projede çalıştırır. Birinin kotası bitince izin verdiğin bir başkası aynı dosyalardan devam eder. Testini UOS çalıştırır, varsayılan ayarda son sözü sen söylersin.

https://github.com/user-attachments/assets/f7f67a7c-6658-47b4-a35f-8ff25e0b0485

<sub>37 saniye, sesli. Konuşma İngilizce, [Türkçe altyazılısı sayfada](https://ahmedkececi.github.io/ultimate-orchestration-skills/?lang=tr#film). Veriler uydurma.</sub>

**Burada ne oluyor?** Claude yarım bir sayfayla duruyor. Codex bitiriyor. Codex yanlış bir toplamla “bitti” derse testin bunu yakalar ve Codex bir düzeltme hakkı alır. Simülasyonda bunu da görürsün. Ödeme sayfası gibi riskli kodu başka bir model ailesi inceler. Sonra UOS sana sorar.

<p><a href="https://ahmedkececi.github.io/ultimate-orchestration-skills/?lang=tr"><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="assets/handoff-tr-dark-phone.svg">
  <source media="(max-width: 600px)" srcset="assets/handoff-tr-light-phone.svg">
  <source media="(prefers-color-scheme: dark)" srcset="assets/handoff-tr-dark.svg">
  <img src="assets/handoff-tr-light.svg" width="1000" alt="Ödeme sayfası istiyorsun. Claude’un kotası işin yarısında bitiyor, toplam ve ödeme düğmesi eksik kalıyor. Codex aynı dosyalardan devam edip sayfayı bitiriyor. Testin 60 ₺ bekliyordu, 60 ₺ çıktı. Gemini kodu onayladı. GitHub’a yüklenip yüklenmeyeceğine sen karar veriyorsun.">
</picture></a></p>

Uygun başka bir model yoksa iş bekler. UOS kredi satın almaz. Resim ve [simülasyon](https://ahmedkececi.github.io/ultimate-orchestration-skills/?lang=tr) uydurma veri kullanır. Simülasyonda [dosyayı özel yapıp](https://ahmedkececi.github.io/ultimate-orchestration-skills/?lang=tr&case=private#lab) işin neden Claude’u beklediğini de görebilirsin.

## Hızlı kurulum
Python 3.9 veya üzeri, Git geçmişinde en az bir kayıt (commit) olan bir proje ve oturum açtığın bir araç yeterli. Tek hesapla başlayabilirsin. Devir için izin verdiğin ikinci bir model gerekir. Aşağıdaki komutlardan **birini** seç. Terminal komutlarını proje klasöründe çalıştır. Windows’ta Git Bash kullan.

**Claude Code** · Eklentiyi kurmak için sohbete yapıştır.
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

Çalıştırmadan önce [kurulum betiğini incele](install.sh). Betik, yayımlanan son sürümün arşivini SHA-256 ile doğrular, becerileri kopyalar ve `uos` komutunu eklemeyi dener. Bittiğinde **Done!** yazısını görürsün. UOS [kancalarını](examples/autonomous-and-hooks.md#türkçe) da projendeki araç ayarlarına ekler. Kancalar işlemleri denetler ve sohbetini panele bağlar. Diğer ayarların olduğu gibi kalır. Kanca istemiyorsan `--no-hooks` ekle. Claude eklentisi kendi kancalarıyla gelir.

<details><summary>Codex için npx ve diğer kurulum seçenekleri</summary>

Node.js ve Skills CLI kullanıyorsan Codex becerilerini şu komutla da kurabilirsin.
```sh
npx skills add ahmedkececi/ultimate-orchestration-skills --agent codex --copy \
  --skill uos-sol --skill uos-astra --skill uos-overnight \
  --skill uos-memory --skill uos-benchmarks --skill uos-update --skill uos-protect --skill uos-close --skill uos-panel --skill uos-awake
```

Eklenti ve Skills CLI dosyaları depodan alır. Claude Code’da doğrulanmış sürümü kurmak için Codex terminal komutunda `--client codex` yerine `--client claude` yaz. Önce nelerin kurulacağını görmek için sonuna `--dry-run` ekle. Geliştirme sürümünü seçen `--ref main` seçeneği arşiv doğrulamasını atlar.

[Araç kurulumu ve oturum açma](examples/workspace-and-faq.md#cli-kurulum-ve-oturum-açma-başvurusu) · [Yerel kopyayla tek mesajda kurulum](examples/start-remove-safety.md#türkçe)

</details>

## Projede ilk adım
Projende **yeni bir sohbet** aç. Kullandığın aracın satırını mesaj olarak gönder.

**Claude Code**
```text
/uos-opus Bu projede UOS ayarlarını yap. Profili kaydetmeden önce hesapları, erişim izni verilecek dosyaları ve kontrolleri bana göster. İşe başlamak için benden haber bekle.
```
**Codex**
```text
$uos-sol Bu projede UOS ayarlarını yap. Profili kaydetmeden önce hesapları, erişim izni verilecek dosyaları ve kontrolleri bana göster. İşe başlamak için benden haber bekle.
```
**Antigravity**
```text
/uos-neon Bu projede UOS ayarlarını yap. Profili kaydetmeden önce hesapları, erişim izni verilecek dosyaları ve kontrolleri bana göster. İşe başlamak için benden haber bekle.
```

Oturumu kullandığın araçta kendin aç. Yalnızca istediğin hesaplara ve dosyalara izin ver, özel dosyaları işaretle. UOS onları kendiliğinden tanımaz. Kuralların `.orchestration/project-profile.md` dosyasına, yerel kota bilgisi `.orchestration/provider-state.json` dosyasına kaydedilir.

**`uos` komutunu hazırla.** Eklenti veya `npx` ile kurduysan sohbette bir kez `/uos-panel` aç (Codex’te `$uos-panel`). Panel bağlantısını paylaşma. Panel sıradaki adımını gösterir, ayarlarındaki **Rehber** de başka neler yapabileceğini anlatır. Sonra `uos why --role coding --unit-size m` orta büyüklükte bir iş için hangi modelde yer olduğunu gösterir. Bir sorun varsa `uos doctor` çalıştır. Terminal `uos` komutunu bulamıyorsa sohbette [komutun bulunduğu klasörü kontrol etmesini](examples/live-panel.md#paneli-açma) iste.

**İlk işi ver.** Projende başarısız olan bir test seç. Aynı sohbette şöyle yazabilirsin.

> Geçmeyen testi ve değiştirmeyi planladığın dosyaları göster. Onayımı alınca düzeltmeyi UOS ile ayrı bir kopyada bir modele devret. Teste dokunma. Değişiklikleri projeye aktarmadan önce hangi satırların değiştiğini ve testin her iki sonucunu da göster. Kabul ve commit işini bana bırak.

**Ne göreceksin?**
1. Testinin işten önceki sonucu.
2. Seçilen model ve nedeni.
3. Değişen dosyalar.
4. Aynı testin işten sonraki sonucu, değişiklik riskliyse inceleme.
5. Kabul edip etmediğin sorusu. İstersen geri de alabilirsin.

### Koordinatör seçimi
<details><summary>Projeni yönetebilecek her model için bir sohbet komutu, toplam beş</summary>

Koordinatör, sohbetinde projeyi yöneten modeldir. Kullandığın araçta seçtiğin modele uygun komutu yaz. Hangi modellerden yardım isteyebileceğini proje profilinde görebilirsin.

| Araç | Sohbet komutu ve model |
| --- | --- |
| Claude Code | Claude Opus 5.6 için [`/uos-opus`](skills/uos-opus/SKILL.md) · Mythos veya Fable için [`/uos-fable`](skills/uos-fable/SKILL.md) |
| Codex | `gpt-6.2-sol` için [`$uos-sol`](skills/uos-sol/SKILL.md) · `gpt-6.3-astra` için [`$uos-astra`](skills/uos-astra/SKILL.md) |
| Antigravity | `gemini-4-neon` için [`/uos-neon`](skills/uos-neon/SKILL.md) |

</details>

## Sana göre mi?
- **Evet,** bu araçlardan birden fazlasını kullanıyorsan, sık sık kota sınırına geliyorsan ya da işi kabul etmeden önce bir testin ve ikinci bir modelin bakmasını istiyorsan.
- **Pek değil,** tek hesap sana yetiyorsa ve işlerin küçükse. UOS araya adımlar ekler, talimatları da biraz kota harcar.

## Nasıl çalışır?
1. **Seçim.** Çalışabilecek modelleri ve geçmesi gereken testi sen söylersin. UOS kurallarına, model puanlarına ve kotaya bakar. Mevcut ya da tahmini kullanım beş saatlik veya haftalık kotanın %90’ına ulaşınca başka bir model arar. %95’te o modele yeni iş vermez.
2. **Çalışma.** UOS bir geri alma noktası kaydeder ve test baştan geçiyorsa bunu söyler. Kota işin ortasında biterse izin verdiğin sıradaki model dosyaları ve son mesajı alır. Küçük ve net bir düzeltmeyi koordinatör kendisi yapabilir.
3. **Kontrol.** UOS testini işten önce ve sonra çalıştırır. İşten sonra geçmezse model bir düzeltme hakkı alabilir. Testin geçmesi yalnızca o testin baktığını kanıtlar. Oturum açma veya ödeme kodu gibi riskli değişiklikleri varsayılan ayarda başka bir model ailesi incelemek zorundadır. UOS bunları çoğunlukla dosya adından tanır, diğer riskli işleri `--high-stakes` ile sen işaretle. Sonradan dosya değişirse inceleme geçersiz olur.
4. **Karar.** Kabul eder, reddeder veya geri alırsın. Git’in yok saydığı dosyalar geri alınmaz.

**İki tür devir var.** *İşçi* tek bir işi yapar, yarım kalan dosyaları başka bir modele geçebilir. *Yönetici* senin sohbetindir. Devri açarsan sohbetinin kotası bitince başka bir yapay zekâ bütün projeyi devralabilir. *Bu, gerçekten biten bir kotayla henüz denenmedi.* “Şimdi devret” ile elle de yapabilirsin.

**Ne zaman sorar?** Varsayılan ayar “Bana sor”. “Benim yerime onayla” seçeneğinde yönetici commit’i kendisi yapar, uzak depoya göndermeden veya yayınlamadan önce sorar. “Tam yetki” sekiz saat boyunca bunlara da izin verir.

**Telefonundan.** Bir kez eşleştir, aynı panelde sohbet et ve soruları yanıtla. Bunun için Tailscale ve açık kalan bir bilgisayar gerekir. Telefon ve yönetici devri küçük bir arka plan programını açık tutar. Normal işler için gerekmez. *iPhone’da denendi, Android’de henüz denenmedi.*

**Sen uyurken.** `uos queue work` listendeki işleri sırayla yapar. Uzak depoya gönderme, yayınlama ve harcama seni bekler.

[Başlatma, sürdürme, ayrı kopya ve geri alma](skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün) · [Birden çok işi planlama](skills/uos-benchmarks/references/planning.md) · [Devir ve telefon](skills/uos-benchmarks/references/relay.md#yönetici-devri-ve-telefon) · [Gece çalışması](skills/uos-overnight/SKILL.md)

### Canlı izle
Projende `uos` yaz. Kalan kotayı, süren işleri ve seni bekleyen her şeyi görürsün.

[![Kurgusal verilerle UOS paneli. Dokuz hesaptan sekizinde yer var. Çubuklar Claude, Codex ve Gemini için beş saatlik ve haftalık kotayı gösteriyor.](docs/panel-web.tr.png)](examples/live-panel.md#canlı-panel)

## Günlük komutlar
Bu komutları **projenin terminalinde** çalıştır. Her işin (*unit*) bir adı, değiştirebileceği dosyalar ve bir kontrolü vardır.

| Ne yapmak istiyorsun? | Komut |
| --- | --- |
| Kotayı, işleri ve kontrolleri görmek | Tarayıcıda `uos` · terminalde `uos t` · [Panel kılavuzu](examples/live-panel.md#canlı-panel) |
| Açık görevleri görmek veya bir iş eklemek | `uos todo` · `uos todo "CSV dosyasının son satırını kontrol et"` · [Yapılacaklar](skills/uos-benchmarks/references/todo.md#yapılacaklar) |
| Bir işi baştan kontrol edilmiş sonuca götürmek | `uos run start` · [Örnekli kılavuz](skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün) |
| Bir işi geri almak | `uos undo --unit AD` |
| Listedeki işleri gece de sırayla yaptırmak | `uos queue add`, sonra `uos queue work` · sohbette [`/uos-overnight`](skills/uos-overnight/SKILL.md) |
| Sohbetimin kotası bitince başka bir yapay zekâ devam etsin | Panelde **Yöneticiler** veya `uos relay on` · [Telefonu da anlatan kılavuz](skills/uos-benchmarks/references/relay.md#yönetici-devri-ve-telefon) |
| Bir modelin neden seçildiğini veya her iş için sıradaki adımı görmek | `uos why` · `uos status` |
| Hiçbir şeyi değiştirmeden sorunları bulmak veya inceleme ayarına bakmak | `uos doctor` · `uos review` |

**Sohbette** `/uos-protect claude` yazarsan Claude’un kotası başka hesapların üstlenemediği işler için saklanır. `/uos-close claude` ise Claude’a yeni iş verilmesini tamamen durdurur. Ayarı geri almak için sırasıyla `/uos-protect off claude` veya `/uos-close off claude` kullan. **Codex’te** `/` yerine `$` yaz. Açık sohbetin ve başlamış işler devam edebilir.

**Oturum açmadan dene.** Bu deponun bir kopyasında `python3 -I -B skills/uos-benchmarks/scripts/web_panel.py --demo` komutu paneli örnek verilerle açar. <kbd>Ctrl</kbd>+<kbd>C</kbd> ile durdur ve terminaldeki bağlantıyı paylaşma. [Örnek dosyalarla model seçimini de deneyebilir](examples/first-run.md#türkçe-kısa-başlangıç) veya [simülatör dosyasını](docs/index.html) indirip tarayıcıda açabilirsin.

## Tüm özellikler
[**48 özelliğin tamamı, her biri kendi kılavuzuna bağlı**](docs/features.tr.md): model seçimi, işin yapılması, kotanın bitmesi veya senin uzakta olman, sonucun kanıtı, hesaplar ve paylaşım, diğer modeller ve maliyet, takip, hafıza ve güvenlik.

## Neler ölçülüyor, neler ölçülmüyor
| | Durum |
| --- | --- |
| İşten önce ve sonra test, bir düzeltme hakkı, geri alma, yarım dosyaların devri | macOS, Windows ve Linux’taki otomatik testler denetliyor |
| Gerçek yapay zekâ işleri | macOS’te yapıldı, Windows ve Linux’ta henüz denenmedi |
| Telefon uygulaması ve bildirimler | iPhone’da denendi, Android’de henüz denenmedi |
| Otomatik yönetici devri | Gerçekten biten bir kotayla henüz denenmedi |
| İkinci bir gerçek Claude veya Gemini hesabı, iki bilgisayar, bulut işleri, ücretli API hesabı | Henüz denenmedi |

**Kararlar.** Yazılı 28 durumda ve üçer yanıtta Sol, UOS ile **84 yanıtın 80’inde** beklenen kararı verdi, UOS olmadan 72’sinde. Astra UOS ile **81**, UOS olmadan 71 yanıtta beklenen kararı verdi. Kazanç, müşteri dosyasını kimin okuyabileceği gibi UOS’un kendi kurallarından geliyor. Diğer durumlarda kazanç yok. UOS böyle bir karara yaklaşık 19.000 girdi tokenı ekliyor. [Yöntem ve sınırlar](evals/README.md#27-aralık-2026-sonucu)

Üç eşit hesapla tek hesabın **3 katına** yakın kota kullanırsın, hesap ekledikçe artar. Bu bir tahmin: UOS yeni işi %90’da başka hesaba kaydırır, %95’te durdurur, yani 2,7 ile 2,85 kat. İşi hepsinin yapabildiği varsayılır.

## Güvenlik
- Onayladığın sağlayıcılar gönderdiğin işi görür. Görev metinlerine ve test komutlarına gizli bilgi yazma. [Yerel dosyalarını](examples/workspace-and-faq.md#çalışma-alanı-dosyaları) gizli tut ve Git’e ekleme. Bunlara görev talimatları, model çıktıları, günlükler, kontrol sonuçları, kota verileri ve kilit dosyaları da girer. [`.gitignore` dosyana eklenecek satırlar](examples/workspace-and-faq.md#gitignore-dosyana-eklenecek-satırlar)
- İşi yapan modelin uzak depoya kod göndermesi, yayın yapması, para harcaması ve canlı sistemleri değiştirmesi yasaktır. Onay istemlerini ve aracın dosya ve komut kısıtlamalarını açık tut. UOS [kancaları](examples/autonomous-and-hooks.md#türkçe) işlemleri sen çalışırken denetler. `orchestration_hook.py` yaygın komutları yakalar ama bazılarını kaçırabilir. [Güvenlik politikası](SECURITY.md)

## Güncelleme
Claude eklentisi için Claude Code’un eklenti yöneticisini kullan. Kopyalanan becerileri güncellemek için sohbette `/uos-update`, Codex’te `$uos-update` yaz. Önce değişiklikleri gösterir ve onayını ister. Oturum başlangıcında çalışan kanca veya oturum denetimi de açık iş kalmadığında imzalı güncellemeleri oturumlar arasında kurabilir. [Otomatik güncellemeyi kapatma ve yedekten dönme](examples/workspace-and-faq.md#güncelleme-ve-v3-geçişi).

## Kaldırma
Çalışan işleri durdur. Kuyrukta Ctrl+C’ye, `uos t` içinde `q` tuşuna bas. Panel sekmesini kapat. `.orchestration/` klasörünü yedekle. Eklentiyi Claude Code’dan kaldır. Dosyaları betikle veya `npx` ile kurduysan önce [kancaları çıkar](examples/autonomous-and-hooks.md#i̇stemciye-göre-etkinleştirme), sonra `.agents/skills/` veya `.claude/skills/` altında yalnızca kurduğun UOS klasörlerini kaldır. Başka projeler kullanıyorsa `uos` komutunu koru. Hesap dosyalarına dokunma. [Kaldırma listesi](examples/start-remove-safety.md#3-uosu-kaldır) eklentileri, paylaşılan dosyaları ve yedekleri de kapsar.

## Lisans
[Güncelleme](#güncelleme) · [Kaldırma](#kaldırma) · [MIT](LICENSE) · [Sürüm notları](CHANGELOG.md) · [Katkıda bulun](CONTRIBUTING.md) · [English](README.md)
