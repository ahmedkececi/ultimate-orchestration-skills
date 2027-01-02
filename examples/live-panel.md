# Live panel

## Open it

| Where | Browser panel | Terminal panel |
| --- | --- | --- |
| In the chat | `/qb-panel` | `/qb-panel t` |
| In your terminal | `qb` | `qb t` |

In Codex, write `!qb`. Codex keeps `/` for its own commands, so the skill is `$qb-panel` there. With the skill, Codex asks for your approval, because its sandbox blocks the panel.
In the terminal client of Claude Code or Codex, `!qb` opens it at once and asks no model. `qb` finds the project around your folder. In your home folder it opens the project where Quebee was installed last.
The browser panel keeps running when you close the terminal. It stops ten minutes after you close its page.
`qb --lang tr` or `qb t --lang tr` changes the language, and later starts keep it.

The installer and `/qb-panel` write the `qb` command to `~/.local/bin`, or to another folder of yours that the shell already searches. On Windows this is `%LOCALAPPDATA%\Microsoft\WindowsApps\qb.cmd`.
If the shell does not find it, ask your manager in the chat: it can add the folder to `PATH`. Another program with the name `qb` is never replaced. Set `ORCHESTRATION_NO_COMMAND=1` if you do not want the command.

## Terminal panel

`qb t` starts this script. Use it directly for more options.
```sh
python3 -B skills/qb-benchmarks/scripts/panel.py --workspace . --interval 5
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

While a panel is open, it reads the quota of all accounts by itself, as soon as one is used on this computer. In our trial Codex and a Claude worker of Quebee showed the new percentage within a second. While you watch, the panel checks Gemini at once and again one and three seconds after use. Google can take a few seconds to update the number. An unused account is checked every one or two minutes. With the Quebee plugin, Claude Code passes on its percentage after every answer and whenever it changes during work, about a second later in our trial. This needs Claude Code 2.1.286 or newer. Without the plugin Quebee has to ask, and Claude refuses frequent questions, so in long work the number changes about every two minutes. Use on claude.ai or another computer also shows only when Quebee asks. This asks no model. `r` reads all at once.
For accounts of the project the reading goes to `.orchestration/provider-state.json`. It turns gray after 15 minutes.
In a project without a Quebee profile the panel finds the logins of this computer and shows them. It writes nothing there. Codex reports its quota only when it runs, so that value can stay old.

The first lines tell how you stand. "At this pace" needs readings at least ten minutes apart while the panel is open.
A weekly quota that restarts within 24 hours with 20% or more left is named, because the rest is lost.
`codex_pool.py select` uses such a Codex account first.

Notifications are off until you press `n`. You then hear when a unit is done or needs you, while the panel is open.
macOS uses `osascript`, Windows a toast message, and Linux `notify-send`. macOS may ask you to allow them for Script Editor.

## Browser panel

```sh
python3 -B skills/qb-benchmarks/scripts/web_panel.py --workspace .
```

The panel opens in your browser. It listens only on `127.0.0.1` and picks a free port.
With `--background` it does not need the terminal, like `qb`.
Use `--port 8765` to choose a port or `--no-open` to open the printed link yourself.
Keep the link private. It contains the access token. Stop the server with `Ctrl-C`.

The panel reads the quota by itself, like the terminal panel. The page is updated every second while you look at it, without using AI quota. A slow computer updates less often, at least every five seconds. Spend uses the same local logs and cache as the terminal.
The tabs are at the side on a computer and at the bottom on a phone. Their signs show your quota, running jobs and spending as they are. While you type on a phone, the bar becomes smaller. The number keys from `1` to `9` open the tabs in order, then the provider accounts and other pages. Use the arrow keys on the tabs and `Escape` to close a menu or go back.

- **General** shows one card for each provider, with the average quota left after reservations and the time of the next reset. Open the card to see every account. The small bars below show all accounts at once. They lead to the page of the provider, where you can show only the accounts that need attention. Only accounts with readings count toward each average. Look here for full accounts, late jobs and weekly quota about to expire.
- **Update quotas** reads all accounts of all providers now, without using AI quota. You also find it on the account pages and under the model name in **Chat**, on the computer and on the phone. For half a minute the panel then shows what changed.
- Tap a manager’s question to open it in **Chat**. In **Managers**, choose **Change order** to show or hide the arrows. These two tabs appear when the relay is available.
- In **To-do**, choose **Start** beside a task. Open **•••** to finish or drop it.
- Switch between the list and board in **Jobs**, or show only waiting, running or late jobs. The line on a bar marks the expected time. Open a job for files, checks, tokens and estimated cost.
- Open **Settings** with the sliders button to change the language or choose System, Light or Dark. The browser remembers both choices in cookies. Pair a phone here on the computer. On your phone you can turn on notices.
- New here? **General** shows your next step, one at a time. **Guide** in Settings lists what you can do, with the text to copy.
- Change projects with the name at the top left, on the computer and on the phone. A project joins the list when you open its panel once. To choose the projects for the phone yourself, turn off **Add projects automatically** in Settings.
- Turn on **Start with my chat** in Settings to use your phone without opening the panel first. The phone connection then starts when you open a chat in a project with Quebee.

The clock follows the server’s time. If the connection drops or eight seconds pass without a new reading, **Last update** shows the time of the last reading.

For screenshots, add `--demo`. It shows only invented data and skips your project and logs.

## Spend

The tab adds up the tokens in the local logs of the last 30 days and prices them as API calls.
You do not pay this amount. It shows what your subscriptions are worth. For a plain list, run:
```sh
python3 -B skills/qb-benchmarks/scripts/spend.py --workspace . --days 30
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
| Sohbette | `/qb-panel` | `/qb-panel t` |
| Terminalde | `qb` | `qb t` |

