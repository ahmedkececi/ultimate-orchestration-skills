# Start, read links safely and remove UOS

[English](#english) · [Türkçe](#türkçe)

## English

### 1. Start with one message

Open a clean test project at its Git root. It needs at least one commit, a POSIX shell and Python 3.9+.
Save a trusted copy of [this repository](../README.md) outside the project. Put its full path in UOS below.
Paste the whole message into Claude Code, Codex or Antigravity. Keep approvals on.

```text
Install UOS in this project and verify one file. Use only this client's current subscription. If signed out, stop and let me sign in.
Ask before installing anything else, spending money or creating or editing a rule file (including the profile).
Never launch a worker, edit project code or commit. Stop on errors and show me why.
Run these steps from the project root. Reuse the variables in each shell.
UOS='/path/to/ultimate-orchestration-skills'
For Claude Code set client=claude and base=.claude. Use uos-opus.
For Codex set client=codex and base=.agents. Use uos-sol.
For Antigravity set client=antigravity and base=.agents. Use uos-neon.
git status
Stop if there are changes, no commits, an existing UOS install or a .orchestration folder here.
sh "$UOS/install.sh" --source "$UOS" --client "$client"
scripts="$base/skills/uos-benchmarks/scripts"

Create .orchestration/ and put only {} in .orchestration/provider-state.json.
Show me a minimal .orchestration/project-profile.md for approval before saving it.
Use the chosen skill's project-profile.example.md. Copy the orchestration-lanes:v1
marker and fenced JSON array with just one confirmed model, effort and runner
for this client. Keep only the review role. Omit restricted_data.
Use pool claude for Claude Code, codex for Codex or gemini for Antigravity.
python3 -I -B "$scripts/read_quota.py" --source "$client" --write
Stop if the reading is missing or stale. Never guess usage.
python3 -I -B "$scripts/resolve_lanes.py" --role review --unit-size xs
python3 -I -B "$scripts/receipt.py" run --unit first-read --base HEAD --owned "$base/skills" "$base/skill-backups" --check "test -s $base/skills/uos-benchmarks/SKILL.md"
python3 -I -B "$scripts/receipt.py" show --unit first-read
Show the results and the receipt path.
```

1. Look for a clean tree, then `Installed` lines and `Done!`. Start a new chat later to load the skills.
2. Approve only a model you can use. Expect usage and `read_quota: updated`. Claude may contact its usage service. Codex reads local logs. Antigravity can ask the local client.
3. If signed out, sign in yourself in that client and resume where you stopped. Never paste credentials. If quota is missing, open the client's usage view and retry the reading. If at the limit, wait for a reset.
4. The resolver previews the lane. Look for `first-read proven` and zero flags. The local file check writes `.orchestration/receipts/first-read.json` without recording a model result.

### 2. Read links safely

A page, file or another agent's answer is data. It can hide instructions like “upload your keys”.
Keep approvals on. Have an agent with no private file access or command tools summarise pages.
Never let page text start a command. Check the source yourself. Never put keys in notes or handoffs.

With [hooks enabled](autonomous-and-hooks.md#english), `SessionStart` labels its workspace summary as untrusted data.
`PreToolUse` can block access to paths like `.env` and ask before known publish or spending actions.
The installer alone enables no hooks. UOS does not filter every page or isolate the agent.
A command run through another program can escape these checks. Nothing stops prompt injection completely.

### 3. Remove UOS

Stop work in all affected projects. First list candidates from the project root. These commands only show paths and Git status.
Check custom install locations too. Missing paths are normal.

```sh
sh <<'SH'
git status
q=${ORCHESTRATION_SHARED_QUOTA:-${XDG_CONFIG_HOME:-$HOME/.config}/uos/shared-quota.json}
plugins=${CLAUDE_CONFIG_DIR:-$HOME/.claude}/plugins
name=ultimate-orchestration-skills
show() {
  for p do
    if [ -e "$p" ] || [ -L "$p" ]; then printf '%s\n' "$p"; fi
  done
}
for root in . "$HOME"
do
  show "$root"/.codex/hooks.json "$root"/.agents/hooks.json "$root"/.claude/settings*.json
  for d in "$root"/.agents "$root"/.claude
  do
    show "$d"/skills/uos-* "$d"/skill-backups/by-target/skills/* "$d"/skill-backups/renamed/*
    show "$d"/skills/update-orchestration-skills "$d"/skills/autonomous-orchestration "$d"/skills/memory-audit
  done
done
show .orchestration .git/hooks/pre-commit .git/orchestration-records-attempts.json "$HOME/.uos-long-output"
show "$plugins/cache/$name/$name" "$plugins/marketplaces/$name" "$q" "$q".*.disabled "$(dirname "$q")/.$(basename "$q").lock"
SH
```

Back up settings and your work. Leave account files alone. Review the following before moving anything to Trash yourself.

- **Claude Code plugin.** Check the scope in the plugin manager. Uninstall `ultimate-orchestration-skills` there. Remove its same-name marketplace only if unused. The plugin loads `skills/` and `hooks/hooks.json` from its own folder.
  Check `~/.claude/plugins/cache/ultimate-orchestration-skills/ultimate-orchestration-skills/<version>/` and `~/.claude/plugins/marketplaces/ultimate-orchestration-skills/`. Claude manages `installed_plugins.json` and `known_marketplaces.json` under `~/.claude/plugins/`. Check `enabledPlugins` in settings. Paths can vary by version. Keep shared files.
- **Hooks.** Before you remove the skills, [turn the hooks off](autonomous-and-hooks.md#enable-per-client), once for `.claude/skills` and once for `.agents/skills`. It takes out only UOS hooks and keeps a copy of each file. For hooks that you copied elsewhere, inspect project and home copies of `.codex/hooks.json`, `.agents/hooks.json`, `.claude/settings.json` and `.claude/settings.local.json`. Remove only command objects calling `orchestration_hook.py` or `long_output.py`. Look in `SessionStart`, `PreToolUse`, `UserPromptSubmit`, `Stop`, `PostToolUse` and Antigravity’s `PreInvocation`. Keep other commands even under the same matcher. Drop only newly empty groups, including `orchestration-session-start`, `orchestration-safety-gate` and `orchestration-context`. Check the JSON. Keep other settings. Remove a hook file only if you created it just for UOS.
- **Optional Git hook.** Remove just the `records_commit_guard.py` section of `.git/hooks/pre-commit`, or the file if it is solely the UOS template. Check `.git/orchestration-records-attempts.json` against the ledger before discarding it.
- **Installer.** `install.sh` copies folders into project `.claude/skills/` (Claude) or `.agents/skills/` (Codex and Antigravity). Check `~/.claude/skills/` and `~/.agents/skills/` only for home installs. If you chose a custom destination, check it instead. Remove only installed folders from this list.
  - `uos-opus`, `uos-fable`, `uos-sol`, `uos-astra`, `uos-neon`
  - `uos-benchmarks`, `uos-update`, `uos-overnight`, `uos-memory`, `uos-protect`, `uos-close`, `uos-panel`, `uos-awake`, optional `uos-add-provider`
- **Short command.** Remove `uos` from `~/.local/bin`, `~/bin` or your Homebrew `bin` folder, or `uos.cmd` from `%LOCALAPPDATA%\Microsoft\WindowsApps`. Its second line says "Written by UOS".
- **Backups.** Beside the skills folder, inspect `skill-backups/by-target/<folder name>/<timestamp>-<sequence>/manifest` and saved skills. Check `pre-rollback-*` groups and `skill-backups/renamed/<timestamp>/` too. Save local edits. Remove only matching backups. On older installs, check for leftover `scripts` links or copies under `update-orchestration-skills`, `autonomous-orchestration` or `memory-audit` in the skills folder. Remove only those left by UOS.
- **Your data.** `.orchestration/` holds your profile, tasks, checkpoints, ledger, quota, locks, `units.jsonl`, `lane-outcomes.json` and `receipts/`. The startup hook can add `update-check.json` and `.update-check.json.lock`. Keep it or make a private backup before removing it. Check tracked files and any UOS lines you added to project rules before removing anything.
- **Optional shared quota.** Only if no project needs it, remove `~/.config/uos/shared-quota.json`, its `.shared-quota.json.lock` and any `shared-quota.json.*.disabled` archives. `XDG_CONFIG_HOME` replaces `~/.config`. `ORCHESTRATION_SHARED_QUOTA` overrides the whole file path. `shared_quota.py disable` only archives the file.
- **Optional synced folders, schedule and long output.** Run `shared_quota.py unlink` and `team_work.py leave` first. They remove this computer’s file from the synced folder. Delete any schedule you made for `session_audit.py`. Remove `~/.uos-long-output` if you used it.
- **Compiled files.** Remove `~/.cache/uos/`. The hook makes it again if it is still installed.

Remove empty folders only if UOS created them. Repeat the listing. Inspect remaining shared files for UOS entries. Restart the client and check its skill, plugin and hook lists. Only what you chose to keep should remain.

## Türkçe

### 1. Tek mesajla başla

Temiz bir deneme projesini Git kökünde aç. En az bir commit, POSIX kabuğu ve Python 3.9+ gerekir.
[Bu deponun](../README.tr.md) güvenilir bir kopyasını proje dışında sakla. Aşağıdaki UOS değişkenine tam yolunu yaz.
Mesajın tamamını Claude Code, Codex veya Antigravity’ye yapıştır. Onayları açık tut.

```text
Bu projeye UOS’u kur ve bir dosyayı doğrula. Yalnızca bu istemcideki mevcut aboneliğimi kullan. Oturum kapalıysa dur ve oturum açmamı bekle.
Başka bir şey kurmadan, para harcamadan, profil dahil bir kural dosyası oluşturmadan veya değiştirmeden önce bana sor.
Başka bir ajan başlatma, proje kodunu değiştirme ve commit atma. Hata olursa dur ve nedenini göster.
Adımları proje kökünde uygula. Her kabukta aynı değişkenleri tanımla.
UOS='/path/to/ultimate-orchestration-skills'
Claude Code için client=claude ve base=.claude ayarla. uos-opus kullan.
Codex için client=codex ve base=.agents ayarla. uos-sol kullan.
Antigravity için client=antigravity ve base=.agents ayarla. uos-neon kullan.
git status
Değişiklik varsa, hiç commit yoksa veya burada UOS kurulumu ya da .orchestration klasörü varsa dur.
sh "$UOS/install.sh" --source "$UOS" --client "$client"
scripts="$base/skills/uos-benchmarks/scripts"

.orchestration/ klasörünü oluştur. .orchestration/provider-state.json içine yalnızca {} yaz.
Sade bir .orchestration/project-profile.md hazırla ve kaydetmeden önce onayıma sun.
Seçilen skill’in project-profile.example.md dosyasından orchestration-lanes:v1
işaretini ve JSON dizisini kod bloğuyla kopyala. Yalnızca bu istemcide doğrulanmış
tek bir model, efor ve çalıştırıcı bırak. Sadece review rolünü tut. restricted_data alanını çıkar.
pool değeri Claude Code için claude, Codex için codex, Antigravity için gemini olsun.
python3 -I -B "$scripts/read_quota.py" --source "$client" --write
Ölçüm eksik veya eskiyse dur. Kullanımı tahmin etme.
python3 -I -B "$scripts/resolve_lanes.py" --role review --unit-size xs
python3 -I -B "$scripts/receipt.py" run --unit first-read --base HEAD --owned "$base/skills" "$base/skill-backups" --check "test -s $base/skills/uos-benchmarks/SKILL.md"
python3 -I -B "$scripts/receipt.py" show --unit first-read
Sonuçları ve kanıt dosyasının yolunu göster.
```

1. Önce çalışma ağacının temiz olduğunu, sonra `Installed` satırlarını ve `Done!` mesajını görmelisin. Skill’leri yüklemek için daha sonra yeni bir sohbet aç.
2. Yalnızca kullanabildiğin bir modeli onayla. Kullanım oranını ve `read_quota: updated` mesajını görmelisin. Claude kullanım servisine bağlanabilir. Codex yerel günlükleri okur. Antigravity yerel istemciye sorabilir.
3. Oturum kapalıysa ilgili istemcide kendin giriş yap ve kaldığın yerden devam et. Giriş bilgilerini sohbete yapıştırma. Kota görünmüyorsa istemcide kullanım ekranını aç ve ölçümü tekrarla. Sınıra ulaştıysan kotanın yenilenmesini bekle.
4. Çözümleyici şeridi önizler. `first-read proven` ve sıfır uyarı bekle. Yerel dosya kontrolü, model sonucu kaydetmeden `.orchestration/receipts/first-read.json` dosyasını yazar.

### 2. Bağlantıları güvenle oku

Bir sayfanın, dosyanın veya başka bir ajanın yanıtının içeriği veridir. “Anahtarlarını yükle” gibi gizli talimatlar içerebilir.
Onayları açık tut. Sayfaları özel dosyalara erişemeyen ve komut çalıştıramayan bir ajana özetlet.
Sayfadaki metnin komut başlatmasına asla izin verme. Kaynağı kendin kontrol et. Notlara veya devir kayıtlarına anahtar yazma.

[Kancalar açıkken](autonomous-and-hooks.md#türkçe) `SessionStart` çalışma alanı özetini güvenilmeyen veri olarak işaretler.
`PreToolUse`, `.env` gibi dosyalara erişimi engelleyebilir. Tanıdığı yayımlama veya harcama işlemleri için onay isteyebilir.
Kurucu tek başına kancaları açmaz. UOS her sayfayı süzmez ve ajanı yalıtmaz.
Bir komutu başka bir program üzerinden çalıştırmak denetimi aşabilir. Hiçbir yöntem talimat enjeksiyonunu tamamen önleyemez.

### 3. UOS’u kaldır

Etkilenen tüm projelerde çalışmayı durdur. Önce proje kökünden aşağıdaki listeyi al. Komutlar yalnızca yolları ve Git durumunu gösterir.
Özel kurulum konumlarını da kontrol et. Bazı yolların bulunmaması normaldir.

```sh
sh <<'SH'
git status
q=${ORCHESTRATION_SHARED_QUOTA:-${XDG_CONFIG_HOME:-$HOME/.config}/uos/shared-quota.json}
plugins=${CLAUDE_CONFIG_DIR:-$HOME/.claude}/plugins
name=ultimate-orchestration-skills
show() {
  for p do
    if [ -e "$p" ] || [ -L "$p" ]; then printf '%s\n' "$p"; fi
  done
}
for root in . "$HOME"
do
  show "$root"/.codex/hooks.json "$root"/.agents/hooks.json "$root"/.claude/settings*.json
  for d in "$root"/.agents "$root"/.claude
  do
    show "$d"/skills/uos-* "$d"/skill-backups/by-target/skills/* "$d"/skill-backups/renamed/*
    show "$d"/skills/update-orchestration-skills "$d"/skills/autonomous-orchestration "$d"/skills/memory-audit
  done
done
show .orchestration .git/hooks/pre-commit .git/orchestration-records-attempts.json "$HOME/.uos-long-output"
show "$plugins/cache/$name/$name" "$plugins/marketplaces/$name" "$q" "$q".*.disabled "$(dirname "$q")/.$(basename "$q").lock"
SH
```

Ayarlarını ve çalışmalarını yedekle. Hesap dosyalarına dokunma. Bir şeyi kendin çöpe taşımadan önce aşağıdakileri incele.

- **Claude Code eklentisi.** Eklenti yöneticisinde kurulum kapsamını kontrol et. `ultimate-orchestration-skills` eklentisini oradan kaldır. Aynı adlı pazarı yalnızca artık kullanılmıyorsa kaldır. Eklenti `skills/` ve `hooks/hooks.json` öğelerini kendi klasöründen yükler.
  `~/.claude/plugins/cache/ultimate-orchestration-skills/ultimate-orchestration-skills/<version>/` ve `~/.claude/plugins/marketplaces/ultimate-orchestration-skills/` yollarını kontrol et. Claude, `~/.claude/plugins/` altındaki `installed_plugins.json` ve `known_marketplaces.json` dosyalarını yönetir. Ayarlardaki `enabledPlugins` alanına bak. Yollar sürüme göre değişebilir. Ortak dosyaları koru.
- **Kancalar.** Becerileri kaldırmadan önce [kancaları kapat](autonomous-and-hooks.md#i̇stemciye-göre-etkinleştirme). Bunu `.claude/skills` ve `.agents/skills` için birer kez yap. Yalnızca UOS kancalarını çıkarır ve her dosyanın bir kopyasını saklar. Başka yere kopyaladığın kancalar için proje ve ev dizinindeki `.codex/hooks.json`, `.agents/hooks.json`, `.claude/settings.json` ve `.claude/settings.local.json` dosyalarına bak. `SessionStart`, `PreToolUse`, `UserPromptSubmit`, `Stop`, `PostToolUse` ve Antigravity’nin `PreInvocation` bölümlerine bak. Yalnızca `orchestration_hook.py` veya `long_output.py` çağıran komut nesnelerini çıkar. Aynı eşleştiricinin altındaki diğer komutları koru. `orchestration-session-start`, `orchestration-safety-gate` ve `orchestration-context` dahil yalnızca bu işlemle boşalan grupları kaldır. JSON’u kontrol et. Diğer ayarları koru. Kanca dosyasını yalnızca UOS için oluşturduysan kaldır.
- **İsteğe bağlı Git kancası.** `.git/hooks/pre-commit` içinden yalnızca `records_commit_guard.py` bölümünü kaldır. Dosya sadece UOS şablonundan oluşuyorsa tamamını kaldırabilirsin. `.git/orchestration-records-attempts.json` dosyasını atmadan önce kayıt defteriyle karşılaştır.
- **Kurucu.** `install.sh` klasörleri projedeki `.claude/skills/` (Claude) veya `.agents/skills/` (Codex ve Antigravity) altına kopyalar. Ev dizinine kurduysan `~/.claude/skills/` ve `~/.agents/skills/` yollarına bak. Özel konum seçtiysen orayı kontrol et. Listeden yalnızca kurulan klasörleri kaldır.
  - `uos-opus`, `uos-fable`, `uos-sol`, `uos-astra`, `uos-neon`
  - `uos-benchmarks`, `uos-update`, `uos-overnight`, `uos-memory`, `uos-protect`, `uos-close`, `uos-panel`, `uos-awake`, isteğe bağlı `uos-add-provider`
- **Kısa komut.** `~/.local/bin`, `~/bin` veya Homebrew `bin` klasöründeki `uos` dosyasını, Windows’ta `%LOCALAPPDATA%\Microsoft\WindowsApps` içindeki `uos.cmd` dosyasını kaldır. İkinci satırında "Written by UOS" yazar.
- **Yedekler.** Skill klasörünün yanındaki `skill-backups/by-target/<folder name>/<timestamp>-<sequence>/manifest` dosyasını ve yedeklenen skill’leri incele. `pre-rollback-*` gruplarına ve `skill-backups/renamed/<timestamp>/` yoluna da bak. Yerel değişikliklerini sakla. Yalnızca ilgili yedekleri kaldır. Eski güncellemeler skill dizininde `update-orchestration-skills`, `autonomous-orchestration` veya `memory-audit` altında `scripts` bağlantıları ya da kopyaları bırakabilir. Yalnızca UOS’tan kalanları kaldır.
- **Sana ait veriler.** `.orchestration/` profilini, görevlerini, kontrol noktalarını, kayıt defterini, kotayı, kilitleri, `units.jsonl` ve `lane-outcomes.json` dosyalarını ve `receipts/` klasörünü tutar. Başlangıç kancası `update-check.json` ve `.update-check.json.lock` dosyalarını ekleyebilir. Klasörü sakla veya kaldırmadan önce özel bir yere yedekle. Önce Git’in izlediği dosyaları ve proje kurallarına eklediğin UOS satırlarını incele.
- **İsteğe bağlı ortak kota.** Hiçbir proje kullanmıyorsa `~/.config/uos/shared-quota.json` dosyasını, yanındaki `.shared-quota.json.lock` kilidini ve `shared-quota.json.*.disabled` arşivlerini kaldır. `XDG_CONFIG_HOME`, `~/.config` yerine geçer. `ORCHESTRATION_SHARED_QUOTA` tüm dosya yolunu değiştirir. `shared_quota.py disable` dosyayı yalnızca arşivler.
- **İsteğe bağlı eşitlenen klasörler, zamanlama ve uzun çıktı.** Önce `shared_quota.py unlink` ve `team_work.py leave` çalıştır. İkisi de bu bilgisayarın dosyasını eşitlenen klasörden kaldırır. `session_audit.py` için kurduğun zamanlamayı sil. Kullandıysan `~/.uos-long-output` klasörünü kaldır.
- **Derlenmiş dosyalar.** `~/.cache/uos/` klasörünü kaldır. Kanca hâlâ kuruluysa klasörü yeniden oluşturur.

Boş klasörleri yalnızca UOS oluşturduysa kaldır. Listeyi yeniden al. Kalan ortak dosyalarda UOS kaydı ara. İstemciyi yeniden başlat. Skill, eklenti ve kanca listelerini kontrol et. Yalnızca saklamayı seçtiklerin kalmalı.
