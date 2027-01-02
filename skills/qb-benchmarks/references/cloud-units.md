# Cloud units

The repository and prompt go to the provider's cloud. Check team and company rules first.
Keep secrets out of both. Output redaction only catches known patterns and does not edit the prompt sent.
Restricted work still needs permission on the current profile row.
The worker can run while the computer sleeps. The local reservation lasts 48 hours from start.
Cloud and local work share the plan allowance. A cloud task may use it faster.
Quebee does not choose the cloud model, so the measured lane score may not describe this run.

## Set up once

- Codex CLI 0.172.0 (experimental). Sign in and create an environment for the repository at
  [chatgpt.com/codex](https://chatgpt.com/codex). Named accounts use the reserved `CODEX_HOME`.
- Claude Code 2.1.346. Sign in and connect GitHub. The session clones the pushed branch and
  pushes a result branch. The machine has no separate charge. There is no status command.
- Antigravity. Sign in and connect the repository to a remote project. Push from its web page.

## Run from the Git root

Push the base and owned files. Run `git fetch origin` and check the upstream, or pass
`--branch origin/main`. Use a fresh quota reading and a lane in the matching pool.

```sh
scripts=skills/qb-benchmarks/scripts
python3 -I -B "$scripts/unit.py" start --unit api-1 --role coding --unit-size s --owns src/api
python3 -I -B "$scripts/cloud_unit.py" submit --unit api-1 --env ENV --prompt-file .orchestration/brief.md
```

For Codex, review the preview and repeat with `--yes`. If stuck at `submitting`, check the
provider page before using `--again --yes`. A second submission can start another task.
For Claude or Antigravity (Gemini pool), replace submit with the first command below.
Use `--runner agy` for Antigravity. Run the printed command in a POSIX terminal on the
pushed branch. Both need interactive use. Attach the result after the worker pushes it.

```sh
python3 -I -B "$scripts/cloud_unit.py" command --unit api-1 --runner claude --prompt-file .orchestration/brief.md
python3 -I -B "$scripts/cloud_unit.py" attach --unit api-1 --ref origin/quebee/api-1
git fetch origin
```

For either route, run `cloud_unit.py status` (optional `--json`). Branch status sees only fetched refs.
For a result branch, the patch starts at its last common commit with the recorded remote branch.
When ready, run `cloud_unit.py fetch --unit api-1`. It checks and applies a text patch up to 5 MiB
without committing. Keep local state out of the patch. Send renames as deletes and additions.
Review the changes before running local checks and writing the receipt.

```sh
python3 -I -B "$scripts/unit.py" finish --unit api-1 --result accepted --check "python3 -B -m unittest tests.test_api"
```

Ignore `.orchestration/cloud-units.json`. Use `cloud_unit.py forget --unit api-1` to remove only
the local record. Stop tasks on the provider page. Close the unit with [unit.py](unit-workflow.md).
Only fake clients and local Git remotes were tested. No real cloud task was started because the account had no cloud environment.

## Türkçe

Depo ve görev metni sağlayıcının bulutuna gider. Önce ekip ve şirket kurallarını denetle.
Gizli bilgileri çıkar. Çıktıda yalnızca bilinen kalıplar gizlenir. Gönderilen görev metni değişmez.
Kısıtlı veriler için güncel profil satırında izin gerekir.
Bilgisayar uyurken iş sürer. Yerel rezervasyon başlangıçtan itibaren 48 saat geçerlidir.
Bulut ve yerel işler aynı plan kotasını kullanır. Bulut kotayı daha hızlı tüketebilir.
Bulut modelini Quebee seçmez. Ölçülen şerit puanı bu çalışmayı yansıtmayabilir.

### İlk kurulum

- Codex CLI 0.172.0 (deneysel). Oturum aç ve [chatgpt.com/codex](https://chatgpt.com/codex)
  üzerinden depo için ortam oluştur. Ayrılan hesabın `CODEX_HOME` dizinini kullan.
- Claude Code 2.1.346. Oturum aç ve GitHub'ı bağla. Oturum gönderilen dalı klonlar ve sonucu
  bir dala gönderir. Makine için ek ücret yoktur. Durum komutu yoktur.
- Antigravity. Oturum aç ve depoyu uzak bir projeye bağla. Sonucu web sayfasından gönder.

### Depo kökünde çalıştır

Temel commit'i ve birime ait dosyaları uzak depoya gönder. `git fetch origin` çalıştır.
İzlenen dalı denetle veya `--branch origin/main` kullan. Kotayı güncelle ve uygun havuzdan
bir şerit seç. Yukarıdaki örnekteki gibi `unit.py start` ile birimi aç.

Codex için `submit` önizlemesini incele ve `--yes` ile tekrarla. Durum `submitting` olarak
kalırsa önce sağlayıcının sayfasını denetle. `--again --yes` ikinci bir görev başlatabilir.
Claude veya Antigravity (Gemini havuzu) için `submit` yerine `command --runner claude` veya
`command --runner agy` kullan. Yazdırılan komutu gönderdiğin dalda etkileşimli bir POSIX
terminalinde çalıştır. Sonuç gönderilince `attach --unit api-1 --ref origin/quebee/api-1`
ve `git fetch origin` çalıştır. `status` yalnızca yereldeki uzak dal kayıtlarını görür.

`cloud_unit.py status` ile izle. Hazır olunca `cloud_unit.py fetch --unit api-1` çalıştır.
Sonuç dalı için yama, kaydedilen uzak dalla son ortak commit'ten başlar.
En fazla 5 MiB metin yamasını denetler ve commit etmeden uygular. Yerel durumu yamaya ekleme.
Ad değişikliklerini silme ve ekleme olarak gönder. Değişiklikleri incele.
Kontrolleri yerelde çalıştırıp makbuzu yazmak için yukarıdaki `unit.py finish` örneğini kullan.
`.orchestration/cloud-units.json` dosyasını Git'te yoksay. `forget --unit api-1` yalnızca
yerel kaydı siler. Görevi sağlayıcının sayfasından durdur ve birimi `unit.py` ile kapat.
Yalnızca sahte istemciler ve yerel Git depoları denendi. Hesapta bulut ortamı olmadığı için gerçek görev başlatılmadı.
