# Run one unit to a proven result

Work from the Git root with a project profile. For submodules, run without `--copy`. Undo covers only the main repository.
Set `scripts` to the installed scripts directory.

```sh
python3 -I -B "$scripts/run.py" start --unit api-1 --role coding --unit-size s \
  --brief brief.md --owns src/api tests/test_api.py --check "python3 -B -m unittest tests.test_api"
```

It checks the brief, reserves a lane, saves an undo point, runs each check once, starts the worker, waits, checks
again and prints at most 20 lines. Start it in the background. No polling is needed.
Exit codes: 0 proven, 1 failed, 2 a person has to decide, 3 could not start (no quota or lane).
The unit stays open. Accept it with the printed `unit.py finish` command or start with `--accept`.

`qb run`, `run.py start` and `unit.py start` check quota themselves. The optional hook
(`ORCHESTRATION_ENFORCE_LANE_GATE=1`) skips them. For direct launches such as `gemini -p` or
`swarm run`, give a project pool or model and its current usage, e.g. `LANE: codex 5h 15%`.
The hook uses the bundled lanes if the profile has no lane list. It checks the name and percentage
format only. It sees only calls the client sends. The supplied Antigravity matcher skips native Swarm.

Action checks recognise common commands, package runners and literal file paths. Aliases, scripts
and paths built at runtime can escape detection. Use client permissions to limit access.

- **Options:** all options of `unit.py start`, `--dry-run`, `--timeout MIN` for each worker turn (default 60) and
  `--check-timeout SECONDS` for each check (default 300).
- **Correction:** after a failed check the same worker gets one round if still allowed. `--no-fix` turns it off.
- **Proof.** `fixed` means at least one check failed before work and all pass now. A missing program
  (exit 127) does not count as a failure before work. Otherwise passing checks show `kept`.
  For a bug fix, `--accept` stops with 2 on `kept`. Inspect the work and use `unit.py finish` to accept it.
  The runner looks for words such as `fix`, `bug`, `regression`, `hata` or `düzelt` in the unit name and the first
  lines of the brief.
  Use `--bugfix` or `--no-bugfix` if the wording could mislead it.
- **No quota before the first file:** short failures are repeated, then the next allowed lane starts.
  If the best lane gets quota back within 10 minutes, the start waits for it once.
- **Quota, login or time ends after files were written:** another lane goes on with the same files, at most twice.
  The attempts are `api-1`, `api-1-2` and `api-1-3`. `--no-handover` turns it off.
- **Chosen lane:** `--candidate` is not replaced unless you add `--or-other`.
- **Separate folder:** With `--copy` alone, the copy starts at `HEAD`. Use `run.py land --unit api-1` to recheck changed files and land.
  With `--copy --accept`, the relay, `queue add --copy` or `qb queue work --max 2` through `4`, copies start from a
  temporary snapshot of tracked files and new files Git does not ignore. Jobs land one at a time and checks run
  again in the project. Without `--accept`, approval stays open. A conflict keeps the copy. After resolving it,
  use `run.py resume --unit api-1` to continue with the same approval choice.
  The job runs alone in the project if a copy cannot open or an uncommitted owned file does not match its last
  accepted receipt. It also runs alone if a check fails only in the copy before work, or fails in both folders
  and the copy lacks an ignored dependency folder. Quebee only looks for `node_modules`, `.venv`, `venv`, `vendor`,
  `Pods` and `.tox`. It cannot tell if dependencies are complete. For parallel copies, set a setup command in
  `.orchestration/copy-setup.json`, for example `{"run":["npm","ci"]}`.
  Ignored files in the copy keep it open. `--discard-ignored` removes them and names them.
- **Files outside the owned paths:** uncommitted ones are saved first. If one changes during the work, the result is 2
  with the command that brings it back.
  The report names files of other units. An edit during a turn counts as outside if the owner was idle.
  If the edit is right, accept the owner's unit first. If both workers ran at the same time, check the edit yourself
  before accepting.
- **Files that Git ignores:** outside the owned paths they are not saved. If a worker changes or deletes one, the run
  does not notice it and cannot bring it back. Save such files yourself first or use `--copy`.
- **File mode:** a changed execute bit counts as a changed file. For files already changed outside the owned paths,
  `unit.py finish` also checks the mode.
