# Ultimate Orchestration Skills

[English](README.md) · **[İş devrini dene](https://ahmedkececi.github.io/ultimate-orchestration-skills/?lang=tr)** · [Kurulum](#hızlı-kurulum) · [İlk kullanım](#projede-ilk-adım) · [Komutlar](#günlük-komutlar) · [Güncelleme](#güncelleme) · [Kaldırma](#kaldırma) · [Güvenlik](#güvenlik) · [MIT](LICENSE)

**Hatayı düzeltirken kota mı bitti? Başka bir model aynı dosyaları devralıp işi tamamlayabilir.**

UOS ile **Claude Code, Codex veya Antigravity** sohbetinden iş dağıtabilirsin. Hangi modellerin çalışabileceğine ve hangi testin geçmesi gerektiğine sen karar verirsin. UOS kalan kotaya bakar, işi uygun modele verir ve testi hem değişiklikten önce hem de sonra çalıştırır.

[![Örnek CSV düzeltmesi. Opus’un kotası bitiyor. Sol, export.py dosyasındaki işi tamamlıyor. Neon değişikliği inceliyor. Kabul kararı sende.](assets/handoff.tr.svg)](https://ahmedkececi.github.io/ultimate-orchestration-skills/?lang=tr)

[**Demoyu başlat →**](https://ahmedkececi.github.io/ultimate-orchestration-skills/?lang=tr) Önce demoda Claude’un kotasını tüket, sonra [CSV dosyasını gizli olarak işaretle](https://ahmedkececi.github.io/ultimate-orchestration-skills/?lang=tr&case=private#lab). Dosyayı yalnızca Claude görebiliyorsa ve kotası yetmiyorsa iş bekler. İki örnek de tarayıcında kurgusal verilerle çalışır.

UOS, sohbet talimatlarından ve Python betiklerinden oluşur. Tek hesapla başlayabilirsin. İşi devretmek için koşulları karşılayan başka bir model gerekir. Varsayılan ayarlarda riskli değişiklikleri başka bir model ailesi inceler.

| Ne olursa | UOS ne yapar |
| --- | --- |
| **İşin ortasında kota biterse** | İzin verdiğin başka bir model yarım kalan dosyalarla devam eder. |
| **Değişiklik önemli bir şeyi bozabilecekse** | Geri dönüş noktası kaydeder. Sen kabul etmeden önce sonucu başka bir şirketin modeli inceler. |
| **Model “bitti” derse** | Kontrolünü düzenlemeden önce ve sonra kendisi çalıştırır. |
| **Haftalık kotan yanmak üzereyse** | Eşit derecede iyi modeller arasında önce onu kullanır. |
| **Sohbetinin kotası biterse** | Bunu açtıysan projenin tamamını başka bir yapay zekâ devralır. Onunla panelden, telefonundan da konuşabilirsin. |
| **Uyumak istersen** | `uos queue work` listendeki işleri sırayla yapar. Push, yayımlama ve harcama seni bekler. |

Vekil sunucu veya ek paket yoktur. Yalnızca başka koordinatöre devri açarsan veya telefon eşlersen arka planda küçük bir program çalışır. UOS, zaten oturum açtığın araçları kullanır.

## Nasıl çalışır?

1. **Seçim.** UOS proje kurallarına, model puanlarına ve kalan kotaya bakar. Mevcut ya da tahmini kullanım beş saatlik veya haftalık kotanın %90’ına ulaşınca UOS başka bir seçenek arar. %95’te o seçeneğe yeni iş vermez.
2. **Çalışma.** UOS bir geri dönüş noktası kaydeder. Çalıştırdığı testlerden hangilerinin baştan geçtiğini belirtir. Modelin kotası işin ortasında biterse sıradaki uygun model dosyaları ve son mesajı devralır. Değişiklikten sonra test geçmezse işi yapan modele bir düzeltme hakkı tanıyabilir.
3. **İnceleme.** Varsayılan ayarlarda oturum açma kodu gibi riskli değişiklikleri başka bir model ailesi inceler. Yalnızca istenen iş mi yapıldı? Düzeltme işe yarıyor mu? Dosya değişirse yeniden inceleme gerekir.
4. **Karar.** Varsayılan ayarlarda iş, kabul edilene kadar açık kalır. Değişiklikleri inceleyebilir, yarım kalan işi sürdürebilir veya yapılanları geri alabilirsin. Git’in yok saydığı dosyalar geri alma kapsamı dışındadır.

[Başlatma, sürdürme, ayrı kopya ve geri alma](skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün) · [Birden çok işi planlama](skills/uos-benchmarks/references/planning.md) · [Gece çalışması](skills/uos-overnight/SKILL.md)

### Canlı izle

Projende `uos` yaz. Kota, süren işler ve seni bekleyen her şey tek sayfada görünür.

[![Kurgusal verilerle UOS paneli. Dokuz hesaptan sekizinde yer var. Çubuklar Claude, Codex ve Gemini için beş saatlik ve haftalık kotayı gösteriyor.](docs/panel-web.tr.png)](examples/live-panel.md#canlı-panel)

## Hızlı kurulum

Git geçmişinde en az bir kayıt (commit) olan bir proje aç. Python 3.9 veya üzeri ve oturum açtığın bir araç yeterli. Aşağıdaki komutlardan **birini** seç. Terminal komutlarını proje klasöründe çalıştır. Windows’ta Git Bash kullan.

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

Çalıştırmadan önce [kurulum betiğini incele](install.sh). Betik, yayımlanan son sürümün arşivini SHA-256 ile doğrular, becerileri kopyalar ve `uos` komutunu eklemeyi dener. Bittiğinde **Done!** yazısını görürsün.

<details>
<summary>Codex için npx ve diğer kurulum seçenekleri</summary>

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

Projende **yeni bir sohbet** aç. Kullandığın araca uygun mesajı gönder.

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

Oturumu kullandığın araçta kendin aç. Yalnızca istediğin hesaplara ve dosyalara izin ver. Projenin kuralları `.orchestration/project-profile.md` dosyasına, yerel kota bilgileri de `.orchestration/provider-state.json` dosyasına kaydedilir.

**İş başlamadan model seçimini gör.** `uos why --role coding --unit-size m`, orta büyüklükte bir kodlama işi için hangi modelde yer olduğunu gösterir. Eklenti veya `npx` ile kurduysan `uos` komutu için sohbette bir kez `/uos-panel` aç (Codex’te `$uos-panel`). Panel bağlantısını paylaşma. Bir sorun varsa `uos doctor` çalıştır. Terminal `uos` komutunu bulamıyorsa sohbette [komutun bulunduğu klasörü kontrol etmesini](examples/live-panel.md#paneli-açma) iste.

**İlk işi ver.** Projende başarısız olan bir test seç. Aynı sohbette şöyle yazabilirsin.

> Geçmeyen testi ve değiştirmeyi planladığın dosyaları göster. Onayımı alınca düzeltmeyi UOS ile ayrı bir kopyada bir modele devret. Teste dokunma. Değişiklikleri projeye aktarmadan önce hangi satırların değiştiğini ve testin her iki sonucunu da göster. Kabul ve commit işini bana bırak.

### Koordinatör seçimi

İşi yöneten model, sohbette kullandığın modeldir. Seçtiğin modele uygun komutu kullan. Hangi modellerden yardım isteyebileceğini proje profilinde görebilirsin.

| Araç | Sohbet komutu ve model |
| --- | --- |
| Claude Code | Claude Opus 5.6 için [`/uos-opus`](skills/uos-opus/SKILL.md) · Mythos veya Fable için [`/uos-fable`](skills/uos-fable/SKILL.md) |
| Codex | `gpt-6.2-sol` için [`$uos-sol`](skills/uos-sol/SKILL.md) · `gpt-6.3-astra` için [`$uos-astra`](skills/uos-astra/SKILL.md) |
| Antigravity | `gemini-4-neon` için [`/uos-neon`](skills/uos-neon/SKILL.md) |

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

<details>
<summary>47 özelliğin listesi, kısa açıklama ve kılavuz bağlantısıyla</summary>

| Özellik | Ne yapar? |
| --- | --- |
| **Model seçimi** | |
| [Her işten önce kota kontrolü](skills/uos-benchmarks/references/quota-routing.md) | UOS beş saatlik ve haftalık kotanı okur. %90’da yeni iş başka modele gider, %95’te o modelde yeni iş başlamaz. Tahminler, biten işlerinle iyileşir. |
| [Sonuçlara göre seçim](skills/uos-benchmarks/references/quota-routing.md) | İşi hangi modelin alacağını yayımlanmış test puanları ve kalan kota belirler. Yeterli kayıt birikince, projende sürekli başarısız olan model geriye düşer. |
| [Seçimin nedeni](skills/uos-benchmarks/references/quota-routing.md) | `uos why AD` bir işin puanını, kalan kotayı ve en çok üç alternatifi gösterir. `--role` ve `--unit-size` ile, işe başlamadan bir modelde yer olup olmadığını söyler. |
| [Kolay ve riskli işler](skills/uos-benchmarks/references/quota-routing.md) | `--difficulty easy` yeterince iyi bir modeli kabul eder. Yalnızca net ve hassas olmayan işlerde kullan. `--high-stakes` bağımsız incelemeyi şart koşar. İş yalnızca `decision.can_start` doğruysa başlar. |
| [Süresi dolan kotaya öncelik](skills/uos-benchmarks/references/quota-routing.md) | Eşit derecede iyi modeller arasında, haftalık kotası 48 saat içinde yenilenecek olan öne geçer. Bunun için yeterli kotasının kalmış olması gerekir. |
| [Aboneliği koruma veya kapatma](skills/uos-protect/SKILL.md) | `/uos-protect` bir aboneliği başkasının yapamayacağı işlere saklar. `/uos-close` ona yeni iş verilmesini durdurur. `5h` eklersen beş saat sonra kendiliğinden biter. |
| [Modeli kendin seçme](skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün) | `--candidate MODEL:EFFORT` ile modeli ve çaba düzeyini sen belirlersin. `--or-other` eklemezsen UOS onu değiştirmez. |
| [Başarı kaydı](skills/uos-benchmarks/references/quota-routing.md#scores-and-outcomes) | `outcomes.py report` her modelin ilk tesliminin bu projede ne sıklıkla kabul edildiğini, olağan süre ve kotayla birlikte gösterir. |
| [Birden çok iş için plan](skills/uos-benchmarks/references/planning.md) | `uos plan` (`plan.py`) en çok on iki işi sıralar, hangilerinin kotaya şimdi sığdığını ve hangilerinin dosya listelerinin çakıştığını söyler. |
| **İşin yapılması** | |
| [Bir işi baştan sona yürütme](skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün) | `uos run start` görev metnini kontrol eder, model seçer, işi başlatır, kontrollerini çalıştırır ve bir düzeltme hakkı verir. `--dry-run` işe başlamadan modeli gösterir. |
| [Devretmeden küçük düzeltme](skills/uos-opus/SKILL.md#the-manager-rule) | Koordinatör, kontrolle kanıtlanabilen küçük ve net bir düzeltmeyi kendisi yapabilir. Güvenlik, canlı veri ve benzeri işler yine başka bir modele gider. |
| [Kendi başlattığın işler](skills/uos-benchmarks/references/unit-workflow.md) | `unit.py start` onlar için kota ve dosya ayırır. `unit.py finish` sonucu kontrol eder ve kabul, ret veya iptal kararını kaydeder. |
| [Yarım işin devri](skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün) | Kota, oturum veya süre biterse izin verdiğin başka bir model aynı dosyalarla devam eder, en çok iki kez. |
| [Hatalardan toparlanma](skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün) | Ağ ve sunucu hatalarında yeniden dener. On dakika ses vermeyen Claude ve Codex çalışanını durdurup işi devreder. `uos run resume` çökmeden sonra kaldığı yerden sürdürür. |
| [Geri alma ve yineleme](skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün) | `uos undo --unit AD` işin dosyalarını önceki haline döndürür. `--redo` bunu geri çevirir. Kontrollerden sonra dosyaları değiştirdiysen durur. Git’in yok saydığı dosyaları kapsamaz. |
| [Ayrı kopyalar](skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün) | `--copy` ile dosyaların `uos run land` diyene kadar değişmez. `uos run combine` birkaç kopyayı birleştirir, verdiğin kontrolleri çalıştırır ve çakışmaları söyler. |
| [Kuyruk ve gece çalışması](skills/uos-overnight/SKILL.md) | `uos queue work` listendeki işleri sırayla, aynı anda en çok dört tane yapar ve verdiğin saatten sonra yeni iş başlatmaz. Bir iş başka bir işi bekleyebilir. `/uos-overnight` sana kalan kararları sabaha bırakır. |
| [Tek yapılacaklar listesi](skills/uos-benchmarks/references/todo.md#yapılacaklar) | `uos todo` ve iki panel, projenin tek Markdown dosyasındaki görevleri gösterir, ekler, bitirir veya koordinatöre iletir. |
| [Bulutta çalışma](skills/uos-benchmarks/references/cloud-units.md#türkçe) | `cloud_unit.py` bir işi sağlayıcının bulutuna verir. Claude ve Antigravity’de bir komutu kendin çalıştırırsın. Değişiklik yama olarak gelir ve bilgisayarında sınanır. *Gerçek bir bulut göreviyle henüz denenmedi.* |
| **Kotan bitince veya başında değilken** | |
| [Sıradaki koordinatör](skills/uos-benchmarks/references/relay.md#yönetici-devri-ve-telefon) | Panelden açarsın. Sohbetinin kotası bitince belirlediğin sıradaki başka bir yapay zekâ devir notuyla yönetimi alır, iş başlatır, kontrol eder ve devam eder. “Şimdi devret” bunu hemen yapar. *Gerçekten biten bir kotayla henüz denenmedi.* |
| [Yeni koordinatörle sohbet](skills/uos-benchmarks/references/relay.md#yönetici-devri-ve-telefon) | Sohbet sekmesi ne yaptığını gösterir ve yazdıklarını ona iletir. Kendi Claude Code, Codex veya Antigravity sohbetin de burada sürer: Ona yazabilir, gönderdiğini düzenleyebilir, izin isteyen adıma onay verebilirsin. Projeyi istediğin an geri alabilirsin. |
| [Ne zaman soracağını sen seçersin](skills/uos-benchmarks/references/relay.md#yönetici-devri-ve-telefon) | “Bana sor”, “Benim yerime onayla” veya “Tam yetki” seç. İkincisinde kendisi karar verir ve commit eder, yalnızca yükleme ve yayından önce sorar. Üçüncüsünde sekiz saat boyunca bunları da kendisi yapar. |
| [Telefonunda UOS](skills/uos-benchmarks/references/relay.md#telefon) | Panel, telefonunda bildirim gönderen bir uygulama olur. QR koduyla bir kez eşlersin. Tailscale üzerinden çalıştığı için internete açık bir şey yoktur. *iPhone’da denendi, Android’de henüz denenmedi.* Yöneticine çıktığını söylersen veya [`/uos-awake`](skills/uos-awake/SKILL.md) yazarsan bilgisayar 12 saat uyanık kalır. |
| **Sonucun kanıtlanması** | |
| [Öncesi ve sonrası kontrol](skills/uos-benchmarks/references/unit-workflow.md) | Kontrollerini UOS kendisi çalıştırır. İşten önce de geçen kontrolü, zayıflatılmış testin bilinen işaretlerini ve güncelliğini yitiren sonucu söyler. |
| [Yalnızca anlaşılan dosyalar](skills/uos-benchmarks/references/unit-workflow.md) | Her iş değiştireceği dosyaları bildirir. Bunların dışındaki bir değişiklik kabulü engeller, iki iş aynı dosyayı alamaz. |
| [Bağımsız inceleme](skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün) | Riskli diye işaretlediğin veya dosya ya da klasör adında login, payment, migration gibi kelimeler geçen işin kabulü için başka bir aileden modelin olumlu incelemesi gerekir. `uos review off` bu kuralı projede kapatır. |
| [Tekrarlanan hataya sınır](skills/uos-opus/references/delegation-and-verification.md) | Birkaç kez reddedilen iş, hangi model denemiş olursa olsun sen karar verene kadar bekletilir. |
| [Proje kontrol tarifi](skills/uos-benchmarks/scripts/recipe.py) | `recipe.py draft` projenin nasıl başlatılacağını, kullanılacağını, bir değişikliğin nasıl kanıtlanacağını ve sonunda nasıl temizlik yapılacağını önerir. İnceleyen model kısa bir bölümünü alır. |
| **Hesaplar ve paylaşım** | |
| [Birden çok hesap](skills/uos-benchmarks/references/accounts.md) | UOS oturumlarını bulur, kotalarını ayrı tutar ve biri dolunca listendeki başka bir hesaba geçer. Elle de değiştirebilirsin. *Claude ve Gemini’de geçiş ikinci bir gerçek hesapla henüz denenmedi.* |
| [Birden çok proje ve bilgisayar](skills/uos-benchmarks/references/shared-work.md#bir-abonelik-birden-fazla-bilgisayar) | Açtığında `shared_quota.py` diğer projelerinin ve bilgisayarlarının ayırdığı kotayı da hesaba katar. *İki gerçek bilgisayarla henüz denenmedi.* |
| [Ekip çalışması](skills/uos-benchmarks/references/shared-work.md#bir-proje-birden-fazla-kişi) | `team_work.py` eşitlenen bir klasör üzerinden kimin hangi dosyalarda çalıştığını gösterir ve o dosyalara yeni iş açılmasını reddeder. Geç eşitleme birini kaçırabilir. *İki gerçek bilgisayarla henüz denenmedi.* |
| **Başka modeller ve maliyet** | |
| [Kendi API modellerin](skills/uos-benchmarks/references/connect-ai.md#model-bağlama) | `connect_ai.py` DeepSeek gibi veya bilgisayarındaki bir modeli uyumlu bir API ile, küçük bir denemeden sonra bağlar. Anahtar ortam değişkeninde kalır. `uos rename` bağlantıya ad verir. *Gerçek bir sağlayıcı hesabıyla henüz denenmedi.* |
| [API bütçesi](skills/uos-benchmarks/references/connect-ai.md#model-bağlama) | Bir bağlantının aylık veya toplam, dolar ya da token bütçesi olabilir. Birkaç proje aynı bütçeyi paylaşabilir. `uos budget` bütçeyi gösterir ve değiştirir. %95’te yeni iş başlamaz. Çalışan bir iş sınırı yine de aşabilir. |
| [Yeni modeller ve puanlar](skills/uos-benchmarks/references/collection.md) | `/uos-benchmarks` yeni modelleri, puanlarını ve API fiyatlarını arar, kendi ölçümlerini de içe aktarır. `refresh.py --preview` etkisini önceden gösterir. `/uos-add-provider` yeni sağlayıcı ekler. |
| [Kullanımının karşılığı](examples/live-panel.md#harcama) | Harcama sekmesi ve `spend.py`, bilgisayarındaki token kullanımının API ile kaça mal olacağını gösterir. Gemini kısmı tahmindir. |
| [UOS’lu ve UOS’suz karşılaştırma](evals/README.md) | `evals/run.py` ve `evals/grade.py` bir modelin UOS’lu ve UOS’suz kararlarını veya iki modeli, süre ve tokenla birlikte karşılaştırır. Kotanı kullanır. |
| **İzleme** | |
| [Canlı panel](examples/live-panel.md#canlı-panel) | `uos` tarayıcıda, `uos t` (`panel.py`) terminalde açar. Kotayı, hesapları, her işin kontrollerini ve maliyetini, kotanın bu hızla ne kadar yeteceğini ve kapalıyken olanları gösterir. Tarayıcıda işleri pano olarak da görebilirsin. |
| [Bildirimler](examples/live-panel.md#terminal-paneli) | Terminal paneli bilgisayarında bildirim gösterebilir. Başta kapalıdır. |
| [Sağlık kontrolü](skills/uos-benchmarks/references/scheduled-check.md#haftalık-sağlık-denetimi) | `uos doctor` kurulum sorunlarını ve çözüm adımını bulur. `session_audit.py` gözetimsiz çalışma öncesi hazırlığı, bağlam boyutunu, Git’e girmiş yerel dosyaları ve eski kota ayırmalarını denetler. Haftalık da çalışabilir. |
| **Hafıza ve güvenlik** | |
| [Hafıza incelemesi](skills/uos-memory/SKILL.md) | UOS; Claude Code, Codex ve Antigravity sohbetlerindeki düzeltme ve kararları proje notlarına aktarmayı önerir, unutulan işleri ve eskimiş kuralları bulur. Bir “ok” ile Claude kotanda başlar. `uos memory undo` geri alır, `uos memory auto off` önerileri kapatır. |
| [Yeni sohbette devam](examples/autonomous-and-hooks.md#türkçe) | Bir devir dosyası işin durumunu saklar, bir kilit aynı anda tek koordinatöre izin verir. Uzun sohbetlerde kanca yeni sohbet önerir. |
| [Kararlar ve kaynaklar](skills/uos-close/references/records.md) | Bir proje kararını veya yararlı bir bağlantıyı kaydetmesini sohbette iste. Yalnızca gerektiğinde okunur. |
| [İşlem kontrolleri](examples/autonomous-and-hooks.md#türkçe) | `orchestration_hook.py` yaygın riskli komutlardan önce sorar ve bilinen anahtar dosyalarını kapalı tutar. Kendi kurallarını `.orchestration/action-gate.json` dosyasına ekleyebilirsin. Bazı komutları kaçırabilir. |
| [Hatırlatmalar](examples/autonomous-and-hooks.md#türkçe) | Kanca, bitmiş ama kapatılmamış işleri koordinatöre hatırlatır. İki isteğe bağlı kontrol daha var: kaydedilmemiş düzeltmeler ve yalnızca kayıtları değiştiren commit’lere sınır. |
| [Özel veriye sınır](skills/uos-opus/references/cli-lanes-and-ledger.md) | Kısıtlı diye işaretlediğin iş yalnızca proje profilinin buna izin verdiği modellere gider. UOS özel dosyaları kendiliğinden tanımaz. |
| [Kısaltılmış komut çıktısı](skills/uos-benchmarks/references/long-output.md#uzun-bash-çıktısı-isteğe-bağlı) | Claude Code için bir deneme özelliği çok uzun Bash çıktısını kısaltır, bilinen gizli bilgileri maskeleyip bir kopyasını bilgisayarında tutar. Başta kapalıdır. `json_query.py` büyük bir JSON dosyasının yalnızca gereken kısmını okur. |
| [İmzalı güncelleme](examples/workspace-and-faq.md#güncelleme-ve-v3-geçişi) | Kopyalanan becerilerde yeni sürümler, açık iş yokken oturumlar arasında kurulur. Açılış kontrolü başarısız olursa eski sürüm döner. `.orchestration/skill-local/` içindeki kendi notların olduğu gibi kalır. |

</details>

## Neler ölçülüyor, neler ölçülmüyor

**Kararlar.** Yazılı 28 durumda ve üçer yanıtta Sol, UOS ile **84 yanıtın 80’inde** beklenen kararı verdi, UOS olmadan 72’sinde. Astra UOS ile **81**, UOS olmadan 71 yanıtta beklenen kararı verdi. Kazanç, müşteri dosyasını kimin okuyabileceği gibi UOS’un kendi kurallarından geliyor. Diğer durumlarda kazanç yok. UOS böyle bir karara yaklaşık 19.000 girdi tokenı ekliyor. [Yöntem ve sınırlar](evals/README.md#27-aralık-2026-sonucu)

**Daha uzun çalışma (tahmin).** Eşit büyüklükte üç abonelik, tek aboneliğin beş saatlik kotasının en çok **2,7 katını** verir. Hesap: 3 abonelik × UOS’un başka hesaba geçtiği %90 sınırı. Üçünün de işi yapabildiği varsayılır.

**Başlangıç skill dosyası** tek başına okunursa beş koordinatörde ilk yüklenen metnin boyutu **%87,3–88,0 azalır**. 2026-12-30 tarihinde her `SKILL.md` dosyasının UTF-8 bayt sayısı, aynı dosya ile `references/*.md` dosyalarının toplamıyla karşılaştırıldı. [Ölçümü tekrarla](tests/test_matrix.py).

Bu bir dosya boyutu ölçümü. Token kullanımı sohbette okunanlara, abonelik kotası ise plana ve modele bağlıdır. Demodaki kota rakamları örnek başlangıç tahminleridir.

[Model puanları](skills/uos-benchmarks/references/model-measurements.md#historical-routing-reference)

## Güvenlik

- Gönderdiğin işi onayladığın sağlayıcılar görür. Görev metinlerine ve test komutlarına gizli bilgi yazma. Çalışma günlüklerini, kontrol kayıtlarını, hesapların kota verilerini ve kilit dosyalarını gizli tut. [`.gitignore` dosyana eklenecek satırlar](examples/workspace-and-faq.md#gitignore-dosyana-eklenecek-satırlar)
- İşi yapan modelin uzak depoya kod göndermesi, yayın yapması, para harcaması ve canlı sistemleri değiştirmesi yasaktır. Onay istemlerini ve aracın dosya ve komut kısıtlamalarını açık tut. Claude eklentisi işlem sırasında devreye giren [kontrollerle](examples/autonomous-and-hooks.md#türkçe) gelir. Kurulum betiği bunları kapalı bırakır. `orchestration_hook.py` yaygın komutları yakalar ama bazılarını kaçırabilir. [Güvenlik politikası](SECURITY.md)

## Güncelleme

Claude eklentisi için Claude Code’un eklenti yöneticisini kullan. Kopyalanan becerileri güncellemek için sohbette `/uos-update`, Codex’te `$uos-update` yaz. Önce değişiklikleri gösterir ve onayını ister. Oturum başlangıcında çalışan kanca veya oturum denetimi de açık iş kalmadığında imzalı güncellemeleri oturumlar arasında kurabilir. [Otomatik güncellemeyi kapatma ve yedekten dönme](examples/workspace-and-faq.md#güncelleme-ve-v3-geçişi).

## Kaldırma

Çalışan işleri durdur. Kuyrukta Ctrl+C’ye, `uos t` içinde `q` tuşuna bas. Panel sekmesini kapat. `.orchestration/` klasörünü yedekle. Eklentiyi Claude Code’dan kaldır. Dosyaları betikle veya `npx` ile kurduysan `.agents/skills/` veya `.claude/skills/` altında yalnızca kurduğun UOS klasörlerini kaldır. Yalnızca UOS’a ait kanca kayıtlarını sil. Başka projeler kullanıyorsa `uos` komutunu koru. Hesap dosyalarına dokunma. [Kaldırma listesi](examples/start-remove-safety.md#3-uosu-kaldır) eklentileri, paylaşılan dosyaları ve yedekleri de kapsar.

## Lisans

[MIT](LICENSE) · [Sürüm notları](CHANGELOG.md) · [Katkıda bulun](CONTRIBUTING.md) · [English](README.md)
