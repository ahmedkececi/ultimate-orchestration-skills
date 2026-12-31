#!/usr/bin/env python3
"""The live screen of panel.py: quota, accounts, units, spend, to do and managers."""

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time

if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import accounts
from catalogs import _configure_stdio
from codex_pool import PoolError, ends_soon, load_config
import live_quota
import logins
from markdown_blocks import strip_fenced_code_blocks
import manager_lock
import notify
import pace
import panel
from pool_limits import LIMITS_FILE
import receipt
import resolve_lanes as lanes
import shared_quota
import spend
from state_lock import replace_file
import todo
import unit
import usage_credits
import why

try:
    import relay_state
except ModuleNotFoundError as exc:
    if exc.name != "relay_state":
        raise
    relay_state = None


WINDOWS = lanes.QUOTA_WINDOWS
OLD = 900  # Seconds. The text panel uses the same limit.
FULL = 90
SPEND_EVERY = 300
QUOTA_EVERY = 15  # Without any use. Each account has its own pace, see live_quota.py.
UNLISTED_EVERY = 60
AWAY = 600
LONG = 15  # Rows of a list on the page of a unit.
KINDS = ("running", "reserved", "check", "review", "waiting", "done")
MIN_WIDTH, MAX_WIDTH = 60, 110
BROKEN = (OSError, ValueError, TypeError, LookupError, AttributeError, RecursionError, OverflowError,
          manager_lock.LockError, PoolError)

BACK, TRACK, PICKED = (18, 21, 27), (35, 41, 54), (33, 40, 54)
COLORS = {"white": (244, 246, 249), "text": (196, 202, 213), "dim": (133, 142, 157), "line": (58, 66, 80),
          "yellow": (244, 201, 93), "red": (255, 138, 128), "green": (127, 220, 164)}
SHADES = {"claude": ((222, 120, 80), (250, 190, 150)), "codex": ((24, 170, 135), (130, 235, 205)),
          "gemini": ((92, 120, 255), (190, 155, 255)), "other": ((110, 125, 150), (180, 192, 212))}
# One color per account. Red and yellow are kept for warnings.
ACCOUNTS = {"claude": ("ff9a6b", "ffd0b0", "d9a0ff", "8fd3e8", "c9d6e8"),
            "codex": ("2fd6a3", "5b9dff", "b78bfa", "f58ad0", "b6e35a", "5ce1f2", "c9d6e8", "d7a98c"),
            "gemini": ("7d8cff", "62c3ff", "c79bff", "8fe0d0", "e3a8d8"),
            "other": ("9fb0c8", "c3a6d8", "8fd0c0", "d8b48f")}
NAMES = {"claude": "Claude", "codex": "Codex", "gemini": "Gemini", "other": "Other"}
ASCII = str.maketrans({"╭": "+", "╮": "+", "╰": "+", "╯": "+", "─": "-", "│": "|", "█": "#", "░": "+", "▄": "#",
                       "▌": ">", "●": "*", "○": "o", "◆": "*", "✓": "v", "✗": "x", "·": "-", "–": "-", "−": "-",
                       "↑": "^", "↓": "v", "←": "<", "→": ">", "…": "~", "’": "'", **dict.fromkeys("▏▎▍▌▋▊▉", "#")})
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

EN = {
    "general": "General", "jobs": "Units", "spend": "Spend", "other": "Other", "main": "main", "live": "live",
    "refreshing": "reading quota", "quota": "Quota", "5h": "5 hours", "week": "week", "running": "Running",
    "reserved": "Reserved", "check": "To be checked", "review": "Review due",
    "waiting": "Waiting for you", "done": "Done today", "nothing": "Nothing here now.",
    "together": "{n} accounts together", "now": "now", "full": "{n} full", "resets": "resets in {t}",
    "read": "read {t} ago", "no reading": "no reading", "in use": "in use", "next": "next", "is full": "full",
    "all": "{p} · all together", "accounts": "Accounts", "count": "{n} accounts", "on these": "Running on these accounts",
    "fine": "All good.", "careful": "Careful.", "none": "No room.", "room": "{a} of {n} accounts have room.",
    "old": "The readings are old. Press r to read the quota.", "lasts": "At this pace {p} lasts {t}.",
    "opens": "{a} opens in {t}.", "fills": "At this pace {a} is full in {t}.", "then": "Next: {a}.",
    "ends": "{a}: {p} of the weekly quota is lost in {t}.", "ends auto": "The manager uses it first.",
    "ends self": "Use it first.", "away": "While you were away:", "finished": "{n} done", "need you": "{n} waiting for you",
    "invalid": "Invalid state. This is the last good screen.", "last": "Last {n} days", "today": "Today",
    "as api": "as API calls", "by day": "Day by day", "ago": "{n} days ago", "models": "Models", "counting": "Counting…",
    "counting long": "Adding up the logs. The first time can take half a minute.",
    "first": "1st try", "per unit": "per unit", "time": "time", "units": "units",
    "no cards": "Averages per unit appear here when units are finished.",
    "unpriced": "Without a price, left out: {m}", "unread": "{n} compressed Codex logs need the zstd tool.",
    "so far": "Used so far", "used": "Used", "tokens": "{n} tokens", "about": "about", "files": "Files",
    "evidence": "Proof", "new": "new", "no files": "No changed files in this folder.", "no proof": "No receipt yet.",
    "more": "{n} more", "expected": "expected {t}", "took": "took {t}", "manager": "Manager", "accepted": "accepted",
    "rejected": "rejected", "proven": "proven", "needs review": "needs review", "stale": "stale", "failed": "failed",
    "no receipt": "no receipt", "no result": "waiting for the result", "expired": "expired", "operator": "needs your approval",
    "review due": "review due", "PARKED": "parked, needs your decision", "LOCKED": "locked, needs your decision",
    "unlocked": "no manager", "autonomous": "autonomous", "closed": "closed", "protected": "protected", "down": "down",
    "k tab": "tab", "k pick": "pick", "k open": "open", "k back": "back", "k read": "read quota", "k quit": "quit",
    "k notes": "notifications", "on": "on", "off": "off", "k period": "day week month", "periods": "d w m",
    "notes on": "Notifications are on.", "no notes": "This system has no notifier.", "failed read": "Not read: {a}",
    "note done": "{u} is done: {r}", "note wait": "{u} is waiting for you", "d": "d", "h": "h", "m": "m", "s": "s",
    "days": "{n}d", "reading": "Reading your quota…",
    "no logins": "No Claude, Codex or Gemini login found on this computer. Sign in to one of them. The panel looks again.",
    "sign-in": "The terminal sign-in of {a} has expired, so its quota cannot be read. Open “claude” in a terminal and send a short message.",
    "sign-in own": "The terminal sign-in of {a} has expired, so its quota cannot be read. Open “claude” with this account in a terminal and send a short message.",
    "no answer codex": "The last question about the quota of {a} got no answer. If this stays so, run “codex login” with this account in a terminal.",
    "no answer gemini": "The last question about the quota of {a} got no answer. If this stays so, run “agy login” in a terminal or open Antigravity.",
    "no list": "UOS cannot read {a} again, because this project has no list of its Codex accounts.",
    "not listed": "UOS does not read {a} again, because it is not on this project's list of Codex accounts.",
    "add seats": "Signed in on this computer: {a}. To use them here, tell your manager: “Add my Codex accounts to this project.”",
    "not set up": "This project is not set up yet. Start the manager, for example with /uos-opus. It asks which accounts to use.",
    "no units": "No units yet. They appear here when the manager gives work to other models.",
    "not started": "start not confirmed", "per day": "{p} a day until the reset", "per rest": "{p} until the reset",
    "per group": "about {p} a day together", "total": "in total", "unit tokens": "tokens",
    "no limit": "no limit", "no budgets": "The API budgets cannot be read.", "no queue": "The queue cannot be read.", "queue": "Queue",
    "after": "after {u}", "goal": "Goal", "choice": "Model choice", "score": "Score {n}", "headroom": "{n}% quota left",
    "not chosen": "Not chosen: {m}. {r}", "independent": "Review", "verdicts": "scope {s}, quality {q}", "passed": "passed",
    "not-reviewed": "not reviewed",
    "waived": "waived", "required": "required", "same-family": "same model family", "unknown-family": "unknown model family",
    "notes": "Notes", "next command": "Next command",
    "todo": "To do", "todo add": "Add", "todo text": "New item", "todo start": "Start", "todo done": "Done",
    "todo drop": "Drop", "todo finished": "Finished", "todo confirm": "Start this now?",
    "todo confirm drop": "Drop this item?", "todo yes": "y", "todo no": "n",
    "todo busy": "The manager will take this when the current work ends.",
    "todo idle": "If the manager is idle, it will see this at the next message. You can also open a new terminal window.",
    "todo window": "Open a new terminal window, or ask an idle manager to take this at the next message.",
    "todo no client": "No Claude, Codex or Antigravity is installed. An idle manager can see the request at the next message.",
    "todo queue": "Ask the manager", "todo cancel": "Cancel", "todo unknown": "Unknown",
    "managers": "Managers", "relay enabled": "Go on with another AI when my quota ends",
    "relay chat": "Write to my chat from the panel",
    "relay off": "The chat in the panel is off.",
    "relay own": "Your own chat manages now.", "relay working": "{name} is managing now.",
    "relay waiting": "Waiting for quota", "relay stopped": "Waiting for you", "relay finished": "Work finished",
    "relay until": "until {time}", "relay ready": "ready", "relay full": "full until {time}",
    "relay login": "sign in needed", "relay unknown": "quota unknown", "relay restricted": "restricted",
    "relay missing": "app missing", "relay no accounts": "No manager accounts found.",
    "relay handover": "Hand over now", "relay back": "Back to my own chat",
    "relay ask": "Ask me", "relay ask detail": "decisions, commit, push, release",
    "relay auto": "Approve for me", "relay auto detail": "asks only before push and release",
    "relay full access": "Full access", "relay full access detail": "never asks, for 8 hours",
    "relay full confirm": "Push and release without asking for 8 hours?",
    "relay unchecked": "Some changes were not checked by UOS.", "relay files": "files: {n}", "relay commits": "commits: {n}",
    "relay api": "Costs money or tokens of your API account. Your chat and project files go to this provider.",
    "relay model": "model", "relay up": "up", "relay down": "down", "relay switch": "on/off",
    "relay message": "Message", "relay question": "Question", "relay answer": "Write an answer",
    "relay send": "Send", "relay send now": "Stop and send", "relay sent": "Sent.",
    "relay control sent": "Request sent.", "relay question changed": "That question is no longer open.",
    "relay error": "Could not update the managers.", "relay unreadable": "Could not read the managers.",
    "relay start failed": "Could not connect the panel to your chat.", "relay starting": "Connecting the panel to your chat…",
    "relay demo": "Sample project", "relay demo preview": "Sample screen",
    "relay demo question": "Which page should I check next?", "relay demo home": "Home page",
    "relay demo help": "Help page",
}
TR = {
    "general": "Genel", "jobs": "İşler", "spend": "Harcama", "other": "Diğer", "main": "ana", "live": "canlı",
    "refreshing": "kota okunuyor", "quota": "Kota", "5h": "5 saat", "week": "hafta", "running": "Çalışıyor",
    "reserved": "Ayrıldı", "check": "Kontrol edilecek", "review": "İnceleme bekliyor",
    "waiting": "Seni bekliyor", "done": "Bugün bitti", "nothing": "Şu an bir şey yok.",
    "together": "{n} hesap birlikte", "now": "şu an", "full": "{n} hesap dolu", "resets": "{t} sonra sıfırlanır",
    "read": "{t} önce okundu", "no reading": "ölçüm yok", "in use": "kullanılıyor", "next": "sırada", "is full": "dolu",
    "all": "{p} · hepsi birlikte", "accounts": "Hesaplar", "count": "{n} hesap", "on these": "Bu hesaplarda çalışan",
    "fine": "Rahatsın.", "careful": "Dikkat.", "none": "Yer yok.", "room": "{n} hesaptan {a} tanesinde yer var.",
    "old": "Ölçümler eski. Kotayı okumak için r’ye bas.", "lasts": "{p} bu hızla {t} yeter.",
    "opens": "{a} {t} sonra açılıyor.", "fills": "Bu hızla {a} {t} içinde dolar.", "then": "Sırada {a} var.",
    "ends": "{a}: haftalık kotanın {p} kadarı {t} sonra yanacak.", "ends auto": "Yönetici önce onu kullanır.",
    "ends self": "Önce onu kullan.", "away": "Sen yokken:", "finished": "{n} iş bitti", "need you": "{n} iş seni bekliyor",
    "invalid": "Veri okunamadı. Bu, son geçerli ekran.", "last": "Son {n} gün", "today": "Bugün",
    "as api": "API’den alsaydın", "by day": "Gün gün", "ago": "{n} gün önce", "models": "Modeller",
    "counting": "Hesaplanıyor…", "counting long": "Kayıtlar toplanıyor. İlk seferde yarım dakika sürebilir.",
    "first": "ilk sefer", "per unit": "iş başı", "time": "süre", "units": "iş",
    "no cards": "İşler bittikçe iş başına ortalamalar burada görünür.",
    "unpriced": "Fiyatı olmadığı için sayılmadı: {m}", "unread": "{n} sıkıştırılmış Codex kaydı için zstd gerekiyor.",
    "so far": "Şu ana kadar", "used": "Kullandı", "tokens": "{n} token", "about": "yaklaşık", "files": "Dosyalar",
    "evidence": "Kanıt", "new": "yeni", "no files": "Bu klasörde değişen dosya yok.", "no proof": "Henüz makbuz yok.",
    "more": "{n} tane daha", "expected": "beklenen {t}", "took": "{t} sürdü", "manager": "Yönetici", "accepted": "kabul",
    "rejected": "ret", "proven": "kanıtlandı", "needs review": "inceleme gerekli", "stale": "güncel değil",
    "failed": "başarısız", "no receipt": "makbuz yok", "no result": "sonuç bekleniyor", "expired": "süresi doldu",
    "operator": "onayını bekliyor", "review due": "inceleme gerekli", "PARKED": "beklemede, kararın gerekiyor",
    "LOCKED": "kilitli, kararın gerekiyor", "unlocked": "yönetici yok", "autonomous": "otonom", "closed": "kapalı",
    "protected": "korumalı", "down": "devre dışı", "k tab": "sekme", "k pick": "seç", "k open": "aç", "k back": "geri",
    "k read": "kotayı oku", "k quit": "çık", "k notes": "bildirim", "on": "açık", "off": "kapalı",
    "k period": "gün hafta ay", "periods": "g h a", "notes on": "Bildirimler açık.",
    "no notes": "Bu sistemde bildirim aracı yok.", "failed read": "Okunamadı: {a}", "note done": "{u} bitti: {r}",
    "note wait": "{u} seni bekliyor", "d": "g", "h": "sa", "m": "dk", "s": "sn", "days": "{n} gün",
    "reading": "Kotan okunuyor…",
    "no logins": "Bu bilgisayarda Claude, Codex veya Gemini girişi bulunamadı. Birinde oturum aç, panel yeniden bakar.",
    "sign-in": "{a} girişinin terminaldeki süresi dolmuş, bu yüzden kotası okunamıyor. Terminalde “claude” yazıp kısa bir mesaj gönder.",
    "sign-in own": "{a} girişinin terminaldeki süresi dolmuş, bu yüzden kotası okunamıyor. Terminalde “claude” programını bu hesapla açıp kısa bir mesaj gönder.",
    "no answer codex": "{a} kotası son sorulduğunda yanıt gelmedi. Böyle kalırsa terminalde bu hesapla “codex login” çalıştır.",
    "no answer gemini": "{a} kotası son sorulduğunda yanıt gelmedi. Böyle kalırsa terminalde “agy login” çalıştır veya Antigravity’yi aç.",
    "no list": "UOS şu hesapları yeniden okuyamıyor, çünkü bu projenin Codex hesap listesi yok: {a}.",
    "not listed": "UOS şu hesapları artık okumuyor, çünkü bu projenin Codex hesap listesinde değiller: {a}.",
    "add seats": "Bu bilgisayarda oturumu açık olanlar: {a}. Burada kullanmak için yöneticine “Codex hesaplarımı bu projeye ekle” yaz.",
    "not set up": "Bu proje henüz kurulmadı. Yöneticiyi başlat, örneğin /uos-opus ile. Hangi hesapları kullanacağını sorar.",
    "no units": "Henüz iş yok. Yönetici başka modellere iş verdikçe burada görünür.",
    "not started": "başlangıç onaylanmadı", "per day": "sıfırlanana kadar günde {p}", "per rest": "sıfırlanana kadar {p}",
    "per group": "birlikte günde yaklaşık {p}", "total": "toplam", "unit tokens": "token",
    "no limit": "sınır yok", "no budgets": "API bütçeleri okunamadı.", "no queue": "Sıra okunamadı.", "queue": "Sıradakiler",
    "after": "önce {u}", "goal": "Amaç", "choice": "Model seçimi", "score": "Puan {n}", "headroom": "kalan kota %{n}",
    "not chosen": "Seçilmedi: {m}. {r}", "independent": "İnceleme", "verdicts": "kapsam {s}, kalite {q}", "passed": "geçti",
    "not-reviewed": "incelenmedi",
    "waived": "vazgeçildi", "required": "gerekli", "same-family": "aynı model ailesi", "unknown-family": "bilinmeyen model ailesi",
    "notes": "Notlar", "next command": "Sonraki komut",
    "todo": "Yapılacaklar", "todo add": "Ekle", "todo text": "Yeni görev", "todo start": "Başlat", "todo done": "Bitir",
    "todo drop": "Bırak", "todo finished": "Kapananlar", "todo confirm": "Şimdi başlatılsın mı?",
    "todo confirm drop": "Bu görev bırakılsın mı?", "todo yes": "e", "todo no": "h",
    "todo busy": "Yönetici mevcut iş bitince bu görevi alacak.",
    "todo idle": "Yönetici boşta ise görevi sonraki mesajda görecek. Yeni bir terminal penceresi de açabilirsin.",
    "todo window": "Yeni bir terminal penceresi açabilir veya boştaki yöneticiden görevi sonraki mesajda almasını isteyebilirsin.",
    "todo no client": "Claude, Codex veya Antigravity kurulu değil. Boştaki yönetici isteği sonraki mesajda görebilir.",
    "todo queue": "Yöneticiden iste", "todo cancel": "Vazgeç", "todo unknown": "Bilinmiyor",
    "managers": "Yöneticiler", "relay enabled": "Kotam bitince başkası devam etsin",
    "relay chat": "Sohbetime panelden yazayım",
    "relay off": "Panelden yazışma kapalı.",
    "relay own": "Şu anda kendi sohbetin yönetiyor.", "relay working": "Şu anda {name} yönetiyor.",
    "relay waiting": "Kota bekleniyor", "relay stopped": "Seni bekliyor", "relay finished": "İş bitti",
    "relay until": "{time} saatine kadar", "relay ready": "hazır", "relay full": "{time} saatine kadar dolu",
    "relay login": "oturum açmak gerekiyor", "relay unknown": "kota bilinmiyor", "relay restricted": "kısıtlı",
    "relay missing": "uygulama yok", "relay no accounts": "Yönetici hesabı bulunamadı.",
    "relay handover": "Şimdi devret", "relay back": "Kendi sohbetime dön",
    "relay ask": "Bana sor", "relay ask detail": "karar, commit, yükleme, yayın",
    "relay auto": "Benim yerime onayla", "relay auto detail": "yalnızca yükleme ve yayından önce sorar",
    "relay full access": "Tam yetki", "relay full access detail": "8 saat boyunca hiç sormaz",
    "relay full confirm": "8 saat boyunca sormadan yüklesin ve yayınlasın mı?",
    "relay unchecked": "Bazı değişiklikler UOS'ta kontrol edilmedi.", "relay files": "{n} dosya", "relay commits": "{n} commit",
    "relay api": "API hesabının parasını veya tokenini harcar. Sohbetin ve proje dosyaların bu sağlayıcıya gider.",
    "relay model": "model", "relay up": "yukarı", "relay down": "aşağı", "relay switch": "aç/kapat",
    "relay message": "Mesaj", "relay question": "Soru", "relay answer": "Yanıt yaz",
    "relay send": "Gönder", "relay send now": "Durdur ve gönder", "relay sent": "Gönderildi.",
    "relay control sent": "İstek gönderildi.", "relay question changed": "Bu soru artık açık değil.",
    "relay error": "Yöneticiler güncellenemedi.", "relay unreadable": "Yöneticiler okunamadı.",
    "relay start failed": "Panel sohbetine bağlanamadı.", "relay starting": "Panel sohbetine bağlanıyor…",
    "relay demo": "Örnek proje", "relay demo preview": "Örnek ekran",
    "relay demo question": "Şimdi hangi sayfayı kontrol edeyim?", "relay demo home": "Ana sayfa",
    "relay demo help": "Yardım sayfası",
}


