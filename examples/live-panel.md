# Live panel

Open a second tab in the repository. The panel only reads local files.
```sh
python3 -B skills/uos-benchmarks/scripts/panel.py --workspace . --interval 5
```
Add `--workspace ../other` to watch another project. Scroll with j/k. Quit with q or Ctrl-C.
Use `--ascii` for plain bars and `--no-color` or `NO_COLOR` to turn off colour.
A pipe or `--once` prints one frame. This example uses `--once --width 80`.
`▒` and + show reservations. Times show time to reset / age. ? means unknown.

```text
Pools   5h / week   used +reserved   reset / age
claude  +8% other projects  5h [██▒···] 40%+6% 2h/3m  week [█▒····] 20%+2% 3d/3m
codex protected  5h [███·······] 33% ?/3m  week no reading
Running
u3  demo:high  search  11m  reserved 6%/2%  expected 5m  late
Waiting
db  PARKED
u4  no result  needs review
Done today
u1  accepted  proven
u2  rejected
u5  accepted  stale
u6  accepted  needs review
Manager
day  since 2026-12-20 11:57 UTC  autonomous
```

The panel reads `.orchestration/units.jsonl` first. Provider state and lane outcomes fill in missing units.
Running rows show the lane, target and age. Finished units wait for a result.
The panel checks saved receipts against current files. A changed file makes the receipt stale.

When sharing is enabled with `shared_quota.py`, the panel shows other projects' reservations separately.
`+8%` covers five hours. A second number, as in `+8%/2%`, covers the week.

# Canlı panel

Depoda ikinci bir sekme açın. Panel yalnızca yerel dosyaları okur.
```sh
python3 -B skills/uos-benchmarks/scripts/panel.py --workspace . --interval 5 --lang tr
```
Başka bir proje için `--workspace ../other` ekleyin. j/k ile kaydırın. q veya Ctrl-C ile çıkın.
Sade çubuklar için `--ascii`, renkleri kapatmak için `--no-color` veya `NO_COLOR` kullanın.
Çıktıyı yönlendirdiğinizde veya `--once` ile tek ekran basılır. Bu örnekte `--once --width 80` kullanıldı.
`▒` ve + ayrılan kotayı gösterir. Süreler sıfırlamaya kalan süre / ölçüm yaşıdır. ? bilinmeyen değerdir.

```text
Havuzlar   5sa / hafta   kullanım +ayrılan   sıfırlama / yaş
claude  +8% diğer projeler [█▒·] 40%+6% 2sa/3dk [█▒·] 20%+2% 3g/3dk
codex korumalı  5sa [███·······] 33% ?/3dk  hafta ölçüm yok
Çalışanlar
u3  demo:high  search  11dk  ayrılan 6%/2%  beklenen 5dk  gecikti
Bekleyenler
db  BEKLEMEDE
u4  sonuç yok  inceleme gerekli
Bugün bitenler
u1  kabul  kanıtlandı
u2  ret
u5  kabul  güncel değil
u6  kabul  inceleme gerekli
Yönetici
day  başlangıç 2026-12-20 11:57 UTC  otonom
```

Panel önce `.orchestration/units.jsonl` dosyasını okur. Eksik işleri sağlayıcı durumundan ve şerit sonuçlarından tamamlar.
Çalışan işlerin şeridi, hedefi ve geçen süresi görünür. Biten işler sonuç bekler.
Panel kayıtlı makbuzları güncel dosyalarla karşılaştırır. Bir dosya değişirse makbuz güncelliğini yitirir.

`shared_quota.py` ile paylaşım açıldığında panel diğer projelere ayrılan kotayı ayrı gösterir.
`+8%` beş saatlik paydır. `+8%/2%` örneğindeki ikinci sayı haftalık paydır.
