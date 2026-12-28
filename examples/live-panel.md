# Live panel

## Open it

| Where | Browser panel | Terminal panel |
| --- | --- | --- |
| In the chat | `/uos-panel` | `/uos-panel t` |
| In your terminal | `uos` | `uos t` |

In Codex, write `!uos`. Codex keeps `/` for its own commands, so the skill is `$uos-panel` there. With the skill, Codex asks for your approval, because its sandbox blocks the panel.
In the terminal client of Claude Code or Codex, `!uos` opens it at once and asks no model. `uos` finds the project around your folder. In your home folder it opens the project where UOS was installed last.
The browser panel keeps running when you close the terminal. It stops ten minutes after you close its page.
`uos --lang tr` or `uos t --lang tr` changes the language, and later starts keep it.

The installer and `/uos-panel` write the `uos` command to `~/.local/bin`, or to another folder of yours that the shell already searches. On Windows this is `%LOCALAPPDATA%\Microsoft\WindowsApps\uos.cmd`.
If the shell does not find it, ask your manager in the chat: it can add the folder to `PATH`. Another program with the name `uos` is never replaced. Set `ORCHESTRATION_NO_COMMAND=1` if you do not want the command.

## Terminal panel

`uos t` starts this script. Use it directly for more options.
```sh
python3 -B skills/uos-benchmarks/scripts/panel.py --workspace . --interval 5
```
Add `--workspace ../other` to watch another project. The panel asks no model and uses no tokens.

![The General, Codex and Spend tabs with invented sample data](../docs/panel.png)

| Key | Action |
| --- | --- |
| `1`–`6`, `←` `→` | Change the tab |
| `↑` `↓` or `j` `k`, `enter`, `esc` | Pick a row, open it, go back |
| `r` | Read the quota of all listed accounts now |
| `n` | Turn notifications on or off |
| `d` `w` `m` | Day, week or month in the Spend tab |
| `q` | Quit |

- **General** shows the average of all accounts per provider. A full account counts as 100%.
- **Claude, Codex, Gemini** show each account in its own color, the one in use and the next one.
- **Units** shows running, waiting and finished units. Press `enter` for changed files, checks, tokens and cost.
- **Spend** is described below.

The panel reads the quota when it opens and then every ten minutes. This asks no model. `r` reads it at once.
For accounts of the project the reading goes to `.orchestration/provider-state.json`. It turns gray after 15 minutes.
In a project without a UOS profile the panel finds the logins of this computer and shows them. It writes nothing there. Codex reports its quota only when it runs, so that value can stay old.

The first lines tell how you stand. "At this pace" needs readings at least ten minutes apart while the panel is open.
A weekly quota that restarts within 24 hours with 20% or more left is named, because the rest is lost.
`codex_pool.py select` uses such a Codex account first.

Notifications are off until you press `n`. You then hear when a unit is done or needs you, while the panel is open.
macOS uses `osascript`, Windows a toast message, and Linux `notify-send`. macOS may ask you to allow them for Script Editor.

## Browser panel

```sh
python3 -B skills/uos-benchmarks/scripts/web_panel.py --workspace .
```

The panel opens in your browser. It listens only on `127.0.0.1` and picks a free port.
With `--background` it does not need the terminal, like `uos`.
Use `--port 8765` to choose a port or `--no-open` to open the printed link yourself.
Keep the link private. It contains the access token. Stop the server with `Ctrl-C`.

The panel reads the quota by itself, like the terminal panel. The page is updated every five seconds. Spend uses the same local logs and cache as the terminal.
Select a provider for account resets or a unit for files, checks, tokens and cost.
Use the language button to switch between English and Turkish. The to-do list is the only thing you can change there.
For screenshots, add `--demo`. It shows only invented data and skips your project and logs.

## Spend

The tab adds up the tokens in the local logs of the last 30 days and prices them as API calls.
You do not pay this amount. It shows what your subscriptions are worth. For a plain list, run:
```sh
python3 -B skills/uos-benchmarks/scripts/spend.py --workspace . --days 30
```
- It reads all projects on this computer, and nothing from other computers or from the web clients.
- Prices are in `references/api-prices.json`. Anthropic and OpenAI prices come from their own pages.
  Gemini prices come from models.dev. A model without a price is left out and named.
- Google does not document the log format of `agy`, so the Gemini part is an estimate.
- Codex compresses old logs. Before Python 3.14 this needs the `zstd` tool.
- The first scan can take half a minute. Counts are then kept beside the shared quota file, without any text from your chats.
- For each model you also see averages per unit: accepted on the first try, cost, time and number of units.
  They come from units that ran through `unit.py`. Units of one model that ran at the same time share their cost.

## One frame as text