def mix(a, b, k):
    return tuple(round(x + (y - x) * k) for x, y in zip(a, b))


def rgb(text):
    return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))


def width_of(text):
    return sum(map(panel.cell_width, text))


class Row(list):
    """One line of (text, color, background, bold) cells."""

    def add(self, text, color="text", back=None, bold=False):
        text = "".join(char for char in str(text) if char.isprintable())
        if text:
            self.append((text, COLORS.get(color, color), back, bold))
        return self

    @property
    def width(self):
        return sum(width_of(cell[0]) for cell in self)

    def to(self, width):
        """Fill or cut the line to this width."""
        over = self.width - width
        while over > 0 and self:
            text, *style = self.pop()
            size = width_of(text)
            if size > over:
                text = panel.clip(text, size - over)
                if text.strip():  # A mark shows that the text goes on.
                    text = panel.clip(text, size - over - 1).rstrip() + "…"
                self.append((text, *style))
            over = self.width - width
        return self.add(" " * (width - self.width))

    def put(self, other):
        self.extend(other)
        return self


class Exact(Row):
    """A line to copy. It is not cut, filled or changed to ASCII."""


def shell_lines(command, width):
    """A command on lines that a POSIX shell joins again. A long word becomes several quoted parts."""
    lines, line, room = [], "", max(20, width) - 2
    for word in shlex.split(command):
        if line and width_of(line + shlex.quote(word)) > room:
            lines.append(line + "\\")
            line = ""
        while width_of(shlex.quote(word)) > room:
            size = next(n for n in range(min(len(word), room), 0, -1) if width_of(shlex.quote(word[:n])) <= room)
            lines.append(shlex.quote(word[:size]) + "\\")
            word = word[size:]
        line += shlex.quote(word) + " "
    return [*lines, line.rstrip()]


def bar(value, width, shades, held=0):
    """A bar with a color gradient. Reserved quota follows the used part."""
    first, last = shades
    row, used = Row(), max(0, min(100, value)) * width / 100
    whole = int(used)
    part = " ▏▎▍▌▋▊▉"[int((used - whole) * 8)]
    reserved = whole + (part != " ") + round(held * width / 100 + (0.49 if held else 0))
    for i in range(width):
        color = mix(first, last, i / max(1, width - 1))
        if i < whole:
            row.add("█", color)
        elif i == whole and part != " ":
            row.add(part, color, TRACK)
        elif i < reserved:
            row.add("░", mix(first, TRACK, 0.35), TRACK)
        else:
            row.add(" ", color, TRACK)
    return row


def wrap(row, width, indent=1):
    """Break a long line between words."""
    lines = [Row()]
    for text, *style in row:
        for word in re.findall(r"\s*\S+|\s+", text):
            if lines[-1].width + width_of(word) > width and lines[-1].width > indent:
                lines.append(Row().add(" " * indent))
                word = word.lstrip()
            if word:
                lines[-1].append((word, *style))
    return lines


def shades_of(color):
    return mix(color, BACK, 0.22), color


def pretty_model(model):
    """claude-opus-5-6 -> Opus 5.6"""
    name = lanes.canonical_model_id(model).lower()
    found = (re.fullmatch(r"claude-(?P<word>[a-z]+)-(?P<version>\d+(?:-\d+)?)", name)
             or re.fullmatch(r"(?:gpt|gemini)-(?P<version>\d+(?:\.\d+)?)-(?P<word>[a-z]+)(?:-high)?", name))
    return f"{found['word'].capitalize()} {found['version'].replace('-', '.')}" if found else model


# --- State -----------------------------------------------------------------------------------------------------------

def settings_path():
    return shared_quota._path().with_name("panel.json")


def load_settings():
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
        found = {"notify": data.get("notify") is True, "seen": dict(data.get("seen") or {})}
        if data.get("guide") in ("new", "done"):
            found["guide"] = data["guide"]
        return dict(found, lang=data["lang"]) if data.get("lang") in ("en", "tr") else found
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        return {"notify": False, "seen": {}}


def save_settings(data):
    path = settings_path()
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=path.parent, prefix=".panel-")
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream)
        replace_file(name, path)
    except OSError:
        pass  # The panel also works without a place for its settings.


def read_window(entry, window, now, provider=None):
    stamp, reset, pct = panel.observation(entry, window)
    origin = entry.get(window + "_origin", entry.get("origin"))
    if (pct is None and stamp and reset and stamp < reset <= now
            and (origin in ("session_log", "app_server") or (provider == "codex" and origin == "codexbar_cache"))):
        pct = 0.0  # A passed Codex reset is free, though it isn't a measured dispatch counter.
    if pct is None or not stamp or stamp > now or window not in entry.get("supported_windows", WINDOWS):
        return {"pct": None, "reset": None, "age": None, "stamp": None}
    if reset and reset <= now:
        pct, reset = 0.0 if stamp < reset else pct, None  # A new window began after the reading.
    age = (now - stamp).total_seconds()
    if entry.get(window + "_source_stale", entry.get("source_stale")):
        age = max(age, OLD + 1)
    return {"pct": pct, "reset": reset, "age": age, "stamp": stamp}


def account_keys(ws, pools):
    """(provider, state key, name, chosen) of every account this project lists."""
    names = panel.connection_names(ws)
    everyone = accounts.load_all(ws)
    selected = accounts.selections(accounts.load(ws))
    seats = sorted(key for key in pools if lanes._is_codex_account(key) and key not in names)
    for pool in accounts.POOLS:
        if pool in everyone:
            for i, entry in enumerate(everyone[pool]):
                yield pool, f"{pool}:{entry['name']}", entry["name"], i == 0
        elif pool in pools:
            yield pool, pool, names.get(pool, ""), True
    for key in seats:
        yield "codex", key, key[len("codex-"):], False
    if "codex" in pools and not seats:
        yield "codex", "codex", names.get("codex", ""), True
    for key in sorted(pools):
        if (key not in (*accounts.POOLS, "codex") and key not in seats and not accounts.named(key.split("/", 1)[0])
                and "/" not in key and lanes.active_scope(key, selected)):
            yield "other", key, names.get(key, key), True


def why_old(account, ws=None, listed=None):
    """Why the reading of an account stays old, as the key of a sentence, or None. `listed` names the Codex accounts."""
    stamp = newest(account)
    if stamp and age_of(account) <= OLD:
        return None
    key = account["key"]
    if account["provider"] == "claude" and (ws or key == "claude"):
        login = unit.login_of(ws, key)
        if login and live_quota.expired(login) > stamp:
            entry = accounts.find(ws, key) if accounts.named(key) else None
            return "sign-in own" if entry and entry.get("home") else "sign-in"
    if account["provider"] == "codex" and key != "codex" and key not in (listed or ()):
        return "no list" if listed is None else "not listed"
    if account["provider"] in ("codex", "gemini") and (ws or key == account["provider"]):
        login = unit.login_of(ws, key)
        if login and live_quota.failed(login) > stamp:
            return "no answer " + account["provider"]
    return None


