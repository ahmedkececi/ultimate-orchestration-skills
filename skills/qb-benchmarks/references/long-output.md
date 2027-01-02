# Long Bash output (optional)

Off by default. Use Claude Code 2.1.121 or later on macOS or Linux with Python 3.9+.
In 26,554 Bash results, the 5% over 12,000 characters held 38% of 67.5 million characters.

To enable it, merge this entry into `~/.claude/settings.json`. Use the absolute
script path and keep your other hooks. Start a new session.

```json
{
  "hooks": {
    "PostToolUse": [{
      "matcher": "Bash",
      "hooks": [{
        "type": "command",
        "command": "python3 -I -B \"/path/to/skills/qb-benchmarks/scripts/long_output.py\""
      }]
    }]
  }
}
```

Above 12,000 stdout characters, the hook shows about 4,000 from the start, 2,000
from the end, up to 40 numbered error, failure or warning lines, the omitted count
and a local path. It can miss errors. Read the file with `cat` or include
`QUEBEE_FULL_OUTPUT=1` in the original command to bypass shortening.

The hook masks common secrets before saving or shortening. It checks token prefixes
only at the start of a word. **Masking can miss secrets.**
Unchanged results keep their original text. Keep `~/.quebee-long-output` outside projects
and backups. The folder uses 0700 and files use 0600. Later runs remove files after
seven days, or sooner, oldest first, to stay within 50 MB.

From the script folder, run `python3 -I -B long_output.py report` now and in two weeks.
Compare totals for shortened results, characters before and after, and estimated opens.
Each later Bash command naming a saved file counts once per file. Counters contain no text.
To disable it, remove this entry and start a new session. Run `python3 -I -B long_output.py clean`
to delete saved output and keep the counters.

# Uzun Bash çıktısı (isteğe bağlı)

Varsayılan olarak kapalıdır. macOS veya Linux üzerinde Claude Code 2.1.121 ya da
daha yeni bir sürüm ve Python 3.9+ gerekir. Ölçülen 26.554 Bash çıktısının 12.000
karakteri aşan %5'lik bölümü, toplam 67,5 milyon karakterin %38'ini içeriyordu.

Açmak için yukarıdaki kaydı `~/.claude/settings.json` dosyasına ekleyin.
Betiğin tam yolunu yazın, diğer kancaları koruyun ve yeni bir oturum başlatın.

Standart çıktı 12.000 karakteri aşarsa kanca baştan yaklaşık 4.000, sondan 2.000
karakter, aradan en çok 40 numaralı hata, başarısızlık veya uyarı satırı, atlanan
karakter sayısı ve yerel dosya yolunu gösterir. Bazı hataları kaçırabilir.
Tamamını görmek için dosyayı `cat` ile okuyun veya ilk komuta `QUEBEE_FULL_OUTPUT=1` ekleyin.

Kanca kaydetmeden ve kısaltmadan önce yaygın gizli bilgileri maskeler.
Erişim belirteci ön eklerini yalnızca sözcük başında arar.
**Maskeleme bazı gizli bilgileri kaçırabilir.** Değişmeyen çıktılar özgün metni korur.
`~/.quebee-long-output` klasörünü projelerin ve yedeklerin dışında tutun.
Klasörün izni 0700, dosyaların izni 0600'dür. Sonraki çalıştırmalarda yedi günü
dolan dosyalar silinir. 50 MB sınırı için en eski dosyalar daha erken silinebilir.

Betik klasöründe şimdi ve iki hafta sonra `python3 -I -B long_output.py report` çalıştırın.
Kısaltılan çıktı sayısını, önceki ve sonraki karakter sayılarını ve tahmini açılma
sayısını karşılaştırın. Sonraki her Bash komutunda adı geçen her kayıtlı dosya bir kez
sayılır. Sayaçlar metin içermez. Kapatmak için eklediğiniz kaydı kaldırıp yeni bir
oturum başlatın. `python3 -I -B long_output.py clean` kayıtlı çıktıları siler, sayaçları korur.