A pipe or `--once` prints one plain frame. This example uses `--once --width 80`.
Use `--ascii` for plain bars and `--no-color` or `NO_COLOR` to turn off colour. Both also work live.
`▒` and + show reservations. Times show time to reset / age. ? means unknown.

```text
Pools   5h / week   used +reserved   reset / age
claude  +8% other projects  5h [██▒···] 40%+6% 2h/3m  week [█▒····] 20%+2% 3d/3m
codex protected  5h [███·······] 33% ?/3m  week no reading
Running
u3  demo:high  search  11m  reserved 6%/2%  expected 5m  late
Waiting
db  PARKED
u4  no result  needs review
Done today
u1  accepted  proven
u2  rejected
u5  accepted  stale
u6  accepted  needs review
Manager
day  since 2026-12-20 11:57 UTC  autonomous
```

The panel reads `.orchestration/units.jsonl` first. Provider state and lane outcomes fill in missing units.
Running rows show the lane, target and age. Finished units wait for a result.
The panel checks saved receipts against current files. A changed file makes the receipt stale.

When sharing is enabled with `shared_quota.py`, the panel shows other projects' reservations separately.
`+8%` covers five hours. A second number, as in `+8%/2%`, covers the week.

# Canlı panel

## Paneli açma

| Nerede | Tarayıcı paneli | Terminal paneli |
| --- | --- | --- |
| Sohbette | `/uos-panel` | `/uos-panel t` |
| Terminalde | `uos` | `uos t` |

Codex'te `!uos` yaz. Codex `/` işaretini kendi komutlarına ayırdığı için beceri orada `$uos-panel` adını alır. Beceriyle açarken korumalı alanı paneli engellediği için Codex onayını ister.
Claude Code veya Codex'in terminal sürümünde `!uos` paneli model kullanmadan hemen açar. `uos`, bulunduğun klasörün projesini açar. Ev klasöründeysen UOS'un son kurulduğu projeyi açar.
Terminali kapatsan da tarayıcı paneli çalışır. Sayfasını kapattıktan on dakika sonra kendisi durur.
Dil bir kez `uos --lang tr` ile seçilir, sonraki açılışlar bunu hatırlar.

Kurucu ve `/uos-panel`, `uos` komutunu `~/.local/bin` klasörüne veya kabuğun zaten baktığı başka bir klasörüne yazar. Windows'ta yeri `%LOCALAPPDATA%\Microsoft\WindowsApps\uos.cmd`.
Kabuk komutu bulamazsa sohbette yöneticine sor, klasörü `PATH`'e ekleyebilir. `uos` adlı başka bir programın üzerine yazılmaz. Komutu istemiyorsan `ORCHESTRATION_NO_COMMAND=1` ayarla.

## Terminal paneli

`uos t` bu betiği başlatır. Diğer seçenekler için doğrudan kullan.
```sh
python3 -B skills/uos-benchmarks/scripts/panel.py --workspace . --interval 5 --lang tr
```
Başka bir proje için `--workspace ../other` ekle. Panel model kullanmaz ve token harcamaz.

| Tuş | İş |
| --- | --- |
| `1`–`6`, `←` `→` | Sekme değiştir |
| `↑` `↓` ya da `j` `k`, `enter`, `esc` | Satır seç, aç, geri dön |
| `r` | Tüm hesapların kotasını şimdi oku |
| `n` | Bildirimleri aç veya kapat |
| `g` `h` `a` | Harcama sekmesinde gün, hafta, ay |
| `q` | Çık |

- **Genel**, her sağlayıcının tüm hesaplarının ortalamasını gösterir. Dolu bir hesap %100 sayılır.
- **Claude, Codex, Gemini** her hesabı kendi rengiyle, kullanılanı ve sıradakini gösterir.
- **İşler** çalışan, bekleyen ve biten işleri gösterir. `enter` ile değişen dosyalar, testler, token ve maliyet açılır.
- **Harcama** aşağıda anlatılıyor.

Panel açılınca ve sonra on dakikada bir kotayı kendisi okur. Bunun için model kullanmaz. `r` hemen okur.
Projedeki hesapların ölçümü `.orchestration/provider-state.json` dosyasına yazılır. 15 dakikadan eskiyse rengi solar.
UOS profili olmayan bir projede panel, bu bilgisayardaki girişleri bulup gösterir. O projeye hiçbir şey yazmaz. Codex kotasını yalnızca çalışırken bildirir, bu yüzden o değer eski kalabilir.

İlk satırlar durumunu anlatır. "Bu hızla" tahmini için panel açıkken en az on dakika arayla iki ölçüm gerekir.
Haftalık kota 24 saat içinde yenilenecekse ve en az %20'si duruyorsa panel bunu söyler, çünkü kalanı yanar.
`codex_pool.py select` böyle bir Codex hesabını önce kullanır.