def collect(workspaces, now, unlisted=()):
    """Everything the screen shows, read from local files."""
    shared = panel.read_shared()
    work = {ws: panel.read_work(ws) for ws in workspaces}
    found, jobs, managers = {}, [], []
    budgets, queue, unread, projects, tasks = {}, [], [], {}, {}
    everything = panel.reserved_totals(work, now) if shared is None else None
    for ws, (pools, pending, finished) in work.items():
        folder = ws / ".orchestration"
        limits = panel.active_limits(ws / LIMITS_FILE, now)
        keys = list(account_keys(ws, pools))
        path = folder / "codex-pool.json"
        listed_seats = path.is_file()
        seats = {"codex-" + home["name"].lower(): home["tier"] for home in load_config(path)["homes"]} if listed_seats else {}
        for _, key, _, _ in keys:
            pools.setdefault(key, {})
        others = panel.other_reservations(ws, shared, pools, now)
        totals = everything if shared is None else panel.reserved_totals({ws: work[ws]}, now)
        units = panel.read_units(ws, pending, finished, now)
        names = panel.connection_names(ws)
        projects[ws] = {"units": units["units"], "outcomes": units["outcomes"], "pending": pending, "names": names}
        times = panel.timings(folder) if units["running"] or units["units"] else {}
        busy = set()
        for kind in ("running", "reserved"):
            for uid, snap, target in units[kind]:
                item = units["units"].get(uid)
                account = (item or {}).get("account") or snap.get("account") or snap.get("pool") or ""
                if kind == "running":
                    busy.add(account)
                words = [] if kind == "running" else ["not started"]
                jobs.append(job(ws, kind, uid, words, item, snap, target, account, times, names))
        for kind in ("waiting", "done"):
            for name, words in units[kind]:
                item = units["units"].get(name)
                place = kind if kind == "done" else "waiting" if item is None and words[0] in (
                    "operator", "PARKED", "LOCKED") else "review" if "review due" in words else "check"
                jobs.append(job(ws, place, name, words, item, (item or {}).get("lane") or pending.get(name, {}),
                                (item or {}).get("target", ""), (item or {}).get("account", ""), times, names))
        checkpoint = strip_fenced_code_blocks(panel.read_text(folder / "orchestration-checkpoint.md"))
        for label, text in panel.checkpoint_waits(checkpoint):
            jobs.append(job(ws, "waiting" if label == "operator" else "review", text or label, [label], None, {}, "", "", {}))
        rows, queued = panel.read_budgets(ws, now), panel.read_queue(ws, units["units"])
        unread += [word for word, value in (("no budgets", rows), ("no queue", queued)) if value is None]
        for row in rows or ():
            budgets.setdefault(row["name"] if row["shared"] else (ws, row["name"]), row)
        queue += [{"id": uid, "after": after} for uid, after in queued or ()]
        lock = manager_lock.get_status(ws, now=now)
        tasks[ws] = dict(panel.read_todo(ws), active=lock["active"])
        managers.append((ws.name, lock["lock"] and lock["lock"]["holder"], bool(lock["expired"]),
                         bool(re.search(r"^\s*[-*]\s*\*\*AUTONOMOUS ACTIVE\*\*", checkpoint, re.M))))
        for place, (provider, key, name, chosen) in enumerate(keys):
            entry = pools[key]
            held = {window: totals[panel.identity(ws, pools, key), window] + others.get(key, (0, 0))[i]
                    for i, window in enumerate(WINDOWS)}
            mode = limits.get(key.partition(":")[0]) or (limits.get("codex") if provider == "codex" else None)
            account = {"provider": provider, "key": key, "name": name, "seat": key in seats,
                       "rank": place if provider != "codex" else seats.get(key) == "personal",
                       "windows": {w: {**read_window(entry, w, now, provider), "held": held[w]} for w in WINDOWS},
                       "used": key in busy or (chosen and provider != "codex"),
                       "flag": "down" if entry.get("status") == "down" else "closed" if mode == "close"
                       else "protected" if mode else ""}
            account["models"] = {name: read_window(usage_credits.model_entry(entry, name), "weekly", now)
                                 for name in entry.get("models") or ()}
            account["why"] = why_old(account, ws, seats if listed_seats else None)
            old = found.get((provider, key))
            if old is None or newest(account) > newest(old):
                account["used"] |= bool(old and old["used"])
                found[provider, key] = account
            else:
                old["used"] |= account["used"]
    listed = {provider for provider, _ in found}
    for place, (provider, key, name, entry) in enumerate(unlisted):
        if provider not in listed:
            windows = {w: {**read_window(entry, w, now, provider), "held": 0} for w in WINDOWS}
            found[provider, key] = {"provider": provider, "key": key, "name": name, "seat": False, "rank": place,
                                    "windows": windows, "used": False, "flag": "", "unlisted": True}
            if provider == "claude":
                found[provider, key]["why"] = why_old(found[provider, key])
    # Only an offer: the user decides which of these accounts the project may use.
    seats = [login for login in logins.find() if login["pool"] == "codex"] if any(
        account.get("why") == "no list" for account in found.values()) else []
    jobs.sort(key=lambda item: KINDS.index(item["kind"]))
    return {"groups": group_accounts(found, now), "jobs": jobs, "managers": managers,
            "budgets": list(budgets.values()), "queue": queue, "unread": sorted(set(unread)),
            "projects": projects, "todo": tasks,
            "seats": [login["name"] for login in seats] if len(seats) > 1 or any(login["own"] for login in seats) else []}


def group_accounts(found, now):
    groups = defaultdict(list)
    for (provider, _), account in sorted(found.items()):
        colors = ACCOUNTS[provider]
        account["color"] = rgb(colors[len(groups[provider]) % len(colors)])
        blocks = [w for w in account["windows"].values() if w["pct"] is not None and w["pct"] + w["held"] >= FULL]
        account["full"] = bool(blocks) or account["flag"] in ("down", "closed")
        opens = [w["reset"] for w in blocks]
        account["opens"] = max(opens) if opens and all(opens) and account["flag"] not in ("down", "closed") else None
        account["known"] = any(w["pct"] is not None for w in account["windows"].values())
        if provider != "other" or account["known"]:
            groups[provider].append(account)
    for group in groups.values():  # The first one with room and without work is next in line.
        free = [a for a in group if not a["used"] and not a["full"] and a["known"] and not a.get("unlisted")]
        if free and len(group) > 1:
            min(free, key=lambda a: order(a, now))["next"] = True
    return {p: groups[p] for p in NAMES if groups.get(p)}


def daily(group, now):
    """What an account, or a group on average, can use per day of its weekly quota: (word, percent) or None."""
    shares, word = [], "per group"
    for account in group:
        week, closed = account["windows"]["weekly"], account["flag"] in ("down", "closed")
        if week["pct"] is None or not week["reset"] or week["age"] > OLD:
            continue
        used = min(100, week["pct"] + week["held"])
        found = pace.daily_share(used, week["reset"], now)
        if not found or closed and len(group) == 1:
            continue
        # On the last day no more than the rest is left.
        shares.append(0 if closed else min(found[0], max(0, pace.WEEKLY_MOVE_PCT - used)))
        if len(group) == 1:
            word = "per day" if (week["reset"] - now).total_seconds() >= 86400 else "per rest"
    return (word, sum(shares) / len(shares)) if shares else None


def newest(account):
    return max((w["stamp"].timestamp() for w in account["windows"].values() if w["stamp"]), default=0)


def order(account, now):
    """The same order as codex_pool.py. A spare Claude or Gemini account is used in the order of its list."""
    week = account["windows"]["weekly"]
    if account["provider"] != "codex":
        return (account["rank"],)
    soon = ends_soon(week["reset"] and week["reset"].isoformat(), now)
    used = max((w["pct"] or 0) + w["held"] for w in account["windows"].values())
    return account["rank"], not soon, used, account["name"]


def job(ws, kind, uid, words, item, lane, target, account, times, names={}):
    model, effort = lane.get("model"), lane.get("effort")
    pool = lane.get("pool") or ""
    provider = next((p for p in ("claude", "codex", "gemini") if pool.startswith(p) and pool not in names), "other")
    start = lanes._quota_time(lane.get("started_at") or (item or {}).get("launched_at") or (item or {}).get("started_at")
                              or lane.get("created_at"))
    return {"ws": ws, "kind": kind, "id": uid, "words": words, "item": item, "target": target if target != uid else "",
            "model": model, "provider": provider, "account": account, "connection": names.get(pool, ""), "start": start,
            "end": lanes._quota_time((item or {}).get("finished_at")),
            "expected": times.get(panel.model_effort(model, effort)) if model and effort else None}


