"""Check the project setup using local files."""

import argparse
from contextlib import suppress
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys

if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).absolute().parent))

import accounts
from catalogs import _configure_stdio
import check_updates
import codex_pool
import logins
import manager_lock
import orchestration_hook
import read_quota
import resolve_lanes as lanes
from state_lock import file_mutex
from uos import HERE, command_language


RULES = ("CLAUDE.md", "AGENTS.md", "GEMINI.md")
HOOKS = sorted(orchestration_hook.PROTECTED_HOOK_FILES | {("hooks", "hooks.json"), (".gemini", "settings.json")})
CLIENTS = {"claude": ("Claude", "claude", "claude auth login"), "codex": ("Codex", "codex", "codex login"),
           "gemini": ("Antigravity", "agy", "agy login")}
KEY = re.compile(
    r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----|"
    r"\b(?:sk-[\w-]{16,}|(?:gh[pousr]_|github_pat_|AIza|xox[baprs]-)[\w-]{16,}|(?:AKIA|ASIA)[A-Z0-9]{16})\b|"
    r"""\b(?:api[_-]?key|secret[_-]?key|access[_-]?token|client[_-]?secret|password)"""
    r"""["']?\s*[:=]\s*["']?[\w/+.-]{12,}""",
    re.I,
)
EXPIRED_CLAUDE = re.compile(r"claude login expired|oauth token expired", re.I)


def git(workspace, *args):
    done = subprocess.run(["git", "rev-parse", *args], cwd=workspace, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=5)
    return done.stdout.strip() if done.returncode == 0 else ""


def script(workspace, name, *args):
    argv = [sys.executable, "-I", "-B", str(HERE / name), *args, "--workspace", str(workspace)]
    return subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)


def clients(add, say, now):
    found = logins.find()
    installed = {"claude": shutil.which("claude"), "codex": shutil.which("codex"), "gemini": read_quota.find_agy()}
    signed = {row["pool"] for row in found if row["pool"] != "gemini" or row.get("own")
              or read_quota.find_antigravity_hub(read_quota._resolve_antigravity_daemon_dir())}
    default = read_quota._resolve_claude_credentials_path()
    credentials = {default} | {Path(row["folder"]) / ".credentials.json" for row in found
                               if row["pool"] == "claude" and row.get("own")}
    expired = {path for path in credentials if EXPIRED_CLAUDE.search(
        read_quota._claude_token_and_plan(path, now)[2] or "")}
    if expired == credentials:
        signed.discard("claude")
    ready = any(installed[pool] for pool in signed)
    enough = say("One signed-in client is enough to start.", "Başlamak için oturum açılmış bir istemci yeterli.")
    add("ok" if ready else "problem",
        enough if ready else say("One signed-in client is enough to start and none were found.",
                                 "Başlamak için oturum açılmış bir istemci yeterli, ancak hiçbiri bulunamadı."),
        say("Install Codex if needed, then run codex login.",
            "Gerekirse Codex kur, sonra codex login komutunu çalıştır."))
    for pool, (name, cli, login) in CLIENTS.items():
        install = say("installed", "kurulu") if installed[pool] else say("not installed", "kurulu değil")
        sign = say("signed in", "oturum açık") if pool in signed else say("login unverified", "oturum doğrulanmadı")
        repair = login if installed[pool] else say(f"Install {cli}, then run {login}.",
                                                  f"{cli} kur, sonra {login} çalıştır.")
        add("ok" if ready else "note", f"{name} {install}, {sign}.", repair)
    for path in sorted(expired):
        command = "claude auth login"
        if path != default:
            command = (f'set "CLAUDE_CONFIG_DIR={path.parent}" && {command}' if os.name == "nt"
                       else f"CLAUDE_CONFIG_DIR={shlex.quote(str(path.parent))} {command}")
        add("note", say("Claude login expired.", "Claude oturumunun süresi doldu."), command)
    return installed, signed, bool(expired)