- **Credentials in a check:** values after options like `--token` or in forms like `--api-key=...`, `Bearer ...` and
  `://user:password@` are hidden from prompts, notes, output and results. Common tokens and private
  key blocks are also hidden. Unrecognised secrets can still appear.
  `job.json` keeps the check as given, and your brief is sent as you wrote it. Prefer an environment variable.
  Quebee hides likely secrets from checks and Git hooks. It looks for sensitive names, common tokens and passwords in URLs.
  It can miss other secrets.
  A check is a normal program and can still read files in your home folder, including `~/.aws`.
  If a check needs a setting, run `python3 -I -B "$scripts/connect_ai.py" checks allow DATABASE_URL` with its name.
  Run `checks` without `allow` to see the list. The project keeps names in `.orchestration/check-env.json`.
  Workers then see this setting too. A paid API key needs its own permission, described below.
  Both `NAME=value command` and `env NAME=value command` set a value for that check only.

```sh
python3 -I -B "$scripts/run.py" resume --unit api-1
python3 -I -B "$scripts/run.py" review --unit api-1
python3 -I -B "$scripts/run.py" undo --unit api-1
python3 -I -B "$scripts/run.py" combine --units api-1 web-1 --check "make test"
```

`resume` says what it found and goes on from there. Use it after a crash or an exit with 2 or 3.
It waits up to the check time limits plus a short margin. If checks ended without an answer, it stops with 2.
The next `resume` repeats them. After acceptance it lists files that changed since.
`review` asks a read-only reviewer from a different family than every author. `--review` also tries when
review is `recommended` for a lower-tier lane, `package.json` or `pyproject.toml`. If no reviewer is available,
recommended reviews can be skipped. Login, payment, database and publishing settings require review by default.
File names are clues. Unusual names may be missed. After a manual `land`, run `review` yourself.
A failed or unclear review is no approval. If it is not
known that the reviewer ended with success, for example after a crash, the next `review` asks again. After your
correction the checks run again and only the new difference is reviewed. There are at most two reviews.
`undo` goes back to before the first attempt. Run `combine` before `land`, while the copies are open.

The full log is in `.orchestration/runs/<unit>/`. Keep it local. It holds the brief and the worker's output.
Subscription workers skip paid API keys by default. If there is no subscription login, or you set a cloud route, the
worker uses its key.
If Quebee cannot identify your key-only login, run `python3 -I -B "$scripts/connect_ai.py" workers allow OPENAI_API_KEY`
with your provider's variable name. This can incur charges. Use `workers` alone to see this separate list.
Nothing is pushed, published or committed.
Workers have no network and cannot install packages (Claude gets file tools only; Codex and Antigravity run sandboxed without network); send such work to a delegate of the manager's own client with `unit.py start`.
Connected pools cannot use `--copy` and cannot review, because their client always works in the project and can write.

# Bir birimi kanıtlanmış sonuca götürün

Git kökünde, proje profiliyle çalışın. Alt modül varsa `--copy` kullanmayın. Geri alma yalnızca ana depoyu kapsar.
`scripts` değişkenine kurulu betik klasörünü yazın.

```sh
python3 -I -B "$scripts/run.py" start --unit api-1 --role coding --unit-size s \
  --brief brief.md --owns src/api tests/test_api.py --check "python3 -B -m unittest tests.test_api"
```

Görev metnini denetler, hat ayırır, geri alma noktası kaydeder, her kontrolü bir kez çalıştırır, işçiyi başlatır,
bekler, yeniden kontrol eder ve en çok 20 satır yazar. Arka planda başlatın. Ara ara sormak gerekmez.
Çıkış kodları: 0 kanıtlandı, 1 başarısız, 2 bir kişi karar vermeli, 3 başlayamadı (kota veya hat yok).
Birim açık kalır. Yazılan `unit.py finish` komutuyla kabul edin veya `--accept` ile başlatın.

`qb run`, `run.py start` ve `unit.py start` kotayı kendileri denetler. İsteğe bağlı kanca
(`ORCHESTRATION_ENFORCE_LANE_GATE=1`) bunları atlar. `gemini -p` veya `swarm run` gibi doğrudan
başlatmalarda projenin havuzunu veya modelini ve güncel kullanımı yazın. Örnek olarak
`ŞERİT: codex 5h %15` kullanabilirsiniz. Profilde hat listesi yoksa kanca yerleşik hatları kullanır.
Yalnızca adı ve yüzdenin biçimini denetler. Sadece istemcinin ilettiği çağrıları görür.
Antigravity ile gelen eşleştirici yerleşik Swarm çağrılarını atlar.

