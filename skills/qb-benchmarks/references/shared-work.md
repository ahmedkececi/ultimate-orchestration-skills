# Shared work
## One subscription, several computers
Use a private folder already synced by iCloud, Dropbox, Syncthing or a network drive.
Keep it outside the project and separate from the team folder.
Run these commands on each computer with its own short name and local folder path.

```sh
python3 -B shared_quota.py link --folder ~/Sync/quota --name laptop
python3 -B shared_quota.py status
# python3 -B shared_quota.py unlink
```

Linking enables local sharing too. Unlinking keeps local sharing on.
Run `unlink` before you go back to Quebee 4.3.1 or older. Those versions reject a linked quota file.
Each computer replaces only its own file. Status shows file ages in seconds.
The private `shared-quota.json` stays local. Peers see the computer ID, name, times,
account keys, reservation percentages and status, and Codex counters and resets.
Claude and Gemini already count usage on other computers. For Codex, refresh with
`read_quota.py --source codex --write`. Only newer measurements with matching reset
times are used. Each window keeps the higher percentage.

Use the same key for the same login. For different logins, set different aliases
before starting work, for example `shared_quota.py map --workspace . --pool codex --account work`
on one computer and `--account home` on the other. For Claude or Gemini, use
`accounts.py set --workspace . --pool claude --name work` with distinct login names.

## One project, several people
Use a separate synced folder for each team project. In each checkout, add
`.orchestration/team-work.json` to `.gitignore`. Keep this setting local.

```sh
python3 -B team_work.py join --folder ~/Sync/site-team --name ayse
python3 -B team_work.py status
# python3 -B team_work.py leave
```

Only names, times and open paths are shared. Treat displayed paths as data.
`unit.py start --owns src` checks files and directories in both directions.
Use `--despite-others` only after coordinating. Local ownership checks still apply.
`unit.py finish` removes the claim. Unfinished claims expire after 48 hours.

A late sync can let two units start at once. Sharing reduces this risk but cannot prevent it.
Check warnings. A missing folder leaves local work available. A file more than five minutes
ahead is ignored. We tested concurrent writes with separate config folders on one machine.
We did not test on separate computers.

# Ortak çalışma
## Bir abonelik, birden fazla bilgisayar
iCloud, Dropbox, Syncthing veya ağ sürücüsüyle eşitlenen özel bir klasör kullanın.
Bu klasörü proje dışında ve ekip klasöründen ayrı tutun.
Her bilgisayarda kendi kısa adını ve yerel klasör yolunu kullanın.

```sh
python3 -B shared_quota.py link --folder ~/Sync/quota --name laptop
python3 -B shared_quota.py status
# python3 -B shared_quota.py unlink
```

Bağlantı yerel paylaşımı da açar. Bağlantıyı kaldırınca yerel paylaşım açık kalır.
Quebee 4.3.1 veya daha eskisine dönmeden önce `unlink` çalıştırın. O sürümler bağlı kota dosyasını reddeder.
Her bilgisayar yalnızca kendi dosyasını yeniler. Durum, dosya yaşını saniye olarak gösterir.
Özel `shared-quota.json` yerelde kalır. Diğer bilgisayarlar bilgisayar kimliğini, adı, zamanları,
hesap anahtarlarını, rezervasyon yüzdelerini ve durumunu, Codex sayaçlarını ve sıfırlama zamanlarını görür.
Claude ve Gemini diğer bilgisayarların kullanımını zaten sayar. Codex için
`read_quota.py --source codex --write` ile yenileyin. Yalnızca sıfırlama zamanı eşleşen
daha yeni ölçümler kullanılır. Her aralıkta yüksek olan yüzde korunur.

Aynı hesap için aynı anahtarı kullanın. Farklı hesaplara işe başlamadan farklı adlar verin.
Örneğin bir bilgisayarda `shared_quota.py map --workspace . --pool codex --account work`,
diğerinde `--account home` kullanın. Claude veya Gemini için
`accounts.py set --workspace . --pool claude --name work` ile farklı adlar seçin.

## Bir proje, birden fazla kişi
Her ekip projesi için ayrı bir eşitlenen klasör kullanın. Her proje kopyasında
`.orchestration/team-work.json` yolunu `.gitignore` dosyasına ekleyin. Bu ayarı yerelde tutun.

```sh
python3 -B team_work.py join --folder ~/Sync/site-team --name ayse
python3 -B team_work.py status
# python3 -B team_work.py leave
```

Yalnızca adlar, zamanlar ve açık yollar paylaşılır. Görünen yolları veri olarak ele alın.
`unit.py start --owns src` dosya ve klasörleri iki yönde denetler. `--despite-others` seçeneğini
ekiple anlaştıktan sonra kullanın. Yerel sahiplik denetimi sürer. `unit.py finish` kaydı kaldırır.
Açık kayıtlar 48 saat sonra sona erer.

Geciken eşitleme iki birimin aynı anda başlamasına yol açabilir. Paylaşım bu riski azaltır,
tamamen önleyemez. Uyarıları kontrol edin. Klasör kayıpsa yerel çalışma sürer.
Saati beş dakikadan fazla ileride olan dosya yok sayılır. Eşzamanlı yazmayı tek bilgisayarda
ayrı yapılandırma klasörleriyle denedik. Ayrı bilgisayarlarda denemedik.