def check_lanes(workspace, authorized, installed, now, add, say):
    def lane_key(row):
        return lanes.lane_key(row["model"], row["effort"], row["pool"])

    defaults = json.loads(lanes.DEFAULT_LANES.read_text(encoding="utf-8"))
    catalog = {lane_key(row): {**row, "runner": defaults["runners"][row["pool"]]} for row in defaults["lanes"]}
    path = workspace / lanes.WORKSPACE_MEASUREMENTS
    try:
        use_workspace = path.exists()
        text = (path if use_workspace else lanes.BUNDLED_MEASUREMENTS).read_text(encoding="utf-8-sig")
        historical = lanes.parse_historical_candidates(text)
        if not use_workspace or lanes.WORKSPACE_DELIMITER in text:
            bundled = lanes.BUNDLED_MEASUREMENTS.read_text(encoding="utf-8-sig") if use_workspace else text
            known = {lane_key(row) for row in historical}
            fallback = lanes.parse_historical_candidates(bundled) if use_workspace else []
            fallback += [row for row in lanes.parse_superseded_candidates(bundled) if lane_key(row) in authorized]
            historical += [row for row in fallback if lane_key(row) not in known]
        observations = lanes.parse_workspace_observations(text, as_of=now.date().isoformat())
        rows = lanes.merge_candidates(historical, observations)
        measured = {lane_key(row) for row in rows if any(score is not None for score in row["profiles"].values())
                    or row["index"] is not None or row.get("observations")}
    except (OSError, ValueError, RecursionError):
        add("problem", say("The lane measurements could not be read.", "Hat ölçümleri okunamadı."),
            say("Restore model-measurements.md from the last working copy.",
                "model-measurements.md dosyasını çalışan son kopyadan geri yükle."))
        measured = set()
    for key, row in {**catalog, **authorized}.items():
        runner = row["runner"].split()[0]
        ready = bool(installed["gemini"] if runner == "agy" else shutil.which(runner))
        allowed, has_score = key in authorized, key in measured
        words = {True: say("yes", "evet"), False: say("no", "hayır")}
        label = f"{row['model']}:{row['effort']} ({key[2]})"
        message = say(f"{label} supported {words[ready]}, allowed {words[allowed]}, measured {words[has_score]}.",
                      f"{label} destekli {words[ready]}, izinli {words[allowed]}, ölçümlü {words[has_score]}.")
        repair = say(f"Add measurements for {label} to {lanes.WORKSPACE_MEASUREMENTS}.",
                     f"{lanes.WORKSPACE_MEASUREMENTS} dosyasına {label} ölçümlerini ekle.") if ready else say(
                         f"Install {runner} or choose another lane in {lanes.WORKSPACE_PROFILE}.",
                         f"{runner} kur veya {lanes.WORKSPACE_PROFILE} dosyasında başka bir hat seç.")
        add("note" if allowed and not (ready and has_score) else "ok", message, repair)