Eylem denetimi yaygın komutları, paket çalıştırıcılarını ve açıkça yazılmış dosya yollarını tanır.
Takma adları, betikleri ve çalışma sırasında oluşturulan yolları kaçırabilir. Erişimi istemci izinleriyle sınırlayın.

- **Seçenekler:** `unit.py start` seçeneklerinin tümü, `--dry-run`, her işçi turu için `--timeout DAKİKA`
  (varsayılan 60) ve her kontrol için `--check-timeout SANİYE` (varsayılan 300).
- **Düzeltme:** başarısız kontrolden sonra profil hattına hâlâ izin veriyorsa aynı işçi bir tur daha alır.
  `--no-fix` bunu kapatır.
- **Kanıt.** `fixed`, işten önce en az bir kontrolün başarısız olduğunu ve şimdi hepsinin geçtiğini gösterir.
  Bulunamayan program (çıkış 127) önceki başarısızlık sayılmaz. Diğer geçen kontrollerde `kept` yazar.
  Hata düzeltmesinde `kept` çıkarsa `--accept` kod 2 ile durur. İşi inceleyip `unit.py finish` ile kabul edebilirsiniz.
  Çalıştırıcı birim adında ve görev metninin ilk satırlarında `fix`, `bug`, `regression`, `hata` veya `düzelt` gibi
  sözcükler arar.
  Metin yanıltıcıysa `--bugfix` veya `--no-bugfix` kullanın.
- **İlk dosyadan önce kota yoksa:** kısa hatalar yinelenir, sonra izinli sıradaki hat başlar.
  En iyi hattın kotası 10 dakika içinde yenilenecekse başlangıç onu bir kez bekler.
- **Dosya yazıldıktan sonra kota, oturum veya süre biterse:** başka bir hat aynı dosyalarla sürdürür, en çok iki kez.
  Denemeler `api-1`, `api-1-2` ve `api-1-3` olur. `--no-handover` bunu kapatır.
- **Seçilen hat:** `--or-other` eklemezseniz `--candidate` değiştirilmez.
- **Ayrı klasör:** Yalnızca `--copy` ile kopya `HEAD` üzerinden açılır. Değişen dosyaları yeniden denetip aktarmak için
  `run.py land --unit api-1` kullanın. `--copy --accept`, devir, `queue add --copy` veya `qb queue work --max 2` ile `4`
  arasında kopya, Git'in izlediği dosyaların ve yok saymadığı yeni dosyaların o anki halinden oluşturulur.
  İşler tek tek projeye aktarılır ve kontroller projede yinelenir. `--accept` yoksa iş onay bekler. Çakışmada kopya
  korunur. Çakışmayı çözdükten sonra aynı onay seçimiyle sürdürmek için `run.py resume --unit api-1` kullanın.
  Kopya açılamazsa veya işin commit edilmemiş bir dosyası son kabul kaydıyla uyuşmazsa iş projede tek başına çalışır.
  İş öncesinde bir kontrol yalnızca kopyada başarısız olursa ya da iki yerde de başarısız olup kopyada Git'in yok
  saydığı bir bağımlılık klasörü eksikse de iş tek başına çalışır. Quebee yalnızca `node_modules`, `.venv`, `venv`, `vendor`,
  `Pods` ve `.tox` klasörlerini arar. Bağımlılıkların eksiksiz olduğunu anlayamaz. Paralel kopyalar için
  `.orchestration/copy-setup.json` dosyasına kurulum komutunu yazın. Örneğin `{"run":["npm","ci"]}`.
  Kopyadaki yok sayılan dosyalar onu açık tutar. `--discard-ignored` bunları siler ve adlarını yazar.
- **Sahip olunan yolların dışı:** commit edilmemiş dosyalar önce kaydedilir. İş sırasında biri değişirse sonuç 2 olur
  ve geri getiren komut yazılır.
  Rapor diğer birimlerin dosyalarını gösterir. Sahibi çalışmıyorsa turdaki değişiklik kapsam dışı sayılır.
  Değişiklik doğruysa önce sahibinin birimini kabul edin. İki işçi aynı anda çalıştıysa kabul etmeden önce
  değişikliği inceleyin.
- **Git'in yok saydığı dosyalar:** sahip olunan yolların dışındaysa kaydedilmez. İşçi birini değiştirir veya silerse
  çalışma bunu fark etmez ve geri getiremez. Bu dosyaları önce kendiniz yedekleyin veya `--copy` kullanın.
