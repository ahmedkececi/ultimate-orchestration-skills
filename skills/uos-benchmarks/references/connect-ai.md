# Connect a model

Run from the project root. Set `S` to the installed `uos-benchmarks/scripts` directory.
Use a separate pool name per connection. Trust the server and the workspace before running a client.
Set the key in your environment. Never put its value in a command, prompt, profile or file.

Claude Code 2.1.346 used Anthropic Messages (`/v1/messages`). Codex 0.172.0 used the streaming
OpenAI Responses API (`/v1/responses`). A Chat Completions-only server needs a gateway.
Both clients wrote a file against fake servers on 127.0.0.1. No real provider account was tried.

```sh
python3 -I "$S/connect_ai.py" add --pool lab --runner claude --base-url https://gateway.example \
  --key-env LAB_KEY --model example-model --limit money --monthly-usd 5 --input-usd 1 --output-usd 3
python3 -I "$S/connect_ai.py" trial --pool lab --model example-model
```

Replace the example ID, address and prices. Repeat `--model` for more IDs. Use `--runner codex` with
a Responses base such as `https://gateway.example/v1`. Only loopback accepts HTTP, `--key-env none`
or `--limit local` (unlimited). For a local trial without a key, omit `--key-env`.

- Money needs a monthly USD budget and USD prices per million input and output tokens.
  Review the estimate, then repeat the trial with `--yes`. Each start reserves 10,000 input and
  2,000 output tokens. Reported usage replaces the estimate. Missing usage costs the full estimate.
  `.orchestration/ai-spend.json` tracks each pool by UTC month. Set the real spending cap at the provider.
- For percent, replace all money options with `--limit percent`. Use the existing provider state.
  Before the trial and around each unit, enter current percentages with
  `python3 -I "$S/read_quota.py" --source manual --provider lab --five-hour 10 --weekly 20 --write`.

The trial checks the server reply, a file and its contents in a temporary Git project, a simulated
exhausted limit and key exposure. Fix the reported step and retry. Each model needs its own pass.
Use `list`, `show --pool lab` or `remove --pool lab`. Replacing a card with `add` invalidates trials
when settings change. Cards and dated results live in `.orchestration/ai-connections.json`.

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

Run only after approval. Inspect the change before acceptance. The client uses a temporary home.
An unscored model needs an explicit easy candidate with publishable data and no high stakes.
It is never recommended. Restricted work needs a score, `--data-class restricted` on the card
and `"restricted_data":true` on the profile row. Keep private files out of publishable workspaces.

# Model bağlama

Proje kökünde çalışın. `S` değişkenini kurulu `uos-benchmarks/scripts` dizinine ayarlayın.
Her bağlantıya ayrı havuz adı verin. Yalnızca güvendiğiniz sunucu ve çalışma alanını kullanın.
Anahtarı ortamda tanımlayın. Değerini komuta, isteme, profile veya dosyaya yazmayın.

Claude Code 2.1.346 Anthropic Messages (`/v1/messages`), Codex 0.172.0 ise akışlı OpenAI Responses
API’sini (`/v1/responses`) kullandı. Yalnızca Chat Completions sunan bir sunucu için ağ geçidi gerekir.
İki istemci de 127.0.0.1 üzerindeki sahte sunucularla dosya yazdı. Gerçek sağlayıcı hesabı denenmedi.

```sh
python3 -I "$S/connect_ai.py" add --pool lab --runner claude --base-url https://gateway.example \
  --key-env LAB_KEY --model example-model --limit money --monthly-usd 5 --input-usd 1 --output-usd 3
python3 -I "$S/connect_ai.py" trial --pool lab --model example-model
```

Örnek kimliği, adresi ve fiyatları değiştirin. Her yeni kimlik için `--model` ekleyin.
`--runner codex` için `https://gateway.example/v1` gibi bir Responses adresi kullanın. HTTP,
`--key-env none` ve `--limit local` (sınırsız) yalnızca bu bilgisayarda geçerlidir.
Anahtarsız yerel denemede `--key-env` seçeneğini atlayabilirsiniz.

- Para sınırı için aylık bütçeyi ve bir milyon giriş ve çıkış belirteci başına fiyatları USD olarak girin.
  Tahmini inceleyip denemeyi `--yes` ile tekrarlayın. Her başlangıçta 10.000 giriş ve 2.000 çıkış
  belirteci için pay ayrılır. Bildirilen kullanım tahminin yerini alır. Bilgi eksikse tahminin tamamı sayılır.
  `.orchestration/ai-spend.json` havuzları UTC ayına göre izler. Asıl harcama sınırını sağlayıcıda ayarlayın.
- Yüzde için para seçeneklerini `--limit percent` ile değiştirin. Mevcut sağlayıcı durumunu kullanın.
  Denemeden önce ve her işin başında ve sonunda güncel yüzdeleri girin.
  `python3 -I "$S/read_quota.py" --source manual --provider lab --five-hour 10 --weekly 20 --write`

Deneme sunucu yanıtını, geçici Git projesindeki dosyayı ve içeriğini, dolu sınır benzetimini ve
anahtar sızıntısını kontrol eder. Hatalı adımı düzeltip tekrarlayın. Her model ayrı ayrı geçmelidir.
`list`, `show --pool lab` veya `remove --pool lab` kullanın. `add` ile ayarları değiştirmek denemeleri
geçersiz kılar. Kartlar ve tarihli sonuçlar `.orchestration/ai-connections.json` dosyasındadır.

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

Yalnızca onaydan sonra çalıştırın. Kabulden önce değişikliği inceleyin. İstemci geçici ev dizini kullanır.
Puansız modeli yalnızca yayımlanabilir verili, düşük riskli, kolay işler için açıkça seçebilirsiniz.
Otomatik önerilmez. Kısıtlı iş için puan, kartta `--data-class restricted` ve profil satırında
`"restricted_data":true` gerekir. Yayımlanabilir çalışma alanına özel dosya koymayın.