def check_quota(workspace, expected, expired, now, add, say):
    path = read_quota.state_path_for(workspace)
    profile_step = say(f"Set up {lanes.WORKSPACE_STATE} from your coordinator preset.",
                       f"Koordinatör önayarıyla {lanes.WORKSPACE_STATE} dosyasını oluştur.")
    if not path.exists() and not path.is_symlink():
        add("note", say("There is no saved quota state.", "Kayıtlı kota durumu yok."), profile_step)
        return
    try:
        raw = read_quota.load_state(path)
        # Validate the readings and pending snapshots before using their fields.
        states, _ = lanes.parse_provider_state(raw, now, lanes.DEFAULT_STALE_MINUTES)
        pending = lanes.parse_pending(raw)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, read_quota.QuotaError):
        add("problem", say("The saved quota state could not be read.", "Kayıtlı kota durumu okunamadı."),
            say(f"Restore {lanes.WORKSPACE_STATE} from the last working copy.",
                f"{lanes.WORKSPACE_STATE} dosyasını çalışan son kopyadan geri yükle."))
        return
    by_scope = {lanes.normalize_state_key(k): row for k, row in raw.items() if k not in lanes.RESERVED_STATE_KEYS}
    selected = accounts.selections(accounts.load(workspace))
    expected = {selected.get(pool, pool) for pool in expected}
    config = codex_pool.resolve_config_path(workspace)
    homes = {}
    pooled_codex = any(lanes._is_codex_account(scope) for scope in states)
    if config.exists() or config.is_symlink():
        try:
            homes = {codex_pool._account_key(home): home["path"] for home in codex_pool.load_config(config)["homes"]}
        except codex_pool.PoolError:
            pooled_codex = True
            add("problem", say("The Codex pool config could not be read.", "Codex havuzu yapılandırması okunamadı."),
                say(f"Fix or restore {config}.", f"{config} dosyasını düzelt veya geri yükle."))
    pooled_codex = pooled_codex or bool(homes)
    if pooled_codex and "codex" in expected:
        expected = (expected - {"codex"}) | homes.keys()
    for scope in sorted(expected | states.keys()):
        entry = by_scope.get(scope, {})
        pool = lanes.normalize_pool(scope.partition(":")[0])
        source = {"claude": "claude", "codex": "codex", "gemini": "antigravity"}.get(pool)
        if scope in homes:
            repair = script(workspace, "read_quota.py", "--source", "codex", "--write",
                            "--codex-home", homes[scope], "--codex-pool", scope)
        elif scope == "codex" and pooled_codex:
            repair = say(f"Record fresh shared Codex quota in {lanes.WORKSPACE_STATE}.",
                         f"{lanes.WORKSPACE_STATE} dosyasına güncel ortak Codex kotasını kaydet.")
        elif source and scope != pool:
            repair = say(f"Select the {scope} login in uos t and refresh its quota.",
                         f"uos t içinde {scope} oturumunu seç ve kotasını yenile.")
        elif source:
            repair = script(workspace, "read_quota.py", "--source", source, "--write")
        else:
            repair = say(f"Record fresh usage for {scope} in {lanes.WORKSPACE_STATE}.",
                         f"{scope} için güncel kullanımı {lanes.WORKSPACE_STATE} dosyasına kaydet.")
        fields = ("limit", "note", "error", "warnings")
        if pool == "claude" and EXPIRED_CLAUDE.search(" ".join(str(entry.get(key, "")) for key in fields)):
            if not expired:
                add("note", say("Claude login expired.", "Claude oturumunun süresi doldu."), "claude auth login")
            repair = "claude auth login"
        for window in states.get(scope, {}).get("supported_windows", lanes.QUOTA_WINDOWS):
            observation = lanes._quota_observation(entry, window)
            if observation["pct"] is None and scope not in expected:
                continue
            age, problem = lanes._evaluate_window(entry, observation, scope, window, now,
                                                  timedelta(minutes=lanes.DEFAULT_STALE_MINUTES), False)
            name = say("five-hour", "beş saatlik") if window == "five_hour" else say("weekly", "haftalık")
            if observation["pct"] is None:
                message = say(f"{scope} has no {name} quota reading.", f"{scope} için {name} kota ölçümü yok.")
            elif age is None:
                message = say(f"{scope} has no date for its {name} quota reading.",
                              f"{scope} için {name} kota ölçümünün tarihi yok.")
            elif age < 0:
                message = say(f"{scope} {name} quota reading is {-age:.1f} min in the future.",
                              f"{scope} {name} kota ölçümünün tarihi {-age:.1f} dk ileride.")
            else:
                message = say(f"{scope} {name} quota reading is {age:.1f} min old.",
                              f"{scope} {name} kota ölçümü {age:.1f} dk önce alındı.")
            add("note" if problem or observation["pct"] is None else "ok", message, repair)

    units = None
    for uid, item in pending.items():
        created = lanes._quota_time(item.get("created_at"))
        if created and now - created > timedelta(days=1):
            if units is None:
                from unit import LOG, load_units
                units = {}
                with suppress(OSError, ValueError, TypeError, KeyError):
                    units = load_units(workspace / LOG)
            repair = (script(workspace, "unit.py", "finish", "--unit", uid, "--result", "cancelled")
                      if uid in units and not units[uid].get("result")
                      else script(workspace, "resolve_lanes.py", "--cancel-unit", uid))
            add("note", say(f"Reservation for {uid} is over 24 hours old.", f"{uid} için ayrılan kota 24 saati geçti."),
                say(f"If the work has stopped, run {repair}.", f"İş durduysa {repair} komutunu çalıştır."))


