# Run one unit to a proven result

Work from the Git root with a project profile. Set `scripts` to the installed scripts directory.

```sh
python3 -I -B "$scripts/run.py" start --unit api-1 --role coding --unit-size s \
  --brief brief.md --owns src/api tests/test_api.py --check "python3 -B -m unittest tests.test_api"
```

It checks the brief, reserves a lane, saves an undo point, runs each check once, starts the worker, waits, checks
again and prints at most 20 lines. Start it in the background. No polling is needed.
Exit codes: 0 proven, 1 failed, 2 a person has to decide, 3 could not start (no quota or lane).
The unit stays open. Accept it with the printed `unit.py finish` command or start with `--accept`.

- **Options:** all options of `unit.py start`, `--dry-run`, `--timeout MIN` for each worker turn (default 60) and
  `--check-timeout SECONDS` for each check (default 300).
- **Correction:** after a failed check the same worker gets one round if still allowed. `--no-fix` turns it off.
- **Check that already passes:** a note says so, because it proves no change.
- **No quota before the first file:** short failures are repeated, then the next allowed lane starts.
  If the best lane gets quota back within 10 minutes, the start waits for it once.
- **Quota, login or time ends after files were written:** another lane goes on with the same files, at most twice.
  The attempts are `api-1`, `api-1-2` and `api-1-3`. `--no-handover` turns it off.
- **Chosen lane:** `--candidate` is not replaced unless you add `--or-other`.
- **Separate folder:** `--copy` leaves your files alone until `run.py land --unit api-1`.
  Ignored files in the copy keep it open. `--discard-ignored` removes them and names them.
- **Files outside the owned paths:** uncommitted ones are saved first. If one changes during the work, the result is 2
  with the command that brings it back.
- **Files that Git ignores:** outside the owned paths they are not saved. If a worker changes or deletes one, the run
  does not notice it and cannot bring it back. Save such files yourself first or use `--copy`.
- **File mode:** a changed execute bit counts as a changed file. For files already changed outside the owned paths,
  `unit.py finish` also checks the mode.
- **Credentials in a check:** values after options like `--token` or in forms like `--api-key=...`, `Bearer ...` and
  `://user:password@` are hidden from prompts, notes, output and results. Other forms are not recognised.
  `job.json` keeps the check as given, and your brief is sent as you wrote it. Prefer an environment variable.

```sh
python3 -I -B "$scripts/run.py" resume --unit api-1
python3 -I -B "$scripts/run.py" review --unit api-1
python3 -I -B "$scripts/run.py" undo --unit api-1
python3 -I -B "$scripts/run.py" combine --units api-1 web-1 --check "make test"
```

`resume` says what it found and goes on from there. Use it after a crash or an exit with 2 or 3.
It waits for checks that still run. If they ended without an answer, it stops with 2. The next `resume` repeats them.
`review` asks a model of another family, read only, and stores its answer. `--review` at the start does this for
units that need it, but with `--copy` you run it after `land`. A failed or unclear review is no approval. If it is not
known that the reviewer ended with success, for example after a crash, the next `review` asks again. After your
correction the checks run again and only the new difference is reviewed. There are at most two reviews.
`undo` goes back to before the first attempt. Run `combine` before `land`, while the copies are open.

The full log is in `.orchestration/runs/<unit>/`. Keep it local. It holds the brief and the worker's output.
Workers get no keys of other providers. Nothing is pushed, published or committed.
Connected pools cannot use `--copy` and cannot review, because their client always works in the project and can write.

# Bir birimi kanıtlanmış sonuca götürün

Git kökünde, proje profiliyle çalışın. `scripts` değişkenine kurulu betik klasörünü yazın.

```sh
python3 -I -B "$scripts/run.py" start --unit api-1 --role coding --unit-size s \
  --brief brief.md --owns src/api tests/test_api.py --check "python3 -B -m unittest tests.test_api"
```

Görev metnini denetler, hat ayırır, geri alma noktası kaydeder, her kontrolü bir kez çalıştırır, işçiyi başlatır,
bekler, yeniden kontrol eder ve en çok 20 satır yazar. Arka planda başlatın. Ara ara sormak gerekmez.
Çıkış kodları: 0 kanıtlandı, 1 başarısız, 2 bir kişi karar vermeli, 3 başlayamadı (kota veya hat yok).
Birim açık kalır. Yazılan `unit.py finish` komutuyla kabul edin veya `--accept` ile başlatın.

