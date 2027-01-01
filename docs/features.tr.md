# Tüm özellikler

[English](features.md) · [README’ye dön](../README.tr.md)

48 özellikten birinin kılavuzunu açmak için adına tıkla. `uos` ile başlayan komutları terminale yazarsın. `/` ile başlayanlar sohbete yazılır. Codex’te `/` yerine `$` kullan.

<details><summary>Model seçimi (9) · İşine uygun, kotası yeterli bir model bul.</summary>

- [Her işten önce kota kontrolü](../skills/uos-benchmarks/references/quota-routing.md). UOS beş saatlik ve haftalık kotanda hem kullanıma hem de iş bitince ulaşacağın tahmini orana bakar. %90’da başka bir hesap arar, %95’te o hesaba yeni iş vermez. Tamamlanan işler sonraki tahminleri iyileştirir.
- [Sonuçlara göre seçim](../skills/uos-benchmarks/references/quota-routing.md). UOS model seçerken yayımlanmış test puanlarına ve kalan kotaya bakar. Yeterli kayıt birikince, projende sürekli başarısız olan model geriye düşer.
- [Seçimin nedeni](../skills/uos-benchmarks/references/quota-routing.md). `uos why AD` işin puanını, kalan kotayı ve en çok üç alternatifi gösterir. İşe başlamadan hangi modelde yer olduğunu görmek için `--role` ve `--unit-size` ekle.
- [Kolay ve riskli işler](../skills/uos-benchmarks/references/quota-routing.md). `--difficulty easy` yeterince iyi bir modeli kabul eder. Yalnızca net ve hassas olmayan işlerde kullan. `--high-stakes` bağımsız incelemeyi şart koşar. İşin başlaması için `decision.can_start` değeri doğru olmalı.
- [Süresi dolan kotaya öncelik](../skills/uos-benchmarks/references/quota-routing.md). Eşit derecede iyi modeller arasında, haftalık kotası 48 saat içinde yenilenecek olan öne geçer. Bunun için yeterli kotasının kalmış olması gerekir.
- [Aboneliği koruma veya kapatma](../skills/uos-protect/SKILL.md). `/uos-protect claude` Claude’u başkasının üstlenemeyeceği işlere saklar. `/uos-close claude` yeni iş almasını durdurur. `5h` eklersen beş saat sonra kendiliğinden biter.
- [Modeli kendin seçme](../skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün). `--candidate MODEL:EFFORT` ile modeli ve çaba düzeyini sen belirlersin. `--or-other` eklemezsen UOS onu değiştirmez.
- [Başarı kaydı](../skills/uos-benchmarks/references/quota-routing.md#scores-and-outcomes). `outcomes.py report` her modelin ilk tesliminin bu projede ne sıklıkla kabul edildiğini, olağan süre ve kotayla birlikte gösterir.
- [Birden çok iş için plan](../skills/uos-benchmarks/references/planning.md). `uos plan` (`plan.py`) en çok on iki işi sıralar. Hangi işlerin kalan kotana sığdığını ve hangilerinin aynı dosyaları kullanacağını gösterir.
</details>
<details><summary>İşin yapılması (10) · Birkaç işi birden başlat, yalnızca istediğini geri al.</summary>

- [Bir işi baştan sona yürütme](../skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün). `uos run start` işin tarifini kontrol eder, işçiyi seçer ve değişiklikten önce de sonra da testlerini çalıştırır. Test geçmezse işçiye bir düzeltme hakkı verebilir. Seçimi önceden görmek için `--dry-run` ekle.
- [Devretmeden küçük düzeltme](../skills/uos-opus/SKILL.md#the-manager-rule). Kendi sohbetindeki yönetici küçük, net ve sonucu doğrulanabilir düzeltmeleri kendisi yapabilir. Güvenlik, canlı veri ve benzeri işler yine başka bir modele gider.
- [Kendi başlattığın işler](../skills/uos-benchmarks/references/unit-workflow.md). `unit.py start` onlar için kota ve dosya ayırır. `unit.py finish` sonucu kontrol eder ve kabul, ret veya iptal kararını kaydeder.
- [Yarım işin devri](../skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün). Kota, oturum veya süre biterse izin verdiğin başka bir model aynı dosyalarla devam edebilir. UOS bir işi en çok iki kez devredebilir.
- [Hatalardan toparlanma](../skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün). Ağ veya sunucu hatasında UOS yeniden dener. Claude ya da Codex aboneliğinle çalışan işçiden on dakika ses çıkmazsa başka işçi arar. Çökmeden sonra `uos run resume` ile devam et.
- [Geri alma ve yineleme](../skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün). `uos undo --unit AD` işin dosyalarını önceki hâline döndürür. `--redo` bunu geri çevirir. Kontrollerden sonra dosyaları değiştirdiysen durur. Git’in yok saydığı dosyaları kapsamaz.
- [Ayrı kopyalar](../skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün). `--copy` ile işçiyi ayrı bir klasörde çalıştır. Değişiklikleri inceleyip `uos run land` ile projene aktar. Birkaç kopyayı birlikte sınamak ve çakışmaları görmek için `uos run combine` kullan. API ile bağladığın işçiler doğrudan projede çalışır.
- [Kuyruk ve gece çalışması](../skills/uos-overnight/SKILL.md). `uos queue work` listendeki işleri sırayla yürütür. Aynı anda en çok dört iş çalışır. Bir iş diğerini bekleyebilir. Belirlediğin saatten sonra yeni iş başlamaz. `/uos-overnight` sana kalan kararları sabaha bırakır.
- [Tek yapılacaklar listesi](../skills/uos-benchmarks/references/todo.md#yapılacaklar). Projenin tek bir Markdown görev listesi vardır. `uos todo` veya iki panelden biriyle görevleri görebilir, ekleyebilir, bitirebilir ya da yöneticiye iletebilirsin.
- [Bulutta çalışma](../skills/uos-benchmarks/references/cloud-units.md#türkçe). `cloud_unit.py` bir işi sağlayıcının bulutuna verir. Claude ve Antigravity’de bir komutu kendin çalıştırırsın. Değişiklik yama olarak gelir ve bilgisayarında sınanır.
</details>
<details><summary>Kotan bitince veya sen yokken (5) · Bilgisayardan kalkınca işini telefonundan sürdür.</summary>

- [Sıradaki yönetici](../skills/uos-benchmarks/references/relay.md#yönetici-devri-ve-telefon). **Yöneticiler** sayfasında otomatik devri aç, her hesapta ne kadar kota kalınca devredeceğini seç. Sırayı sen belirle ya da **Otomatik** kutusunu işaretle. Bu durumda UOS her devirde kotaları yeniden okur, yenilenme zamanına ve kalan kotaya göre seçim yapar. Beklemek istemezsen **Şimdi devret**’e bas.
- [Panelden sohbet](../skills/uos-benchmarks/references/relay.md#yönetici-devri-ve-telefon). **Sohbetine buradan yaz** seçeneğini devir kapalıyken de açabilirsin. **Sohbet**’te alıntılara yanıt ver, mesajlarını düzenle, Claude Code veya Codex’ten gelen izin isteklerini yanıtla. Antigravity izinlerini uygulamada verirsin.
- [Ne zaman soracağını sen seçersin](../skills/uos-benchmarks/references/relay.md#yönetici-devri-ve-telefon). Varsayılan ayar **Bana sor**. **Benim yerime onayla** ile yönetici karar verir ve commit eder. Uzak depoya göndermeden veya yayımlamadan önce sana sorar. **Tam yetki** ile uzak depoya bağlı o anki dalda bu işlemleri de yapabilir. Sekiz saat sonra ayar **Benim yerime onayla**’ya döner.
- [Telefonunda UOS](../skills/uos-benchmarks/references/relay.md#telefon). İki cihazda da Tailscale’i aç. **Ayarlar**’daki QR kodunu telefonunla bir kez okut. Bilgisayar açık kalsın. Eşleştirdiğin telefondan bildirim alabilir, proje değiştirebilir, yüklemeye veya yayımlamaya izin verebilirsin.
- [`/uos-awake`](../skills/uos-awake/SKILL.md). Yöneticine bilgisayarın başından ayrıldığını söyle veya bu komutu yaz. Telefonundan yazdıkların ulaşsın diye bilgisayarın 12 saat uyanık kalır. Dizüstünün kapağını açık tut.
</details>
<details><summary>Sonucun kanıtlanması (5) · Nelerin değiştiğini ve hangi testlerin geçtiğini gör.</summary>

- [Öncesi ve sonrası kontrol](../skills/uos-benchmarks/references/unit-workflow.md). Kontrollerini UOS kendisi çalıştırır. İşten önce de geçen kontrolü, zayıflatılmış testin bilinen işaretlerini ve güncelliğini yitiren sonucu söyler.
- [Yalnızca anlaşılan dosyalar](../skills/uos-benchmarks/references/unit-workflow.md). Her iş değiştireceği dosyaları bildirir. Bunların dışındaki bir değişiklik kabulü engeller, iki iş aynı dosyayı alamaz.
- [Bağımsız inceleme](../skills/uos-benchmarks/references/run.md#bir-birimi-kanıtlanmış-sonuca-götürün). Varsayılan ayarda riskli diye işaretlediğin işleri başka bir aileden bir modelin onaylaması gerekir. Dosya veya klasör adında login, payment ya da migration gibi sözcükler geçen işler de bu kapsamdadır. `uos review off` bu kuralı projende kapatır.
- [Tekrarlanan hataya sınır](../skills/uos-opus/references/delegation-and-verification.md). Birkaç kez reddedilen iş, sen karar verene kadar bekletilir.
- [Proje kontrol tarifi](../skills/uos-benchmarks/scripts/recipe.py). `recipe.py draft` projenin nasıl başlatılacağını, kullanılacağını, bir değişikliğin nasıl kanıtlanacağını ve sonunda nasıl temizlik yapılacağını önerir. İnceleyen model kısa bir bölümünü alır.
</details>
<details><summary>Hesaplar ve paylaşım (3) · Kimin ne kadar kota ayırdığını ve hangi dosyalarda çalıştığını gör.</summary>

- [Birden çok hesap](../skills/uos-benchmarks/references/accounts.md). UOS oturumlarını listeler, her hesabın kotasını ayrı tutar. Yeni işe kota yetmezse eklediğin yedek hesaba geçebilir. Önce sağlayıcının kullanım koşullarına bak.
- [Birden çok proje ve bilgisayar](../skills/uos-benchmarks/references/shared-work.md#bir-abonelik-birden-fazla-bilgisayar). Açtığında `shared_quota.py` diğer projelerinin ve bilgisayarlarının ayırdığı kotayı da hesaba katar.
- [Ekip çalışması](../skills/uos-benchmarks/references/shared-work.md#bir-proje-birden-fazla-kişi). `team_work.py` eşitlenen bir klasör üzerinden kimin hangi dosyalarda çalıştığını gösterir. Bu dosyalarda yeni iş başlatılmasını engeller. Eşitleme gecikirse bir çakışmayı gözden kaçırabilir.
</details>
<details><summary>Başka modeller ve maliyet (5) · Kendi modellerini ekle, bütçeni belirle.</summary>

- [API hesapları ve yerel modeller](../skills/uos-benchmarks/references/connect-ai.md#model-bağlama). Bilgisayarında **Genel** veya **Yöneticiler** sayfasından **API anahtarıyla ekle**’yi seç. Bir sağlayıcı seç veya uyumlu bir adres gir. Bilgisayarındaki modelin adresini de kullanabilirsin. Anthropic Messages için Claude Code, Responses için Codex kullan. Dosya yazma testi başarısız olsa bile ücret çıkabilir. Önce maliyete bak. Hesabın projeyi yönetmesini istiyorsan **Yöneticiler**’den aç.
- [API bütçesi](../skills/uos-benchmarks/references/connect-ai.md#model-bağlama). Toplam sınırı token cinsinden ya da fiyatı bilinen modeller için dolar cinsinden belirle. Yönetici ve işçiler aynı bütçeyi kullanır. Sınırı veya anahtarı panelden değiştirebilirsin. Aylık ya da ortak bütçe için `connect_ai.py`, harcamayı görmek için `uos budget` kullan. Süren iş sınırı aşabilir. Kesin sınırı sağlayıcıda koy.
- [Yeni modeller ve puanlar](../skills/uos-benchmarks/references/collection.md). `/uos-benchmarks` yeni modelleri, puanlarını ve API fiyatlarını arar, kendi ölçümlerini de içe aktarır. `refresh.py --preview` etkisini önceden gösterir. `/uos-add-provider` yeni sağlayıcı ekler.
- [Kullanımının karşılığı](../examples/live-panel.md#harcama). Harcama sekmesi ve `spend.py`, bilgisayarındaki token kullanımının API ile kaça mal olacağını gösterir. Gemini kısmı tahmindir.
- [UOS’lu ve UOS’suz karşılaştırma](../evals/README.md). `evals/run.py` ve `evals/grade.py` bir modelin UOS’lu ve UOS’suz kararlarını veya iki modeli, süre ve tokenla birlikte karşılaştırır. Kotanı kullanır.
</details>
<details><summary>Takip (3) · Tüm projelerinde seni bekleyen işleri gör.</summary>

- [Canlı panel](../examples/live-panel.md#canlı-panel). Her projede bir kez `uos` yaz. Ardından bilgisayarında veya telefonunda sol üstteki proje adına basıp başka bir projeye geçebilirsin. **Kotaları güncelle** tüm hesapları yapay zekâ kotası harcamadan okur. **İşler**’de yalnızca bekleyen, süren veya geciken işleri gösterebilirsin. Dosyaları, kontrolleri ve maliyeti görmek için işi aç. Terminal paneli için `uos t` (`panel.py`) kullan.
- [Bildirimler](../examples/live-panel.md#terminal-paneli). Terminal paneli bilgisayarında bildirim gösterebilir. Başta kapalıdır.
- [Sağlık kontrolü](../skills/uos-benchmarks/references/scheduled-check.md#haftalık-sağlık-denetimi). `uos doctor` kurulum sorunlarını ve çözüm adımını bulur. `session_audit.py` gözetimsiz çalışma öncesi hazırlığı, bağlam boyutunu, Git’e girmiş yerel dosyaları ve eski kota ayırmalarını denetler. Haftalık da çalışabilir.
</details>
<details><summary>Hafıza ve güvenlik (8) · Kararlarını yeni sohbete taşı, özel dosyalarını koru.</summary>

- [Hafıza incelemesi](../skills/uos-memory/SKILL.md). UOS yerel Claude Code, Codex ve Antigravity sohbetlerindeki düzeltmeleri, kararları ve yarım işleri arar. Öneriye “ok” dersen inceleme Claude kotanı kullanır, notları ve kuralları güncelleyebilir. Tek tek onaylamak için `uos memory ask on`, geri almak için `uos memory undo`, önerileri kapatmak için `uos memory auto off` yaz.
- [Yeni sohbette devam](../examples/autonomous-and-hooks.md#türkçe). UOS açık işleri devir dosyasında tutar. Claude Code veya Codex’te **Şimdi tazele** ile son mesajlarını ve açık işleri aynı modelle yeni bir sohbete taşırsın. UOS kaydettiği kararları senin yazdıklarınla karşılaştırır, gerekirse eski mesajları getirir. İstersen [otomatik tazelemeyi](../skills/uos-benchmarks/references/relay.md#model-düşünme-seviyesi-ve-bağlam) açabilirsin.
- [Kararlar ve kaynaklar](../skills/uos-close/references/records.md). Bir proje kararını veya yararlı bir bağlantıyı kaydetmesini sohbette iste. Yalnızca gerektiğinde okunur.
- [İşlem kontrolleri](../examples/autonomous-and-hooks.md#türkçe). Kurulum betiği Claude Code, Codex ve Antigravity için kancaları varsayılan olarak kurar. Codex’te `/hooks` ile izin ver. `npx` kullandıysan kancaları ilk açılışta yönetici kurar. `orchestration_hook.py` sık kullanılan riskli komutları ve anahtar dosyalarını denetler, bazılarını kaçırabilir. Kendi kurallarını `.orchestration/action-gate.json` dosyasına ekle.
- [Hatırlatmalar](../examples/autonomous-and-hooks.md#türkçe). Kanca, bitmiş ama kapatılmamış işleri yöneticiye hatırlatır. İstersen kaydedilmemiş düzeltmeler için hatırlatma açabilir ve yalnızca kayıtları değiştiren commit’leri sınırlayabilirsin.
- [Özel veriye sınır](../skills/uos-opus/references/cli-lanes-and-ledger.md). Kısıtlı diye işaretlediğin iş yalnızca proje profilinin buna izin verdiği modellere gider. UOS özel dosyaları kendiliğinden tanımaz.
- [Kısaltılmış komut çıktısı](../skills/uos-benchmarks/references/long-output.md#uzun-bash-çıktısı-isteğe-bağlı). Claude Code’daki bir deneme özelliği çok uzun Bash çıktısını kısaltır. Yaygın gizli bilgileri maskeler ve bir kopyasını bilgisayarında tutar. Başta kapalıdır. `json_query.py` büyük bir JSON dosyasının yalnızca gereken kısmını okur.
- [İmzalı güncelleme](../examples/workspace-and-faq.md#güncelleme-ve-v3-geçişi). Kopyalanan becerilerde yeni sürümler, açık iş yokken oturumlar arasında kurulur. Açılış kontrolü başarısız olursa eski sürüm döner. `.orchestration/skill-local/` içindeki kendi notların olduğu gibi kalır.
</details>

## Skill metinlerinin boyutu
**Başlangıç skill metni**, beş yönetici kaynakları gerektikçe okuduğunda **%87,3–88,0 daha kısa**. Karşılaştırma her `SKILL.md` dosyasının tek başına ve `references/*.md` dosyalarıyla birlikte UTF-8 cinsinden kaç bayt tuttuğuna dayanıyor (2026-12-30).

Dosya boyutu tek başına token kullanımını göstermez. Abonelik kotasının ne kadar yeteceğini tahmin ederken paketi, modeli ve sohbetin okuduğu dosyaları da hesaba kat. [Model puanları](../skills/uos-benchmarks/references/model-measurements.md#historical-routing-reference)