def hook_commands(item):
    if not isinstance(item, (dict, list)):
        return
    for key, value in item.items() if isinstance(item, dict) else enumerate(item):
        if key == "command" and isinstance(value, str):
            yield value
        elif isinstance(value, (dict, list)):
            yield from hook_commands(value)


def check_hooks(workspace, add, say):
    for folder, name in HOOKS:
        path = workspace / folder / name
        if not path.exists():
            continue
        rel = path.relative_to(workspace).as_posix()
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            commands = list(hook_commands(data if folder == ".agents" else data.get("hooks", {})))
        except (OSError, ValueError, AttributeError, RecursionError):
            add("note", say(f"{rel} could not be read.", f"{rel} okunamadı."),
                say(f"Fix the JSON in {rel}.", f"{rel} dosyasındaki JSON'u düzelt."))
            continue
        missing = set()
        for command in commands:
            command = command.replace("$(git rev-parse --show-toplevel 2>/dev/null || pwd)", str(workspace))
            plugin = os.environ.get("CLAUDE_PLUGIN_ROOT") or HERE.parents[2]
            for var, base in (("CLAUDE_PROJECT_DIR", str(workspace)), ("CLAUDE_PLUGIN_ROOT", str(plugin))):
                command = command.replace("${" + var + "}", base).replace("$" + var + "/", base + "/")
            try:
                words = shlex.split(command)
            except ValueError:
                continue
            extensions = (".py", ".sh", ".js", ".ps1", ".rb", ".bat", ".cmd")
            for word in words:
                if Path(word).suffix.lower() in extensions and "$" not in word:
                    file = (path.parent if folder == ".agents" else workspace) / word
                    if not file.is_file():
                        missing.add(file.relative_to(workspace).as_posix() if workspace in file.parents else str(file))
                    break
        for word in sorted(missing):
            add("problem", say(f"{rel} points to a missing script.", f"{rel} bulunamayan bir betiği gösteriyor."),
                say(f"Restore {word} or fix its path in {rel}.",
                    f"{word} dosyasını geri yükle veya {rel} içinde yolunu düzelt."))
        if not missing:
            add("ok", say(f"{rel} has no missing hook scripts.", f"{rel} içinde eksik kanca betiği yok."))


def check_lock(workspace, now, add, say):
    claim = script(workspace, "manager_lock.py", "claim", "--who", "manager")
    try:
        loaded = manager_lock._load_lock(manager_lock.lock_path_for(workspace))
        expired = manager_lock._evaluate_lock(loaded, now)["expired"]
        active_claim = loaded["_claim_file"] if loaded else None
        add("note" if expired else "ok",
            say("The manager claim expired.", "Yönetici talebinin süresi doldu.") if expired else
            say("No expired manager lock.", "Süresi dolmuş yönetici kilidi yok."), claim)
        for path in sorted(manager_lock._claims_dir(workspace).glob("*.claim")):
            if (path.name != active_claim and not path.is_symlink() and path.is_file()
                    and now.timestamp() - path.stat().st_mtime > manager_lock.DEFAULT_TTL_MINUTES * 60):
                rel = path.relative_to(workspace).as_posix()
                add("note", say(f"Manager claim {rel} is old and unused.",
                                f"{rel} yönetici talebi eski ve kullanılmıyor."),
                    say(f"Remove {rel}.", f"{rel} dosyasını sil."))
    except (OSError, ValueError, manager_lock.LockError):
        add("problem", say("The manager lock or claim could not be read.", "Yönetici kilidi veya talebi okunamadı."),
            say(f"Check {manager_lock.WORKSPACE_LOCK} before starting a manager.",
                f"Yönetici başlatmadan önce {manager_lock.WORKSPACE_LOCK} dosyasını denetle."))