Codex'te `!qb` yaz. Codex `/` işaretini kendi komutlarına ayırdığı için beceri orada `$qb-panel` adını alır. Beceriyle açarken korumalı alanı paneli engellediği için Codex onayını ister.
Claude Code veya Codex'in terminal sürümünde `!qb` paneli model kullanmadan hemen açar. `qb`, bulunduğun klasörün projesini açar. Ev klasöründeysen Quebee'nin son kurulduğu projeyi açar.
Terminali kapatsan da tarayıcı paneli çalışır. Sayfasını kapattıktan on dakika sonra kendisi durur.
Dil bir kez `qb --lang tr` ile seçilir, sonraki açılışlar bunu hatırlar.

Kurucu ve `/qb-panel`, `qb` komutunu `~/.local/bin` klasörüne veya kabuğun zaten baktığı başka bir klasörüne yazar. Windows'ta yeri `%LOCALAPPDATA%\Microsoft\WindowsApps\qb.cmd`.
Kabuk komutu bulamazsa sohbette yöneticine sor, klasörü `PATH`'e ekleyebilir. `qb` adlı başka bir programın üzerine yazılmaz. Komutu istemiyorsan `ORCHESTRATION_NO_COMMAND=1` ayarla.

## Terminal paneli

`qb t` bu betiği başlatır. Diğer seçenekler için doğrudan kullan.
```sh
python3 -B skills/qb-benchmarks/scripts/panel.py --workspace . --interval 5 --lang tr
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

Panel açıkken bütün hesapların kotasını kendiliğinden, hesap bu bilgisayarda kullanılır kullanılmaz okur. Denememizde Codex ve Quebee'nin çalıştırdığı Claude yeni yüzdeyi bir saniye içinde gösterdi. Sen bakarken panel Gemini kotasını hemen, ardından kullanımdan bir ve üç saniye sonra yeniden okur. Google'ın sayıyı güncellemesi birkaç saniye sürebilir. Kullanılmayan hesaba bir iki dakikada bir bakılır. Quebee eklentisi kuruluysa Claude Code yüzdesini her yanıttan sonra ve çalışırken her değiştiğinde iletir. Denememizde bu yaklaşık bir saniye sürdü. Bunun için Claude Code 2.1.286 veya daha yenisi gerekir. Eklenti yoksa Quebee sormak zorundadır. Claude sık soruları reddettiği için uzun işte sayı yaklaşık iki dakikada bir değişir. claude.ai'deki veya başka bir bilgisayardaki kullanım da yalnızca Quebee sorunca görünür. Bunun için model kullanmaz. `r` hepsini hemen okur.
Projedeki hesapların ölçümü `.orchestration/provider-state.json` dosyasına yazılır. 15 dakikadan eskiyse rengi solar.
Quebee profili olmayan bir projede panel, bu bilgisayardaki girişleri bulup gösterir. O projeye hiçbir şey yazmaz. Codex kotasını yalnızca çalışırken bildirir, bu yüzden o değer eski kalabilir.

İlk satırlar durumunu anlatır. "Bu hızla" tahmini için panel açıkken en az on dakika arayla iki ölçüm gerekir.
Haftalık kota 24 saat içinde yenilenecekse ve en az %20'si duruyorsa panel bunu söyler, çünkü kalanı yanar.
`codex_pool.py select` böyle bir Codex hesabını önce kullanır.

Bildirimler sen `n` tuşuna basana kadar kapalıdır. Sonra panel açıkken bir iş bittiğinde veya seni beklediğinde haber gelir.
macOS `osascript`, Windows kendi bildirimini, Linux `notify-send` kullanır. macOS, Script Editor için izin isteyebilir.

## Tarayıcı paneli

```sh
python3 -B skills/qb-benchmarks/scripts/web_panel.py --workspace .
```

Panel tarayıcında açılır. Yalnızca `127.0.0.1` adresinde dinler ve boş bir bağlantı noktası seçer.
`--background` eklersen `qb` gibi terminale bağlı kalmaz.
Bağlantı noktasını seçmek için `--port 8765`, yazdırılan bağlantıyı kendin açmak için `--no-open` kullan.
Bağlantı erişim anahtarını içerir. Kimseyle paylaşma. Sunucuyu `Ctrl-C` ile durdur.

Panel, terminal paneli gibi kotayı kendisi okur. Sayfa sen bakarken her saniye yenilenir ve bunun için yapay zekâ kotası harcamaz. Yavaş bir bilgisayarda aralık en fazla beş saniyeye çıkar. Harcama için terminalle aynı yerel kayıtları ve önbelleği kullanır.
Sekmeler bilgisayarda üstte, telefonda altta durur. Telefonda yazarken gizlenir. `1` ile `9` arasındaki tuşlar sırayla sekmeleri ve ardından sağlayıcı hesapları gibi sayfaları açar. Sekmeler arasında ok tuşlarıyla gez. Geri dönmek veya menüyü kapatmak için `Escape` tuşuna bas.

- **Genel**, ayrılan miktar düşüldükten sonra kalan kotayı gösterir. Sağlayıcıyı seçince her hesabın payını kendi renginde ve yenilenme süresini görürsün. Her dönem için yalnızca ölçümü olan hesaplar ortalamaya girer. Dolu hesaplar, geciken işler ve yakında silinecek haftalık kota ilgili bilginin yanında gösterilir.
- Yöneticinin sorusuna dokununca **Sohbet** o soruda açılır. **Yöneticiler** sayfasında okları göstermek veya gizlemek için **Sırayı değiştir**’i seç. Bu iki sekme devir özelliği varsa görünür.
- **Yapılacaklar** bölümünde görevin yanındaki **Başlat**’ı seç. Bitirmek veya bırakmak için **•••** menüsünü aç.
- **İşler**’i liste veya pano olarak görebilirsin. Dosyalar, kontroller, token ve tahmini maliyet için işi aç.
- Dil ve görünüm için sağ üstteki düğmeyle **Ayarlar**’ı aç. Sistem, Açık veya Koyu seçebilirsin. Tarayıcı iki tercihini de çerezlerde saklar. Bilgisayardan telefonunu burada bağla. Telefonda bildirimleri açabilirsin.
- Yeni misin? **Genel** sayfası sıradaki adımını tek tek gösterir. Ayarlar'daki **Rehber** yapabileceklerini, kopyalayacağın metinle birlikte listeler.
- Bilgisayarda ve telefonda sol üstteki addan proje değiştir. Bir projenin panelini bir kez açınca proje listeye girer. Telefondaki projeleri kendin seçmek istersen Ayarlar'da **Projeleri otomatik ekle**'yi kapat.
- Telefonu paneli açmadan kullanmak için Ayarlar'da **Sohbetimle birlikte başlat**'ı aç. Quebee'li bir projede sohbet açınca telefon bağlantısı da başlar.

Saat sunucunun saatine göre işler. Bağlantı kesilirse veya sekiz saniye boyunca yeni ölçüm gelmezse **Son güncelleme** son ölçümün saatini gösterir.

Ekran görüntüsü için `--demo` ekle. Bu mod yalnızca örnek verileri gösterir, projeni ve kayıtlarını okumaz.

## Harcama

Bu sekme son 30 günün yerel kayıtlarındaki tokenları toplar ve API fiyatıyla hesaplar.
Bu parayı ödemezsin; aboneliklerinin karşılığını gösterir. Düz liste için:
```sh
python3 -B skills/qb-benchmarks/scripts/spend.py --workspace . --days 30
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
