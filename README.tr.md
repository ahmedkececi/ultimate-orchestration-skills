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
| **Uyumak istersen** | `uos queue work` listendeki işleri sırayla yapar. Push, yayımlama ve harcama seni bekler. |

Sürekli çalışan bir servis, vekil sunucu veya ek paket yoktur. UOS, zaten oturum açtığın araçları kullanır.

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
  --skill uos-memory --skill uos-benchmarks --skill uos-update --skill uos-protect --skill uos-close --skill uos-panel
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
| Bir modelin neden seçildiğini sormak | `uos why` |
| Her iş için sıradaki adımı görmek | `uos status` |
| Bağımsız inceleme ayarına bakmak | `uos review` |
| Ayarları değiştirmeden sorunları bulmak | `uos doctor` |

**Sohbette** `/uos-protect claude` yazarsan Claude’un kotası başka hesapların üstlenemediği işler için saklanır. `/uos-close claude` ise Claude’a yeni iş verilmesini tamamen durdurur. Ayarı geri almak için sırasıyla `/uos-protect off claude` veya `/uos-close off claude` kullan. **Codex’te** `/` yerine `$` yaz. Açık sohbetin ve başlamış işler devam edebilir.

<details>
<summary>Oturum açmadan dene</summary>

Bu deponun bir kopyası elindeyse ana klasöründe şu komutla yerel paneli örnek verilerle aç. Durdurmak için <kbd>Ctrl</kbd>+<kbd>C</kbd> kullan. Terminaldeki bağlantıyı paylaşma. İçinde erişim anahtarı var.

```sh
python3 -I -B skills/uos-benchmarks/scripts/web_panel.py --demo
```