def check_files(workspace, add, say):
    left, right = (workspace / folder / "skills" for folder in (".claude", ".agents"))
    for copy in sorted(left.glob("*/VERSION")):
        name = copy.parent.name
        other = right / name / copy.name
        if other.is_file():
            first, second = (check_updates.read_installed_version(file.parent / "scripts") for file in (copy, other))
            if first and second and first != second:
                add("note", say(f"{name} has different versions in .claude ({first}) and .agents ({second}).",
                                f"{name} sürümleri .claude ({first}) ve .agents ({second}) içinde farklı."),
                    say("Run /uos-update in Claude or $uos-update in Codex for both copies.",
                        "Her iki kopya için Claude'da /uos-update veya Codex'te $uos-update çalıştır."))
    rules = [workspace / name for name in RULES if (workspace / name).is_file()]
    for path in rules:
        if path.stat().st_size > 8192:
            add("note", say(f"{path.name} is over 8 KB.", f"{path.name} dosyası 8 KB sınırını aşıyor."),
                say(f"Shorten {path.name} to 8 KB or less.", f"{path.name} dosyasını 8 KB veya altına indir."))
    directory = workspace / ".orchestration"
    files = sorted(directory.rglob("*")) if directory.is_dir() and not directory.is_symlink() else []
    for path in [*rules, *files]:
        if path.is_symlink() or not path.is_file():
            continue
        rel = path.relative_to(workspace).as_posix()
        try:
            text = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            continue
        if "\0" in text:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if KEY.search(line):
                add("problem", say(f"Possible key at {rel}:{number}.", f"{rel}:{number} konumunda olası anahtar var."),
                    say(f"Remove the key at {rel}:{number} and rotate it if real.",
                        f"{rel}:{number} konumundaki anahtarı kaldır ve gerçekse yenile."))


def check_phone(add, say):
    import phone_link

    file, lock = (phone_link.config_dir() / name for name in ("phone.json", "phone-server.lock"))
    try:
        if not file.is_file() or not phone_link._read(file)["devices"]:
            return add("ok", say("No phone is paired. The panel pairs one under Settings.",
                                 "Bağlı telefon yok. Panelde Ayarlar’dan bağlayabilirsin."))
        phone_link.status()
        if lock.is_file():  # This check changes nothing, so it does not create the file.
            with file_mutex(lock, timeout_sec=0):
                pass  # Nobody holds it, so the server is off.
    except TimeoutError:
        return add("ok", say("The phone connection is on.", "Telefon bağlantısı açık."))
    except phone_link.PhoneError as exc:
        return add("note", say("Your phone cannot connect.", "Telefonun bağlanamıyor."), say(exc.text(), exc.text("tr")))
    add("note", say("The phone connection is off.", "Telefon bağlantısı kapalı."),
        say("Open the panel with uos. To start it with your chat, change this under Settings.",
            "Paneli uos ile aç. Sohbetinle birlikte başlaması için Ayarlar’dan seç."))