- **Dosya kipi:** çalıştırma izni değişen dosya değişmiş sayılır. `unit.py finish`, birime ait yolların dışında önceden
  değişmiş dosyaların kipini de denetler.
- **Kontroldeki gizli bilgi:** `--token` gibi seçeneklerden sonraki ve `--api-key=...`, `Bearer ...`,
  `://kullanıcı:parola@` gibi biçimlerdeki değerler işçi metninde, notlarda, çıktıda ve sonuçlarda gizlenir.
  Yaygın erişim belirteçleri ve özel anahtar blokları da gizlenir. Tanınmayan gizli bilgiler görünebilir.
  `job.json` kontrolü olduğu gibi tutar, görev metniniz de yazdığınız gibi gönderilir. Ortam
  değişkeni kullanın. Quebee gizli görünen ayarları kontrollerden ve Git kancalarından gizler. Ayar adlarına,
  bilinen belirteç kalıplarına ve adreslerdeki parolalara bakar. Bazılarını gözden kaçırabilir. Kontrol normal bir programdır.
  Ev klasörünüzdeki dosyaları, örneğin `~/.aws` içeriğini okuyabilir.
  Gereken ayarın adıyla `python3 -I -B "$scripts/connect_ai.py" checks allow DATABASE_URL` komutunu çalıştırın.
  Listeyi görmek için yalnızca `checks` kullanın. Quebee ayar adlarını projenin `.orchestration/check-env.json` dosyasında tutar.
  Bu ayarı işçiler de görür. Ücretli API anahtarı için aşağıdaki ayrı izin gerekir.
  `NAME=value komut` ve `env NAME=value komut` yalnızca o kontrol için değer atar.

`resume` ne bulduğunu söyler ve oradan sürdürür. Çökmeden veya 2 ya da 3 koduyla çıkıştan sonra kullanın.
Kontrol sürelerine kısa bir pay ekleyerek bekler. Kontroller yanıtsız bittiyse 2 ile durur. Sonraki `resume`
onları yineler. Kabulden sonra değişen dosyaları da gösterir.
`review` tüm yazarların ailelerinden farklı bir aileye salt okunur inceleme yaptırır. Alt düzey bir hat,
`package.json` veya `pyproject.toml` için inceleme önerilir (`recommended`). `--review` inceleyen bulamazsa
bu işlere devam eder. Oturum açma, ödeme, veritabanı ve yayımlama ayarları için varsayılan olarak inceleme gerekir.
Dosya adlarından anlaşılmayan durumlar gözden kaçabilir. Elle `land` yaptıktan sonra `review` komutunu siz çalıştırın.
Başarısız veya belirsiz inceleme onay
değildir. İnceleyenin başarıyla bittiği bilinmiyorsa, örneğin bir çökmeden sonra, sonraki `review` yeniden sorar.
Düzeltmenizden sonra kontroller yinelenir ve yalnızca yeni fark incelenir. En çok iki inceleme yapılır.
`undo` ilk denemeden önceki hale döner. `combine` komutunu `land` öncesinde, kopyalar açıkken çalıştırın.

Tam günlük `.orchestration/runs/<birim>/` klasöründedir. Yerelde tutun. Görev metnini ve işçi çıktısını içerir.
Üyelikle çalışan işçiler varsayılan olarak ücretli API anahtarlarını almaz. Yalnızca anahtarla açılan oturum
veya seçtiğiniz bulut bağlantısı kendi anahtarını kullanabilir. Quebee anahtarlı oturumunuzu tanıyamazsa
`python3 -I -B "$scripts/connect_ai.py" workers allow OPENAI_API_KEY` komutunu sağlayıcınızın değişken adıyla
çalıştırın. Bu işlem ücret doğurabilir. Bu ayrı listeyi görmek için yalnızca `workers` kullanın.
Hiçbir şey gönderilmez, yayımlanmaz veya commit edilmez.
İşçilerin ağ erişimi yoktur ve paket kuramazlar (Claude yalnızca dosya araçları alır; Codex ve Antigravity ağsız yalıtımda çalışır); bu tür işleri `unit.py start` ile yöneticinin kendi istemcisindeki bir alt ajana verin.
Bağlı havuzlar `--copy` kullanamaz ve inceleme yapamaz, çünkü istemcileri hep projede çalışır ve yazabilir.
