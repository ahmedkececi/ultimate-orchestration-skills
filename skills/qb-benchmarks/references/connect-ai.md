# Connect a model

## From the computer

In the panel, choose **Add with an API key**. You find it under your quotas on **General** and at the end of **Managers**. Choose a provider or enter a trusted
address, with or without `https://` and `/v1`. That server receives the key to list models. Pick
models. Press **Not in the list?** and type part of a name to see matches. Tap one to tick it.
**Continue** selects a single match for you. If several match, choose one first. If none match,
enter the exact name and check the warning before the trial. You can give the
account a name of your own. Otherwise Quebee calls it `DeepSeek-1`, for example. Use Claude Code for Anthropic Messages or Codex for Responses. Install
the matching app first. EVREN wants you to accept its terms of use on its site before the first call.
GLM needs a typed name. For a Qwen workspace, use its own address. Gemini API is left out
because these workers need Messages or Responses, which the Gemini API does not provide.

Set a total USD or token limit. If Quebee does not know a price, it goes on with a token limit only.
With **No limit**, Quebee counts the tokens but never stops the work. Check the estimate before
**Try it**. In a trial, each selected model writes one small file through the app, which takes about
3,000 tokens plus what the model thinks. Quebee checks the file. Even failures can cost money.
The account gets the models that pass. The panel says why another one failed. Spending is Quebee's estimate for this account.
Set a hard cap at the provider. Ask your coordinator to show you the proposed project profile
change and wait for your approval before allowing paid work.

Models that pass also appear in [Managers](relay.md). The account starts off. Turn it on only
if you agree to spend its money or tokens and send your chat and project files to the provider.
The manager and workers share the budget. A manager reads the project and the chat at every step, so it uses many more tokens than a worker. Removing the account also removes it from the handover order.

If a provider has sent nothing for 30 seconds, Quebee sends the request once more and takes the first answer. The provider may charge for both, so both count for the limit. Models on your own computer get only one request.

**New key** replaces the key without a paid test. **Change limit** sets a new total. What was spent still counts. **Remove** deletes the account and its key.
Do this on the computer. Keys stay in the login Keychain on macOS, in a file protected by
Windows DPAPI for your user, or in the Linux key store through `secret-tool`. Without that tool,
the panel warns before using an unencrypted private file (0600). Store failures stop the operation.
Remove the account before moving the project. The key is tied to this computer, project path and account.

API managers and workers get a temporary local address and job token. They never receive the key or
its storage name. A program running as your user could still ask the system key store directly
or read your private files. Use trusted projects and providers.

## From the command line

Run from the project root. Set `S` to the installed `qb-benchmarks/scripts` directory.
Use a pool name per connection and a trusted server and workspace. Keep keys in environment variables.
Never put a key value in a command, prompt, profile or file. Quebee recognises common key prefixes and
the configured key value in addresses and model IDs. It can miss other keys.

Claude uses `/v1/messages` and Codex streams `/v1/responses`. Chat Completions needs a gateway.

```sh
python3 -I "$S/connect_ai.py" add --pool lab --runner claude --base-url https://gateway.example \
  --key-env LAB_KEY --model example-model --limit money --total-usd 50 --input-usd 1 --output-usd 3
python3 -I "$S/connect_ai.py" trial --pool lab --model example-model
```

Use `--runner codex` with a Responses base such as `https://gateway.example/v1`. HTTP,
`--key-env none` and `--limit local` are for loopback only.

- The $50 total stays until spent. `--monthly-usd` resets in UTC. For tokens, use `--limit tokens`
  with `--total-tokens` or `--monthly-tokens` and omit prices. Repeat the trial with `--yes` after review.
- Prices are USD per million. Cache prices default to input. With no price flags, known prices apply on
  exact price-source hosts or catalog or API hosts listed for the maker. Enter gateway prices.
  Repeat `--model` and use
  `--model-price MODEL=INPUT,OUTPUT[,CACHE_READ[,CACHE_WRITE]]` for model prices.
- `--budget NAME` shares a budget across projects on this machine. It defaults to the pool name.
  Use `budget` to check usage and `budget --pool lab --set 75` to raise it without a trial.
  The shared budget keeps its amount. Old cards keep their project ledger.
  A missing or unreadable budget blocks only pools that use it. Restore `api-budgets.json` if possible.
  If it was deleted, use `budget --pool lab --set 25` with the amount left. This cannot recover lost spending records.
  Each start reserves a size-based estimate until usage arrives. Set the real cap at the provider.
  Claude money workers get a cap at the 95% line. A running Codex job can pass the budget.
- For `--limit percent`, enter current percentages before the trial and around each unit.
  `python3 -I "$S/read_quota.py" --source manual --provider lab --five-hour 10 --weekly 20 --write`.

The trial checks the reply, a temporary file, an exhausted limit and key exposure. Each model needs
a pass after a card change. Use `list`, `show --pool lab` or `remove --pool lab`.
Cards and trial results live in `.orchestration/ai-connections.json`.
`rename --pool lab --name "My name"` changes only the shown name. An empty name restores the automatic one.