def checks(workspace, add, say):
    now = datetime.now(timezone.utc)
    try:
        root = git(workspace, "--show-toplevel")
        if not root:
            add("problem", say("This folder is outside a Git project.", "Bu klasör bir Git projesinin dışında."),
                say(f"Run git init in {workspace}.", f"{workspace} klasöründe git init çalıştır."))
        elif not git(workspace, "--verify", "HEAD"):
            command = 'git commit --allow-empty -m "Initial commit"'
            add("problem", say("The first Git commit is missing.", "İlk Git kaydı eksik."),
                say(f"Run {command} in {root}.", f"{root} klasöründe {command} çalıştır."))
        else:
            add("ok", say("The Git project has a commit.", "Git projesinin kaydı var."))
    except FileNotFoundError:
        add("problem", say("Git is missing.", "Git kurulu değil."), say("Install Git.", "Git kur."))
    version = ".".join(map(str, sys.version_info[:3]))
    add("ok" if sys.version_info >= (3, 9) else "problem",
        say(f"Python {version} is in use.", f"Python {version} kullanılıyor."),
        say("Install Python 3.9 or newer and run uos with it.",
            "Python 3.9 veya yenisini kur ve uos komutunu onunla çalıştır."))

    installed, signed, expired = clients(add, say, now)
    profile = lanes.WORKSPACE_PROFILE
    authorized = {}
    repair = say("Open /uos-opus in Claude, $uos-sol in Codex, or /uos-neon in Antigravity from the project folder.",
                 "Proje klasöründe Claude'da /uos-opus, Codex'te $uos-sol veya Antigravity'de /uos-neon aç.")
    try:
        data = (workspace / profile).read_text(encoding="utf-8-sig")
        authorized = lanes.parse_authorized_lanes(data) or {}
        lanes.parse_routing(data)
        add("ok", say("The project profile is readable.", "Proje profili okunabiliyor."))
        if not authorized:
            add("note", say("The project profile has no allowed lanes.", "Proje profilinde izinli hat yok."),
                say(f"Add an authorized lane block to {profile}.", f"{profile} dosyasına izinli hatlar bloğu ekle."))
    except FileNotFoundError:
        add("problem", say("The project profile is missing.", "Proje profili eksik."), repair)
    except (OSError, ValueError, RecursionError):
        authorized = {}
        add("problem", say("The project profile could not be read.", "Proje profili okunamadı."),
            say(f"Fix or restore {profile}.", f"{profile} dosyasını düzelt veya geri yükle."))
    check_lanes(workspace, authorized, installed, now, add, say)
    check_quota(workspace, {key[2] for key in authorized} & signed, expired, now, add, say)
    check_hooks(workspace, add, say)
    check_lock(workspace, now, add, say)
    check_files(workspace, add, say)
    check_phone(add, say)
    update = check_updates.check_for_updates(workspace, cached_only=True)
    if update["update_available"]:
        latest = update["latest_version"]
        add("note", say(f"Cached update v{latest} is available.", f"Önbelleğe göre v{latest} güncellemesi var."),
            say("Run /uos-update in Claude or $uos-update in Codex.",
                "Claude'da /uos-update veya Codex'te $uos-update çalıştır."))


def main(argv=None):
    _configure_stdio()
    parser = argparse.ArgumentParser(prog="uos doctor", description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path("."))
    parser.add_argument("--lang", choices=("en", "tr"))
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args(argv)
    tr = command_language(args.lang) == "tr"
    rows = []

    def say(en, turkish):
        return turkish if tr else en

    def add(status, message, repair=None):
        row = dict(status=status, message=KEY.sub("[…]", message))
        if status != "ok":
            row["repair"] = KEY.sub("[…]", repair)
        rows.append(row)

    try:
        workspace = args.workspace.resolve()
        if not workspace.is_dir():
            raise ValueError("workspace")
        checks(workspace, add, say)
    except (OSError, ValueError, TypeError, AttributeError, RecursionError, subprocess.SubprocessError):
        message = say("Setup checks could not run. Check the project path and file permissions.",
                      "Kurulum denetimi çalışmadı. Proje yolunu ve dosya izinlerini denetle.")
        print(json.dumps({"error": message}, ensure_ascii=False) if args.format == "json" else message)
        return 1
    code = 4 if any(row["status"] == "problem" for row in rows) else 0
    shown = rows if args.all else [row for row in rows if row["status"] != "ok"]
    if args.format == "json":
        print(json.dumps({"checks": shown}, ensure_ascii=False))
    elif not shown:
        print(say("UOS setup looks good.", "UOS kurulumu iyi görünüyor."))
    else:
        labels = {"ok": "iyi", "note": "not", "problem": "sorun"} if tr else {}
        for row in shown:
            print(f"{labels.get(row['status'], row['status'])} · {row['message']}" +
                  (f" {row['repair']}" if "repair" in row else ""))
    return code


if __name__ == "__main__":
    sys.exit(main())