- **Seçenekler:** `unit.py start` seçeneklerinin tümü, `--dry-run`, her işçi turu için `--timeout DAKİKA`
  (varsayılan 60) ve her kontrol için `--check-timeout SANİYE` (varsayılan 300).
- **Düzeltme:** başarısız kontrolden sonra profil hattına hâlâ izin veriyorsa aynı işçi bir tur daha alır.
  `--no-fix` bunu kapatır.
- **Baştan geçen kontrol:** bir not bunu söyler, çünkü değişikliği kanıtlamaz.
- **İlk dosyadan önce kota yoksa:** kısa hatalar yinelenir, sonra izinli sıradaki hat başlar.
  En iyi hattın kotası 10 dakika içinde yenilenecekse başlangıç onu bir kez bekler.
- **Dosya yazıldıktan sonra kota, oturum veya süre biterse:** başka bir hat aynı dosyalarla sürdürür, en çok iki kez.
  Denemeler `api-1`, `api-1-2` ve `api-1-3` olur. `--no-handover` bunu kapatır.
- **Seçilen hat:** `--or-other` eklemezseniz `--candidate` değiştirilmez.
- **Ayrı klasör:** `--copy`, `run.py land --unit api-1` komutuna kadar dosyalarınıza dokunmaz.
  Kopyadaki yok sayılan dosyalar onu açık tutar. `--discard-ignored` bunları siler ve adlarını yazar.
- **Sahip olunan yolların dışı:** commit edilmemiş dosyalar önce kaydedilir. İş sırasında biri değişirse sonuç 2 olur
  ve geri getiren komut yazılır.
- **Git'in yok saydığı dosyalar:** sahip olunan yolların dışındaysa kaydedilmez. İşçi birini değiştirir veya silerse
  çalışma bunu fark etmez ve geri getiremez. Bu dosyaları önce kendiniz yedekleyin veya `--copy` kullanın.
- **Dosya kipi:** çalıştırma izni değişen dosya değişmiş sayılır. `unit.py finish`, birime ait yolların dışında önceden
  değişmiş dosyaların kipini de denetler.
- **Kontroldeki gizli bilgi:** `--token` gibi seçeneklerden sonraki ve `--api-key=...`, `Bearer ...`,
  `://kullanıcı:parola@` gibi biçimlerdeki değerler işçi metninde, notlarda, çıktıda ve sonuçlarda gizlenir. Başka
  biçimler tanınmaz. `job.json` kontrolü olduğu gibi tutar, görev metniniz de yazdığınız gibi gönderilir. Ortam
  değişkeni kullanın.

`resume` ne bulduğunu söyler ve oradan sürdürür. Çökmeden veya 2 ya da 3 koduyla çıkıştan sonra kullanın.
Süren kontrolleri bekler. Yanıtsız bittilerse 2 ile durur. Sonraki `resume` onları yineler.
`review` başka aileden bir modele salt okunur sorar ve yanıtını kaydeder. Başlangıçta `--review`, gereken birimler
için bunu kendisi yapar, `--copy` ile ise `land` sonrasında siz çalıştırırsınız. Başarısız veya belirsiz inceleme onay
değildir. İnceleyenin başarıyla bittiği bilinmiyorsa, örneğin bir çökmeden sonra, sonraki `review` yeniden sorar.
Düzeltmenizden sonra kontroller yinelenir ve yalnızca yeni fark incelenir. En çok iki inceleme yapılır.
`undo` ilk denemeden önceki hale döner. `combine` komutunu `land` öncesinde, kopyalar açıkken çalıştırın.

Tam günlük `.orchestration/runs/<birim>/` klasöründedir. Yerelde tutun. Görev metnini ve işçi çıktısını içerir.
İşçiler başka sağlayıcıların anahtarlarını almaz. Hiçbir şey gönderilmez, yayımlanmaz veya commit edilmez.
Bağlı havuzlar `--copy` kullanamaz ve inceleme yapamaz, çünkü istemcileri hep projede çalışır ve yazabilir.