Add this row to the lane array (or `add` array) under `<!-- orchestration-lanes:v1 -->` in
`.orchestration/project-profile.md`. Match the runner, pool, ID and effort.

```json
{"model":"example-model","effort":"medium","pool":"lab","runner":"claude","roles":["coding"]}
```

```sh
python3 -I "$S/unit.py" start --unit demo --role coding --unit-size xs --owns note.txt \
  --candidate example-model:medium --difficulty easy
python3 -I "$S/connect_ai.py" run --unit demo --prompt 'Write a one-line greeting in note.txt.'
python3 -I "$S/unit.py" finish --unit demo --result accepted --check 'grep -q . note.txt'
```

Run after approval and inspect changes before acceptance. Unscored models need an explicit easy
candidate, publishable data and low stakes. Restricted work needs a score, `--data-class restricted`
on the card and `"restricted_data":true` in the profile. Keep private files out of publishable workspaces.

# Model bağlama

## Bilgisayardan

Panelde **API anahtarıyla ekle** seçeneğini aç. **Genel** sayfasında kotalarının altında ve **Yöneticiler** sayfasının sonunda bulursun. Sağlayıcı seç veya güvendiğin
adresi gir. `https://` ve `/v1` kısımlarını yazman gerekmez. Model listesini almak için anahtar bu
sunucuya gönderilir. Modelleri seç. **Listede yok mu?** yazısına basıp adın bir kısmını yaz.
Eşleşen modellerden birine dokunursan kutusu işaretlenir. Tek eşleşme varsa **Devam et** onu
kendiliğinden seçer. Birden çok eşleşme varsa önce birini seç. Hiçbiri eşleşmezse tam adı yaz
ve denemeden önce uyarıyı kontrol et. Hesaba kendi istediğin adı verebilirsin. Vermezsen Quebee örneğin `DeepSeek-1` der. Anthropic Messages için Claude Code,
Responses için Codex kurulu olmalı. EVREN'de önce kendi sitesinde kullanım şartlarını kabul et.
GLM için adı elle yaz. Qwen çalışma alanın varsa kendi adresini kullan. Gemini API bu iki
biçimi desteklemediği için listede yok.

Toplam dolar veya token sınırı koy. Quebee fiyatı bilmiyorsa yalnızca token sınırıyla devam eder.
**Sınır yok** seçiliyken Quebee tokenleri sayar ama işi hiç durdurmaz. **Dene** düğmesine basmadan önce
tahmini incele. Denemede her model uygulama üzerinden küçük bir dosya yazar, Quebee dosyayı kontrol
eder. Bu yaklaşık 3.000 token ve modelin düşünmesi kadar tutar. Başarısız denemeler bile ücretli olabilir. Geçen modeller hesaba eklenir. Panel, geçmeyenin nedenini söyler. Harcama Quebee'nin bu hesap için tahminidir.
Kesin sınırı sağlayıcıda ayarla. Ücretli işler için yöneticinden proje profilinde yapacağı
değişikliği göstermesini ve onayını beklemesini iste.

Denemeyi geçen modeller [Yöneticiler](relay.md) bölümünde de görünür. Hesap başta kapalıdır.
Yalnızca hesabın parasını veya tokenini harcamayı ve sohbetinle proje dosyalarını sağlayıcıya
göndermeyi kabul ediyorsan aç. Yönetici ve işçiler aynı bütçeyi kullanır. Yönetici her adımda projeyi ve sohbeti okur, bu yüzden bir işçiden çok daha fazla token harcar.
Hesabı kaldırınca devir sırasından da çıkar.

Sağlayıcı 30 saniye boyunca hiçbir şey göndermezse Quebee isteği bir kez daha gönderir ve ilk gelen cevabı alır. Sağlayıcı ikisini de ücretlendirebilir, bu yüzden ikisi de sınıra sayılır. Bilgisayarındaki modellere yalnızca tek istek gider.

**Yeni anahtar** ücretli deneme yapmadan anahtarı değiştirir. **Sınırı değiştir** yeni bir toplam belirler. Önceki harcama da sayılır. **Kaldır** hesabı ve anahtarı siler.
Bu işlemler yalnızca bilgisayarda yapılır. Anahtar macOS'te oturum anahtar zincirinde,
Windows'ta kullanıcıya özel DPAPI ile şifrelenmiş dosyada, Linux'ta `secret-tool` ile sistemin
anahtar deposunda saklanır. Linux'ta bu araç yoksa panel şifresiz özel dosya (0600) kullanmadan
önce uyarır. Depo hatasında işlem durur. Anahtar bu bilgisayara, proje yoluna ve bağlantıya
bağlıdır. Projeyi taşımadan önce hesabı kaldır.

API kullanan yöneticilere ve işçilere geçici bir yerel adres ve işe özel erişim kodu verilir.
Anahtar ve depodaki adı verilmez. Aynı kullanıcıyla çalışan bir program yine de sistemin
anahtar deposuna başvurabilir veya özel dosyalarını okuyabilir. Güvendiğin projeleri ve sağlayıcıları kullan.

