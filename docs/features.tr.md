# Tüm özellikler

[English](features.md) · [README’ye dön](../README.tr.md)

48 özellikten birinin kılavuzunu açmak için adına tıkla. `uos` ile başlayan komutları terminale yazarsın. `/` ile başlayanlar sohbete yazılır. Codex’te `/` yerine `$` kullan.

<details><summary>Model seçimi (9)</summary>

- [Her işten önce kota kontrolü](../skills/uos-benchmarks/references/quota-routing.md). UOS beş saatlik ve haftalık kotanı okur. %90’da başka bir model arar. %95’te o hesaba yeni iş vermez. Biten işlerin tahminleri iyileştirir.
- [Sonuçlara göre seçim](../skills/uos-benchmarks/references/quota-routing.md). İşi hangi modelin alacağını yayımlanmış test puanları ve kalan kota belirler. Yeterli kayıt birikince, projende sürekli başarısız olan model geriye düşer.
- [Seçimin nedeni](../skills/uos-benchmarks/references/quota-routing.md). `uos why AD` işin puanını, kalan kotayı ve en çok üç alternatifi gösterir. İşe başlamadan hangi modelde yer olduğunu görmek için `--role` ve `--unit-size` ekle.
- [Kolay ve riskli işler](../skills/uos-benchmarks/references/quota-routing.md). `--difficulty easy` yeterince iyi bir modeli kabul eder. Yalnızca net ve hassas olmayan işlerde kullan. `--high-stakes` bağımsız incelemeyi şart koşar. İş yalnızca `decision.can_start` doğruysa başlar.
- [Süresi dolan kotaya öncelik](../skills/uos-benchmarks/references/quota-routing.md). Eşit derecede iyi modeller arasında, haftalık kotası 48 saat içinde yenilenecek olan öne geçer. Bunun için yeterli kotasının kalmış olması gerekir.
- [Aboneliği koruma veya kapatma](../skills/uos-protect/SKILL.md). `/uos-protect` bir aboneliği başkasının yapamayacağı işlere saklar. `/uos-close` ona yeni iş verilmesini durdurur. `5h` eklersen beş saat sonra kendiliğinden biter.
- [Modeli kendin seçme](../skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün). `--candidate MODEL:EFFORT` ile modeli ve çaba düzeyini sen belirlersin. `--or-other` eklemezsen UOS onu değiştirmez.
- [Başarı kaydı](../skills/uos-benchmarks/references/quota-routing.md#scores-and-outcomes). `outcomes.py report` her modelin ilk tesliminin bu projede ne sıklıkla kabul edildiğini, olağan süre ve kotayla birlikte gösterir.
- [Birden çok iş için plan](../skills/uos-benchmarks/references/planning.md). `uos plan` (`plan.py`) en çok on iki işi sıralar. Hangi işlerin kalan kotana sığdığını ve hangilerinin aynı dosyaları kullanacağını gösterir.
</details>
<details><summary>İşin yapılması (10)</summary>

- [Bir işi baştan sona yürütme](../skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün). `uos run start` görev metnini kontrol eder, model seçer, işi başlatır, kontrollerini çalıştırır ve bir düzeltme hakkı verir. `--dry-run` işe başlamadan modeli gösterir.
- [Devretmeden küçük düzeltme](../skills/uos-opus/SKILL.md#the-manager-rule). Koordinatör, kontrolle kanıtlanabilen küçük ve net bir düzeltmeyi kendisi yapabilir. Güvenlik, canlı veri ve benzeri işler yine başka bir modele gider.
- [Kendi başlattığın işler](../skills/uos-benchmarks/references/unit-workflow.md). `unit.py start` onlar için kota ve dosya ayırır. `unit.py finish` sonucu kontrol eder ve kabul, ret veya iptal kararını kaydeder.
- [Yarım işin devri](../skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün). Kota, oturum veya süre biterse izin verdiğin başka bir model aynı dosyalarla devam edebilir. UOS bir işi en çok iki kez devredebilir.
- [Hatalardan toparlanma](../skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün). UOS ağ ve sunucu hatalarında yeniden dener. Claude veya Codex on dakika yanıt vermezse UOS işi durdurup başka bir model arar. Çökmeden sonra `uos run resume` ile kaldığın yerden devam edebilirsin.
- [Geri alma ve yineleme](../skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün). `uos undo --unit AD` işin dosyalarını önceki hâline döndürür. `--redo` bunu geri çevirir. Kontrollerden sonra dosyaları değiştirdiysen durur. Git’in yok saydığı dosyaları kapsamaz.
- [Ayrı kopyalar](../skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün). `--copy` ile dosyaların `uos run land` diyene kadar değişmez. `uos run combine` birkaç kopyayı birleştirir, verdiğin kontrolleri çalıştırır ve çakışmaları söyler.
- [Kuyruk ve gece çalışması](../skills/uos-overnight/SKILL.md). `uos queue work` listendeki işleri sırayla yürütür. Aynı anda en çok dört iş çalışır. Bir iş diğerini bekleyebilir. Belirlediğin saatten sonra yeni iş başlamaz. `/uos-overnight` sana kalan kararları sabaha bırakır.
- [Tek yapılacaklar listesi](../skills/uos-benchmarks/references/todo.md#yapılacaklar). Projenin tek bir Markdown görev listesi vardır. `uos todo` veya iki panelden biriyle görevleri görebilir, ekleyebilir, bitirebilir ya da koordinatöre iletebilirsin.
- [Bulutta çalışma](../skills/uos-benchmarks/references/cloud-units.md#türkçe). `cloud_unit.py` bir işi sağlayıcının bulutuna verir. Claude ve Antigravity’de bir komutu kendin çalıştırırsın. Değişiklik yama olarak gelir ve bilgisayarında sınanır. *Gerçek bir bulut göreviyle henüz denenmedi.*
</details>
<details><summary>Kotan bitince veya sen yokken (5)</summary>

- [Sıradaki koordinatör](../skills/uos-benchmarks/references/relay.md#yönetici-devri-ve-telefon). Panelde otomatik devri açıp sırayı belirle. Sohbetinin kotası bitince sıradaki uygun yapay zekâ devir notuyla yönetimi alabilir, iş başlatabilir ve sonuçları kontrol edebilir. “Şimdi devret” ile hemen yönetici değiştirebilirsin. *Gerçekten biten bir kotayla henüz denenmedi.*
- [Yeni koordinatörle sohbet](../skills/uos-benchmarks/references/relay.md#yönetici-devri-ve-telefon). **Sohbet** sekmesinde yöneticinin ne yaptığını görebilir, ona yazabilir ve gönderdiğin mesajları düzenleyebilirsin. Claude Code, Codex veya Antigravity sohbetin de burada sürer. Claude Code ve Codex’te bir adıma izin verebilir veya isteği reddedebilirsin (yalnızca Claude Code ile denendi). Antigravity izinleri uygulamada kalır. Projeyi istediğin an geri alabilirsin.
- [Ne zaman soracağını sen seçersin](../skills/uos-benchmarks/references/relay.md#yönetici-devri-ve-telefon). Varsayılan ayar “Bana sor”. “Benim yerime onayla” seçeneğinde yönetici karar verir ve commit eder. Yüklemeden veya yayımlamadan önce sana sorar. “Tam yetki” ile sekiz saat boyunca bunları da kendisi yapabilir.
- [Telefonunda UOS](../skills/uos-benchmarks/references/relay.md#telefon). QR koduyla bir kez eşleştir. Panel, telefonunda bildirim gönderen bir uygulama olur. Tailscale ile özel bağlantı kurulur. Panel internete açılmaz. *iPhone’da denendi, Android’de henüz denenmedi.*
- [`/uos-awake`](../skills/uos-awake/SKILL.md). Yöneticine bilgisayarın başından ayrıldığını söyle veya bu komutu yaz. Telefonundan yazdıkların ulaşsın diye bilgisayarın 12 saat uyanık kalır. Dizüstünün kapağını açık tut.
</details>
<details><summary>Sonucun kanıtlanması (5)</summary>

- [Öncesi ve sonrası kontrol](../skills/uos-benchmarks/references/unit-workflow.md). Kontrollerini UOS kendisi çalıştırır. İşten önce de geçen kontrolü, zayıflatılmış testin bilinen işaretlerini ve güncelliğini yitiren sonucu söyler.
- [Yalnızca anlaşılan dosyalar](../skills/uos-benchmarks/references/unit-workflow.md). Her iş değiştireceği dosyaları bildirir. Bunların dışındaki bir değişiklik kabulü engeller, iki iş aynı dosyayı alamaz.
- [Bağımsız inceleme](../skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün). Varsayılan ayarda riskli diye işaretlediğin işleri başka bir aileden bir modelin onaylaması gerekir. Dosya veya klasör adında login, payment ya da migration gibi sözcükler geçen işler de bu kapsamdadır. `uos review off` bu kuralı projende kapatır.
- [Tekrarlanan hataya sınır](../skills/uos-opus/references/delegation-and-verification.md). Birkaç kez reddedilen iş, hangi model denemiş olursa olsun sen karar verene kadar bekletilir.
- [Proje kontrol tarifi](../skills/uos-benchmarks/scripts/recipe.py). `recipe.py draft` projenin nasıl başlatılacağını, kullanılacağını, bir değişikliğin nasıl kanıtlanacağını ve sonunda nasıl temizlik yapılacağını önerir. İnceleyen model kısa bir bölümünü alır.
</details>
<details><summary>Hesaplar ve paylaşım (3)</summary>

- [Birden çok hesap](../skills/uos-benchmarks/references/accounts.md). UOS oturumlarını bulur, kotalarını ayrı tutar ve biri dolunca listendeki başka bir hesaba geçer. Elle de değiştirebilirsin. *Claude ve Gemini’de geçiş ikinci bir gerçek hesapla henüz denenmedi.*
- [Birden çok proje ve bilgisayar](../skills/uos-benchmarks/references/shared-work.md#bir-abonelik-birden-fazla-bilgisayar). Açtığında `shared_quota.py` diğer projelerinin ve bilgisayarlarının ayırdığı kotayı da hesaba katar. *İki gerçek bilgisayarla henüz denenmedi.*
- [Ekip çalışması](../skills/uos-benchmarks/references/shared-work.md#bir-proje-birden-fazla-kişi). `team_work.py` eşitlenen bir klasör üzerinden kimin hangi dosyalarda çalıştığını gösterir. Bu dosyalarda yeni iş başlatılmasını engeller. Eşitleme gecikirse bir çakışmayı gözden kaçırabilir. *İki gerçek bilgisayarla henüz denenmedi.*
</details>
<details><summary>Başka modeller ve maliyet (5)</summary>

- [Kendi API modellerin](../skills/uos-benchmarks/references/connect-ai.md#model-bağlama). `connect_ai.py` DeepSeek gibi veya bilgisayarındaki bir modeli uyumlu bir API ile, küçük bir denemeden sonra bağlar. Anahtar ortam değişkeninde kalır. `uos rename` bağlantıya ad verir. *Gerçek bir sağlayıcı hesabıyla henüz denenmedi.*
- [API bütçesi](../skills/uos-benchmarks/references/connect-ai.md#model-bağlama). Bir bağlantının aylık veya toplam, dolar ya da token bütçesi olabilir. Birkaç proje aynı bütçeyi paylaşabilir. `uos budget` bütçeyi gösterir ve değiştirir. %95’te yeni iş başlamaz. Çalışan bir iş sınırı yine de aşabilir.
- [Yeni modeller ve puanlar](../skills/uos-benchmarks/references/collection.md). `/uos-benchmarks` yeni modelleri, puanlarını ve API fiyatlarını arar, kendi ölçümlerini de içe aktarır. `refresh.py --preview` etkisini önceden gösterir. `/uos-add-provider` yeni sağlayıcı ekler.
- [Kullanımının karşılığı](../examples/live-panel.md#harcama). Harcama sekmesi ve `spend.py`, bilgisayarındaki token kullanımının API ile kaça mal olacağını gösterir. Gemini kısmı tahmindir.
- [UOS’lu ve UOS’suz karşılaştırma](../evals/README.md). `evals/run.py` ve `evals/grade.py` bir modelin UOS’lu ve UOS’suz kararlarını veya iki modeli, süre ve tokenla birlikte karşılaştırır. Kotanı kullanır.
</details>
<details><summary>Takip (3)</summary>

- [Canlı panel](../examples/live-panel.md#canlı-panel). Paneli tarayıcıda `uos` ile, terminalde `uos t` (`panel.py`) ile aç. Hesaplarını, kotanı, her işin kontrollerini ve maliyetini görebilirsin. Panel kotanın bu hızla ne kadar yeteceğini tahmin eder. Kapalıyken olanları da gösterir. Tarayıcıda bir görev panosu da var.
- [Bildirimler](../examples/live-panel.md#terminal-paneli). Terminal paneli bilgisayarında bildirim gösterebilir. Başta kapalıdır.
- [Sağlık kontrolü](../skills/uos-benchmarks/references/scheduled-check.md#haftalık-sağlık-denetimi). `uos doctor` kurulum sorunlarını ve çözüm adımını bulur. `session_audit.py` gözetimsiz çalışma öncesi hazırlığı, bağlam boyutunu, Git’e girmiş yerel dosyaları ve eski kota ayırmalarını denetler. Haftalık da çalışabilir.
</details>
<details><summary>Hafıza ve güvenlik (8)</summary>

- [Hafıza incelemesi](../skills/uos-memory/SKILL.md). UOS, Claude Code, Codex ve Antigravity sohbetlerindeki düzeltme ve kararları proje notlarına aktarmayı önerir. Unutulan işleri ve eskimiş kuralları bulur. “ok” yazarsan inceleme Claude kotanı kullanarak başlar. `uos memory undo` ile geri alabilir, `uos memory auto off` ile önerileri kapatabilirsin.
- [Yeni sohbette devam](../examples/autonomous-and-hooks.md#türkçe). Bir devir dosyası işin durumunu saklar, bir kilit aynı anda tek koordinatöre izin verir. Uzun sohbetlerde kanca yeni sohbet önerir.
- [Kararlar ve kaynaklar](../skills/uos-close/references/records.md). Bir proje kararını veya yararlı bir bağlantıyı kaydetmesini sohbette iste. Yalnızca gerektiğinde okunur.
- [İşlem kontrolleri](../examples/autonomous-and-hooks.md#türkçe). `orchestration_hook.py` yaygın riskli komutlardan önce sorar ve bilinen anahtar dosyalarını kapalı tutar. Kendi kurallarını `.orchestration/action-gate.json` dosyasına ekleyebilirsin. Bazı komutları kaçırabilir.
- [Hatırlatmalar](../examples/autonomous-and-hooks.md#türkçe). Kanca, bitmiş ama kapatılmamış işleri koordinatöre hatırlatır. İstersen kaydedilmemiş düzeltmeler için hatırlatma açabilir ve yalnızca kayıtları değiştiren commit’leri sınırlayabilirsin.
- [Özel veriye sınır](../skills/uos-opus/references/cli-lanes-and-ledger.md). Kısıtlı diye işaretlediğin iş yalnızca proje profilinin buna izin verdiği modellere gider. UOS özel dosyaları kendiliğinden tanımaz.
- [Kısaltılmış komut çıktısı](../skills/uos-benchmarks/references/long-output.md#uzun-bash-çıktısı-isteğe-bağlı). Claude Code’daki bir deneme özelliği çok uzun Bash çıktısını kısaltır. Yaygın gizli bilgileri maskeler ve bir kopyasını bilgisayarında tutar. Başta kapalıdır. `json_query.py` büyük bir JSON dosyasının yalnızca gereken kısmını okur.
- [İmzalı güncelleme](../examples/workspace-and-faq.md#güncelleme-ve-v3-geçişi). Kopyalanan becerilerde yeni sürümler, açık iş yokken oturumlar arasında kurulur. Açılış kontrolü başarısız olursa eski sürüm döner. `.orchestration/skill-local/` içindeki kendi notların olduğu gibi kalır.
</details>

## Skill metinlerinin boyutu
**Başlangıç skill dosyası** tek başına okunursa beş koordinatörde ilk yüklenen metnin boyutu **%87,3–88,0 azalır**. 2026-12-30 tarihinde her `SKILL.md` dosyasının UTF-8 bayt sayısı, aynı dosya ile `references/*.md` dosyalarının toplamıyla karşılaştırıldı. [Ölçümü tekrarla](../tests/test_matrix.py).

Bu bir dosya boyutu ölçümü. Token kullanımı sohbette okunanlara, abonelik kotası ise plana ve modele bağlıdır. Demodaki kota rakamları örnek başlangıç tahminleridir. [Model puanları](../skills/uos-benchmarks/references/model-measurements.md#historical-routing-reference)