Bildirimler sen `n` tuşuna basana kadar kapalıdır. Sonra panel açıkken bir iş bittiğinde veya seni beklediğinde haber gelir.
macOS `osascript`, Windows kendi bildirimini, Linux `notify-send` kullanır. macOS, Script Editor için izin isteyebilir.

## Tarayıcı paneli

```sh
python3 -B skills/uos-benchmarks/scripts/web_panel.py --workspace .
```

Panel tarayıcında açılır. Yalnızca `127.0.0.1` adresinde dinler ve boş bir bağlantı noktası seçer.
`--background` eklersen `uos` gibi terminale bağlı kalmaz.
Bağlantı noktasını seçmek için `--port 8765`, yazdırılan bağlantıyı kendin açmak için `--no-open` kullan.
Bağlantı erişim anahtarını içerir. Kimseyle paylaşma. Sunucuyu `Ctrl-C` ile durdur.

Panel, terminal paneli gibi kotayı kendisi okur. Sayfa beş saniyede bir yenilenir. Harcama için terminalle aynı yerel kayıtları ve önbelleği kullanır.
Hesapların yenilenme süreleri için sağlayıcıyı, dosyalar, kontroller, token ve maliyet için işi seç.
Dil düğmesiyle Türkçe ve İngilizce arasında geçiş yapabilirsin. Orada yalnızca yapılacaklar listesini değiştirebilirsin.
Ekran görüntüsü için `--demo` ekle. Bu mod yalnızca örnek verileri gösterir, projeni ve kayıtlarını okumaz.

## Harcama

Bu sekme son 30 günün yerel kayıtlarındaki tokenları toplar ve API fiyatıyla hesaplar.
Bu parayı ödemezsin; aboneliklerinin karşılığını gösterir. Düz liste için:
```sh
python3 -B skills/uos-benchmarks/scripts/spend.py --workspace . --days 30
```
- Bu bilgisayardaki tüm projeleri okur. Başka bilgisayarları ve web istemcilerini görmez.
- Fiyatlar `references/api-prices.json` dosyasındadır. Anthropic ve OpenAI fiyatları kendi sayfalarından,
  Gemini fiyatları models.dev sitesinden alındı. Fiyatı olmayan model sayılmaz ve adı yazılır.
- Google, `agy` kayıtlarının biçimini belgelemiyor. Bu yüzden Gemini kısmı tahmindir.
- Codex eski kayıtları sıkıştırır. Python 3.14 öncesinde bunun için `zstd` aracı gerekir.
- İlk tarama yarım dakika sürebilir. Sayılar sonra ortak kota dosyasının yanında saklanır; konuşma metni saklanmaz.
- Her model için iş başına ortalamalar da görünür: ilk seferde kabul oranı, maliyet, süre ve iş sayısı.
  Bunlar `unit.py` ile yürüyen işlerden gelir. Aynı anda çalışan aynı model işler maliyeti paylaşır.

## Metin olarak tek ekran

Çıktıyı yönlendirdiğinde veya `--once` ile tek sade ekran basılır. Bu örnekte `--once --width 80` kullanıldı.
Sade çubuklar için `--ascii`, renkleri kapatmak için `--no-color` veya `NO_COLOR` kullan. İkisi canlı ekranda da çalışır.
`▒` ve + ayrılan kotayı gösterir. Süreler sıfırlamaya kalan süre / ölçüm yaşıdır. ? bilinmeyen değerdir.

```text
Havuzlar   5sa / hafta   kullanım +ayrılan   sıfırlama / yaş
claude  +8% diğer projeler [█▒·] 40%+6% 2sa/3dk [█▒·] 20%+2% 3g/3dk
codex korumalı  5sa [███·······] 33% ?/3dk  hafta ölçüm yok
Çalışanlar
u3  demo:high  search  11dk  ayrılan 6%/2%  beklenen 5dk  gecikti
Bekleyenler
db  BEKLEMEDE
u4  sonuç yok  inceleme gerekli
Bugün bitenler
u1  kabul  kanıtlandı
u2  ret
u5  kabul  güncel değil
u6  kabul  inceleme gerekli
Yönetici
day  başlangıç 2026-12-20 11:57 UTC  otonom
```

Panel önce `.orchestration/units.jsonl` dosyasını okur. Eksik işleri sağlayıcı durumundan ve şerit sonuçlarından tamamlar.
Çalışan işlerin şeridi, hedefi ve geçen süresi görünür. Biten işler sonuç bekler.
Panel kayıtlı makbuzları güncel dosyalarla karşılaştırır. Bir dosya değişirse makbuz güncelliğini yitirir.

`shared_quota.py` ile paylaşım açıldığında panel diğer projelere ayrılan kotayı ayrı gösterir.
`+8%` beş saatlik paydır. `+8%/2%` örneğindeki ikinci sayı haftalık paydır.
