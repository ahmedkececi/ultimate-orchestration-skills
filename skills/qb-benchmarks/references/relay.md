# Manager relay and phone

The AI in your chat manages the project. When its quota ends, the chat stops. With the relay on, another AI from a different quota takes over with the handover note, starts workers, checks their results and goes on. You can talk to it in the panel, also from your phone.

## Turn it on

1. Open the panel with `qb` and choose **Managers**. The project must be set up with Quebee first.
2. Turn on **Hand over automatically when quota runs out**. Choose **Change order** to show the arrows, move the accounts and choose it again to hide the arrows. Switch off accounts you do not want. If you only want to write to your chat from the panel or phone, turn on **Write to your chat from here** instead. No other AI then takes over by itself: when the quota ends, your chat waits until it renews, and unfinished work goes on when you write again. **Hand over now** still works.
3. Choose when it asks you:

| | Ask me | Approve for me | Full access |
| --- | --- | --- | --- |
| Decisions about the work | asks | decides itself | decides itself |
| Commit | asks | does it | does it |
| Push, release | asks | asks | does it, for eight hours |

**Ask me** is the default. You can change it at any time in **Chat**, next to the model name. It stays when another manager takes over. After eight hours **Full access** goes back to **Approve for me** by itself. It counts only for the branch you are on, which must be connected to an online repository.

Before a push you see the target, the number of commits and files, and whether Quebee checked all changes. A yes counts once and only for exactly that content. If a file, the branch or the online copy changes meanwhile, it asks again. Meanwhile the manager goes on with work that does not depend on your answer.

The terminal panel has a simpler Managers page: you can switch handover on or off, reorder or toggle accounts, pick a model, change the mode, hand over, answer open questions and send a message. It shows only the latest answer or open question, with no chat history, and its **Full access** confirmation does not name the branch. Commands work too: `qb relay on`, `chat` (without handover), `order`, `move POOL up`, `use POOL off`, `model POOL MODEL`, `effort POOL high`, `fast POOL on`, `adapt on`, `mode ask`, `mode auto`, `mode full --hours 8`, `handover`, `fresh`, `pause`, `resume`, `stop`, `back`, `off`.

Before pushing, Quebee runs your Git `pre-push` hook with a limit of five minutes. If the outgoing work changed the hook folder, review it and push by hand. Quebee looks for the usual `filter=lfs` setting in committed `.gitattributes` files. It can miss custom rules. If that setting is present and the hook is missing, install Git LFS and push by hand.

## Handover order

On the computer, choose **Add with an API key** under the list. [Try the models](connect-ai.md) first.
Only those that pass appear here. The account starts off. You can turn it on and move it on your
computer or phone. It spends your money or tokens and sends your chat and project files to the provider.
Quebee reads the local budget and marks the account full at 90% spent. Removing the account during work
starts a handover if automatic handover is on.

Tick **Automatic** and Quebee chooses the best account at every handover. Just before, it asks all switched-on subscriptions for their quota again, because your manager may have used them for work meanwhile. It keeps no order. Ready accounts come first, by soonest renewal, then most quota left, using whichever quota has less left (short or weekly). Next come accounts with 20% or less left or at their limit, then ready API accounts, then full, protected, closed and signed-out accounts, followed by those with unknown quota. Switched-off accounts stay off and come last. While it is on, you do not move accounts or choose who takes over. Your own order comes back when you turn it off. It is off at first.

Some Claude plans, such as Pro, bill Fable to usage credits. **May use usage credits** under Managers decides whether Quebee may use such a model as manager or worker. It is off at first, holds for all your projects and only shows up when one of your accounts needs it.

Quebee decides this for each account from Claude's own quota answer, not from the name of the plan. If the answer lists a weekly quota for Fable, also an unused one, the plan includes it: the panel shows what is left, and Quebee stops there. If it does not, Fable is not offered. Without a complete answer from the last two hours, Quebee waits for one.

If credits are on in your Claude account but not allowed here, Quebee hands over with 5% left even at a limit of 0%, and it stops a job as soon as Claude reports that it is spending credits. A single request can still cross that line. To rule that out, turn credits off in Claude's own settings.

Without the panel, use `relay.py credits on` or `relay.py credits off`.

Tap the limit under an account, for example **Hand over at 5% left**. Quebee normally hands over at 5% left to the next account in order. You can choose another percentage and a specific account. With **0%** the account works until its quota has ended, so the handover can come in the middle of an answer. The next account goes on from there. For example, if is1 hands over to is4 at 15% and is4 cannot work, Quebee follows the order. If no account has more than its own limit left, the chat goes on until 5% is left.

## Continue the same chat from your phone

With **Write to your chat from here** on, write once in the app chat that manages the project. **Chat** shows its name, the latest answer and each new answer. You can leave your desk and keep writing here, including replies to a quote. **Hand over now** is for switching to another account.