[Örnek dosyalarla model seçimini dene](examples/first-run.md#türkçe-kısa-başlangıç) · [Simülatör dosyasını](docs/index.html) indirip tarayıcıda açabilirsin.

</details>

<details>
<summary>Betiklerle çalışanlar ve büyük projeler için</summary>

- [`unit.py`](skills/uos-benchmarks/references/unit-workflow.md) kendin başlatacağın bir iş için dosyaları ve kotayı ayırır. [`plan.py`](skills/uos-benchmarks/references/planning.md) kota ayırmadan hangi işlerin hangi sırayla yapılabileceğini gösterir. [`panel.py`](examples/live-panel.md#terminal-paneli) ilerlemeyi gösterir.
- [`shared_quota.py`](skills/uos-benchmarks/references/shared-work.md#ortak-çalışma) diğer projelerin ayırdığı kotayı da hesaba katar. [`session_audit.py`](examples/autonomous-and-hooks.md#türkçe) gözetimsiz çalışma öncesi hazırlıkları denetler.
- [Model seçiciyi](skills/uos-benchmarks/references/quota-routing.md#read-the-decision) kullanırken yalnızca `decision.can_start` değeri doğruysa (`true`) işe başla. `--difficulty easy` yalnızca açıkça tanımlanmış, kolayca doğrulanabilen, hassas olmayan işler içindir. Kimlik doğrulama, güvenlik, canlı veri, veri taşıma veya kısıtlı kararlar için kullanma. Hatanın bedeli ağır olacaksa `--high-stakes` kullan.
- [Model verilerini içe aktarmadan](skills/uos-benchmarks/references/collection.md) önce `refresh.py --preview` seçeneğiyle etkisini gör. [Projedeki sonuçlar](skills/uos-benchmarks/references/quota-routing.md#scores-and-outcomes) sonraki seçimleri etkileyebilir.

</details>

## Neler ölçülüyor, neler ölçülmüyor

**Kararlar.** Yazılı 28 durumda ve üçer yanıtta Sol, UOS ile **84 yanıtın 80’inde** beklenen kararı verdi, UOS olmadan 72’sinde. Astra UOS ile **81**, UOS olmadan 71 yanıtta beklenen kararı verdi. Kazanç, müşteri dosyasını kimin okuyabileceği gibi UOS’un kendi kurallarından geliyor. Diğer durumlarda kazanç yok. UOS böyle bir karara yaklaşık 19.000 girdi tokenı ekliyor. [Yöntem ve sınırlar](evals/README.md#27-aralık-2026-sonucu)

**Daha uzun çalışma (tahmin).** Eşit büyüklükte üç abonelik, tek aboneliğin beş saatlik kotasının en çok **2,7 katını** verir. Hesap: 3 abonelik × UOS’un başka hesaba geçtiği %90 sınırı. Üçünün de işi yapabildiği varsayılır.

**Başlangıç skill dosyası** tek başına okunursa beş koordinatörde ilk yüklenen metnin boyutu **%87,2–87,9 azalır**. 2026-12-28 tarihinde her `SKILL.md` dosyasının UTF-8 bayt sayısı, aynı dosya ile `references/*.md` dosyalarının toplamıyla karşılaştırıldı. [Ölçümü tekrarla](tests/test_matrix.py).

Bu bir dosya boyutu ölçümü. Token kullanımı sohbette okunanlara, abonelik kotası ise plana ve modele bağlıdır. Demodaki kota rakamları örnek başlangıç tahminleridir.

[Model puanları](skills/uos-benchmarks/references/model-measurements.md#historical-routing-reference)

## Güvenlik

- Gönderdiğin işi onayladığın sağlayıcılar görür. Görev metinlerine ve test komutlarına gizli bilgi yazma. Çalışma günlüklerini, kontrol kayıtlarını, hesapların kota verilerini ve kilit dosyalarını gizli tut. [Git’in yok sayacağı dosyalar](examples/workspace-and-faq.md#çalışma-alanı-dosyaları) listesine görev metinleri ve model çıktılarının bulunduğu `.orchestration/runs/` klasörünü de ekle.
- İşi yapan modelin uzak depoya kod göndermesi, yayın yapması, para harcaması ve canlı sistemleri değiştirmesi yasaktır. Onay istemlerini ve aracın dosya ve komut kısıtlamalarını açık tut. Claude eklentisi işlem sırasında devreye giren [kontrollerle](examples/autonomous-and-hooks.md#türkçe) gelir. Kurulum betiği bunları kapalı bırakır. `orchestration_hook.py` yaygın komutları yakalar ama bazılarını kaçırabilir. [Güvenlik politikası](SECURITY.md)

<details>
<summary><code>.gitignore</code> dosyana eklenecek satırlar</summary>

Bu dosyalar tek bir bilgisayara aittir. `.orchestration/` içindeki diğer dosyaları commit edebilirsin. Son iki satır isteğe bağlıdır.

```gitignore
.orchestration/provider-state.json
.orchestration/units.jsonl
.orchestration/cloud-units.json
.orchestration/receipts/
.orchestration/runs/
.orchestration/work-queue.json
.orchestration/manager-lock.json
.orchestration/.*.lock
.orchestration/manager-claims/
.orchestration/update-check.json
.orchestration/session-stamp.json
.orchestration/pool-limits.json
.orchestration/closing-times.json
.orchestration/team-work.json
.orchestration/ai-connections.json
.orchestration/ai-spend.json
.orchestration/scheduled-check.json
.orchestration/correction-signal.json
.orchestration/stop-reminders/
.orchestration/autonomous-*.md
.orchestration/pending-backups/
.orchestration/memory-audit/
.orchestration/codex-pool.json
.orchestration/accounts.json
```

</details>

## Güncelleme

Claude eklentisi için Claude Code’un eklenti yöneticisini kullan. Kopyalanan becerileri güncellemek için sohbette `/uos-update`, Codex’te `$uos-update` yaz. Önce değişiklikleri gösterir ve onayını ister. Oturum başlangıcında çalışan kanca veya oturum denetimi de açık iş kalmadığında imzalı güncellemeleri oturumlar arasında kurabilir. [Otomatik güncellemeyi kapatma ve yedekten dönme](examples/workspace-and-faq.md#güncelleme-ve-v3-geçişi).

## Kaldırma

Çalışan işleri durdur. Kuyrukta Ctrl+C’ye, `uos t` içinde `q` tuşuna bas. Panel sekmesini kapat. `.orchestration/` klasörünü yedekle. Eklentiyi Claude Code’dan kaldır. Dosyaları betikle veya `npx` ile kurduysan `.agents/skills/` veya `.claude/skills/` altında yalnızca kurduğun UOS klasörlerini kaldır. Yalnızca UOS’a ait kanca kayıtlarını sil. Başka projeler kullanıyorsa `uos` komutunu koru. Hesap dosyalarına dokunma. [Kaldırma listesi](examples/start-remove-safety.md#3-uosu-kaldır) eklentileri, paylaşılan dosyaları ve yedekleri de kapsar.

## Lisans

[MIT](LICENSE) · [Sürüm notları](CHANGELOG.md) · [Katkıda bulun](CONTRIBUTING.md) · [English](README.md)
