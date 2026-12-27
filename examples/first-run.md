# Try Ultimate Orchestration Skills

[One-message setup, link safety and removal](start-remove-safety.md#english)

This walkthrough has three parts. Run the measurement helper against an example bundle, resolve authorized lanes deterministically from a sample quota state without signing in, then read a sample handoff at a quota limit. The models, scores and quota readings in this example are fixtures. They do not rank real providers.

> **Want to explore routing & quota savings in your browser first?** Try the [interactive browser simulator](https://ahmedkececi.github.io/ultimate-orchestration-skills/) with zero setup. Ready to install right away? Use `/plugin install ultimate-orchestration-skills --marketplace ahmedkececi/ultimate-orchestration-skills` in Claude Code or the [one-line `install.sh` installer](../README.md#quick-install).

## Preview model data offline

With Git and Python 3.9 or newer:

```sh
git clone https://github.com/ahmedkececi/ultimate-orchestration-skills.git
cd ultimate-orchestration-skills
python3 -I skills/uos-benchmarks/scripts/refresh.py \
  --workspace . --input examples/measurements.json --preview \
  | awk '/^## Live workspace measurements/{show=1} /^<!-- observations:start -->/{exit} show'
```

`refresh.py --preview` shows which routing decisions an import would change before you save it. Omit the `awk` filter to see the comparison above the historical snapshot, live tables and JSON observations. The filter shows only **Live workspace measurements**.

Under **Benchmark coverage by model and effort**, you will see the exact coverage matrix rendered by the helper (models sorted alphabetically, cohort in parentheses, and `-` for every unverified benchmark column):

| Model | Effort | Checked on | FC2 | TB4 | TBS | CritPt | HLE-D | Omni acc | Non-hallucination | Briefcase | AutoB | GDP.pdf |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `demo-backup` | medium | - | 75% (`demo-fixture`) | 63% (`demo-fixture`) | - | - | - | - | - | - | - | - |
| `demo-primary` | medium | - | 72% (`demo-fixture`) | 61% (`demo-fixture`) | - | - | - | - | - | - | - | - |

This is a local import using sample data. The live refresh skill also supports checking public catalogs, model selection and source verification. [Refresh skill](../skills/uos-benchmarks/)

## Resolve lanes deterministically offline

Use `resolve_lanes.py` with the Astra sample profile to rank permitted workers
against the bundled benchmark snapshot and a fixed quota reading. The
`--now` value makes the fixture's age reproducible.

```sh
python3 -I skills/uos-benchmarks/scripts/resolve_lanes.py \
  --workspace . --profile skills/uos-astra/project-profile.example.md \
  --role coding --state examples/provider-state.json --now 2026-11-21T16:00:00Z

python3 -I skills/uos-benchmarks/scripts/resolve_lanes.py \
  --workspace . --profile skills/uos-astra/project-profile.example.md \
  --role review --author-family openai \
  --state examples/provider-state.json --now 2026-11-21T16:00:00Z

# Pre-dispatch projected-overflow check for a large (`l`) coding unit
python3 -I skills/uos-benchmarks/scripts/resolve_lanes.py \
  --workspace . --profile skills/uos-astra/project-profile.example.md \
  --role coding --unit-size l \
  --state examples/provider-state.json --now 2026-11-21T16:00:00Z
```

Start a worker only when `decision.can_start` is true, even with `--candidate`. In Markdown, look for `can_start: true` on the `Decision` line.

- Add `--difficulty easy` only when the spec is clear, the check is cheap and nothing sensitive is involved. Never use it for auth, security, live data, migrations or restricted decisions.
- If a mistake would be expensive, use `--high-stakes` to require independent review.

What the output demonstrates:

- **Coding:** Astra manages this example project. The profile's authorization
  block allows the specified Opus, Sonnet and Sol efforts as workers (with
  `gpt-6.2-sol` `xhigh` reserved for `--role reasoning`). For `--role coding`,
  `resolve_lanes.py` recommends healthy `claude-opus-5-6` (`high`, score `95`,
  `42%` headroom) first, with `claude-opus-5-6` (`medium`, score `94`) inside
  the ±3-point equivalence band (`equivalent`). `claude-sonnet-5-6` (`high`,
  score `88`) falls below that band. `gpt-6.2-sol` (`high`, score `76`) is
  `below (+1 verification)` because its score trails Opus by 19 points and
  `deprioritized` because Codex weekly usage is `91%`, above the `90%` move
  threshold. That usage also triggers the suggestion to offer
  `/uos-close chatgpt` to the operator. The evidence grade is `weak` because
  the sample has no local results and uses bundled scores.
- **Cross-family review:** Both `gemini-4-neon (high)` (Google family, score
  `84.7`, `60%` headroom) and `claude-opus-5-6 (high)` (Claude family, score
  `85.3`, `42%` headroom) are authorized for review outside the author's OpenAI
  family and sit within the ±3-point equivalence band, so
  `gemini-4-neon (high)` ranks first on higher headroom. The authorized Sol
  reviewer (`gpt-6.2-sol` `high`, score `67.3`) is flagged `same-family` and
  `deprioritized`.
- **Pre-dispatch projected overflow & post-unit EWMA calibration:** Passing
  `--unit-size l` projects `current + estimated_burn × safety_margin` against
  the unified `95%` stop mark before dispatch — on `examples/provider-state.json`
  Codex's projected weekly usage reaches `96.32%` (`projected-overflow` ->
  excluded, just like a calibrated ~`11%` `l` unit at `89%` five-hour). Among
  the remaining equivalent Claude lanes, healthy `claude-opus-5-6 (medium)`
  (score `94`, projected headroom `35.35%`) beats `claude-opus-5-6 (high)`
  (score `95`, projected headroom `34.02%`) because `medium` leaves more
  projected headroom before work begins. After a unit
  finishes, log real before/after usage to a writable state file so future
  estimates automatically calibrate to your plan (skipping EWMA updates if a
  window reset occurred):

  ```sh
  python3 -I skills/uos-benchmarks/scripts/resolve_lanes.py \
    --workspace . --state .orchestration/provider-state.json \
    --record-burn --burn-provider codex --burn-model gpt-6.2-sol --burn-effort high \
    --unit-size l --before-5h 72 --after-5h 83 --before-weekly 40 --after-weekly 44
  ```
- In a real project, save the authorization block in
  `.orchestration/project-profile.md` and omit `--profile`. Use
  `--restricted-data` to require a lane approved for that data and
  `--providers` to narrow the pool list. Without an authorization block
  the ranking is advisory and the recommendation is empty.

For multiple Codex homes, use the [named account workflow](../skills/uos-benchmarks/references/quota-routing.md#route-a-named-codex-account) to select, refresh, resolve and launch the same account. A fresh measured zero can pass the gate. An unknown required window needs a measurement before work starts.

## Follow a quota handoff

**Example task:** Update three files to render timestamps consistently. The project lets two independent model pools see the repository and run the relevant checks. The manager owns the plan and final review. A third authorized model family can independently review the result.

1. **Before the limit:** Worker A owns the first file. The manager records the goal, writable paths, expected behavior and acceptance checks in `.orchestration/orchestration-checkpoint.md`. Each remaining unit has an owner or is marked pending.
2. **At the configured move threshold (or pre-dispatch `projected-overflow`):** Suppose Pool A reaches 90% usage on either its weekly or five-hour window (the unified 90% move / 95% stop threshold for both windows — or earlier if a pre-dispatch `resolve_lanes.py --unit-size` check flags `projected-overflow` >= 95%). The next unit moves to Worker B after checking its data permissions, tools, quality profile and separate quota headroom. In the sample benchmark table above, both coding scores (`FC2` and `TB4`) are available on the same `demo-fixture` cohort, while `GDP.pdf` is `-` (unknown — not usable for document-work decisions).
3. **After the handoff:** Worker B reads `.orchestration/orchestration-checkpoint.md`, finishes its assigned files and returns the 4-line contract (`STATUS` / `RESULT` / `EVIDENCE` / `NOT DONE`). The manager refreshes post-unit quota and runs `--record-burn --unit <id> --format json` for the attempt reserved at dispatch. If `pending_cleared` is `false`, the manager checks `window_status`, refreshes the counters in `pending_windows` and `pending_scopes`, and retries with the same ID. A fresh reviewer from another authorized model family receives the diff and acceptance criteria. The manager uses that evidence to decide whether the task is done.

A checkpoint excerpt in `.orchestration/orchestration-checkpoint.md` follows the [workflow templates](../skills/uos-sol/workflow-templates.md#handoff-and-routing-record) format:

```markdown
Goal and current baseline: Render UTC timestamps consistently across 3 report pages on branch `fix/utc-timestamps` (commit `a1b2c3d`).
Accepted decisions and unresolved decisions: Accepted — reuse `src/utils/formatUtc.ts`. Unresolved — none.

| Unit | Owner or lane | Depends on | State | Path or evidence | Next check |
| --- | --- | --- | --- | --- | --- |
| Unit 1 (summary page) | Worker A (Pool A) | — | done | `src/pages/summary.ts`; `npm test -- summary` passed | Verify diff in final check |
| Units 2–3 (detail & export pages) | Worker B (Pool B) | Unit 1 | in_progress | `src/pages/detail.ts`, `src/pages/export.ts` | Compare all 3 pages against UTC fixture |

| Pool | Current status | Reset time with timezone | Fallback |
| --- | --- | --- | --- |
| Pool A | weekly 91% (above 90% move threshold) | 2026-11-24 00:00 UTC | Pool B |
| Pool B | weekly 28% / 5h 15% (healthy) | 2026-11-24 00:00 UTC | Local review |

Manager verification already run: Confirmed Unit 1 diff stays inside `src/pages/summary.ts` and fixture test passes.
Independent review status: Pending on an authorized third model family after Units 2–3 return.
Exact next action and completion condition: Wait for Worker B's 4-line return (`STATUS`/`RESULT`/`EVIDENCE`/`NOT DONE`), run cross-family review across all 3 pages, then accept.
```

Use the [workflow templates](../skills/uos-sol/workflow-templates.md) to write your own brief and handoff. The prespecified quota thresholds and fallback candidates live in the [coordinator presets](../README.md#choose-a-coordinator). The sample describes a decision the coordinator makes using its configured runners and observed quota.

## What to type in chat

After installing a coordinator skill, open your client in the project root and use the starter printed by `install.sh` or one of the prompts below. If `.orchestration/` does not exist yet, the coordinator checks which CLIs (`claude`, `codex`, `agy`) are installed and signed in, links the official install page and guides sign-in for the ones you want to use, and creates `.orchestration/` before starting.

1. **First-time setup & CLI check only (recommended starter prompt before your first task):**
   ```text
   /uos-opus Check my installed CLIs (claude, codex, agy) and sign-in status, guide me through installing or signing in to the ones I want to use, set up .orchestration/ if missing, and wait for me to give you a task to delegate.
   ```
   *(In Codex use `$uos-sol` or `$uos-astra`; in Antigravity use `/uos-neon`; in Claude Code you can also use `/uos-fable`.)*

2. **Start a real task right away (works on both fresh and configured repos):**
   ```text
   /uos-opus Check my installed CLIs (claude, codex, agy) and sign-in status, help me install or sign in to the ones I want to use, set up .orchestration/ if missing, then plan and delegate updating UTC timestamp rendering in src/pages/ with unit tests in tests/. Verify with `npm test` and run an independent cross-family review before accepting.
   ```

3. **Resume in another client after a quota handoff:**
   ```text
   $uos-sol Read .orchestration/orchestration-checkpoint.md and .orchestration/provider-state.json, run `git status --short`, and continue the remaining units.
   ```

4. **Refresh benchmarks or add a provider:**
   ```text
   /uos-benchmarks
   /uos-add-provider <PROVIDER>
   ```
   *(Replace `/` with `$` in Codex.)*

### v2.0.0 companion tools

Once your workspace is initialized, use these zero-dependency helpers and skills alongside your coordinator:

- **Live multi-pool quota refresh:** `python3 -I -B skills/uos-benchmarks/scripts/read_quota.py --source all --write` (reads Codex session logs, Claude OAuth/CodexBar fallback, and Antigravity local RPC).
- **Compact dispatch summary:** `python3 -I -B skills/uos-benchmarks/scripts/resolve_lanes.py --workspace . --role coding --unit-size m --compact` (concise `<= 12`-line go/no-go gate).
- **Startup & context-budget audit.** Run `python3 -I -B skills/uos-benchmarks/scripts/session_audit.py --workspace . --strict` to enforce document structure and budgets. Add `--require-ready` after setup to fail if quota state is missing, empty, unreadable, or invalid. Add `--dry-run` for a read-only preview using the existing update cache.
- **Pre-dispatch brief linter:** `python3 -I -B skills/uos-benchmarks/scripts/brief_lint.py <brief.md> --runner <agy|codex|claude> --workspace .` (catches missing 4-line contracts, `PARKED`/`LOCKED` targets, and `agy` traps at zero token cost).
- **Companion skills:** [`/uos-overnight`](autonomous-and-hooks.md#english) for overnight backlog execution, [`/uos-memory`](../skills/uos-memory/SKILL.md) for approval-only memory & rule-budget maintenance, and [`/uos-update`](../skills/uos-update/SKILL.md) for safe in-chat upgrades with `install.sh --rollback` recovery.

## Türkçe kısa başlangıç

[Tek mesajla kurulum, bağlantı güvenliği ve kaldırma](start-remove-safety.md#türkçe)

> **Yönlendirmeyi ve kota tasarrufunu önce tarayıcıda denemek ister misin?** Kurulum gerektirmeyen [etkileşimli tarayıcı simülatörünü](https://ahmedkececi.github.io/ultimate-orchestration-skills/) aç. Hemen kurmaya hazırsan Claude Code’da `/plugin install ultimate-orchestration-skills --marketplace ahmedkececi/ultimate-orchestration-skills` komutunu veya [tek satırlık `install.sh` kurucusunu](../README.tr.md#hızlı-kurulum) kullanabilirsin.

### Chate ne yazarak başlarsın?

Koordinatör skill’ini kurduktan sonra istemcini proje dizininde aç. `install.sh` çıktısındaki başlangıç komutunu veya aşağıdaki mesajlardan birini kullan. `.orchestration/` klasörü henüz yoksa koordinatör hangi CLI’ların (`claude`, `codex`, `agy`) kurulu ve oturum açık olduğunu kontrol eder, kullanmak istediklerinin resmi kurulum sayfasını verip oturum açman için seni yönlendirir ve `.orchestration/` dosyalarını oluşturur.

1. **Yalnızca ilk kurulum ve CLI kontrolü (ilk görevden önce önerilen açılış promptu):**
   ```text
   /uos-opus Kurulu CLI'ları (claude, codex, agy) ve oturum durumlarını kontrol et, kullanmak istediklerimin kurulumu/oturum açması için beni yönlendir, .orchestration/ henüz yoksa kur; delege etmek için sana görev vermemi bekle.
   ```
   *(Codex’te `$uos-sol` veya `$uos-astra`, Antigravity’de `/uos-neon`, Claude Code’da istersen `/uos-fable` kullan.)*

2. **Doğrudan gerçek bir göreve başla (hem yeni hem kurulu repoda çalışır):**
   ```text
   /uos-opus Kurulu CLI'ları (claude, codex, agy) ve oturum durumlarını kontrol et, kullanmak istediklerimin kurulumu/oturum açması için beni yönlendir, .orchestration/ henüz yoksa kur; ardından src/pages/ altında UTC zaman damgası düzenlemesini ve tests/ testlerini planlayıp yetkili ajana delege et. `npm test` ile doğrula ve kabul etmeden önce farklı model ailesinden bağımsız inceleme yaptır.
   ```

3. **Kota devri sonrası başka istemciden devam etme:**
   ```text
   $uos-sol .orchestration/orchestration-checkpoint.md ve .orchestration/provider-state.json dosyalarını oku, `git status --short` çalıştır ve kalan iş birimlerinden devam et.
   ```

4. **Model ölçümlerini yenileme veya sağlayıcı ekleme:**
   ```text
   /uos-benchmarks
   /uos-add-provider <SAĞLAYICI>
   ```
   *(Codex’te `/` yerine `$` kullan.)*

### v2.0.0 yardımcı araçları

Çalışma alanın kurulduktan sonra koordinatörünün yanında şu sıfır bağımlılıklı yardımcıları ve skill’leri kullanabilirsin:

- **Canlı çoklu havuz kota yenileme:** `python3 -I -B skills/uos-benchmarks/scripts/read_quota.py --source all --write` (Codex oturum günlüklerini, Claude OAuth/CodexBar yedeğini ve Antigravity yerel RPC’sini okur).
- **Kompakt dağıtım özeti:** `python3 -I -B skills/uos-benchmarks/scripts/resolve_lanes.py --workspace . --role coding --unit-size m --compact` (`<= 12` satırlık öz karar çıktısı).
- **Açılış ve bağlam bütçesi denetimi.** Belge yapısını ve bütçeleri denetlemek için `python3 -I -B skills/uos-benchmarks/scripts/session_audit.py --workspace . --strict` çalıştır. Kurulumdan sonra `--require-ready` eklenirse eksik, boş, okunamayan veya bozuk kota durumu hata verir. Mevcut güncelleme önbelleğini kullanan salt okunur önizleme için `--dry-run` ekle.
- **İş öncesi brif denetleyicisi:** `python3 -I -B skills/uos-benchmarks/scripts/brief_lint.py <brief.md> --runner <agy|codex|claude> --workspace .` (eksik 4 satırlık sözleşmeleri, `PARKED`/`LOCKED` hedefleri ve `agy` tuzaklarını sıfır token maliyetiyle yakalar).
- **Yardımcı skill’ler:** Gece boyu otonom kuyruk yürütme için [`/uos-overnight`](autonomous-and-hooks.md#türkçe), yalnızca onaylı bellek ve kural bütçesi bakımı için [`/uos-memory`](../skills/uos-memory/SKILL.md), sohbet içinden güvenli yükseltme ve `install.sh --rollback` geri dönüşü için [`/uos-update`](../skills/uos-update/SKILL.md).

### Adlandırılmış Codex hesabıyla çalıştırma

Çalışma alanında `provider-state.json` oluşturulmuş ve Sol `high` modeli proje profilinde `codex` havuzu için yetkilendirilmiş olmalı. `select --json` çıktısındaki `name`, `path` ve `account` değerlerini kullanın. Aşağıdaki örnekte bunlar `work1`, `~/.codex-work1` ve `codex-work1`. Her deneme için ayrı bir iş kimliği seçin.

```sh
scripts=skills/uos-benchmarks/scripts
python3 -I -B "$scripts/codex_pool.py" --workspace . select --json
python3 -I -B "$scripts/read_quota.py" --workspace . --source codex \
  --codex-home "$HOME/.codex-work1" --codex-pool codex-work1 --write
python3 -I -B "$scripts/resolve_lanes.py" --workspace . --role coding \
  --candidate gpt-6.2-sol:high --candidate-pool codex --account codex-work1 \
  --unit-size xs --unit oku-001 --format json
```

Aynı hesapta işi yalnızca JSON çıktısında `decision.can_start` değeri `true` ise başlatın. Hesap son kontrolde engellenirse `resolve_lanes.py --cancel-unit oku-001` ile rezervasyonu bırakın ve başka bir hesabı yeni deneme kimliğiyle değerlendirin.

```sh
python3 -I -B "$scripts/codex_pool.py" --workspace . run --home work1 --unit oku-001 -- \
  exec -m gpt-6.2-sol -c model_reasoning_effort=high -s read-only -- \
  'README.md dosyasında açıklanan kota pencerelerini listele.' < /dev/null
```

Ölçümü bulunmayan oturum için `python3 -I -B "$scripts/codex_pool.py" --workspace . probe --home work1` sabit, salt okunur bir ölçüm isteği gönderir. Desteklenen pencerelerde bilinmeyen kota normal görevleri engeller. Gerçek `%0` ölçümü geçerlidir. Tanımlı bir ortak `codex` kotası varsa hesapla birlikte denetlenir. Yalnız genel `codex` havuzunu kullanan profiller hesap seçimi olmadan çalışır. `--candidate-pool` aynı model ve eforu sunan havuzlar arasından seçim yapar. İnceleme bağımsızlığı için model ailesi `family` ile belirtilebilir. [Yapılandırma ve kota ayrıntıları](../skills/uos-benchmarks/references/quota-routing.md).

### Çevrimdışı demo özeti

Yukarıdaki [çevrimdışı komutu](#preview-model-data-offline) Git ve Python 3.9+ ile çalıştırabilirsin. `refresh.py --preview`, içe aktarılan ölçümlerin hangi yönlendirme kararlarını değiştireceğini kaydetmeden önce gösterir. `awk` filtresi yalnızca canlı çalışma alanı tablolarını gösterir. Filtreyi kaldırırsan karşılaştırmayı tarihsel arşivin üstünde görebilirsin. Doğrulanmamış testler `-` görünür; değerler gösterim amaçlıdır.

[Kota devri örneğinde](#follow-a-quota-handoff) ilk havuz birleşik taşıma eşiğine (**%90** taşıma / **%95** durdurma — hem 5 saatlik hem haftalık pencerede) ulaşınca veya iş öncesi `--unit-size` kontrolü `projected-overflow` (`>= %95`) işaretleyince kalan iş yetkili ikinci havuza aktarılır.

- `--difficulty easy` yalnızca tanımı net, doğrulama maliyeti düşük ve hassas konulara dokunmayan işler içindir. Kimlik doğrulama, güvenlik, canlı veri, veri geçişleri veya kısıtlı kararlar için asla kullanma.
- Hatanın bedeli yüksekse bağımsız inceleme için `--high-stakes` kullan.

[Çevrimdışı hat çözümleme](#resolve-lanes-deterministically-offline) bölümündeki `resolve_lanes.py` komutları bu eşiği, `--unit-size l` taşma korumasını ve çapraz aile inceleme sıralamasını örnek `provider-state.json` üzerinde doğrudan gösterir: `--role coding` için sağlıklı `claude-opus-5-6` (`high`, skor `95`, `%42` kalan kota) ilk sırada önerilir. `claude-opus-5-6` `medium` (skor `94`) ±3 puanlık eşdeğerlik bandındadır.

`gpt-6.2-sol` (`high`, skor `76`) puan farkı nedeniyle `below (+1 verification)` olur. Codex haftalık kullanımı `%91` olduğu için (`%90` taşıma eşiğinin üzerinde) ayrıca `deprioritized` olur ve çözücü kullanıcıya `/uos-close chatgpt` önerilmesini yazar. `--unit-size l` çalıştırmasında Codex `%96,32` öngörülen kullanımla `projected-overflow` olarak dışlanır ve daha fazla öngörülen kalan kota (`%35,35`) nedeniyle `claude-opus-5-6` (`medium`, skor `94`) seçilir.

Henüz bu projeden kayıtlı sonuç bulunmadığı ve canlı benchmark güncellemesi yerine paketli skorlar kullanıldığı için kanıt düzeyi `weak` olarak bildirilir.

İş bitince kotayı yenileyip gönderimden önce ayrılan deneme için `--record-burn --unit <id> --format json` çalıştır. `pending_cleared` değeri `false` ise `window_status` alanını kontrol et, `pending_windows` ve `pending_scopes` alanlarındaki ölçümleri yenile ve aynı kimlikle tekrar çalıştır. Sıfırlanan pencere EWMA hesabına girmez. `.orchestration/orchestration-checkpoint.md` içindeki devir kaydı hangi dosyaların kaldığını, havuzların durumunu ve yeni ajanın ilk neyi kontrol edeceğini gösterir.
