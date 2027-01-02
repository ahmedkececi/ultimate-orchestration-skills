# Weekly health check

Quebee installs no schedule. These examples run on Monday at 09:00 local time.
Replace all paths with full paths to Python 3.9+, the script and the workspace.
Schedulers start in another folder with a short PATH. Include Git and the desktop notifier.
Try the command once in a terminal. Exit 0 means healthy, 4 needs attention and 1 means the check failed.
The check runs offline. Add `--format json` to see all counts, or omit `--notify` to silence desktop alerts.
It checks lane settings without probing seats. An old quota reading alone raises no alert.
It counts unfinished pending units older than 24 hours and stale reservations (48 hours by default).
Each new kind gets one alert, a reminder every seven local calendar days and a zero when resolved.
The next session shows open issues once, even if desktop alerts fail. Keep `.orchestration/scheduled-check.json` local.

## macOS · launchd

Try `/usr/bin/python3 -I -B "/Users/lee/Quebee/skills/qb-benchmarks/scripts/session_audit.py" --workspace "/Users/lee/Work" --scheduled --notify`.
Save this as `~/Library/LaunchAgents/local.quebee.health.plist`.

```xml
<plist version="1.0"><dict>
<key>Label</key><string>local.quebee.health</string>
<key>ProgramArguments</key><array>
<string>/usr/bin/python3</string><string>-I</string><string>-B</string>
<string>/Users/lee/Quebee/skills/qb-benchmarks/scripts/session_audit.py</string>
<string>--workspace</string><string>/Users/lee/Work</string>
<string>--scheduled</string><string>--notify</string></array>
<key>AbandonProcessGroup</key><true/>
<key>EnvironmentVariables</key><dict><key>PATH</key><string>/usr/bin:/bin</string></dict>
<key>StartCalendarInterval</key><dict><key>Weekday</key><integer>1</integer>
<key>Hour</key><integer>9</integer><key>Minute</key><integer>0</integer></dict>
</dict></plist>
```

Run `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.quebee.health.plist`.
To remove it, run `launchctl bootout gui/$(id -u)/local.quebee.health` and delete the plist.

## Linux · cron

Try the command after the five time fields. Add this line with `crontab -e`. Delete the line to remove it.
For desktop alerts, check that `notify-send` can reach your login session's D-Bus.

```cron
0 9 * * 1 PATH=/usr/bin:/bin DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$(id -u)/bus /usr/bin/python3 -I -B "/home/lee/Quebee/skills/qb-benchmarks/scripts/session_audit.py" --workspace "/home/lee/Work" --scheduled --notify
```

## Windows · Task Scheduler

Create a task named Quebee Health. Choose weekly, Monday 09:00, only when logged on.
Start a program with `C:\Python312\python.exe` and these arguments.
`-I -B "C:\Quebee\skills\qb-benchmarks\scripts\session_audit.py" --workspace "C:\Work" --scheduled --notify`
Check that Git and PowerShell are on PATH. Select **Run** to try it or **Delete** to remove it.

# Haftalık sağlık denetimi

Quebee zamanlama kurmaz. Örnekler her pazartesi yerel saatle 09.00'da çalışır.
Python 3.9+, betik ve çalışma alanı için tam yolları girin. Başlangıç klasörü farklı, PATH kısadır.
Git ve bildirim aracını PATH'e ekleyin. Çıkış kodu 0 sağlıklı, 4 dikkat gerekiyor, 1 denetim başarısız demektir.
Denetim çevrimdışı çalışır. Tüm sayılar için `--format json` ekleyin. Bildirim istemiyorsanız `--notify` seçeneğini kaldırın.
Hesapları sorgulamadan hat ayarlarını denetler. Eski bir kota ölçümü tek başına uyarı oluşturmaz.
24 saati aşan tamamlanmamış işleri ve süresi dolan rezervasyonları (varsayılan 48 saat) sayar.
Yeni sorun türü bir kez bildirilir. Yerel takvime göre yedi günde bir hatırlatma gelir. Sorun çözülünce sayı sıfır olur.
Bildirim ulaşmasa da sonraki oturum açık sorunları bir kez gösterir. `.orchestration/scheduled-check.json` yerel kalsın.

**macOS** · Yukarıdaki komutu terminalde deneyin. XML'i `~/Library/LaunchAgents/local.quebee.health.plist` olarak kaydedin.
Yukarıdaki `launchctl bootstrap` komutunu çalıştırın. Kaldırmak için `launchctl bootout` komutunu çalıştırıp dosyayı silin.

**Linux** · İlk beş alandan sonraki komutu deneyin. Yukarıdaki satırı `crontab -e` ile ekleyin, kaldırmak için silin.
Masaüstü bildirimleri için `notify-send` oturumunuzun D-Bus bağlantısına erişebilmelidir.

**Windows** · Görev Zamanlayıcı'da Quebee Health görevini oluşturun. Her pazartesi 09.00'u ve yalnızca oturum açıkken çalışmayı seçin.
Program olarak `C:\Python312\python.exe` yazın ve yukarıdaki Windows bağımsız değişkenlerini girin.
Git ve PowerShell PATH'te olmalı. Denemek için **Çalıştır**, kaldırmak için **Sil** seçin.
