# Connect a model

Run from the project root. Set `S` to the installed `uos-benchmarks/scripts` directory.
Use a pool name per connection and a trusted server and workspace. Keep keys in environment variables.
Never put a key value in a command, prompt, profile or file. UOS recognises common key prefixes and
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

Proje kökünde çalışın. `S` değişkenini kurulu `uos-benchmarks/scripts` dizinine ayarlayın.
Her bağlantıya havuz adı verin. Güvendiğiniz sunucuyu ve çalışma alanını kullanın. Anahtarı ortamda saklayın.
Anahtar değerini komuta, isteme, profile veya dosyaya yazmayın. UOS adreslerde ve model kimliklerinde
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