- **Waiting** tells you why the message is still here. **Delivered** means the chat received the message. If its quota runs out before it finishes, the next manager gets the unfinished request.
- During work the chat reads your messages at its next tool call, model request or stopping point. Idle Claude Code listens in the background without asking a model, also while another manager works. An idle Codex or Antigravity chat takes the message in the app as if you had typed it there. Codex looks for such messages only every ten seconds. In the ChatGPT app on macOS, Quebee asks it to look at once (0.3 to 1.1 seconds in our trial). That link is not documented by OpenAI. If it stops working, the message arrives up to ten seconds later, as in a terminal and on Windows. For Antigravity, Quebee adds a small helper named **Quebee panel** on the app's **Automations** page. If you turn it off there, it stays off, and the message waits until the chat works again.
- When the app is closed, Quebee goes on with the same conversation in the background, with the same account, model, thinking level and project hooks. You find everything in the app when you open it again. Quebee first makes sure that the app has gone. If it cannot tell, or if Antigravity cannot open the conversation, the message waits. The computer must stay on.
- A chat in a terminal works the same way in Claude Code and Codex. Antigravity runs its helper only in the app, so Quebee asks an `agy` chat to keep a small command (`.orchestration/panel-listen.py`) running in the background. It ends when you write in the panel, and that wakes the chat. If you refuse or stop it, the message waits until you write in the chat or close it.
- When Claude Code or Codex asks for permission, tap the phone notice and check the app, tool and command or file in **Chat**. **Allow** or **Deny** applies once to that call. Quebee hides common secrets and marks shortened text. A chat message cannot give permission. After ten minutes without an answer, background work gets a refusal.
- With the app open, Quebee waits only after a message from the panel or while `/qb-awake` is on. Otherwise use the app as usual. Codex shows its own prompt after hooks finish. Background runs keep the chat’s permissions or stricter limits. A rule or managed check can still block the call. Antigravity does not tell its hook when it would ask, so its permissions stay in the app.

The panel can show an answer as soon as the app saves it in the transcript, even while the turn is still open. Quebee reads only assistant text from the main conversation. It skips private reasoning, tool output and other agents. The panel marks shortened answers. Some clients save only the final answer. Quebee uses that answer when the transcript is missing or late. Codex may ask you to trust new project hooks in `/hooks`.

The Antigravity helper only calls the chat, with a short line such as "New message from the Quebee panel". The chat's own hook then brings your message, so its text never appears on a command line. To remove the helper, turn off **Quebee panel** in **Automations**, quit Antigravity and delete `~/.gemini/config/sidecars/qb-panel/`. The relay can recreate the files, so leave the helper disabled.

## Model, thinking level and context

Press the model name under the message field in **Chat**. The choices belong to that account and count from the manager's next step. They do not change the workers, whose model Quebee picks for each job.

While your own chat manages, the same place shows its model, thinking level and context, and you can change the first two for that chat:

- **Claude Code**: at once, or when the present answer is finished. If the panel asks you to restart Claude Code, it has not loaded the new module of Quebee yet.
- **Antigravity**: with the next message you send from the panel.
- **Codex**: at once in a terminal, also the speed. The ChatGPT app shares a chat it has open with no other program. The panel tells you when you have to change it there.

When a chat gets long, two buttons help:

- **Refresh now** goes on in a new conversation of the same app, with the same model. Quebee hands over the last messages, the handover note, the open work and the place of the old conversation. No model writes that, and the panel shows one chat. A small model of the same provider lists your decisions in the background while the chat is idle, so older ones come along too. Quebee keeps a line only if your own words prove it. When your message touches something older, the manager gets the old messages about it. It can also search all of them with `relay.py recall`. Claude Code stays in the same window. Its old conversation is still there under `/resume`. An open Codex window keeps the old conversation, and the chat goes on in the panel.
- **Compact** shortens the same conversation to a summary, as `/compact` does. Details can get lost. In our [measurement with Codex](https://github.com/ahmedkececi/quebee/tree/main/evals/refresh), refreshing used about 90% fewer tokens up to the first answer, and the manager followed all 20 old decisions we tested.

Turn on the switch above them and Quebee refreshes by itself after an answer, once 300K tokens or 80% of the model's room are full. In Codex it does so only while you write from the panel. Refreshing waits until running jobs are finished. The switch is off at first. Antigravity shortens its chats by itself.

The rest of this list is about a manager that took over:

- **Thinking level** starts at the level we recommend for the model. Lower it to save quota, raise it for harder work. The manager can change it by itself if you allow that.
- **Speed** is only there for Codex. [Fast uses twice the quota](https://learn.chatgpt.com/docs/pricing#speed-multipliers) with Astra 6.3 and Sol 6.2. It is off by default and pauses when 10% of the quota is left. Claude's fast mode is not offered, because on subscriptions [it needs paid usage credits](https://code.claude.com/docs/en/fast-mode).
- **Context** shows how full the manager's memory of this session is. At 300K tokens, or at 80% if the model has less room, the same manager goes on in a fresh session with its handover note. Running jobs are not touched. **Refresh now** does it earlier. The size for Antigravity comes from Google's documents, because the program does not report it. With a manager that runs in Claude Code, also over an API, **Compact** shortens its conversation instead. Codex and Antigravity managers can only be refreshed.
- Codex "ultra" and Claude "ultracode" are not offered. They start their own helpers, which Quebee could neither see nor count.

The same sheet shows the quota left in every account.

## What happens

- Automatic handover applies to your own chat and to the manager that takes over. Five points before the limit (normally at 10% left), the manager is asked to refresh the note and start nothing new. With 0% it goes on working and only keeps the note up to date. Quebee also hands over if the app reports a quota limit or hangs. If you stop the chat yourself, nothing takes over.
- A long command, a subagent or an open permission question does not count as a hang in Claude Code and Codex.
- **Hand over now** does it at once, also after the work is finished. To choose the account yourself, press the model name in Chat and pick it under **Manager**, or press **Hand over to it now** under its handover limit in Managers. **My own chat** in the same list brings the project back to you.
- In **Chat** you see what each manager says and can write to it. The steps in between are one line that opens. Your old chat only reads until you take the project back.
- Scroll up to read earlier messages, even after a context refresh or a change of manager. Select a passage, tap **Quote** and write your reply in the small box. The quote then waits above the message box. Tap it to change your reply or remove it. You can add up to ten and a general message, and send all of it together. Tap a sent quote to return to the original.
- Tap the pencil under one of your messages to edit it. If nobody has read it yet, only the new version is sent. Otherwise the panel folds the old part. In the Claude desktop app, Claude then really forgets that part, and one line such as "Edited · 4 earlier messages" stays in its place. Click it to see the old messages again. Small gaps and a line about the compacted session stay too, because the app draws them itself. In a terminal, in Codex and Antigravity, for the first message of a chat, or when this does not work, the chat is told to ignore the old part, and the app shows the new version below the old messages. If you go back to a message in the app itself and write it again, the panel folds that part too, with your next message. If you undo it in the app, the part comes back. File changes stay as they are.
- The new manager never changes files itself. It asks a program on your computer to start workers, run checks and commit accepted files. That program asks you first where your choice says so. If a Git hook of your project changes files during a commit, it does not commit and tells the manager.
- The relay recognises common test, lint, type check and build commands with simple targets. It checks command names and arguments. It cannot tell what a project script does. Hook warnings check common settings and cannot tell whether the client trusts the hooks.
- After a mere answer it says nothing more. When work is finished it tells you, and asks who should manage the project from now on: your own chat, which then takes over from the new state, or the present manager. You can also skip the question and write the next job. If your own chat still has no quota, it says when that renews and asks then. It never interrupts the work for this question. With **Approve for me** or **Full access** it does not stop for questions.
- After three handovers without finished work, or when every quota is full, it stops or waits and tells you.

The computer must stay on. Quebee keeps it from falling asleep by itself while a manager works or waits. While your own chat manages, write `/qb-awake` before you leave, or tell the chat that you are leaving. Closing the lid of a laptop still stops everything. Managers and workers can use subscriptions or API accounts you allow. Quebee never buys credits.

Quebee hides likely secrets from checks and Git hooks by default. [Project permissions](run.md) can allow individual settings. The relay still blocks paid API keys. The filter can miss secrets. A check runs as you and can still read files in your home folder, including `~/.aws`.

## Phone

The panel becomes an app on your phone, with notices. It uses [Tailscale](https://tailscale.com), a private connection between your own devices. Nothing is open to the internet.

1. Install Tailscale on the computer and the phone and sign in to both with the same account.
2. On the computer open **Settings**, then **Connected phones**. Choose **Show QR** and scan it with the phone’s camera.
3. Add the page to the home screen and open Quebee there. If it asks for a code, choose **Get a code** beside your phone on the computer. On your phone, open **Settings** and tap **Turn on notices**. Choose the project here if you have several.

You do this once. A paired phone controls every project in its list. A project joins when you open its panel or turn on its relay, unless you turn off **Add projects automatically**. It can approve a push or release and turn on **Full access**. Its cookie lasts one year and renews on use. When Tailscale Serve supplies a login, Quebee links the phone to that login at pairing or on its next visit. Remove a phone in the same place. After a restart of the computer, open the panel or start the relay once, or turn on **Start with my chat**.

## What is stored and sent

Each API manager uses a private folder and a temporary token. The app gets no API key or personal
settings. Claude can resume its session. Codex starts each turn from the note and recent messages
to avoid counting old tokens again. API managers use the default thinking level, with no fast mode
or background model. `qb relay forget` also removes their folders and choices.

While the relay is on, your messages to the manager, its answers, the handover note and session names are kept in your user folder (`~/.config/quebee/relay/`), with common secrets hidden. They are not in the project and not in Git. At a handover the note and the latest messages go to the next manager's provider, so turn off the managers that must not see them. The small model that lists your decisions belongs to the provider of the manager and reads only your messages and the questions and quotes they answer. Read messages are deleted after 30 days unless a saved quote or a listed decision still links to them. `qb relay off` and then `qb relay forget` deletes everything at once.

Phone notices go through the push service of Apple, Google or Mozilla without any text. The phone reads the text from your computer.

When a manager asks a question, tap the notice to open it in Chat. On Android you can also answer with the buttons in the notice, if there are not more options than the browser can show (usually two). iPhone does not allow buttons in the notices of web apps. For a push or release there are no buttons, so that you see the details first. The buttons were not yet tried on a real Android phone.

# Yönetici devri ve telefon

Projeyi sohbetindeki yapay zekâ yönetir. Kotası bitince sohbet durur. Devir açıksa başka kotadan bir yapay zekâ devir notuyla yönetimi alır, işleri başlatır, sonuçları kontrol eder ve devam eder. Onunla panelden, telefonundan da konuşabilirsin.

## Açmak için

1. `qb` ile paneli aç ve **Yöneticiler** sekmesine geç. Önce projede Quebee kurulu olmalı.
2. **Kota bitince otomatik devret** ayarını aç. **Sırayı değiştir**’i seçip oklarla hesapları sırala. Tekrar seçince oklar gizlenir. İstemediğin hesapları kapat. Yalnızca panelden veya telefondan sohbetine yazmak istiyorsan bunun yerine **Sohbetine buradan yaz** ayarını aç. O zaman kimse kendiliğinden devralmaz: kota bitince sohbetin, kota yenilenene kadar bekler, yarım kalan iş sen yeniden yazınca sürer. **Şimdi devret** yine çalışır.
3. Sana ne zaman soracağını seç:

| | Bana sor | Benim yerime onayla | Tam yetki |
| --- | --- | --- | --- |
| İşle ilgili kararlar | sorar | kendi karar verir | kendi karar verir |
| Commit | sorar | kendisi yapar | kendisi yapar |
| Yükleme, yayın | sorar | sorar | sekiz saat boyunca kendisi yapar |

Başta **Bana sor** seçilidir. Bunu istediğin zaman **Sohbet**'te, model adının yanından değiştirebilirsin. Yönetici değişse de seçimin kalır. **Tam yetki** sekiz saat sonra kendiliğinden **Benim yerime onayla**'ya döner. Yalnızca o anki dalın için geçerlidir ve dalın çevrimiçi bir depoya bağlı olması gerekir.

Yüklemeden önce hedefi, commit ve dosya sayısını ve Quebee'nin bütün değişiklikleri kontrol edip etmediğini görürsün. İzin bir kez ve yalnızca o içerik için geçerlidir. Bu arada bir dosya, dal veya çevrimiçi kopya değişirse yeniden sorulur. Yönetici bu sırada yanıtına bağlı olmayan işlere devam eder.

Terminal panelinde daha sade bir Yöneticiler sayfası var: devri açıp kapatabilir, hesapları sıralayabilir veya kapatabilir, model ve kip seçebilir, devredebilir, açık soruları yanıtlayabilir ve mesaj gönderebilirsin. Yalnızca son yanıtı veya açık soruyu gösterir, sohbet geçmişi yoktur ve **Tam yetki** onay sorusunda dal adı yazmaz. Komutlar da çalışır: `qb relay on`, `chat` (devirsiz), `order`, `move HAVUZ up`, `use HAVUZ off`, `model HAVUZ MODEL`, `effort HAVUZ high`, `fast HAVUZ on`, `adapt on`, `mode ask`, `mode auto`, `mode full --hours 8`, `handover`, `fresh`, `pause`, `resume`, `stop`, `back`, `off`.

Quebee yüklemeden önce Git `pre-push` kancanı çalıştırır ve en fazla beş dakika bekler. Yüklenecek iş kanca klasörünü değiştirdiyse değişiklikleri inceleyip elle yükle. Quebee, Git'e kaydedilen `.gitattributes` dosyalarında yaygın `filter=lfs` ayarını arar. Özel kuralları gözden kaçırabilir. Bu ayar varsa ve kanca yoksa Git LFS'i kurup elle yükle.

## Devir sırası

Bilgisayarda listenin altındaki **API anahtarıyla ekle** seçeneğine bas. Önce [modelleri dene](connect-ai.md).
Yalnızca denemeyi geçenler görünür. Hesap başta kapalıdır. Bilgisayardan veya telefondan açıp
sırasını değiştirebilirsin. API hesabının parasını veya tokenini harcar. Sohbetin ve proje dosyaların
bu sağlayıcıya gider. Quebee bütçeyi yerel kayıttan okur. %90 harcanınca hesabı dolu gösterir.
Çalışırken hesabı kaldırırsan otomatik devir açıksa başka bir yönetici devralır.

**Otomatik** kutusunu işaretlersen Quebee her devirde o an en uygun hesabı seçer. Hemen öncesinde açık üyeliklerin kotasını yeniden sorar, çünkü yöneticin bu hesapları iş sırasında kullanmış olabilir. Sıra kaydetmez. Önce hazır hesaplar gelir: kısa süreli ve haftalık kotadan daha az kalanı esas alır, kotası en erken yenilenene, eşitlikte en çok kotası kalana öncelik verir. Ardından %20 veya daha az kotası kalan ya da devir sınırına ulaşan hesaplar gelir. Sonra hazır API hesapları gelir. Onları dolu, korumalı, kapalı, oturumu kapalı ve kotası bilinmeyen hesaplar izler. Senin kapattığın hesaplar kapalı kalır ve en sona gider. Kutu işaretliyken hesapları taşımaz, devralacak hesabı seçmezsin. İşareti kaldırınca kendi sıran geri gelir. Kutu başta işaretsizdir.

Pro gibi bazı Claude paketlerinde Fable kullanım kredisi harcar. Quebee'nin böyle bir modeli yönetici veya işçi olarak kullanıp kullanamayacağını Yöneticiler'deki **Kullanım kredisi harcayabilsin** anahtarı belirler. Anahtar başta kapalıdır, bütün projelerinde geçerlidir ve yalnızca bir hesabında gerekiyorsa görünür.

Quebee buna her hesap için paketin adına göre değil, Claude'un kendi kota cevabına göre karar verir. Cevapta Fable için haftalık bir kota varsa, hiç kullanılmamış olsa bile, paket onu içerir: panel kalan payı gösterir, Quebee da dolunca durur. Yoksa Fable sunulmaz. Son iki saatten eksiksiz bir cevap yoksa Quebee yenisini bekler.

Krediler Claude hesabında açık ama burada izinli değilse Quebee, devir sınırı %0 olsa bile %5 kala devreder ve Claude kredi harcadığını bildirdiği anda işi durdurur. Tek bir istek yine de bu sınırı aşabilir. Bunu tamamen önlemek için kredileri Claude'un kendi ayarlarından kapat.

Panelsiz kullanım için `relay.py credits on` veya `relay.py credits off` yazabilirsin.

Hesabın altındaki sınıra dokun, örneğin **%5 kalınca devret**. Normalde %5 kalınca sıradaki hesap devralır. Başka bir yüzde ve devralacak hesabı seçebilirsin. **%0** seçersen hesap kotası tamamen bitene kadar çalışır, bu yüzden devir bir yanıtın ortasında olabilir. Sıradaki hesap oradan sürdürür. Örneğin is1'de %15 kalınca is4 devralacaksa ve o anda is4 çalışamıyorsa Quebee sırayı izler. Kendi sınırının üstünde kotası kalan başka hesap yoksa sohbet %5 kalana kadar sürer.

## Aynı sohbete telefondan devam etmek

**Sohbetine buradan yaz** açıkken uygulamada projeyi yöneten sohbete bir kez yaz. **Sohbet** ekranında uygulamanın adını, son yanıtı ve yeni yanıtları görürsün. Masadan kalkınca buradan yazmaya devam edebilir, bir bölümü alıntılayıp yanıtlayabilirsin. Başka bir hesaba geçmek için **Şimdi devret** seçeneğini kullan.

- **Bekliyor** yazısının yanında mesajın neden beklediğini görürsün. **İletildi** yazıyorsa mesaj sohbete ulaşmıştır. İş bitmeden kota tükenirse sıradaki yönetici yarım kalan isteği de alır.
- Çalışan sohbet, bir araç kullandığında, modele yeniden sorduğunda ya da duracağı sırada mesajlarını okur. Boştaki Claude Code, başka bir yönetici çalışırken de modele sormadan arka planda bekler. Boştaki Codex ve Antigravity sohbeti mesajı, uygulamaya sen yazmışsın gibi alır. Codex bu mesajlara yalnızca on saniyede bir bakar. macOS'teki ChatGPT uygulamasında Quebee hemen bakmasını ister (denememizde 0,3 ile 1,1 saniye). OpenAI bu bağlantıyı belgelemiyor. Çalışmazsa mesaj, terminalde ve Windows'ta olduğu gibi, en geç on saniye sonra ulaşır. Quebee, Antigravity'nin **Automations** sayfasına **Quebee panel** adlı küçük bir yardımcı ekler. Oradan kapatırsan kapalı kalır ve mesaj, sohbet yeniden çalışana kadar bekler.
- Uygulama kapalıysa Quebee aynı sohbete arka planda devam eder. Hesap, model, düşünme seviyesi ve proje kancaları aynı kalır. Uygulamayı yeniden açtığında konuşulan her şeyi orada bulursun. Quebee önce uygulamanın kapandığından emin olur. Emin olamazsa veya Antigravity sohbeti açamıyorsa mesaj bekler. Bilgisayar açık kalmalı.
- Terminalde açtığın Claude Code ve Codex sohbetleri de aynı şekilde çalışır. Antigravity yardımcıyı yalnızca uygulamada çalıştırır. Bu yüzden Quebee, `agy` sohbetinden arka planda küçük bir komut (`.orchestration/panel-listen.py`) çalıştırmasını ister. Panelden yazdığında bu komut biter ve sohbet uyanır. Komuta izin vermezsen veya onu durdurursan mesaj, sen sohbete yazana ya da sohbeti kapatana kadar bekler.
- Claude Code veya Codex izin istediğinde telefon bildirimine dokun. **Sohbet**’te uygulamayı, aracı ve komutu veya dosyayı kontrol et. **İzin ver** veya **Reddet** yalnızca o işlem için bir kez geçerlidir. Quebee yaygın gizli bilgileri maskeler, kısalttığı metni belirtir. Sohbet mesajıyla izin veremezsin. On dakika yanıt gelmezse arka plandaki istek reddedilir.
- Uygulama açıksa Quebee yalnızca son mesajını panelden gönderdiğinde veya `/qb-awake` açıkken bekler. Diğer durumlarda uygulamadan yanıtla. Codex kendi sorusunu kancalar bittikten sonra gösterir. Arka planda sohbetin izinleri ya da daha dar izinler geçerlidir. Kurallar ve kurum politikaları işlemi engelleyebilir. Antigravity ne zaman izin isteyeceğini kancaya bildirmediği için izinler uygulamada kalır.

Uygulama yanıtı sohbet kaydına yazar yazmaz, adım henüz bitmemiş olsa bile panel yanıtı gösterebilir. Quebee yalnızca ana sohbetteki yanıt metinlerini alır. Düşünme adımlarını, araç çıktılarını ve diğer ajanların yazdıklarını atlar. Kısaltılan yanıtları panelde belirtir. Bazı uygulamalar yalnızca son yanıtı kaydeder. Sohbet kaydı yoksa veya geç gelirse Quebee son yanıtı kullanır. Codex yeni proje kancalarına `/hooks` üzerinden izin vermeni isteyebilir.

Antigravity yardımcısı sohbete yalnızca "Quebee panelinden yeni mesaj" gibi kısa bir satır gönderir. Mesajını sohbetin kendi kancası getirir, bu yüzden metin komut satırında görünmez. Yardımcıyı kaldırmak için **Automations** sayfasında **Quebee panel**'i kapat, Antigravity'den çık ve `~/.gemini/config/sidecars/qb-panel/` klasörünü sil. Devir bu dosyaları yeniden oluşturabilir. Bu yüzden yardımcıyı kapalı tut.

## Model, düşünme seviyesi ve bağlam

**Sohbet**'te mesaj kutusunun altındaki model adına bas. Seçimler o hesaba aittir ve yöneticinin sonraki adımında geçerli olur. Çalışanları etkilemez, onların modelini her iş için Quebee seçer.

Kendi sohbetin yönetirken aynı yerde onun modelini, düşünme seviyesini ve bağlamını görürsün. İlk ikisini o sohbet için değiştirebilirsin:

- **Claude Code**: hemen, cevap yazıyorsa o cevap bitince. Panel Claude Code'u yeniden başlatmanı istiyorsa Quebee'nin yeni modülü orada henüz yüklenmemiştir.
- **Antigravity**: panelden göndereceğin sonraki mesajla.
- **Codex**: terminalde hemen, hız dahil. ChatGPT uygulaması, içinde açık olan sohbeti başka programlarla paylaşmıyor. Orada değiştirmen gerektiğinde panel söyler.

Sohbet uzayınca iki düğme yardım eder:

- **Şimdi tazele**, aynı uygulamada aynı modelle yeni bir yazışmada devam eder. Quebee son mesajları, devir notunu, açık işleri ve eski yazışmanın yerini aktarır. Bunu hiçbir model yazmaz, panel de tek bir sohbet gösterir. Sohbet boştayken aynı sağlayıcının küçük bir modeli arka planda kararlarını listeler, böylece eskiler de gelir. Quebee bir satırı ancak kendi sözlerin onu doğruluyorsa saklar. Mesajın eski bir konuya değinirse yönetici o konudaki eski mesajları alır. Hepsinde `relay.py recall` ile arama da yapabilir. Claude Code aynı pencerede kalır, eski yazışma `/resume` altında durur. Açık bir Codex penceresi eski yazışmada kalır, sohbet panelde sürer.
- **Sıkıştır**, `/compact` gibi aynı yazışmayı bir özete indirir. Ayrıntılar kaybolabilir. [Codex ile yaptığımız ölçümde](https://github.com/ahmedkececi/quebee/tree/main/evals/refresh) tazeleme, ilk cevaba kadar yaklaşık yüzde 90 daha az token harcadı ve yönetici denediğimiz 20 eski kararın hepsine uydu.

Üstlerindeki düğmeyi açarsan 300 bin token veya modelin yerinin yüzde 80'i dolunca Quebee cevaptan sonra kendisi tazeler. Codex'te bunu yalnızca panelden yazarken yapar. Tazeleme, çalışan işlerin bitmesini bekler. Bu düğme başta kapalıdır. Antigravity sohbetlerini kendisi kısaltır.

Listenin kalanı devralan yönetici içindir:

- **Düşünme seviyesi**, model için önerdiğimiz seviyeyle başlar. Kota kazanmak için düşür, zor iş için yükselt. İzin verirsen yönetici de kendisi değiştirebilir.
- **Hız** yalnızca Codex'te var. [Hızlı mod](https://learn.chatgpt.com/docs/pricing#speed-multipliers) Astra 6.3 ve Sol 6.2'de iki kat kota harcar. Kapalı gelir ve kotanın yüzde 10’u kalınca durur. Claude'un hızlı modu yok, çünkü üyeliklerde [ücretli kullanım kredisi istiyor](https://code.claude.com/docs/en/fast-mode).
- **Bağlam**, yöneticinin bu oturumdaki belleğinin ne kadar dolduğunu gösterir. 300 bin tokenda, modelin yeri daha azsa yüzde 80'inde, aynı yönetici devir notuyla temiz bir oturumda devam eder. Çalışan işlere dokunulmaz. **Şimdi tazele** bunu daha erken yapar. Antigravity'nin sınırı Google'ın belgelerinden alınır, çünkü program bunu bildirmiyor. Claude Code ile çalışan yöneticide (API hesabı da olabilir) **Sıkıştır** yazışmayı özete indirir. Codex ve Antigravity yöneticileri yalnızca tazelenir.
- Codex "ultra" ve Claude "ultracode" sunulmaz. Kendi yardımcılarını başlatırlar ve Quebee bunları göremez, kotalarını sayamaz.

Aynı yerde her hesabın kalan kotasını da görürsün.

## Neler olur

- Otomatik devir hem kendi sohbetin hem de devralan yönetici için geçerlidir. Sınıra beş puan kala (normalde %10 kalınca) Quebee yöneticiden devir notunu yenilemesini ve yeni işe başlamamasını ister. %0'da ise çalışmayı sürdürür, yalnızca notu güncel tutar. Uygulama kota uyarısı verirse veya takılırsa da iş devredilir. Sohbeti sen durdurduysan kimse devralmaz.
- Claude Code ve Codex'te uzun süren bir komut, çalışan bir alt ajan veya açık kalan bir izin sorusu takılma sayılmaz.
- **Şimdi devret** bunu hemen yapar, iş bittikten sonra da çalışır. Hesabı kendin seçmek için Sohbet’te model adına basıp **Yöneten** listesinden seç. Yöneticiler’de hesabın devir sınırının altındaki **Şimdi buna devret** de aynı işi görür. Listedeki **Kendi sohbetim** projeyi sana geri verir.
- **Sohbet** sekmesinde her yöneticinin yazdıklarını görür, ona yazabilirsin. Aradaki adımlar tek satırdır, dokununca açılır. Projeyi geri alana kadar eski sohbetin yalnızca okur.
- Bağlam tazelense veya yönetici değişse de yukarı kaydırarak eski mesajları okuyabilirsin. Bir bölümü seçip **Alıntıla**'ya dokun ve yanıtını açılan küçük kutuya yaz. Alıntı mesaj kutusunun üstünde bekler. Yanıtını değiştirmek veya alıntıyı kaldırmak için üstüne dokun. En çok on alıntı ve genel bir mesaj ekleyip hepsini birlikte gönderebilirsin. Gönderdikten sonra alıntıya dokunarak asıl mesaja dön.
- Bir mesajını düzenlemek için altındaki kaleme dokun. Mesajı henüz kimse okumadıysa yalnızca yeni hâli gider. Okunduysa panel eski bölümü katlar. Claude masaüstü uygulamasında Claude o bölümü gerçekten unutur ve yerinde "Düzenlendi · önceki 4 mesaj" gibi bir satır kalır. Satıra basınca eski mesajlar yeniden görünür. Küçük boşluklar ve sıkıştırılmış oturum satırı da kalır, çünkü onları uygulama kendisi çizer. Terminalde, Codex ve Antigravity'de, sohbetin ilk mesajında ya da bu yapılamadığında sohbete eski bölümü yok sayması söylenir ve uygulama yeni hâlini eski mesajların altında gösterir. Uygulamanın kendisinde bir mesaja geri dönüp yeniden yazarsan panel bir sonraki mesajında o bölümü de katlar. Uygulamada bunu geri alırsan bölüm yeniden görünür. Dosya değişiklikleri olduğu gibi kalır.
- Yeni yönetici dosyaları kendisi değiştirmez. İşleri başlatmayı, kontrolleri ve kabul edilen dosyaların commit edilmesini bilgisayarındaki bir programdan ister. O program, seçimine göre gereken yerde önce sana sorar. Projendeki bir Git kancası commit sırasında dosyaları değiştirirse commit etmez ve bunu yöneticiye bildirir.
- Devir, basit hedefli yaygın test, lint, tür denetimi ve derleme komutlarını tanır. Komut adını ve bağımsız değişkenleri denetler. Proje betiğinin ne yaptığını bilemez. Kanca uyarısı yaygın ayarlara bakar. İstemcinin kancalara güvenip güvenmediğini bilemez.
- Yalnızca bir soruyu yanıtladıysa başka bir şey demez. İş bitince haber verir ve projeyi bundan sonra kimin yönetmesini istediğini sorar: son durumdan devam edecek olan kendi sohbetin mi, şimdiki yönetici mi? Soruyu geçip yeni bir iş de yazabilirsin. Kendi sohbetinin kotası hâlâ doluysa ne zaman yenileneceğini söyler ve o zaman sorar. Bu soru için çalışmayı hiç bölmez. **Benim yerime onayla** ve **Tam yetki** seçiliyken soru için durmaz.
- Biten iş olmadan üç devir yapılırsa veya tüm kotalar doluysa durur ya da bekler ve sana haber verir.

Bilgisayar açık kalmalı. Bir yönetici çalışırken veya beklerken Quebee bilgisayarın kendiliğinden uyumasını önler. Projeyi kendi sohbetin yönetiyorsa çıkmadan önce `/qb-awake` yaz veya sohbete çıktığını söyle. Dizüstü bilgisayarın kapağını kapatırsan yine her şey durur. Yönetici ve işçiler izin verdiğin üyelikleri veya API hesaplarını kullanabilir. Quebee hiçbir zaman kredi satın almaz.

Quebee gizli görünen ortam değişkenlerini varsayılan olarak kontrollerden ve Git kancalarından saklar. [Proje izinleriyle](run.md) tek tek ayarlara izin verebilirsin. Devir sırasında ücretli API anahtarları yine engellenir. Filtre bazı gizli bilgileri kaçırabilir. Kontrol senin yetkilerinle çalışır ve ev klasöründeki dosyaları, örneğin `~/.aws` içeriğini okuyabilir.

## Telefon

Panel, telefonunda bildirim gönderen bir uygulama olur. Kendi cihazların arasında özel bağlantı kuran [Tailscale](https://tailscale.com) kullanılır. İnternete açık bir şey yoktur.

1. Bilgisayara ve telefona Tailscale kur. İkisinde de aynı hesapla giriş yap.
2. Bilgisayarda **Ayarlar**’ı aç. **Bağlı telefonlar** bölümünde **QR göster**’i seç ve kodu telefonun kamerasıyla okut.
3. Sayfayı ana ekrana ekle ve Quebee'yi oradan aç. Kod isterse bilgisayarda telefonunun yanındaki **Kod al**’ı seç. Telefonda **Ayarlar**’ı açıp **Bildirimleri aç**’a dokun. Birden fazla proje varsa buradan seçebilirsin.

Bunu bir kez yaparsın. Eşleşen telefon, listesindeki tüm projeleri yönetir. Bir projenin panelini veya devrini açınca proje listeye girer. İstemezsen **Projeleri otomatik ekle**'yi kapat. Yükleme ve yayın izni verebilir, **Tam yetki**'yi açabilir. Telefonun çerezi bir yıl geçerlidir ve her kullanımda yenilenir. Tailscale Serve hesap bilgisini iletirse Quebee telefonu eşleşirken veya ilk ziyarette o hesaba bağlar. Telefonu aynı yerden kaldırabilirsin. Bilgisayar yeniden başlarsa paneli bir kez aç, devri başlat veya **Sohbetimle birlikte başlat** ayarını aç.

## Neler saklanır ve gönderilir

Her API yöneticisi özel bir klasör ve geçici bir erişim kodu kullanır. Uygulamaya API anahtarın ve
kişisel ayarların verilmez. Claude aynı oturumu sürdürebilir. Codex eski tokenleri tekrar saymamak
için her adımda devir notu ve son mesajlarla başlar. API yöneticileri varsayılan düşünme seviyesini
kullanır. Hızlı mod ve arka planda çalışan küçük model yoktur. `qb relay forget` bu hesapların
yönetici klasörlerini ve seçimlerini de siler.

Devir açıkken yöneticiye yazdıkların, cevapları, devir notu ve oturum adları kullanıcı klasöründe (`~/.config/quebee/relay/`) tutulur. Bilinen gizli bilgi türleri gizlenir. Bunlar projede ve Git'te yer almaz. Devirde not ve son mesajlar sıradaki yöneticinin sağlayıcısına gider. Bunları görmemesi gereken yöneticileri kapat. Kararlarını listeleyen küçük model yöneticinin sağlayıcısındandır. Yalnızca senin mesajlarını ve bunların cevapladığı soru ve alıntıları okur. Okunan mesajlar 30 gün sonra silinir, ancak bir alıntının veya listelenen bir kararın dayandığı mesajlar saklanır. Önce `qb relay off`, sonra `qb relay forget` yazarsan hepsi hemen silinir.

Telefon bildirimleri Apple, Google veya Mozilla'nın bildirim hizmetinden metin olmadan geçer. Telefon metni bilgisayarından okur.

Yönetici soru sorunca bildirime dokun, soru Sohbet'te açılır. Android'de bildirimdeki düğmelerle de yanıtlayabilirsin. Bunun için seçenek sayısı tarayıcının gösterebildiğini (genelde iki) geçmemeli. iPhone, web uygulamalarının bildirimlerinde düğmeye izin vermiyor. Yükleme ve yayın için düğme çıkmaz, çünkü önce ayrıntıları görmen gerekir. Düğmeler gerçek bir Android telefonda henüz denenmedi.