def job_details(item, *, git_env=None):
    """Changed files with line counts, and the receipt. Git runs without taking a lock."""
    ws, data = item["ws"], item["item"]
    files, proof = [], None
    if not data:
        return files, proof
    env = {**os.environ, **(git_env or {}), "GIT_OPTIONAL_LOCKS": "0"}
    for command in (["diff", "--no-ext-diff", "--no-renames", "--numstat", data["base"], "--", *data["owned"]],
                    ["ls-files", "--others", "--exclude-standard", "--", *data["owned"]]):
        if not data["owned"]:
            break
        try:
            result = subprocess.run(["git", *command], cwd=ws, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                    timeout=10)
        except (OSError, subprocess.SubprocessError):
            continue
        for line in result.stdout.decode("utf-8", "replace").splitlines() if not result.returncode else ():
            added, removed, name = line.split("\t", 2) if command[0] == "diff" else ("", "", line)
            files.append((name, added, removed))
    try:
        proof = receipt.read_receipt(receipt.receipt_path(ws, item["id"]), item["id"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return files, proof


def job_facts(item, project):
    """The goal, choice, review, notes and next command of a unit, from local files."""
    ws, data = item["ws"], item["item"] or {}
    notes = data.get("notes") or []
    notes = [*(notes if isinstance(notes, list) else [notes]), data.get("no_receipt"), data.get("review_waived")]
    try:
        for target, entry in panel.read_object(ws / ".orchestration" / "target-rejects.json").items():
            notes += [row["reason"] for row in entry.get("rejects", ()) if item["id"] == (row["unit"] if data else target)]
    except BROKEN:
        pass
    facts = {"goal": "", "choice": data.get("choice"), "review": None, "notes": [str(note) for note in notes if note],
             "next": ""}
    if not data:
        return facts
    facts["goal"] = panel.brief_goal(ws, data)
    found = panel.unit_status(ws, data, project["pending"].get(item["id"], {}), project["units"]) or {}
    if found.get("next", "").isprintable():  # What is copied is what is seen.
        facts["next"] = found.get("next", "")
    state, review = found.get("review_state", "unavailable"), data.get("review") or {}
    if state in ("unavailable", "not-required"):
        state = "required" if "review due" in item["words"] else ""
    if state or review:
        facts["review"] = {"state": state, "by": ":".join(filter(None, (review.get("model"), review.get("effort")))),
                           "scope": review.get("scope"), "quality": review.get("quality"), "note": review.get("note") or ""}
    return facts


def choice_lines(choice, lang, names={}):
    """Why this model does the work. An odd entry in the log gives no lines."""
    words = TR if lang == "tr" else EN
    try:
        chosen = (choice or {}).get("chosen") or {}
        parts = [words[key].format(n=f"{chosen[key]:g}") for key in ("score", "headroom") if chosen.get(key) is not None]
        lines = [", ".join(parts) + "."] if parts else []
        lines += [why.reason(code, lang) for code in chosen.get("reason_codes", ())]
        others = [{**other, "pool": names.get(other.get("pool"), other.get("pool"))} for other in (choice or {}).get("others", ())[:3]]
        return lines + [words["not chosen"].format(m=why.lane_name(other), r=" ".join(
            why.reason(code, lang) for code in other["reason_codes"])) for other in others]
    except (ValueError, TypeError, LookupError, AttributeError):
        return []


def refresh(workspaces, now=True, ask=True):
    """Read the quota of the listed accounts, all or those whose turn it is. The providers do not count this as model use.

    Without `ask` only local files are read.
    """
    tasks = []
    for ws in workspaces:
        keys = listed_keys(ws)
        tasks += [(ws, key) for key in keys]
        if not now and ask:
            tasks += [(None, login) for login in relay_logins(ws, keys)]

    def read(task):
        ws, key = task
        try:
            if ws is None:
                logins.read_paced(key)
            elif now and ask:
                return unit.refresh_quota(ws, key)
            else:
                unit.keep_fresh(ws, key, ask=ask)
            return True
        except (*BROKEN, unit.read_quota.QuotaError):
            return False

    with ThreadPoolExecutor(8) as pool:
        return [task[1] if isinstance(task[1], str) else logins.key_of(task[1]) for task, good in zip(tasks, pool.map(read, tasks)) if not good]


def listed_keys(ws):
    return [key for provider, key, _, _ in account_keys(ws, panel.read_work(ws)[0]) if provider != "other"]


def watched(workspaces):
    """The names of all logins whose use changes a number on the screen."""
    found = set()
    for ws in workspaces:
        with suppress(*BROKEN):
            keys = listed_keys(ws)
            found.update(filter(None, (unit.login_of(ws, key) for key in keys)))
            found.update(map(logins.name_of, relay_logins(ws, keys)))
    if not any((ws / lanes.WORKSPACE_PROFILE).exists() for ws in workspaces) and not any(
            login.startswith("gemini|") for login in found):
        found.update(logins.name_of(login) for login in logins.find() if login["pool"] == "gemini")
    return sorted(found)


def relay_logins(ws, keys):
    """Codex logins that the list of managers shows although the project does not list them."""
    try:
        import relay_state

        allowed = lanes.parse_authorized_lanes(panel.read_text(ws / lanes.WORKSPACE_PROFILE))
        if not relay_state.settings(ws)["enabled"] or allowed and not any(scope == "codex" for _, _, scope in allowed):
            return []
        known = {unit.codex_home(ws, key).resolve() for key in keys if lanes._is_codex_account(key) or key == "codex"}
        return [login for login in logins.find() if login["pool"] == "codex" and Path(login["folder"]).resolve() not in known]
    except (ModuleNotFoundError, AttributeError, *BROKEN):
        return []


def find_unlisted(workspaces):
    """Logins for a project that no manager has set up yet. They are shown and never written to the project."""
    listed = set()
    for ws in workspaces:
        if (ws / ".orchestration" / "project-profile.md").exists():
            return []  # The operator chose the accounts.
        listed |= {row[0] for row in account_keys(ws, panel.read_work(ws)[0])}

    def read(login):
        try:
            return logins.read_paced(login)
        except (*BROKEN, unit.read_quota.QuotaError):
            return {}

    found = [login for login in logins.find() if login["pool"] not in listed]
    with ThreadPoolExecutor(4) as pool:
        entries = list(pool.map(read, found))
    # The `agy` client can be installed without a login, so an unread Gemini is left out.
    return [(login["pool"], logins.key_of(login), login["name"] if login["own"] else "", entry)
            for login, entry in zip(found, entries) if entry or not login["own"] and login["pool"] != "gemini"]


# --- Screen ----------------------------------------------------------------------------------------------------------

class Dashboard:
    def __init__(self, workspaces, lang="en", color="true", ascii=False, settings=None, demo=False):
        self.workspaces = workspaces
        self.lang, self.color, self.ascii = lang, color, ascii
        self.words = TR if lang == "tr" else EN
        self.data = self.report = self.detail = self.opened = None
        self.broken = False
        self.tab, self.days = "general", spend.DAYS
        self.pick, self.offset = 0, 0
        self.targets = []
        self.history = defaultdict(list)
        self.known = None
        self.away = self.message = self.unread = ""
        self.settings = load_settings() if settings is None else settings
        self.costs = {}
        self.processes = {}
        self.watch, self.watched, self.fresh = live_quota.Watch(), [], False
        self.gemini = {}
        self.next_spend = self.next_quota = self.next_unlisted = 0.0
        self.unlisted = []
        self.todo_input = self.todo_confirm = None
        self.todo_back = "general"
        self.demo = demo
        self.relay_views, self.relay_failed, self.relay_starts = {}, {}, {}
        self.relay_input = self.relay_confirm = None
        self.relay_back = "general"

    # Words and numbers

    def t(self, key, **values):
        return self.words.get(key, key).format(**values)

    def pct(self, value):
        text = f"{value:.0f}"
        return "%" + text if self.lang == "tr" else text + "%"

    def number(self, value, digits=0):
        text = f"{value:,.{digits}f}"
        return text.translate(str.maketrans(",.", ".,")) if self.lang == "tr" else text

    def usd(self, value):
        return "$" + panel.short(value, self.lang, self.number(value, 0 if value >= 10 else 2))

    def time(self, seconds):
        seconds = max(0, int(seconds))
        if seconds >= 2 * 86400:
            return self.t("days", n=round(seconds / 86400))
        hours, minutes = seconds // 3600, seconds // 60 % 60
        if hours:
            return f"{hours}{self.t('h')} {minutes:02d}{self.t('m')}"
        return f"{minutes}{self.t('m')}" if minutes else f"{seconds}{self.t('s')}"

    def name(self, account):
        return account["name"] or self.t("main")

    def label(self, provider):
        return self.t("other") if provider == "other" else NAMES[provider]

    # Data

    def update(self, now):
        if self.tab == "managers" and not self.demo:
            for ws in self.workspaces:
                self.read_relay(ws)
        try:
            self.data = collect(self.workspaces, now, self.unlisted)
            self.broken = False
        except BROKEN:
            self.broken = True
            return
        for group in self.data["groups"].values():
            for account in group:
                window = account["windows"]["five_hour"]
                seen = self.history[account["key"]]
                if window["pct"] is not None and (not seen or seen[-1][0] != window["stamp"]):
                    if seen and window["pct"] < seen[-1][1]:
                        seen.clear()  # A new window.
                    seen.append((window["stamp"], window["pct"]))
        self.news(now)
        if self.detail:
            self.open(self.detail)

    def news(self, now):
        jobs = {(str(item["ws"]), "finished" if "no result" in item["words"] else item["kind"], item["id"]): item
                for item in self.data["jobs"] if item["kind"] in ("waiting", "done") or "no result" in item["words"]}
        if self.known is None:
            self.away = self.while_away(now)
        elif self.settings["notify"]:
            for (ws, stage, uid), item in jobs.items():
                if (ws, stage, uid) in self.known:
                    continue
                key = "note wait" if stage == "waiting" else "note done"
                text = self.phrase(item) if stage == "done" else self.t(item["kind"])
                notify.send(f"UOS · {item['ws'].name}", self.t(key, u=uid, r=text), cwd=item["ws"])
        self.known = set(jobs)

    def counts(self, done, waiting):
        parts = [self.t("finished", n=done)] if done else []
        return ", ".join(parts + ([self.t("need you", n=waiting)] if waiting else []))

    def while_away(self, now):
        done = 0
        for ws, project in self.data["projects"].items():
            seen = lanes._quota_time(self.settings["seen"].get(shared_quota._digest(str(ws))))
            if seen is None or (now - seen).total_seconds() < AWAY:
                continue
            done += sum(item.get("result") in ("accepted", "rejected") and lanes.parse_iso_utc(item["time"]) > seen
                        for item in project["units"].values())
        waiting = sum(item["kind"] == "waiting" for item in self.data["jobs"])
        return f"{self.t('away')} {self.counts(done, waiting)}." if done else ""

    def remember(self, now):
        saved = load_settings()
        for ws in self.workspaces:
            saved["seen"][shared_quota._digest(str(ws))] = lanes.format_iso_utc(now)
        self.settings["seen"] = saved["seen"]
        if saved.get("guide") == "done":  # Another panel may have seen it.
            self.settings["guide"] = "done"
        save_settings(self.settings)

    def start(self, name, script, *extra):
        """Slow reads run beside the screen."""
        if name in self.processes:
            return
        command = [sys.executable, "-I", "-B", str(Path(__file__).with_name(script)), *extra]
        for ws in self.workspaces:
            command += ["--workspace", str(ws)]
        output = tempfile.TemporaryFile()
        try:
            self.processes[name] = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=output,
                                                    stderr=subprocess.DEVNULL), output
        except OSError:
            output.close()

    def save_gemini(self, login):
        """Put a published answer on disk before the next frame, without waiting for --local."""
        for ws in self.workspaces:
            with suppress(*BROKEN, unit.read_quota.QuotaError):
                for key in listed_keys(ws):
                    if key.partition(":")[0] == "gemini" and unit.login_of(ws, key) == login:
                        unit.keep_fresh(ws, key, ask=False)

    def check_gemini(self, looking):
        for login, client in list(self.gemini.items()):
            if not client.is_alive():
                del self.gemini[login]
                if client.failed:
                    self.next_quota = 0
            elif login not in self.watched or not client.current():
                client.stop()
        for login in self.watch.used:
            if not login.startswith("gemini|"):
                continue
            home = login.split("|", 2)[1] or None
            if not looking or (not home and os.environ.get("GEMINI_DAEMON_DIR")):
                self.next_quota = 0
                continue
            current = live_quota.login_name("gemini", home)
            if current != login:
                self.watched = [current if name == login else name for name in self.watched]
            if current in self.gemini:
                self.gemini[current].used()
            elif live_quota.Gemini.paused(current):
                self.next_quota = 0
            else:
                client = self.gemini[current] = live_quota.Gemini(current, self.save_gemini)
                client.start()
        if self.watch.readings and any(row[0] == "gemini" for row in self.unlisted):
            self.update_unlisted()

    def update_unlisted(self):
        for login in logins.find():
            if login["pool"] != "gemini":
                continue
            name = logins.name_of(login)
            if name in self.watch.readings and (reading := live_quota.heard(name)):
                for i, (pool, key, label, _) in enumerate(self.unlisted):
                    if key == logins.key_of(login):
                        self.unlisted[i] = pool, key, label, logins.as_entry(login, reading)

    def poll(self, now, looking=True):
        for ws, process in list(self.relay_starts.items()):
            code = process.poll()
            if code is not None:
                del self.relay_starts[ws]
                if code and self.tab == "managers":
                    self.message = self.t("relay start failed")
        if time.monotonic() >= self.next_spend:
            self.next_spend = time.monotonic() + SPEND_EVERY
            self.start("spend", "spend.py", "--format", "report")
        news = self.watch.news(self.watched)
        self.check_gemini(looking)
        if news - {"gemini"}:
            self.fresh = True
        if self.fresh and "news" not in self.processes:
            self.fresh = False
            self.start("news", "dashboard.py", "--refresh", "--local")  # Codex and workers of UOS name the quota themselves.
        if news - {"codex", "gemini", ""}:
            self.next_quota = 0  # The others have to be asked.
        if time.monotonic() >= self.next_quota and "quota" not in self.processes:
            self.next_quota = time.monotonic() + QUOTA_EVERY
            unlisted = time.monotonic() >= self.next_unlisted
            if unlisted:
                self.next_unlisted = time.monotonic() + UNLISTED_EVERY
            self.start("quota", "dashboard.py", "--refresh", "--due", *(["--unlisted"] if unlisted else []))
        for name, (process, output) in list(self.processes.items()):
            if process.poll() is None:
                continue
            del self.processes[name]
            output.seek(0)
            try:
                data = json.loads(output.read())
            except ValueError:
                continue
            finally:
                output.close()
            if name == "spend":
                self.report = data
                self.price(now)
            else:
                failed = [key.partition(":")[2] or key for key in data["failed"]]
                self.watched = data["watch"]
                if name == "news":
                    pass
                elif failed:
                    self.message = self.unread = self.t("failed read", a=", ".join(failed))
                elif self.message == self.unread:
                    self.message = ""
                if data["found"] is not None:
                    self.unlisted = data["found"]
                self.update(now)

    def price(self, now):
        self.costs = {}
        for ws, project in (self.data or {"projects": {}})["projects"].items():
            try:
                self.costs[ws] = spend.unit_costs(self.report, ws, project["units"], now)
            except (ValueError, KeyError, TypeError):
                self.costs[ws] = {}

    def stop(self):
        self.watch.close()
        for client in self.gemini.values():
            client.stop()
        for client in self.gemini.values():
            client.join()
        self.gemini.clear()
        for process, output in self.processes.values():
            if process.poll() is None:
                process.terminate()
            process.wait()
            output.close()
        self.processes = {}

    # Keys

    def tabs(self):
        if self.demo:
            return ["managers"]
        return ["general", *(self.data["groups"] if self.data else ()), "jobs", "spend", "todo", "managers"]

    def go(self, tab):
        if tab != self.tab or self.detail:
            if tab == "todo" and self.tab != "todo":
                self.todo_back = self.tab
            if tab == "managers" and self.tab != "managers":
                self.relay_back = self.tab
                for ws in self.workspaces:
                    self.read_relay(ws)
            self.tab, self.detail, self.opened = tab, None, None
            self.pick = self.offset = 0
            self.targets = []
            self.todo_input = self.todo_confirm = None
            self.relay_input = self.relay_confirm = None

    def open(self, key):
        item = next((item for item in self.data["jobs"] if job_key(item) == key), None)
        if item is None:
            self.detail = self.opened = None
        else:
            self.detail = key
            self.opened = item, *job_details(item), job_facts(item, self.data["projects"][item["ws"]])

    def press(self, key, now):
        self.message = self.away = ""
        tabs = self.tabs()
        periods = dict(zip(self.t("periods").split(), (1, 7, spend.DAYS)))
        if self.tab == "todo" and self.todo_key(key):
            return
        if self.tab == "managers" and self.relay_key(key, now):
            return
        if self.demo and key not in ("up", "down", "j", "k"):
            return
        if key == "t":
            self.go("todo")
        elif key == "g":
            self.go("managers")
        elif key.isascii() and key.isdigit() and 1 <= int(key) <= len(tabs):
            self.go(tabs[int(key) - 1])
        elif key in ("left", "right", "\t"):
            at = tabs.index(self.tab) if self.tab in tabs else 0
            self.go(tabs[(at + (-1 if key == "left" else 1)) % len(tabs)])
        elif key in ("up", "k"):
            self.pick = max(0, self.pick - 1)
            self.offset -= not self.targets
        elif key in ("down", "j"):
            self.pick = min(max(0, len(self.targets) - 1), self.pick + 1)
            self.offset += not self.targets
        elif key == "enter" and self.targets:
            kind, value = self.targets[min(self.pick, len(self.targets) - 1)]
            if kind in ("tab", "todo"):
                self.go(value if kind == "tab" else "todo")
            else:
                self.pick = self.offset = 0
                self.open(value)
        elif key == "esc":
            if self.detail:
                self.detail = self.opened = None
                self.pick = self.offset = 0
            else:
                self.go("general")
        elif key == "r":
            self.start("quota", "dashboard.py", "--refresh", "--unlisted")
        elif key == "n":
            self.settings["notify"] = not self.settings["notify"]
            if self.settings["notify"] and not notify.send("UOS", self.t("notes on")):
                self.settings["notify"] = False
                self.message = self.t("no notes")
            self.remember(now)
        elif self.tab == "spend" and key in periods:
            self.days = periods[key]

    def todo_key(self, key):
        selected = self.targets[min(self.pick, len(self.targets) - 1)][1] if self.targets else None
        if self.todo_input is not None:
            ws, line = self.todo_input
            if key == "esc":
                self.todo_input = None
            elif key == "enter":
                self.todo_input = None
                if not self.todo_change(ws, "add", line):
                    self.todo_input = (ws, line)
            elif key in ("\x7f", "\b"):
                self.todo_input = ws, line[:-1]
            elif len(key) == 1 and key.isprintable() and len(line) < 300:
                self.todo_input = ws, line + key
        elif self.todo_confirm:
            ws, action, row = self.todo_confirm
            if key.lower() in ("y", self.t("todo yes")):
                self.todo_confirm = None
                self.todo_change(ws, action, row["number"])
            elif key.lower() in ("esc", "n", self.t("todo no")):
                self.todo_confirm = None
        elif key == "esc":
            self.go(self.todo_back)
        elif key == "a":
            self.todo_input = (selected[0] if selected else self.workspaces[0]), ""
        elif key in ("enter", "d", "x"):
            if selected:
                ws, row = selected
                if key == "d":
                    self.todo_change(ws, "done", row["number"])
                else:
                    self.todo_confirm = ws, "start" if key == "enter" else "drop", row
        else:
            return False
        return True

    def todo_change(self, ws, action, value):
        active = self.data["todo"][ws]["active"]
        result = False
        try:
            client = None
            if action == "start":
                active = manager_lock.get_status(ws)["active"]
                if not active:
                    client = next(iter(todo.installed_clients(self.data["todo"][ws]["last"])), None)
            key, *values = todo.panel_action(ws, action, value, client)
            self.message = panel.todo_word(key, self.lang).format(*values)
            result = True
        except todo.TodoError as exc:
            key, *values = exc.args
            self.message = panel.todo_word(key, self.lang).format(*values)
        except BROKEN:
            self.message = panel.todo_word("The backlog could not be updated.", self.lang)
        self.data["todo"][ws] = dict(panel.read_todo(ws), active=active)
        self.targets = []
        return result

    def read_relay(self, ws):
        if relay_state is not None:
            try:
                view = relay_state.snapshot(ws)
                if (any(not isinstance(row["text"], str) for row in view["chat"])
                        or any(question and (question["kind"] != "question" or not isinstance(question["text"], str)
                                             or not isinstance(question.get("options", []), list)
                                             or not all(isinstance(option, str) for option in question.get("options", [])))
                               for question in (view["question"], view["approval"]))):
                    raise ValueError("Invalid relay conversation")
                self.relay_views[ws] = view
                self.relay_failed.pop(ws, None)
            except relay_state.RelayError as exc:
                self.relay_failed[ws] = self.relay_error(exc, "relay unreadable")
            except BROKEN:
                self.relay_failed[ws] = self.t("relay unreadable")

    def relay_error(self, exc, fallback):
        if not exc.args:
            return self.t(fallback)
        word, *values = exc.args
        if self.lang == "tr":
            from relay_publish import WORDS

            text = relay_state.WORDS.get(word) or WORDS.get(word)
        else:
            text = word
        return text.format(*values) if text else self.t(fallback)

    def relay_selected(self):
        if self.targets:
            kind, value = self.targets[min(self.pick, len(self.targets) - 1)]
            if kind == "relay":
                return value
        return None, None, None

    def relay_key(self, key, now):
        ws, action, value = self.relay_selected()
        if self.relay_input is not None:
            project, question, line = self.relay_input
            if key == "esc":
                self.relay_input = None
            elif key == "enter" or (key == "\x07" and question is None):
                if line.strip() and self.relay_change(project, self.relay_post, project, line.strip(), question, key == "\x07"):
                    self.relay_input = None
            elif key in ("\x7f", "\b"):
                self.relay_input = project, question, line[:-1]
            elif len(key) == 1 and key.isprintable() and len((line + key).encode("utf-8")) <= 16384:
                self.relay_input = project, question, line + key
        elif self.relay_confirm is not None:
            project = self.relay_confirm
            if key.lower() in ("y", self.t("todo yes")):
                self.relay_confirm = None
                self.relay_change(project, relay_state.set_mode, project, "full")
            elif key.lower() in ("esc", "n", self.t("todo no")):
                self.relay_confirm = None
        elif key == "esc":
            self.go(self.relay_back)
        elif key in ("enter", " ", "u", "d", "m"):
            if self.demo or relay_state is None or ws is None or ws in self.relay_failed:
                return True
            view = self.relay_views[ws]
            if key == "m" and view["enabled"]:
                self.relay_input = ws, None, ""
            elif action == "account":
                row = next((row for row in view["candidates"] if row["pool"] == value), None)
                if row and key in ("u", "d"):
                    pools, by = [row["pool"] for row in view["candidates"]], -1 if key == "u" else 1
                    held, at = (view["manager"] or {}).get("pool"), pools.index(value)
                    if value != held:
                        passes = 0 <= at + by < len(pools) and pools[at + by] == held
                        self.relay_change(ws, relay_state.move, ws, value, by * 2 if passes else by)
                elif row and key == " " and value != (view["manager"] or {}).get("pool"):
                    self.relay_change(ws, relay_state.switch, ws, value, not row["on"])
                elif row and key == "enter":
                    models = row["models"]
                    if models and (len(models) > 1 or row["model"] not in models):
                        index = models.index(row["model"]) if row["model"] in models else -1
                        self.relay_change(ws, relay_state.choose_model, ws, value, models[(index + 1) % len(models)])
            elif key in ("enter", " ") and action == "enabled":
                self.relay_change(ws, self.relay_enable, ws, "chat" if view["handover"] else "on")
            elif key in ("enter", " ") and action == "chat":
                self.relay_change(ws, self.relay_enable, ws, "off" if view["enabled"] else "chat")
            elif key in ("enter", " ") and action == "mode":
                if value == "full":
                    self.relay_confirm = ws
                else:
                    self.relay_change(ws, relay_state.set_mode, ws, value)
            elif key == "enter" and action == "control":
                if self.relay_change(ws, relay_state.post, ws, "user", "control", value, place="panel"):
                    self.message = self.t("relay control sent")
            elif key == "enter" and action == "reply":
                self.relay_input = ws, value, ""
            elif key == "enter" and action == "answer":
                question, option = value
                self.relay_change(ws, self.relay_post, ws, option, question, False)
            elif key == "enter" and action == "permission":
                self.relay_change(ws, relay_state.panel_permission, ws, *value)
        else:
            return False
        return True

    def relay_change(self, ws, call, *args, **fields):
        try:
            result = call(*args, **fields) is not False
        except relay_state.RelayError as exc:
            self.message = self.relay_error(exc, "relay error")
            result = False
        except BROKEN:
            self.message = self.t("relay error")
            result = False
        self.read_relay(ws)
        return result

    def relay_enable(self, ws, choice):
        if ws in self.relay_starts:
            self.message = self.t("relay starting")
            return False
        if choice == "off":
            relay_state.set_enabled(ws, False)
            return True
        script = Path(__file__).resolve().with_name("relay.py")
        try:
            if not script.is_file():
                raise FileNotFoundError(script)
            relay_state.set_enabled(ws, True, handover=choice == "on")
            flags = ({"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
                     if os.name == "nt" else {"start_new_session": True})
            command = [sys.executable, "-I", "-B", str(script), "--lang", self.lang, choice]
            self.relay_starts[ws] = subprocess.Popen(command, cwd=ws, stdin=subprocess.DEVNULL,
                                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **flags)
        except OSError:
            self.message = self.t("relay start failed")
            return False
        return True

    def relay_post(self, ws, text, question, now):
        if not relay_state.settings(ws)["enabled"]:
            self.message = self.t("relay off")
            return False
        if question is not None:
            if question not in map(relay_state.state(ws).get, ("question", "approval")):
                self.message = self.t("relay question changed")
                return False
            relay_state.post(ws, "user", "answer", text, to=question, place="panel")
        else:
            row = relay_state.post(ws, "user", "message", text, now=now, place="panel")
            if row["place"] == "waiting":
                self.message = panel.todo_word("Asked for, waiting for the manager.", self.lang)
                return True
        self.message = self.t("relay sent")
        return True

    # Drawing. A body line is (row, target). Lines with a target can be picked.

    def box(self, title, lines, right="", color="white"):
        width = self.width
        top = Row().add("╭─ ", "line").add(title, color, bold=True).add(" ", "line")
        room = width - top.width - 2 - (width_of(right) + 2 if right else 0)
        top.add("─" * room, "line")
        if right:
            top.add(f" {right} ", color if color in ("yellow",) else "dim")
        body = [(top.add("─╮", "line"), None)]
        for line in lines:
            row, target = line if isinstance(line, tuple) else (line, None)
            body.append((Row().add("│", "line").add(" ").put(row.to(width - 4)).add(" ").add("│", "line"), target))
        return [*body, (Row().add("╰" + "─" * (width - 2) + "╯", "line"), None)]

    def head(self, now):
        names = ", ".join(ws.name for ws in self.workspaces)
        busy = "quota" in self.processes
        right = Row().add("● ", "yellow" if busy or self.broken else "green")
        right.add(self.t("refreshing" if busy else "live") + " ", "dim").add(f"{now:%H:%M}", "white")
        first = Row().add(" UOS", "white", bold=True).add("  " + names, "dim").to(self.width - right.width - 1).put(right)
        groups = self.data["groups"] if self.data else {}
        tabs = self.tabs()
        for counted, gap in ((True, "  "), (True, ""), (False, "")):
            row = Row().add(" ")
            for i, tab in enumerate(tabs[:-1], 1):
                name = self.label(tab) if tab in NAMES else self.t(tab)
                count = f"{len(groups[tab])} " if tab in groups and counted else ""
                if tab == self.tab:
                    back = mix(*SHADES[tab], 0.5) if tab in SHADES else (232, 236, 242)
                    row.add(f" {i} {name} {count}", BACK, back, True)
                else:
                    row.add(f" {i} ", "dim").add(name + " ").add(count, "dim")
                row.add(gap)
            if row.width <= self.width:
                break
        managers = f" {len(tabs)} {self.t('managers')} "
        label = Row().add(managers, BACK, (232, 236, 242), True) if self.tab == "managers" else Row().add(managers, "dim")
        rows = [row.put(label)] if row.width + label.width <= self.screen_width else [row, label]
        return [first, Row(), *rows, Row()]

    def keys(self, room):
        """The keys that work here. The least needed ones go first on a narrow screen."""
        if self.detail:
            words = [("esc", self.t("k back"), 0)]
        elif self.tab == "todo":
            if self.todo_input is not None:
                words = [("enter", self.t("todo add"), 0), ("esc", self.t("todo cancel"), 0)]
            elif self.todo_confirm:
                words = [("esc", self.t("todo cancel"), 0)]
            else:
                words = [("↑↓", self.t("k pick"), 1), ("enter", self.t("todo start"), 0),
                         ("d", self.t("todo done"), 0), ("x", self.t("todo drop"), 0),
                         ("a", self.t("todo add"), 0), ("esc", self.t("k back"), 0)]
        elif self.tab == "managers":
            words = self.relay_keys()
        else:
            words = [(f"1–{len(self.tabs())}", self.t("k tab"), 0), ("t", self.t("todo"), 0),
                     ("g", self.t("managers"), 5)]
            if self.targets:
                words += [("↑↓", self.t("k pick"), 3), ("enter", self.t("k open"), 1)]
            if self.tab == "spend":
                words.append((self.t("periods"), self.t("k period"), 1))
            else:
                state = self.t("on" if self.settings["notify"] else "off")
                words += [("r", self.t("k read"), 2), ("n", f"{self.t('k notes')}: {state}", 4)]
        if self.todo_input is None and self.relay_input is None and self.relay_confirm is None:
            words.append(("q", self.t("k quit"), int(self.tab == "managers")))
        while True:
            row = Row()
            for key, word, _ in words:
                row.add(" " + key, "text").add(f" {word}  ", "dim")
            last = max(words, key=lambda item: item[2])
            if row.width <= room + 2 or not last[2]:
                return row
            words.remove(last)

    def relay_keys(self):
        if self.relay_input is not None:
            words = [("enter", self.t("relay send"), 0), ("esc", self.t("todo cancel"), 0)]
            if self.relay_input[1] is None:
                words.insert(1, ("ctrl+g", self.t("relay send now"), 0))
            return words
        if self.relay_confirm is not None:
            return [("esc", self.t("todo cancel"), 0)]
        words = [("esc", self.t("k back"), 0)]
        if self.demo:
            return [("↑↓", self.t("k pick"), 0), *words]
        ws, action, _ = self.relay_selected()
        if action is None or ws in self.relay_failed:
            return words
        if self.relay_views[ws]["enabled"] and self.relay_views[ws]["candidates"]:
            words = [("u", self.t("relay up"), 0), ("d", self.t("relay down"), 0),
                     ("space", self.t("relay switch"), 0), *words]
        label = {"account": "relay model", "enabled": "relay switch", "chat": "relay switch"}.get(action, "k pick")
        words.insert(-1, ("enter", self.t(label), 1))
        if len(self.targets) > 1:
            words.insert(0, ("↑↓", self.t("k pick"), 0))
        return words

    def relay_said(self, row, text=None):
        """A row or one of its options in the language of the screen."""
        if self.lang != "tr":
            return text or row["text"]
        text = text or row.get("tr") or row["text"]
        return relay_state.WORDS.get(text, text) if relay_state else text

    def relay_facts(self, row):
        facts = row.get("approve") or {}
        lines = [" · ".join(str(facts[key]) for key in ("target", "branch", "version", "message") if facts.get(key))]
        if facts.get("count") is not None:
            more, less = facts["lines"]
            commits = [self.t("relay commits", n=facts["commits"])] if facts.get("commits") else []
            lines.append(", ".join([*commits, self.t("relay files", n=facts["count"]), f"+{more} -{less}"]))
        lines += [*facts.get("files", ()), *facts.get("notes", "").splitlines()]
        if facts.get("checked") is False:
            lines.append(self.t("relay unchecked"))
        return [" ".join(line.split()) for line in lines if line]

    def relay_page(self, now):
        body = []
        for ws in self.workspaces:
            title = ws.name if len(self.workspaces) > 1 else ""
            view = self.relay_views.get(ws)
            if ws in self.relay_failed:
                body.append((Row().add(f" {title}  " if title else " ").add(self.relay_failed[ws], "yellow"), None))
            if not view or not view["enabled"]:
                if ws not in self.relay_failed:
                    for action, word in (("chat", "relay chat"), ("enabled", "relay enabled")) if view else ((None, "relay off"),):
                        text = self.t(word) + ("  " + self.t("off") if view else "")
                        body.append((Row().add(" ").add(f" {title}  " if title else " ").add(text, "dim"),
                                     ("relay", (ws, action, None)) if view else None))
                continue
            body += self.relay_project(ws, view, now, title)
        return body

    def relay_project(self, ws, view, now, title):
        def target(row, action, value=None):
            return row, ("relay", (ws, action, value))

        def switch(label, on):
            return Row().add(self.t(label)).add("  " + self.t("on" if on else "off"), "green" if on else "dim")

        phase, manager = view["phase"], view["manager"] or {}
        if phase in ("off", "watching"):
            status = self.t("relay own")
        elif phase == "running":
            status = self.t("relay working", name=manager.get("label") or self.t("manager"))
        else:
            status = view["reason"][self.lang == "tr"] if view["reason"] else self.t("relay " + phase)
            until = lanes._quota_time(view["until"])
            if phase == "waiting" and until:
                status += " " + self.t("relay until", time=f"{until.astimezone(now.tzinfo):%H:%M}")
        lines = [target(switch("relay enabled", view["handover"]), "enabled"), Row().add(status, "dim")]
        if not view["handover"]:  # With handover the chat is always on. This saves a row on a small screen.
            lines.insert(0, target(switch("relay chat", True), "chat"))
        # The account in use leaves the order and stands above it.
        held = manager.get("pool") if view["enabled"] else None
        rest = [account["pool"] for account in view["candidates"] if account["pool"] != held]
        for account in sorted(view["candidates"], key=lambda row: row["pool"] != held):
            flag = account["status"]
            reset = lanes._quota_time(account["reset"])
            if flag == "full":
                status = self.t("relay full", time=f"{reset.astimezone(now.tzinfo):%H:%M}") if reset else self.t("is full")
            elif flag in ("closed", "protected"):
                status = self.t(flag)
            else:
                status = self.t("relay " + flag)
            on = account["on"]
            mark = f"{rest.index(account['pool']) + 1}. [{self.t('on' if on else 'off')}] " if account["pool"] != held else "● "
            on = on or account["pool"] == held
            detail = f"{pretty_model(account['model'])}  ·  {status}"
            row = Row().add(mark, "green" if on else "dim").add(("API · " if account.get("api") else "") + account["label"])
            room = min(27, self.width - 6 - width_of(detail))
            row.to(max(width_of(mark) + 8, room)).add("  " + detail, "dim")
            lines.append(target(row, "account", account["pool"]))
            if account.get("api") and not account["on"]:
                lines.extend(wrap(Row().add(self.t("relay api"), "yellow"), self.width - 4, 2))
        if not view["candidates"]:
            lines.append(Row().add(self.t("relay no accounts"), "dim"))
        for choice, word in (("ask", "relay ask"), ("auto", "relay auto"), ("full", "relay full access")):
            on, detail = view["mode"] == choice, self.t(word + " detail")
            until = lanes._quota_time(view["until_full"]) if on else None
            if until:
                detail = self.t("relay until", time=f"{until.astimezone(now.tzinfo):%H:%M}")
            color = ("yellow" if choice == "full" else "green") if on else "dim"
            lines.append(target(Row().add("[x] " if on else "[ ] ", color).add(self.t(word)).add("  " + detail, "dim"), "mode", choice))
        lines.append(target(Row().add(self.t("relay handover")), "control", "handover"))
        if phase in ("running", "waiting", "stopped", "finished"):
            lines.append(target(Row().add(self.t("relay back")), "control", "back"))
        body = self.box(self.t("managers"), lines, title)
        # The watcher may still be processing an answer.
        done = {row.get("to") for row in view["chat"] if row["kind"] == "answer"}
        question = next((row for row in (view["approval"], view["question"]) if row and row["id"] not in done), None)
        if question:
            text = " ".join(self.relay_said(question).split())
            lines = wrap(Row().add(text), self.width - 4, 0)
            facts = question.get("approve") or {}
            ticket = facts.get("request") if facts.get("do") == "permission" else None
            if ticket:
                for line in facts["message"].split("\n"):
                    while True:
                        part = panel.clip(line, max(2, self.width - 4))
                        lines.append(Row().add(part, "dim"))
                        if part == line:
                            break
                        line = line[len(part):]
            else:
                for fact in self.relay_facts(question):
                    lines += wrap(Row().add(fact, "dim"), self.width - 4, 0)
            for option in question.get("options", []):
                value = (question["id"], option, ticket) if ticket else (question["id"], option)
                lines.append(target(Row().add(self.relay_said(question, option)), "permission" if ticket else "answer", value))
            if question is view["question"]:
                lines.append(target(Row().add(self.t("relay answer")), "reply", question["id"]))
            body += self.box(self.t("relay question"), lines, color="yellow")
        else:
            last = next((row for row in reversed(view["chat"]) if row["from"] != "user" and row["kind"] in ("message", "notice")), None)
            if last:
                body.append((Row().add(" ").add(" ".join(self.relay_said(last).split()), "dim"), None))
        return body

    def relay_field(self):
        ws, _, _ = self.relay_selected()
        if self.relay_input is not None:
            ws, question, text = self.relay_input
            label = " " + self.t("relay message" if question is None else "relay answer")
            if len(self.workspaces) > 1:
                label += " · " + panel.clip(ws.name, self.screen_width // 4)
            row = Row().add(label + " > ")
            return row.add(panel.clip(text[::-1], max(1, self.screen_width - row.width))[::-1])
        if self.relay_views.get(ws, {}).get("enabled") and ws not in self.relay_failed:
            return Row().add(" " if self.demo else " m ").add(self.t("relay message") + " >", "dim")
        return Row()

    def relay_demo(self, now):
        ws = self.workspaces[0]
        self.tab = self.relay_back = "managers"
        reset = lanes.format_iso_utc(now + timedelta(hours=2))
        candidates = [dict(place=i, pool=pool, label=label, model=model, status=status, on=status != "login", reset=reset)
                      for i, (pool, label, model, status) in enumerate((
                          ("codex:sample", "Codex", "gpt-6.3-astra", "ready"),
                          ("claude:sample", "Claude", "claude-opus-5-6", "full"),
                          ("gemini:sample", "Antigravity", "gemini-4-neon-high", "login")), 1)]
        self.relay_views[ws] = dict(enabled=True, handover=True, mode="ask", until_full=None, phase="running", manager={"label": "Codex"},
                                    until=None, candidates=candidates, approval=None,
                                    question={"id": 2, "text": self.t("relay demo question"),
                                              "options": [self.t("relay demo home"), self.t("relay demo help")]},
                                    chat=[])

    def average(self, group, window):
        values = [a["windows"][window]["pct"] for a in group if a["windows"][window]["pct"] is not None]
        held = sum(a["windows"][window]["held"] for a in group) / len(group)
        return (sum(values) / len(values) if values else None), held

    def value(self, value, held=0, old=False, bold=True):
        if value is None:
            return "–".rjust(4), "dim", None, False
        level = value + held
        return (self.pct(value).rjust(4),
                "red" if level >= FULL else "yellow" if level >= 75 else "dim" if old else "white", None, bold)

    def pace(self, account):
        """Seconds until the five-hour quota is full, measured while the panel is open."""
        seen = [point for point in self.history[account["key"]]
                if (self.history[account["key"]][-1][0] - point[0]).total_seconds() <= 3600]
        window = account["windows"]["five_hour"]
        if len(seen) < 2 or window["pct"] is None or window["age"] > OLD:
            return None
        span, grown = (seen[-1][0] - seen[0][0]).total_seconds(), seen[-1][1] - seen[0][1]
        if span < 600 or grown <= 0:
            return None
        return max(0, 100 - window["pct"] - window["held"]) * span / grown, grown / span

    def advice(self, now):
        """One sentence about the state, and at most one about quota that ends soon."""
        everyone = [a for p, group in self.data["groups"].items() if p != "other" for a in group]
        known = [a for a in everyone if a["known"]]
        row = Row().add(" ")
        if not known or min(age_of(a) for a in known) > OLD:
            if everyone:
                row.add(self.t("old"))
            return [row]
        free = [a for a in known if not a["full"]]
        word, color = (("none", "red") if not free else ("fine", "green") if len(free) * 2 >= len(known)
                       else ("careful", "yellow"))
        row.add(self.t(word), color, bold=True).add(" " + self.t("room", a=len(free), n=len(everyone)))
        ends = []
        for provider, group in self.data["groups"].items():
            speed = sum(rate[1] for account in group if (rate := self.pace(account)))
            if speed:
                left = sum(max(0, 100 - a["windows"]["five_hour"]["pct"] - a["windows"]["five_hour"]["held"])
                           for a in group if a["windows"]["five_hour"]["pct"] is not None and not a["full"]) / speed
                if left < 5 * 3600:
                    ends.append((left, provider))
        if ends:
            left, provider = min(ends)
            row.add(" " + self.t("lasts", p=self.label(provider), t=self.time(left)))
        elif not free:
            opens = [a for a in known if a["opens"]]
            if opens:
                first = min(opens, key=lambda a: a["opens"])
                row.add(" " + self.t("opens", a=f"{self.label(first['provider'])} {self.name(first)}",
                                     t=self.time((first["opens"] - now).total_seconds())))
        return [row, *self.ending(everyone, now)]

    def ending(self, group, now):
        found = []
        for account in group:
            week = account["windows"]["weekly"]
            if week["pct"] is not None and not account["full"] and ends_soon(
                    week["reset"] and week["reset"].isoformat(), now) and week["pct"] + week["held"] <= 80:
                found.append((week["reset"], week["pct"] + week["held"], account["name"], account))
        if not found:
            return []
        reset, used, _, account = min(found, key=lambda item: item[:3])
        name = self.name(account) if account["name"] else self.label(account["provider"])
        row = Row().add(" ").add("● ", account["color"]).add(self.t(
            "ends", a=name, p=self.pct(100 - used), t=self.time((reset - now).total_seconds())))
        if account["seat"]:
            row.add(" " + self.t("ends auto") if account.get("next") or account["used"] else "")
        elif len(self.data["groups"][account["provider"]]) > 1:
            row.add(" " + self.t("ends self"))
        return [row]

    def hint(self):
        """What is missing before the manager can work here."""
        groups = self.data["groups"]
        if not groups:
            return self.t("reading" if "quota" in self.processes else "no logins")
        return self.t("not set up") if any(a.get("unlisted") for g in groups.values() for a in g) else ""

    def reasons(self, provider):
        """Why readings of this provider stay old, and what the user can do."""
        found = defaultdict(list)
        for account in self.data["groups"].get(provider, ()):
            if account.get("why"):
                label = [] if provider == "codex" and account["name"] else [self.label(provider)]
                found[account["why"]].append(" ".join(label + [account["name"]] * bool(account["name"])))
        lines = [self.t(why, a=", ".join(names)) for why, names in found.items()]
        if "no list" in found and self.data.get("seats"):
            lines.append(self.t("add seats", a=", ".join(self.t("main") if n == "main" else n for n in self.data["seats"])))
        return lines

    def reason_rows(self, *providers):
        return [(line, None) for provider in providers for text in self.reasons(provider)
                for line in wrap(Row().add(" ").add(text, "yellow"), self.width)]

    def share(self, group, now, at):
        """The line about the weekly quota per day, below the weekly bar if there is room."""
        found = daily(group, now)
        text = self.t(found[0], p=self.pct(found[1])) if found else ""
        return [Row().add(" " * min(at, self.width - 4 - width_of(text))).add(text, "dim")] if found else []

    def budget_rows(self, size):
        rows, inner = [], self.width - 4
        first = min(26, max([12, *(width_of(budget["label"]) + 2 for budget in self.data["budgets"])]))
        for budget in self.data["budgets"]:
            spent, limit = (panel.short(budget[key], self.lang, None if budget["unit"] == "tokens" else self.number(
                budget[key], 0 if budget[key] == int(budget[key]) else 2)) for key in ("spent", "limit"))
            kind = self.t("unit tokens") if budget["unit"] == "tokens" else budget["unit"]
            text = f"{spent} / {limit} {kind}, {self.pct(budget['pct'])}"
            if budget["limit"] >= panel.connect_ai.NO_LIMIT:
                text = f"{spent} {kind}, {self.t('no limit')}"
            row = Row().add("◆ ", mix(*SHADES["other"], 0.4)).add(budget["label"], "white", None, True).to(first).add(" ")
            row.put(bar(budget["pct"], max(4, min(size, inner - first - 3 - width_of(text))), SHADES["other"]))
            row.add("  ").add(text, self.value(budget["pct"])[1], None, True)
            period = "  " + self.t(budget["period"])
            rows.append(row.add(period, "dim") if row.width + width_of(period) <= inner else row)
        return rows

    def general(self, now):
        inner = self.width - 4
        size = (inner - 29) // 2
        lines = [Row().add(" " * 13).add(self.t("5h"), "dim").to(13 + size + 10).add(self.t("week"), "dim")]
        for provider, group in self.data["groups"].items():
            if provider == "other":
                continue
            shades, old = SHADES[provider], max((age_of(a) for a in group if a["known"]), default=0) > OLD
            row = Row().add("◆ ", mix(*shades, 0.4)).add(self.label(provider), "white", bold=True).to(13)
            for i, window in enumerate(WINDOWS):
                value, held = self.average(group, window)
                row.put(bar(value or 0, size, shades, held)).add("  ").add(*self.value(value, held, old))
                row.add("    " if i == 0 else "")
            if len(lines) > 1:
                lines.append(Row())
            below, share = Row().add(" " * 13).put(self.about(group, now)), self.share(group, now, 13 + size + 10)
            if share and below.width + 2 <= width_of(share[0][0][0]):  # Both fit on one line.
                share = [below.to(width_of(share[0][0][0])).put(share[0][1:])]
            else:
                share.insert(0, below)
            lines += [(row, ("tab", provider)), *share]
        body = [(line, None) for row in self.advice(now) for line in wrap(row, self.width)]
        if self.away:
            body.append((Row().add(" " + self.away, "white", bold=True), None))
        if self.hint():
            body += [(line, None) for line in wrap(Row().add(" " + self.hint(), "dim"), self.width)]
        body += self.reason_rows(*self.data["groups"])
        body += [(Row().add(" " + self.t(word), "yellow"), None) for word in self.data["unread"]]
        body.append((Row(), None))
        lines, budgets = lines if len(lines) > 1 else [], self.budget_rows(size)
        if lines or budgets:
            body += self.box(self.t("quota"), lines + ([Row()] if lines and budgets else []) + budgets)
        return body + self.todo_page(now, short=True) + self.job_boxes(now, short=True)

    def todo_page(self, now, short=False):
        body = []
        for ws, tasks in self.data["todo"].items():
            opened, closed = tasks["open"], tasks["closed"]
            lines = []
            for row in opened[:todo.PREVIEW] if short else opened:
                wrapped = wrap(Row().add(panel.todo_line(row, self.lang)), self.width - 4)
                lines.append((wrapped[0], ("task", (ws, row))) if not short else wrapped[0])
                if not short:
                    lines.extend(wrapped[1:])
            if short and (len(opened) > todo.PREVIEW or closed):
                n = max(0, len(opened) - todo.PREVIEW) + len(closed)
                lines.append((Row().add(self.t("more", n=n), "dim"), ("todo", None)))
            elif closed:
                lines.append(Row().add(self.t("todo finished"), "dim", bold=True))
                lines.extend(Row().add(panel.todo_line(row, self.lang), "dim") for row in closed)
            if not lines:
                word = "The to-do list cannot be read." if tasks["unreadable"] else "No items."
                lines.append(Row().add(panel.todo_word(word, self.lang), "dim"))
            body += self.box(self.t("todo"), lines, ws.name if len(self.workspaces) > 1 else "")
        return body

    def about(self, group, now):
        """The line below a bar. Parts that do not fit are left out whole, the least needed first."""
        parts, used = {}, [a for a in group if a["used"]]
        full, reset = sum(a["full"] for a in group), group[0]["windows"]["five_hour"]["reset"]
        if len(group) > 1:
            parts["count"] = Row().add(self.t("together", n=len(group)), "dim")
            if used:
                names = parts["names"] = Row().add(self.t("now") + " ", "dim")
                for i, account in enumerate(used[:3]):
                    names.add(" " if i else "").add("● ", account["color"]).add(self.name(account))
                names.add(f" +{len(used) - 3}" if len(used) > 3 else "", "dim")
            if full:
                parts["full"] = Row().add(self.t("full", n=full), "red")
        else:
            if group[0]["flag"]:
                parts["full"] = Row().add(self.t(group[0]["flag"]), "yellow")
            if reset:
                parts["count"] = Row().add(self.t("resets", t=self.time((reset - now).total_seconds())), "dim")
            elif not group[0]["known"]:
                parts["count"] = Row().add(self.t("no reading"), "dim")
        ages = [age_of(a) for a in group if a["known"]]
        if ages and max(ages) > OLD:
            parts["age"] = Row().add(self.t("read", t=self.time(max(ages))), "yellow")
        for name in ("names", "count"):
            if sum(part.width + 3 for part in parts.values()) - 3 > self.width - 17:
                parts.pop(name, None)
        row = Row()
        for part in parts.values():
            row.add(" · " if row else "", "dim").put(part)
        return row

    def provider_advice(self, group, now):
        soon = [a for a in group if a["opens"]]
        row = Row().add(" ")
        if soon:
            first = min(soon, key=lambda a: a["opens"])
            row.add(self.t("opens", a=self.name(first), t=self.time((first["opens"] - now).total_seconds())) + " ")
        paces = ((rate[0], account) for account in group if (rate := self.pace(account)))
        left, account = min(paces, key=lambda pair: pair[0], default=(None, None))
        if left is not None and left < 5 * 3600:
            row.add(self.t("fills", a=self.name(account), t=self.time(left)) + " ")
        following = next((a for a in group if a.get("next")), None)
        if following:
            row.add(self.t("then", a=self.name(following)))
        return ([row] if row.width > 1 else []) + self.ending(group, now)

    def provider(self, now):
        group = self.data["groups"][self.tab]
        inner = self.width - 4
        body = [(line, None) for text in self.provider_advice(group, now) for line in wrap(text, self.width)]
        body += self.reason_rows(self.tab)
        body.append((Row(), None))

        if len(group) > 1 and self.tab != "other":
            size = inner - 9 - 8
            lines = []
            for key, window in (("5h", "five_hour"), ("week", "weekly")):
                value, held = self.average(group, window)
                row, drawn, exact = Row().add(self.t(key), "dim").to(9), 0, 0.0
                for account in group:  # Each account adds its own color.
                    exact += (account["windows"][window]["pct"] or 0) / len(group) * size / 100
                    cells = round(exact) - drawn
                    row.add("█" * cells, account["color"])
                    drawn += cells
                lines.append(row.add(" " * (size - drawn), "text", TRACK).add("  ").add(*self.value(value, held)))
            body += self.box(self.t("all", p=self.label(self.tab)), lines, self.t("count", n=len(group)),
                             SHADES[self.tab][1])

        long = max(width_of(self.name(a)) for a in group)
        first = min(16, max(9, long)) + 3
        wide = inner >= 68
        size = max(4, (inner - first - 13 - 2 * (16 if wide else 6)) // 2)
        step = size + (16 if wide else 6)
        lines = [Row().add(" " * first).add(self.t("5h"), "dim").to(first + step).add(self.t("week"), "dim")]
        for account in group:
            color, old = account["color"], account["known"] and age_of(account) > OLD
            row = Row().add("○ " if account["full"] else "● ", color)
            row.add(self.name(account), "white" if account["used"] else "text", None, account["used"]).to(first)
            for i, window in enumerate(WINDOWS):
                found = account["windows"][window]
                row.put(bar(found["pct"] or 0, size, shades_of(color), found["held"]))
                row.add(" ").add(*self.value(found["pct"], found["held"], old, False))
                if wide and found["reset"]:
                    row.add(" " + self.time((found["reset"] - now).total_seconds()), "dim")
                row.to(first + step * (i + 1))
            if account["flag"]:
                row.add(self.t(account["flag"]), "yellow")
            elif not account["known"]:
                row.add(self.t("no reading"), "dim")
            elif account["full"]:
                row.add(self.t("is full"), "red")
            elif account["used"]:
                row.add(self.t("in use"), color)
            elif account.get("next"):
                row.add(self.t("next"))
            lines.append(row)
            for name, found in account.get("models", {}).items():  # Only the week has a quota of its own.
                lines.append(Row().add("  " + name.capitalize(), "dim").to(first + step)
                             .put(bar(found["pct"] or 0, size, shades_of(color), 0)).add(" ").add(*self.value(found["pct"], 0, old, False)))
            lines += self.share([account], now, first + step)
        ages = [age_of(a) for a in group if a["known"]]
        right = self.t("read", t=self.time(max(ages))) if ages and max(ages) > OLD else ""
        body += self.box(self.t("accounts"), lines, right)
        mine = {account["key"]: account for account in group}
        running = [item for item in self.data["jobs"] if item["kind"] == "running"
                   and (item["account"] in mine or item["provider"] == self.tab)]
        if running:
            body += self.box(self.t("on these"), [self.running(item, now) for item in running], str(len(running)))
        return body

    def account_of(self, item):
        for group in self.data["groups"].values():
            for account in group:
                if account["key"] == item["account"]:
                    return account

    def phrase(self, item):
        return "  ".join(f"{self.t(word[0])} {word[1]}" if isinstance(word, tuple) else self.t(word)
                         for word in item["words"] if word)

    def spinner(self, now):
        return "*" if self.ascii else SPINNER[int(now.timestamp() * 5) % len(SPINNER)]

    def place(self, item, short=False):
        """Model and account of a running unit, or only the account."""
        name = item["connection"] or (self.account_of(item) or {}).get("name")
        words = [pretty_model(item["model"])] if item["model"] else []
        if name:
            words = [name] if short else [*words, name]
        return " · ".join(words) or "?"

    def lane(self, item):
        """The model of a unit, with the name of its API connection."""
        return " · ".join(filter(None, (pretty_model(item["model"]), item["connection"])))

    def columns(self):
        """Widths of the name and the place, equal for all running units. The bar gets the rest."""
        jobs = [item for item in self.data["jobs"] if item["kind"] == "running"]
        room = self.width - 4 - 20 - 8
        names = max((width_of(item["id"]) for item in jobs), default=0) + 4
        for short in (False, True):
            wide = [(width_of(self.place(item, short)) + 2, max(0, width_of(item["connection"]) - 12)) for item in jobs]
            places = max((size for size, _ in wide), default=0)
            if names + max((size - cut for size, cut in wide), default=0) <= room:  # A connection name can be cut to 12.
                places = min(places, room - names)
                break
        else:
            places = min(places, room // 2)
        spare = room - places
        first = min(max(names, 20 if self.width >= 80 else 0), spare)
        return first, places + min(4, max(0, spare - first - 12)), short

    def running(self, item, now):
        inner = self.width - 4
        account = self.account_of(item)
        color = account["color"] if account else SHADES[item["provider"]][1]
        first, second, short = self.columns()
        place = self.place(item, short)
        row = Row().add(self.spinner(now) + " ", color).put(Row().add(item["id"], "white").to(first - 3)).to(first)
        row.put(Row().add(place, "dim").to(second - 1)).to(first + second)
        spent = (now - item["start"]).total_seconds() if item["start"] and item["start"] <= now else None
        size = inner - first - second - 20
        expected = item["expected"]
        if spent is not None and expected:
            row.put(bar(100 * spent / expected, size, shades_of(color)))
        else:
            row.add(" " * size, "text", TRACK)
        row.add("  ").add(self.time(spent) if spent is not None else "?",
                          "yellow" if expected and spent and spent > 2 * expected else "text")
        if expected:
            row.add(" / " + self.time(expected), "dim")
        return row, ("job", job_key(item))

    def job_boxes(self, now, short=False):
        body = []
        for kind in KINDS:
            jobs = [item for item in self.data["jobs"] if item["kind"] == kind]
            if not jobs:
                if kind == "running":
                    text = self.t("nothing" if self.data["jobs"] else "no units")
                    body += self.box(self.t(kind), wrap(Row().add(text, "dim"), self.width - 4, 0))
                continue
            lines = []
            for item in jobs[:4] if short and kind != "waiting" else jobs:
                if kind == "running":
                    lines.append(self.running(item, now))
                    continue
                bad = "rejected" in item["words"]
                mark, color = {"done": ("✗ ", "red") if bad else ("✓ ", "green"), "waiting": ("! ", "yellow"),
                               "reserved": ("– ", "dim")}.get(kind, ("○ ", "dim"))
                detail = self.phrase(item)
                row, name, size = Row().add(mark, color, None, True), item["connection"], width_of(item["id"])
                room = self.width - 8 - width_of(detail)
                row.put(Row().add(item["id"], "white" if kind == "waiting" else "text")
                        .to(min(max(24, size), max(size, room - width_of(name) - 2 * bool(name)), room)))
                row.add("  " + detail, "yellow" if kind == "waiting" else "dim")
                if not short:
                    cost = self.costs.get(item["ws"], {}).get(item["id"])
                    extra = [("  " + self.usd(cost["usd"]), "text")] if cost else []
                    if item["model"]:
                        extra.insert(0, ("  " + pretty_model(item["model"]), "dim"))
                    for text, shade in extra:
                        if row.width + width_of(text) <= self.width - 4:
                            row.add(text, shade)
                if name:  # It gets the room that is left.
                    name = Row().add("  " if short else " · ", "dim").add(name, "dim")
                    row.put(name.to(min(name.width, self.width - 4 - row.width)))
                lines.append((row, ("job", job_key(item))))
            if len(lines) < len(jobs):
                lines.append(Row().add("  " + self.t("more", n=len(jobs) - len(lines)), "dim"))
            body += self.box(self.t(kind), lines, str(len(jobs)), "yellow" if kind == "waiting" else "white")
        queue = self.data["queue"]
        if queue:
            lines = [Row().add(row["id"]).add("  " + self.t("after", u=", ".join(row["after"])) if row["after"] else "", "dim")
                     for row in queue]
            body += self.box(self.t("queue"), self.cut(lines, 4 if short else LONG), str(len(queue)))
        return body

    def cut(self, rows, most=LONG):
        return rows[:most] + ([Row().add("  " + self.t("more", n=len(rows) - most), "dim")] if len(rows) > most else [])

    def text_box(self, title, texts, right=""):
        """A box of whole sentences, or nothing without a text."""
        inner = self.width - 4
        rows = [line for text in texts[:LONG] for line in wrap(Row().add(text), inner, 0)]
        rows += self.cut(texts)[LONG:]
        return self.box(self.t(title), rows, right) if texts else []

    def jobs(self, now):
        body = self.job_boxes(now)
        lines = []
        for name, holder, expired, auto in self.data["managers"]:
            row = Row().add(name + "  " if len(self.workspaces) > 1 else "", "dim")
            row.add(holder or self.t("unlocked"), "text" if holder else "dim")
            for word in (["expired"] if expired else []) + (["autonomous"] if auto else []):
                row.add("  " + self.t(word), "yellow" if word == "expired" else "green")
            lines.append(row)
        return body + self.box(self.t("manager"), lines)

    def job_page(self, now):
        item, files, proof, facts = self.opened
        body = [(Row().add(" ").add(item["id"], "white", bold=True).add("  " + item["target"]), None), (Row(), None)]
        lines = [self.running(item, now)[0]] if item["kind"] == "running" else []
        if not lines:
            row = Row()
            if item["model"]:
                row.add(self.lane(item) + "  ", "white")
            row.add(self.phrase(item), "red" if "rejected" in item["words"] else "text")
            if item["start"] and item["end"]:
                row.add("  " + self.t("took", t=self.time((item["end"] - item["start"]).total_seconds())), "dim")
            lines = wrap(row, self.width - 4, 0)
        cost = self.costs.get(item["ws"], {}).get(item["id"])
        if cost:
            row = Row().add(self.t("so far" if item["kind"] == "running" else "used"), "dim").add("  ")
            row.add(self.t("tokens", n=panel.short(cost["tokens"], self.lang))).add(f"  {self.t('as api')} ", "dim")
            row.add(f"{self.t('about')} " if cost["shared"] else "", "dim").add(self.usd(cost["usd"]), "white", bold=True)
            lines.append(row)
        body += self.box(self.t(item["kind"]), lines, color="yellow" if item["kind"] == "waiting" else "white")
        if not item["item"]:
            return body + self.text_box("notes", facts["notes"])
        if facts["goal"]:
            goal = Row().add(f" {self.t('goal')}: ", "dim").add(facts["goal"])
            body[1:1] = [(line, None) for line in wrap(goal, self.width)]
        body += self.text_box("choice", choice_lines(facts["choice"], self.lang, self.data["projects"][item["ws"]]["names"]))
        lines = []
        for name, added, removed in files:
            row = Row().add(name).to(max(20, self.width - 22)).add("  ")
            row.add(f"+{added} " if added else self.t("new"), "green")
            lines.append(row.add(f"−{removed}" if removed not in ("", "0") else "", "red"))
        body += self.box(self.t("files"), self.cut(lines) or [Row().add(self.t("no files"), "dim")], str(len(files) or ""))
        lines = []
        for check in (proof or {}).get("checks", []):
            good = check["exit_code"] == 0 and not check["timed_out"]
            row = Row().add("✓ " if good else "✗ ", "green" if good else "red")
            row.put(Row().add(shlex.join(check["argv"])).to(self.width - 18))
            lines.append(row.add("  " + self.time(check["duration"]), "dim"))
        for flag in (proof or {}).get("flags", []):
            lines.append(Row().add("✓ " if "reason" in flag else "! ", "green" if "reason" in flag else "yellow")
                         .add(f"{flag['kind']} {flag['file']}:{flag['line']}"))
        body += self.box(self.t("evidence"), self.cut(lines) or [Row().add(self.t("no proof"), "dim")],
                         self.t(proof["verdict"].replace("-", " ")) if proof else "")
        review = facts["review"]
        if review:
            words = [review["by"]] if review["by"] else []
            if words:
                words.append(self.t("verdicts", **{key[0]: self.t("passed" if review[key] == "pass" else "failed")
                                                   for key in ("scope", "quality")}))
            texts = [text for text in ("  ".join(words), review["note"]) if text]
            state = self.t(review["state"])
            fallback = self.t("review due") if review["state"] == "required" else state
            body += self.text_box("independent", texts or [fallback], state if texts else "")
        body += self.text_box("notes", facts["notes"])
        if facts["next"]:  # Without a frame, so that it can be copied.
            body.append((Row().add(" " + self.t("next command"), "dim"), None))
            body += [(Exact().add(line, "white"), None) for line in shell_lines(facts["next"], self.screen_width)]
        return body

    def spending(self, now):
        report, inner = self.report, self.width - 4
        if report is None:
            return [(Row().add(" " + self.t("counting long")), None)]
        periods = {}
        row = Row()
        for days in (1, 7, spend.DAYS):
            title = self.t("today") if days == 1 else self.t("last", n=days)
            entries = spend.since(report, days)
            usd = sum(entry[4] for entry in entries)
            periods[days] = title, entries, usd
            picked = days == self.days
            row.add(f" {title} ", "white" if picked else "dim", None, picked)
            row.add(self.usd(usd), "green" if picked else "white", None, True).add("     ")
        body = [(row, None), (Row(), None)]
        title, entries, total = periods[self.days]
        found = spend.totals(entries, 1)
        size, lines = inner - 13 - 18, []
        for provider, usd in found:
            row = Row().add("◆ ", mix(*SHADES[provider], 0.4)).add(self.label(provider), "white", bold=True).to(13)
            row.put(bar(100 * usd / found[0][1], size, SHADES[provider])).add("  " + self.usd(usd).rjust(8), "white", None, True)
            lines.append(row.add("  " + self.pct(100 * usd / total), "dim"))
        body += self.box(title, lines or [Row().add(self.t("nothing"), "dim")], self.t("as api"))
        body += self.box(self.t("by day"), self.chart(spend.by_day(report), inner))
        body += self.box(self.t("models"), self.models(spend.totals(entries, 3), inner))
        if report["unpriced"]:
            body.append((Row().add(" " + self.t("unpriced", m=", ".join(sorted(report["unpriced"]))), "dim"), None))
        if report["unread"]:
            body.append((Row().add(" " + self.t("unread", n=report["unread"]), "yellow"), None))
        return body

    def chart(self, days, inner, height=6):
        """Two dots per character. Providers are stacked."""
        most = max((sum(day.values()) for day in days.values()), default=0)
        if not most:
            return [Row().add(self.t("nothing"), "dim")]
        gap = 1 if inner >= 2 * len(days) + 8 else 0
        columns = []
        for day in days.values():
            dots, value = [], 0
            for provider in spend.PROVIDERS:
                value += day.get(provider, 0)
                dots += [mix(*SHADES[provider], 0.35)] * (round(value / most * height * 2) - len(dots))
            if not dots and value:
                dots = [mix(*SHADES[max(day, key=day.get)], 0.35)]
            columns.append(dots + [None] * (height * 2 - len(dots)))
        rows = []
        for level in range(height * 2 - 1, 0, -2):
            row = Row().add(self.usd(most).rjust(6) if level == height * 2 - 1 else " " * 6, "dim").add("  ")
            for dots in columns:
                upper, lower = dots[level], dots[level - 1]
                if upper:
                    row.add("█", lower) if upper == lower else row.add("▄", lower, upper)
                else:
                    row.add("▄" if lower else " ", lower or "text")
                row.add(" " * gap)
            rows.append(row)
        last = self.t("today").lower()
        end = 8 + len(columns) * (1 + gap) - gap
        rows.append(Row().add(" " * 8).add(self.t("ago", n=len(columns) - 1), "dim").to(end - width_of(last)).add(last, "dim"))
        return rows

    def model_rows(self, found):
        cards = {}
        for ws, project in self.data["projects"].items() if self.data else ():
            try:
                fresh = spend.scorecard(project["outcomes"], project["units"], self.costs.get(ws, {}))
            except (ValueError, KeyError, TypeError):
                continue
            for model, card in fresh.items():
                if model not in cards or card["total"] > cards[model]["total"]:
                    cards[model] = card  # The project with the most units speaks for the model.
        merged = {}
        for (provider, model), usd in found:
            key = lanes.canonical_model_id(model).lower()
            merged.setdefault(key, [provider, model, 0.0])[2] += usd
        return sorted(merged.items(), key=lambda item: -item[1][2])[:7], cards

    def models(self, found, inner):
        rows, cards = self.model_rows(found)
        if not rows:
            return [Row().add(self.t("nothing"), "dim")]
        shown = any(cards.get(key, {}).get("total") for key, _ in rows) and inner >= 72
        columns = ("first", "per unit", "time", "units") if shown else ()
        size = inner - 16 - 10 - 10 * len(columns)
        lines = []
        if columns:
            lines.append(Row().add(" " * (16 + size + 10)).add("".join(self.t(name).rjust(10) for name in columns), "dim"))
        for key, (provider, model, usd) in rows:
            row = Row().add("● ", mix(*SHADES[provider], 0.35)).add(pretty_model(model)).to(16)
            row.put(bar(100 * usd / rows[0][1][2], size, SHADES[provider])).add(self.usd(usd).rjust(10), "white", None, True)
            card = cards.get(key)
            if columns and card and card["total"]:
                row.add(self.pct(100 * card["passed"] / card["total"]).rjust(10))
                row.add((self.usd(card["usd"]) if card["usd"] is not None else "–").rjust(10))
                row.add((self.time(card["seconds"]) if card["seconds"] is not None else "–").rjust(10))
                row.add(str(card["total"]).rjust(10), "dim")
            lines.append(row)
        if not columns and inner >= 72:
            lines.append(Row().add(self.t("no cards"), "dim"))
        return lines

    def lines(self, now, columns, height):
        """The visible rows, all with the same width."""
        self.width = max(MIN_WIDTH, min(MAX_WIDTH, columns))
        self.screen_width = min(columns, self.width)
        if self.data and self.tab not in self.tabs():
            self.go("general")
        selected = self.relay_selected() if self.tab == "managers" else None
        if self.tab == "managers":
            body = self.relay_page(now)
        elif self.data is None:
            body = [(Row().add(" " + self.t("invalid" if self.broken else "counting"), "yellow"), None)]
        elif self.opened:
            body = self.job_page(now)
        else:
            page = {"general": self.general, "jobs": self.jobs, "spend": self.spending,
                    "todo": self.todo_page}.get(self.tab, self.provider)
            body = page(now)
        note = self.message or (self.t("relay demo preview") if self.demo else "")
        note = note or (self.t("invalid") if self.broken and self.data and self.tab != "managers" else "")
        if self.relay_confirm:
            note = f"{self.t('relay full confirm')} ({self.t('todo yes')}/{self.t('todo no')})"
        head = self.head(now)
        if note:
            head[-1] = Row().add(" " + note, "yellow")
        if self.todo_input is not None:
            ws, line = self.todo_input
            label = self.t("todo text") + (" · " + ws.name if len(self.workspaces) > 1 else "")
            head.append(Row().add(" " + label + " › ").add(line[-max(1, self.screen_width - width_of(label) - 5):]))
        if self.todo_confirm:
            _, action, row = self.todo_confirm
            key = "todo confirm" if action == "start" else "todo confirm drop"
            head.append(Row().add(f" {self.t(key)} ({self.t('todo yes')}/{self.t('todo no')})  {row['number']} {row['text']}"))
        picks = [i for i, (_, target) in enumerate(body) if target]
        self.targets = [body[i][1] for i in picks]
        if selected and ("relay", selected) in self.targets:
            self.pick = self.targets.index(("relay", selected))
        self.pick = max(0, min(self.pick, len(picks) - 1))
        room = max(1, height - len(head) - 2)
        if len(body) > room:  # Empty rows go first on a small screen.
            keep = [i for i, (row, target) in enumerate(body) if target or "".join(c[0] for c in row).strip(" │")]
            body, picks = [body[i] for i in keep], [keep.index(i) for i in picks]
        if picks:
            at = picks[self.pick]
            row = body[at][0]
            body[at] = Row([("▌", COLORS["white"], None, True), *row[1:]]), "picked"
            self.offset = min(max(self.offset, at - room + 2), max(0, at - 1))
            if self.pick == 0:
                self.offset = 0
        self.offset = max(0, min(self.offset, len(body) - room))
        visible = body[self.offset:self.offset + room]
        place = f"{self.offset + 1}–{self.offset + len(visible)}/{len(body)}" if len(body) > room else ""
        foot = self.keys(self.width - len(place) - 1).to(self.width - len(place) - 1).add(place, "dim")
        rows = [(row, False) for row in head] + [(row, target == "picked") for row, target in visible]
        rows += [(self.relay_field() if self.tab == "managers" else Row(), False), (foot, False)]
        return [(row if isinstance(row, Exact) else row.to(self.screen_width).to(columns), picked) for row, picked in rows]

    def paint(self, now, columns, height):
        """The screen as text with terminal colors."""
        rows = []
        for row, picked in self.lines(now, columns, height):
            text, last = "", None
            for part, color, back, bold in row:
                if self.ascii and not isinstance(row, Exact):
                    part = part.translate(ASCII)
                    part = part if part.isascii() else panel.Panel.clean(self, part)
                if self.color:
                    style = "\033[0;" + ("1;" if bold else "") + self.code(38, color) + ";" + self.code(
                        48, back or (PICKED if picked else BACK)) + "m"
                    text += (style if style != last else "") + part
                    last = style
                else:
                    text += part
            # A line to copy keeps its color open, so that live() fills the rest without spaces.
            rows.append(text + "\033[0m" if self.color and not isinstance(row, Exact) else text.rstrip())
        return rows

    def code(self, layer, color):
        if self.color == "true":
            return f"{layer};2;{color[0]};{color[1]};{color[2]}"
        return f"{layer};5;{nearest(color)}"


def nearest(color):
    """The closest of the 256 terminal colors, for terminals without 24-bit color."""
    steps = (0, 95, 135, 175, 215, 255)
    cube = [min(range(6), key=lambda i: abs(steps[i] - part)) for part in color]
    gray = max(0, min(23, round((sum(color) / 3 - 8) / 10)))
    options = [(16 + 36 * cube[0] + 6 * cube[1] + cube[2], [steps[i] for i in cube]), (232 + gray, [8 + 10 * gray] * 3)]
    return min(options, key=lambda item: sum((a - b) ** 2 for a, b in zip(item[1], color)))[0]


def age_of(account):
    return max((w["age"] for w in account["windows"].values() if w["age"] is not None), default=0)


def job_key(item):
    return str(item["ws"]), item["id"], item["words"][0] if item["item"] is None and item["words"] else ""


def color_mode(no_color, env=os.environ, windows=os.name == "nt"):
    if no_color or env.get("NO_COLOR"):
        return ""
    modern = env.get("TERM_PROGRAM") in ("iTerm.app", "vscode", "WezTerm", "ghostty", "Hyper", "Tabby")
    if windows or modern or env.get("COLORTERM") in ("truecolor", "24bit") or env.get("WT_SESSION") \
            or env.get("TERM", "").endswith("-direct"):
        return "true"
    return "256"  # Terminal.app before macOS 26 shows wrong colors for 24-bit codes.


ESCAPES = {b"A": "up", b"B": "down", b"C": "right", b"D": "left"}
WINDOWS_KEYS = {"H": "up", "P": "down", "M": "right", "K": "left"}


def read_key(timeout):
    """A character, or up, down, left, right, enter and esc. None if nothing was pressed."""
    if not sys.stdin.isatty():
        time.sleep(timeout)
        return None
    if os.name == "nt":
        import msvcrt
        end = time.monotonic() + timeout
        while not msvcrt.kbhit():
            if time.monotonic() >= end:
                return None
            time.sleep(0.02)
        key = msvcrt.getwch()
        if key in ("\x00", "\xe0"):
            return WINDOWS_KEYS.get(msvcrt.getwch())
    else:
        import select
        fd = sys.stdin.fileno()
        if not select.select([sys.stdin], [], [], timeout)[0]:
            return None
        raw = os.read(fd, 1) or b"q"
        if 0xc2 <= raw[0] <= 0xf4:
            size = 2 if raw[0] < 0xe0 else 3 if raw[0] < 0xf0 else 4
            for _ in range(size - 1):
                if not select.select([sys.stdin], [], [], 0.03)[0]:
                    break
                raw += os.read(fd, 1)
        key = raw.decode("utf-8", "ignore")
        if key == "\x1b" and select.select([sys.stdin], [], [], 0.03)[0]:
            rest = os.read(fd, 8)
            return ESCAPES.get(rest[1:2]) if rest[:1] in (b"[", b"O") else None
    return {"\r": "enter", "\n": "enter", "\x1b": "esc"}.get(key, key) or None


def terminate(signum, frame):
    raise KeyboardInterrupt


def live(workspaces, args):
    demo = getattr(args, "demo", False)
    screen = (demo_screen(args) if demo else Dashboard(workspaces, args.lang, color_mode(args.no_color), args.ascii))
    previous = signal.signal(signal.SIGTERM, terminate)
    settings = None
    try:
        if os.name == "nt":
            os.system("")  # Turns on terminal codes in the old Windows console.
        elif sys.stdin.isatty():
            import termios
            import tty
            fd = sys.stdin.fileno()
            settings = termios.tcgetattr(fd)
            tty.setcbreak(fd, termios.TCSANOW)
        print("\033[?1049h\033[?25l", end="", flush=True)
        last, deadline, saved = None, 0, time.monotonic()
        while True:
            now = datetime.now().astimezone()
            if not demo:
                if time.monotonic() >= deadline:
                    start = time.monotonic()
                    screen.update(now)
                    took = time.monotonic() - start  # A slow computer reads less often.
                    deadline = time.monotonic() + max(args.interval, min(5, 10 * took))
                screen.poll(now)
            size = shutil.get_terminal_size()
            columns = min(size.columns, args.width or size.columns)
            frame = "\r\n".join(screen.paint(now, columns, size.lines))
            if frame != last:
                # The terminal shows the new screen at once, so nothing flickers.
                clear = "\033[2J" if last is None or len(frame.splitlines()) != len(last.splitlines()) else ""
                print("\033[?2026h\033[H" + clear + frame.replace("\r\n", "\033[K\r\n") + "\033[K\033[J\033[?2026l",
                      end="", flush=True)
                last = frame
            key = read_key(0.2)
            editing = screen.todo_input is not None or screen.relay_input is not None or screen.relay_confirm is not None
            if key == "\x03" or (key in ("q", "Q") and not editing):
                break
            if key and (screen.data or demo or screen.tab == "managers" or key == "g"):
                screen.press(key, now)
            if not demo and time.monotonic() - saved > 60:
                saved = time.monotonic()
                screen.remember(now)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            if settings is not None:
                termios.tcsetattr(fd, termios.TCSANOW, settings)
        finally:
            signal.signal(signal.SIGTERM, previous)
            print("\033[0m\033[?25h\033[?1049l" if screen.color else "\033[?25h\033[?1049l", end="", flush=True)
            screen.stop()
            if screen.data:
                screen.remember(datetime.now().astimezone())


def demo_screen(args):
    screen = Dashboard([], args.lang, color_mode(args.no_color), args.ascii, settings={"notify": False, "seen": {}}, demo=True)
    screen.workspaces = [Path(screen.t("relay demo"))]
    screen.relay_demo(datetime.now().astimezone())
    return screen


def main(argv=None):
    _configure_stdio()
    parser = argparse.ArgumentParser(description="Start the live screen with panel.py, or preview Managers with --demo.")
    parser.add_argument("--workspace", type=Path, action="append")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--refresh", action="store_true", help="Read the quota of all listed accounts.")
    mode.add_argument("--demo", action="store_true", help="Show Managers with sample data.")
    parser.add_argument("--due", action="store_true", help="With --refresh: only the accounts whose turn it is.")
    parser.add_argument("--local", action="store_true", help="With --refresh: only what local files say, without a question.")
    parser.add_argument("--unlisted", action="store_true", help="With --refresh: also logins that the project does not list.")
    parser.add_argument("--lang", choices=("en", "tr"), default="en")
    parser.add_argument("--ascii", action="store_true")
    parser.add_argument("--no-color", action="store_true")
    parser.add_argument("--width", type=int)
    args = parser.parse_args(argv)
    if args.width is not None and not MIN_WIDTH <= args.width <= 200:
        parser.error("--width must be between 60 and 200")
    if args.demo:
        if sys.stdout.isatty() and sys.stdin.isatty():
            live([], args)
        else:
            args.no_color = True
            print("\n".join(demo_screen(args).paint(datetime.now().astimezone(), args.width or 80, 24)))
        return
    if not args.workspace:
        parser.error("--refresh requires --workspace")
    workspaces = [path.resolve() for path in args.workspace]
    failed, found = refresh(workspaces, not (args.due or args.local), not args.local), None
    if args.unlisted and not args.local:
        try:
            found = find_unlisted(workspaces)
        except BROKEN:
            found = []
    print(json.dumps({"failed": failed, "found": found, "watch": watched(workspaces)}))


if __name__ == "__main__":
    main()
