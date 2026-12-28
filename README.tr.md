# <img src=".claude-plugin/icon.png" width="36" height="36" align="absmiddle" alt="Ultimate Orchestration Skills logosu" /> Ultimate Orchestration Skills

[![CI](https://github.com/ahmedkececi/ultimate-orchestration-skills/actions/workflows/ci.yml/badge.svg)](https://github.com/ahmedkececi/ultimate-orchestration-skills/actions/workflows/ci.yml)
[![Lisans: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![İstemciler](https://img.shields.io/badge/Clients-Claude%20Code%20%7C%20Codex%20%7C%20Antigravity-6366f1)](#koordinatör-seç)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776ab)](#günlük-akış)

[English](README.md) · [Etkileşimli simülatör](https://ahmedkececi.github.io/ultimate-orchestration-skills/) · [Çevrimdışı demo](examples/first-run.md#türkçe-kısa-başlangıç) · [Canlı panel](examples/live-panel.md#canlı-panel) · [Kancalar ve gece modu](examples/autonomous-and-hooks.md#türkçe) · [Güvenlik](SECURITY.md)

Ultimate Orchestration Skills, Claude Code, Codex ve Antigravity üzerinde kodlama, muhakeme, olgusal doğruluk, bilgi işi ve inceleme görevlerini yönetmek için taşınabilir Markdown skill’leri ile sıfır bağımlılıklı Python 3.9+ betikleri sunar. Açık oturumun yönetici olur: her iş birimini görev profiline ve canlı kalan kotaya göre yetkili bir modele verir, her teslimi denetler (hatanın bedeli yüksekse farklı model ailesinden bir inceleyiciyle) ve kota penceresi dolduğunda `.orchestration/` dosyalarıyla devreder. Arka plan servisi, proxy veya token kasası çalıştırmaz; oturumu açık bir ya da iki havuzla başlayıp sonradan yenilerini ekleyebilirsin.

![Ultimate Orchestration Skills terminal demosu](assets/demo.gif)

## Kullanımda nasıl görünür?

Bir iş birimi aç, bitince kontrolleriyle kapat ve ikinci bir terminalde canlı durumu izle:

```sh
scripts=skills/uos-benchmarks/scripts
python3 -I -B "$scripts/unit.py" start --unit api-1 --role coding --unit-size s \
  --target api --owns src/api tests/test_api.py --brief .orchestration/brief.md
```

Birimi ancak işçi teslim ettikten ve işi kabul ettikten sonra kapat.

```sh
python3 -I -B "$scripts/unit.py" finish --unit api-1 --result accepted \
  --check "python3 -B -m unittest tests.test_api"
python3 -I -B "$scripts/panel.py" --workspace . --once --width 80 --lang tr
```

```text
Havuzlar   5sa / hafta   kullanım +ayrılan   sıfırlama / yaş
claude  +8% diğer projeler [█▒·] 40%+6% 2sa/3dk [█▒·] 20%+2% 3g/3dk
codex korumalı  5sa [███·······] 33% ?/3dk  hafta ölçüm yok
Çalışanlar
u3  demo:high  search  11dk  ayrılan 6%/2%  beklenen 5dk  gecikti
Bugün bitenler
u1  kabul  kanıtlandı
```

## Hızlı kurulum
[Tek mesajla başla, bağlantıları güvenle oku ve UOS’u kaldır](examples/start-remove-safety.md#türkçe)

İstemcin için bir yöntemi seç. Her biri koordinatör profilini, yardımcı skill’leri ve betikleri kurar.

**Claude Code eklentisi (Node.js gerekmez):**

```text
/plugin install ultimate-orchestration-skills --marketplace ahmedkececi/ultimate-orchestration-skills
```

**Kabuk kurucusu (Node.js gerekmez — Codex, Claude Code, Antigravity):**

Kurucu, GitHub’da yayımlanan son sürümün arşivini açmadan önce Python 3 ile SHA-256 değerini doğrular. v4.3.1 ve öncesinde sürüm etiketini klonlar ve sağlama toplamı olmadığını bildirir. Geliştirme sürümü için `--ref main` kullan.

```sh
curl -fsSL https://raw.githubusercontent.com/ahmedkececi/ultimate-orchestration-skills/main/install.sh | sh -s -- --client codex
# veya: --client claude | --client antigravity | --preset sol --with-provider
```

**Skills CLI (`npx skills add`):**

```sh
npx skills add ahmedkececi/ultimate-orchestration-skills --agent codex --copy \
  --skill uos-sol --skill uos-astra --skill uos-overnight \
  --skill uos-memory --skill uos-benchmarks --skill uos-update --skill uos-protect --skill uos-close --skill uos-panel
```

UOS oturumlar arasında kendini günceller ve sana kalan bir adım varsa söyler. 4.3.1 ve daha eski sürümlerde son bir kez `/uos-update` (Codex’te `$uos-update`) çalıştır. `install.sh --rollback` ile geri alabilirsin. Güncelleme seçenekleri, v3 öncesi geçiş ve yerel uyarlamalar için [Çalışma alanı ve SSS](examples/workspace-and-faq.md#güncelleme-ve-v3-geçişi) sayfasına bak.

## Başlangıç

Proje kökünde istemcini aç ve bir koordinatör çağır (Claude Code’da `/uos-opus`, Codex’te `$uos-sol`, Antigravity’de `/uos-neon`). `.orchestration/` henüz yoksa koordinatör kurulu CLI’ları (`claude`, `codex`, `agy`) ve oturum durumlarını kontrol eder, seçtiklerinde oturum açmana rehberlik eder ve `.orchestration/project-profile.md` ile `.orchestration/provider-state.json` dosyalarını oluşturur.

```text
/uos-opus Kurulu CLI'ları (claude, codex, agy) ve oturum durumlarını kontrol et, kullanmak istediklerimin kurulumu ve oturum açması için beni yönlendir, .orchestration/ henüz yoksa kur; delege etmek için sana görev vermemi bekle.
```

Çevrimdışı örnekler, devir kayıtları ve ek başlangıç mesajları için [examples/first-run.md](examples/first-run.md#türkçe-kısa-başlangıç) dosyasına bak.

## Günlük akış

Tüm betikler `skills/uos-benchmarks/scripts/` (veya kurulu `uos-benchmarks/scripts/`) altındadır ve `python3 -I -B` ile çalışır.

| Komut | Amaç | Rehber |
| --- | --- | --- |
| `unit.py start / finish / resume` | İş birimi aç (brif, dosya sahipliği, şerit, rezervasyon), kontrol/makbuz/tüketimle kapat veya kaldığın yerden sürdür | [Birim akışı](skills/uos-benchmarks/references/unit-workflow.md) |
| `cloud_unit.py submit / command / status / fetch` | Açık birimi sağlayıcının bulutunda çalıştır, değişiklikleri yerelde denetle | [Bulut birimleri](skills/uos-benchmarks/references/cloud-units.md#türkçe) |
| `plan.py --workspace . --units DOSYA` | Onaylı işleri salt okunur kota görüntüsüne göre sırala; hiçbir şey başlatmaz veya ayırmaz | [Planlama](skills/uos-benchmarks/references/planning.md) |
| `/uos-panel` · `uos` · `uos t` | Paneli sohbetten aç (Codex'te `!uos`), ya da terminalinden tarayıcıda (`uos`) veya olduğun yerde (`uos t`) aç | [Paneli açma](examples/live-panel.md#paneli-açma) |
| `panel.py --workspace . [--interval 5] [--once] [--lang tr]` | İkinci terminalde kota, her hesap, işler ve harcama için canlı sekmeler; istersen bildirim | [Canlı panel](examples/live-panel.md#canlı-panel) |
| `web_panel.py --workspace . [--demo]` | Paneli yerel tarayıcıda aç. Örnek veriler için `--demo` kullan | [Tarayıcı paneli](examples/live-panel.md#tarayıcı-paneli) |
| `logins.py --workspace . [--add]` | Bu bilgisayardaki tüm Claude, Codex ve Gemini girişlerini kotalarıyla bul, projeye ekle | [Kota yönlendirme](skills/uos-benchmarks/references/quota-routing.md#route-a-named-codex-account) |
| `spend.py --workspace . [--days 30]` | Yerel Claude, Codex ve Gemini kayıtlarındaki tokenları topla, API fiyatıyla göster | [Harcama](examples/live-panel.md#harcama) |
| `read_quota.py --source all --write` | Codex günlüğü, Claude OAuth/önbelleği ve Antigravity RPC’sini yenile veya `--source manual` ile tek havuz yaz | [Kota yönlendirme](skills/uos-benchmarks/references/quota-routing.md) |
| `resolve_lanes.py --workspace . --role ROL --unit-size BOYUT` | Yetkili şeritleri `--difficulty easy`, `--high-stakes`, `--restricted-data`, `--compact` ile sırala | [Karar alanları](skills/uos-benchmarks/references/quota-routing.md#read-the-decision) |
| `receipt.py check / show / run` | Kontrolleri çalıştır ve değişen dosyalar ile testlerin kayıtlı makbuza uyduğunu doğrula | [Birim akışı](skills/uos-benchmarks/references/unit-workflow.md) |
| `outcomes.py --workspace . record / report` | Kabul ve ret edilen ilk teslimleri kaydet; yerel sonuçlar genel puanların yanında sayılır | [Puanlar ve sonuçlar](skills/uos-benchmarks/references/quota-routing.md#scores-and-outcomes) |
| `shared_quota.py enable / status / map / disable` | Aynı bilgisayardaki projeler arasında açık kota rezervasyonlarını paylaş | [Ortak rezervasyon](skills/uos-benchmarks/references/quota-routing.md#reserve-capacity-and-record-burn) |
| `shared_quota.py link` · `team_work.py join / status` | Zaten eşitlediğin bir klasörle tek aboneliği bilgisayarlar arasında paylaş veya kimin hangi dosyada çalıştığını gör | [Ortak çalışma](skills/uos-benchmarks/references/shared-work.md) |
| `connect_ai.py add / trial / run` | Anthropic Messages veya OpenAI Responses API’sini kullanan bir modeli harcama sınırıyla bağla | [Model bağlama](skills/uos-benchmarks/references/connect-ai.md) |
| `session_audit.py --workspace . --strict [--autonomous]` | Bağlam bütçesi, kilit, kota hazırlığı, gece planı (`--autonomous-plan`) ve kapanış saatini denetle | [Kancalar ve gece modu](examples/autonomous-and-hooks.md#türkçe) |
| `manager_lock.py status / claim / heartbeat / release` | Aynı çalışma alanında iki yöneticinin çakışmasını önle | [Çalışma alanı ve SSS](examples/workspace-and-faq.md#çalışma-alanı-dosyaları) |
| `/uos-benchmarks` · `refresh.py --preview` | Çalışma alanındaki model puanlarını yenile ve kaydetmeden önce değişecek kararları önizle | [Veri toplama](skills/uos-benchmarks/references/collection.md) |
| `/uos-protect` · `/uos-close` · `/uos-overnight` · `/uos-memory` | Havuz koru veya kapat, onaylı gece kuyruğunu çalıştır, kural/bellek bakımını onayla | [Kancalar ve gece modu](examples/autonomous-and-hooks.md#türkçe) |

- **İş birimleri (`unit.py start / finish / resume`):** `start` brifi, hedefi ve `--owns` yollarını denetler, şerit seçip kota ayırır; `finish` `--check` komutlarını koşar, makbuz yazar, tüketimi ve sonucu kaydedip rezervasyonu bırakır. `resume` yeni oturuma neyin çalıştığını, kanıtlandığını ve sıradaki komutu gösterir ([birim akışı](skills/uos-benchmarks/references/unit-workflow.md)).
- **Planlama (`plan.py`):** Hiçbir iş başlatmadan ve kapasite ayırmadan hangi onaylı birimlerin bir sonraki kota sıfırlanmasına kadar sığacağını hesaplar ([planlama rehberi](skills/uos-benchmarks/references/planning.md)).
- **Canlı panel (`panel.py`):** Tüm hesapların kotasını birlikte, her sağlayıcı sekmesinde ise hesapları ayrı renklerle gösterir. İşlerin değişen dosyalarını, kanıtını ve tokenların API karşılığını da görürsün. macOS, Windows ve Linux bildirimleri sen `n` tuşuna basana kadar kapalıdır. Model kullanmaz (`--once`, `--ascii`, `--no-color`, `--lang tr`) ([canlı panel](examples/live-panel.md#canlı-panel)).
- **Kolay ve yüksek riskli işler:** İşi yalnızca `decision.can_start` değeri `true` ise başlat. `--difficulty easy` yalnızca tanımı net, kontrolü ucuz ve hassas olmayan işler içindir (kimlik doğrulama, güvenlik, canlı veri, veri geçişleri ve kısıtlı kararlar için asla kullanma); hatanın bedeli yüksekse farklı model ailesinden bağımsız inceleme için `--high-stakes` ekle ([yönlendirme kararları](skills/uos-benchmarks/references/quota-routing.md#read-the-decision)).
- **Projeler arası ortak kota:** `shared_quota.py enable`, aynı bilgisayardaki projelerin açık rezervasyonlarını ortak bir dosyada toplar; böylece iki proje aynı aboneliğin son payını birlikte tüketemez ([kota yönlendirme](skills/uos-benchmarks/references/quota-routing.md#reserve-capacity-and-record-burn)).
- **Projeye göre hesap:** `accounts.py`, projenin hangi Claude veya Gemini hesabını kullandığını kaydeder ve kotasını ayrı tutar. Sağlayıcı başına en fazla beş hesabını eklersen, kota yetmediğinde `unit.py start` sıradaki hesaba geçer ([proje hesapları](skills/uos-benchmarks/references/accounts.md)).
- **İsteğe bağlı kanca ve onay kapısı:** `orchestration_hook.py` `git push`, gizli/anahtar dosya yolları ve kanca değişikliklerini engeller; yayınlama, birleştirme, dağıtım, canlı veritabanı, mesaj, harcama ve üretilen klasörler dışındaki özyinelemeli silme işlemleri (MCP araçları dahil) için onay ister, `AUTONOMOUS ACTIVE` sırasında bunları reddedip Sabah Kuyruğu’na aktarır ([kanca rehberi](examples/autonomous-and-hooks.md#türkçe), [Güvenlik](SECURITY.md)).
- **Gece hazırlığı:** `/uos-overnight` öncesi `session_audit.py --workspace . --autonomous --strict --autonomous-plan <plan.md> --end-time <ISO>` çalıştırarak kota hazırlığını, kilidi, planı ve kapanış saatini doğrula ([kancalar ve gece modu](examples/autonomous-and-hooks.md#türkçe), [`uos-overnight`](skills/uos-overnight/SKILL.md)).

## Koordinatör seç

| Hazır profil | Komut | İstemci ve Model | Ne zaman seçmeli | Projedeki konumu |
| --- | --- | --- | --- | --- |
| [Astra](skills/uos-astra/) | `$uos-astra` | Codex (`gpt-6.3-astra`, medium) | ChatGPT/Codex kotası bolken daha yüksek Codex muhakemesi için | `.agents/skills/` |
| [Sol](skills/uos-sol/) | `$uos-sol` | Codex (`gpt-6.2-sol`, xhigh) | Kotayı gözeten Codex koordinatörü | `.agents/skills/` |
| [Neon](skills/uos-neon/) | `/uos-neon` | Antigravity (`gemini-4-neon`, high / Orchestrator) | Native Swarm, PDF/medya alımı ve Codex + Claude ajanlarıyla Antigravity ana döngüsü | `.agents/skills/` |
| [Mythos/Fable](skills/uos-fable/) | `/uos-fable` | Claude Code (`Mythos` veya `Fable`) | Kısıtlı kotalı üst düzey Claude koordinatörü; rutin işi devreder | `.claude/skills/` |
| [Opus](skills/uos-opus/) | `/uos-opus` | Claude Code (`Claude Opus 5.6`, high/xhigh) | Günlük Claude Code koordinatörü veya Mythos/Fable kotası dolduğunda yedek | `.claude/skills/` |

## Neler ölçülüyor, neler ölçülmüyor

Dosya boyutu, token kullanımı ve abonelik kotası üç ayrı şeydir (dosya baytı token demek değildir):

- **Dosya boyutu (ölçüldü, 2026-12-27):** Başlangıç skill metin yükü beş koordinatör profilinde **%87,2–87,9 daha az bayt** olarak yüklenir. Yöntem: `skills/uos-{astra,fable,neon,opus,sol}/` altındaki `SKILL.md` ile `SKILL.md` + gerektiğinde yüklenen `references/*.md` dosyalarının UTF-8 bayt karşılaştırması; [`tests/test_matrix.py`](tests/test_matrix.py) ile doğrulanır ve [`docs/index.html`](docs/index.html) ile eşleşir.
- **Kararlar (ölçüldü, 2026-12-27):** Yazılı 28 durumda Sol, UOS ile 84 yanıtın 80’inde, UOS olmadan 72’sinde beklenen seçimi yaptı. Astra’da bu sayılar 81 ve 71. Kazanç, UOS kurallarına bağlı durumlardan geliyor. Diğer 19 durumda kazanç yok ve UOS karar başına yaklaşık 19.000 girdi tokenı ekledi ([yöntem ve sınırlar](evals/README.md#27-aralık-2026-sonucu)).
- **Token kullanımı (burada ölçülmedi):** Bu depo oturum token tasarrufu için ölçülmüş bir yüzde içermez. [Etkileşimli simülatörde](https://ahmedkececi.github.io/ultimate-orchestration-skills/) görünen token sayıları görev dağılımına ve efora bağlı modellenmiş tahminlerdir.
- **Abonelik kotası (burada ölçülmedi):** Dönen beş saatlik ve haftalık sınırlar ham token sayısından değil abonelik planından ve model ağırlığından etkilenir. Bu depo kota tasarrufu için ölçülmüş bir yüzde içermez; `resolve_lanes.py` içindeki başlangıç tüketim oranları ve simülatördeki süre çarpanları kendi çalıştırmalarınla kalibre edilene kadar tahmindir.

## Güvenlik

- **Servis, proxy ve token kasası yok:** Resmî CLI’lar (`claude`, `codex`, `agy`) kendi giriş ve sandbox sınırlarını korur. Yardımcı betikler yalnızca standart kütüphane ile `python3 -I -B` altında çalışır.
- **Sınırlar:** Kısıtlı veri yalnızca yetkili şeritlerde kalır; hazır profiller işçilere `git push`, yayınlama, canlı veritabanı değişikliği, mesaj gönderme ve harcamayı yasaklar. İsteğe bağlı kanca yaygın komut kalıplarını yakalar, tam bir sandbox değildir ([Güvenlik](SECURITY.md)).
- **Çalışma alanı `.gitignore`:** `project-profile.md`, `orchestration-checkpoint.md`, `orchestration-ledger.md`, `backlog.md`, `target-rejects.json`, `lane-outcomes.json` ve `model-measurements.md` dosyalarını commit et; makineye özel dosyaları yoksay (tam tablo: [Çalışma alanı ve SSS](examples/workspace-and-faq.md#çalışma-alanı-dosyaları)):

```gitignore
# Yerel hesap kota okumaları, tek yönetici kilidi, önbellekler, birimler, otonom planlar ve budama yedekleri
.orchestration/provider-state.json
.orchestration/units.jsonl
.orchestration/cloud-units.json
.orchestration/receipts/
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
# İsteğe bağlı: bu dosyalar makineye özel hesap klasörleri içeriyorsa yoksay
.orchestration/codex-pool.json
.orchestration/accounts.json
```

## Bağlantılar

- [English README](README.md) · [Etkileşimli simülatör](https://ahmedkececi.github.io/ultimate-orchestration-skills/) · [Çevrimdışı demo](examples/first-run.md#türkçe-kısa-başlangıç) · [Canlı panel](examples/live-panel.md#canlı-panel) · [Kancalar ve gece modu](examples/autonomous-and-hooks.md#türkçe) · [Çalışma alanı, karşılaştırma ve SSS](examples/workspace-and-faq.md#türkçe)
- [Birim akışı](skills/uos-benchmarks/references/unit-workflow.md) · [Planlama](skills/uos-benchmarks/references/planning.md) · [Kota yönlendirme](skills/uos-benchmarks/references/quota-routing.md) · [Paketli ölçümler](skills/uos-benchmarks/references/model-measurements.md) · [Sağlayıcı ekle](skills/uos-add-provider/)
- [Güvenlik](SECURITY.md) · [Katkı](CONTRIBUTING.md) · [Değişiklik günlüğü](CHANGELOG.md) · [MIT Lisansı](LICENSE)
- İstemci belgeleri: [Claude Code](https://code.claude.com/docs/en/skills) · [Codex](https://learn.chatgpt.com/docs/build-skills) · [Antigravity](https://antigravity.google/docs/migration/workflows-to-skills/)