## Komut satırından

Proje kökünde çalışın. `S` değişkenini kurulu `qb-benchmarks/scripts` dizinine ayarlayın.
Her bağlantıya havuz adı verin. Güvendiğiniz sunucuyu ve çalışma alanını kullanın. Anahtarı ortamda saklayın.
Anahtar değerini komuta, isteme, profile veya dosyaya yazmayın. Quebee adreslerde ve model kimliklerinde
yaygın anahtar ön eklerini ve ayarlanan anahtarın değerini tanır. Diğer anahtarları gözden kaçırabilir.

Claude `/v1/messages`, Codex akışlı `/v1/responses` kullanır. Chat Completions için ağ geçidi gerekir.

```sh
python3 -I "$S/connect_ai.py" add --pool lab --runner claude --base-url https://gateway.example \
  --key-env LAB_KEY --model example-model --limit money --total-usd 50 --input-usd 1 --output-usd 3
python3 -I "$S/connect_ai.py" trial --pool lab --model example-model
```

`--runner codex` için `https://gateway.example/v1` gibi bir Responses adresi kullanın.
HTTP, `--key-env none` ve `--limit local` yalnızca yerel geri döngü adreslerinde geçerlidir.

- Toplam 50 dolar harcanana kadar geçerlidir. `--monthly-usd` UTC ayına göre yenilenir. Belirteç için
  `--limit tokens` ile `--total-tokens` veya `--monthly-tokens` kullanın. Fiyat gerekmez. Denemeyi inceleyip `--yes` ile tekrarlayın.
- Fiyatlar milyon belirteç başına USD'dir. Önbellek fiyatı varsayılan olarak giriş fiyatıdır. Fiyat seçeneği
  yoksa bilinen fiyat, fiyat kaynağının veya üretici için listelenen katalog ya da API sunucusunda geçerlidir.
  Ağ geçidinin fiyatını girin.
  Modele özel fiyat için `--model` seçeneğini tekrarlayıp `--model-price MODEL=INPUT,OUTPUT[,CACHE_READ[,CACHE_WRITE]]` kullanın.
- `--budget NAME` aynı bilgisayardaki projelerin bütçesini birleştirir. Varsayılan ad havuz adıdır.
  `budget` kullanımı gösterir. `budget --pool lab --set 75` sınırı denemesiz yükseltir.
  Ortak bütçe tutarını korur. Eski kartlar proje kaydını kullanır.
  Eksik veya okunamayan bütçe yalnızca onu kullanan havuzları durdurur. Mümkünse `api-budgets.json` dosyasını geri yükleyin.
  Dosya silindiyse kalan tutarla `budget --pool lab --set 25` komutunu kullanın. Bu işlem kayıp harcama kayıtlarını geri getirmez.
  Kullanım bildirilene kadar iş boyutuna göre tahmini pay ayrılır. Asıl sınırı sağlayıcıda ayarlayın.
  Para bütçeli Claude işi %95 sınırını alır. Çalışan Codex işi bütçeyi aşabilir.
- `--limit percent` için denemeden önce ve her işin başında ve sonunda güncel yüzdeleri girin.
  `python3 -I "$S/read_quota.py" --source manual --provider lab --five-hour 10 --weekly 20 --write`

Deneme yanıtı, geçici dosyayı, dolu sınırı ve anahtar sızıntısını kontrol eder. Kart değişince her model
yeniden denemeden geçmelidir. `list`, `show --pool lab` veya `remove --pool lab` kullanın.
Kartlar ve deneme sonuçları `.orchestration/ai-connections.json` dosyasındadır.
`rename --pool lab --name "Benim adım"` yalnızca görünen adı değiştirir. Boş ad otomatik adı geri getirir.

`.orchestration/project-profile.md` içinde `<!-- orchestration-lanes:v1 -->` altındaki listeye
(veya `add` listesine) bu satırı ekleyin. İstemci, havuz, kimlik ve efor eşleşmelidir.

```json
{"model":"example-model","effort":"medium","pool":"lab","runner":"claude","roles":["coding"]}
```

```sh
python3 -I "$S/unit.py" start --unit demo --role coding --unit-size xs --owns note.txt \
  --candidate example-model:medium --difficulty easy
python3 -I "$S/connect_ai.py" run --unit demo --prompt 'note.txt içine tek satırlık bir selam yaz.'
python3 -I "$S/unit.py" finish --unit demo --result accepted --check 'grep -q . note.txt'
```

Onaydan sonra çalıştırın ve kabulden önce değişiklikleri inceleyin. Puansız modeli yayımlanabilir verili,
düşük riskli, kolay işlerde açıkça seçin. Kısıtlı iş için puan, kartta `--data-class restricted` ve profilde
`"restricted_data":true` gerekir. Yayımlanabilir çalışma alanına özel dosya koymayın.
