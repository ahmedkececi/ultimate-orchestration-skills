"""Publish a reviewed Git commit only as authorized by the user."""

from collections import defaultdict
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import url2pathname
from uuid import uuid4

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from catalogs import safe_output
import receipt
import relay_state
from secret_patterns import secret_path as _secret_path
from shared_quota import write_file
from state_lock import state_lock
import unit


WORDS = {
    "The permission to push has ended.": "Gönderme izni sona erdi.",
    "The permission to publish has ended.": "Yayımlama izni sona erdi.",
    "Publishing could not check the project or reach its remote.": "Yayımlama sırasında proje denetlenemedi veya uzak depoya ulaşılamadı.",
    "Switch to the branch authorized for pushing.": "Gönderme izni verilen dala geçin.",
    "Publishing needs a named branch with a commit.": "Yayımlamak için kayıt içeren bir dal gerekir.",
    "Set one upstream remote for this branch with the same branch name.": "Bu dalı uzak depodaki aynı adlı bir dala bağlayın.",
    "The branch has no single safe remote address.": "Dalın tek ve güvenli bir uzak depo adresi yok.",
    "The local remote is configured to run programs.": "Yerel uzak depo program çalıştıracak şekilde ayarlanmış.",
    "The remote address changed. Review it and give the permission again.": "Uzak depo adresi değişti. Adresi denetleyin ve izni yeniden verin.",
    "The checked branch or commit changed. Ask again when it is ready.": "Denetlenen dal veya kayıt değişti. Hazır olduğunda yeniden isteyin.",
    "Update this branch from its remote before pushing.": "Göndermeden önce bu dalı uzak depodan güncelleyin.",
    "A commit contains changes that were never accepted.": "Bir kayıtta kabul edilmemiş değişiklikler var.",
    "The receipt for {0} is missing or invalid. Run your check again.": "{0} görevinin kanıtı eksik veya geçersiz. Kontrolünü yeniden çalıştır.",
    "The pre-push hook changed in this work. Review it and push by hand.": "Bu işte pre-push kancası değişti. İnceleyip elle gönderin.",
    "Git LFS needs a pre-push hook. Install it and push by hand.": "Git LFS için pre-push kancası gerekir. Kurup elle gönderin.",
    "The pre-push hook failed. Check it before pushing again.": "Pre-push kancası başarısız oldu. Yeniden göndermeden önce denetleyin.",
    "The pre-push hook timed out. Push by hand.": "Pre-push kancası zaman aşımına uğradı. Elle gönderin.",
    "Could not run the pre-push hook. Push by hand.": "Pre-push kancası çalıştırılamadı. Elle gönderin.",
    "Publishing found a possible secret in the changes.": "Yayımlanacak değişikliklerde gizli bilgi olabilecek içerik bulundu.",
    "A committed file is too large to check for secrets.": "Bir kayıt dosyası gizli bilgi denetimi için fazla büyük.",
    "A file from an accepted unit has uncommitted changes.": "Kabul edilen bir görevin dosyasında kaydedilmemiş değişiklikler var.",
    "Commit or remove all pending changes before releasing.": "Sürüm yayımlamadan önce bekleyen tüm değişiklikleri kaydedin veya kaldırın.",
    "The work changed after the question. Request it again.": "Sorudan sonra iş değişti. Yeniden isteyin.",
    "The branch is already pushed.": "Dal zaten gönderildi.",
    "The branch was pushed.": "Dal gönderildi.",
    "The push could not be confirmed. Ask again to check the remote.": "Gönderme doğrulanamadı. Uzak depoyu denetlemek için yeniden isteyin.",
    "Use a version such as 1.2.3 and provide release notes as text.": "1.2.3 gibi bir sürüm kullanın ve sürüm notlarını metin olarak girin.",
    "The branch must point to a GitHub repository to create a release.": "Sürüm yayımlamak için dal bir GitHub deposuna bağlı olmalı.",
    "Push the current commit before releasing.": "Sürüm yayımlamadan önce geçerli kaydı gönderin.",
    "This release tag already exists. Choose a new version.": "Bu sürüm etiketi zaten var. Yeni bir sürüm seçin.",
    "This version exists for another commit. Choose a new version.": "Bu sürüm başka bir kayıt için var. Yeni bir sürüm seçin.",
    "The release already exists.": "Sürüm zaten yayımlandı.",
    "The release was created.": "Sürüm yayımlandı.",
    "The release could not be confirmed. Ask again to check the remote.": "Sürüm doğrulanamadı. Uzak depoyu denetlemek için yeniden isteyin.",
}

PUSH_PERMISSION = "The permission to push has ended."
RELEASE_PERMISSION = "The permission to publish has ended."
NO_UPSTREAM = "Set one upstream remote for this branch with the same branch name."
CHECK_FAILED = "Publishing could not check the project or reach its remote."
REMOTE_CHANGED = "The remote address changed. Review it and give the permission again."
UNACCEPTED = "A commit contains changes that were never accepted."
SECRET = "Publishing found a possible secret in the changes."
TAG_EXISTS = "This release tag already exists. Choose a new version."
VERSION_EXISTS = "This version exists for another commit. Choose a new version."
UNPUSHED = "Push the current commit before releasing."
CHANGED = "The work changed after the question. Request it again."
PUSH_UNCONFIRMED = "The push could not be confirmed. Ask again to check the remote."
RELEASE_UNCONFIRMED = "The release could not be confirmed. Ask again to check the remote."

OID = re.compile(rb"(?:[0-9a-f]{40}|[0-9a-f]{64})")
BRANCH = re.compile(r"[^\x00-\x20\x7f]+")
VERSION = re.compile(r"v?(?:0|[1-9][0-9]{0,15})(?:\.(?:0|[1-9][0-9]{0,15})){2}")
HOST = r"[A-Za-z0-9][A-Za-z0-9.-]*"
REPO = re.compile(r"/([A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+)")
KEY_FORMAT = re.compile(
    r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----"
    r"|\b(?:sk-[A-Za-z0-9_-]{16,}|sk_(?:live|test)_[A-Za-z0-9]{16,}"
    r"|gh[pousr]_[A-Za-z0-9]{32,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[A-Za-z0-9_-]{35}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}|glpat-[A-Za-z0-9_-]{20,})(?![A-Za-z0-9_-])"
    r"|\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]{8,}(?![A-Za-z0-9_-])"
    r"""|\b[A-Za-z][A-Za-z0-9+.-]*://[^\s/:@"'<>]+:(?P<url_password>[^\s/@"'<>]+)@"""
)
SECRET_LITERAL = re.compile(
    r"""(?<![\w-])[\w-]*(?:token|password|passwd|secret|api[_-]?key|access[_-]?key(?:[_-]?id)?"""
    r"""|private[_-]?key|pwd)["']?\s*[:=]\s*(?:"([^"\s]{16,})"|'([^'\s]{16,})')""", re.I
)
PLACEHOLDER = re.compile(
    r"^(?:(?:your|replace|change|insert|paste|example|sample|placeholder|dummy|fake|test|"
    r"redacted|password|secret|token|changeme|replaceme|not[-_]a[-_]real)[0-9_-]"
    r"|\$\{[\w-]+\}$|\{\{[\w-]+\}\}$|<[\w-]+>$|(.{1,8})\1+$)", re.I
)
TIMEOUT = 30
HOOK_TIMEOUT = 300  # Many projects run their tests in this hook.


class PublishError(ValueError):
    pass


def _message(ws, word):
    return WORDS[word] if relay_state.settings(ws)["lang"] == "tr" else word


def _env(ws):
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith("GIT_") and key.upper() not in {"GH_DEBUG", "GH_HOST", "GH_REPO"}}
    paths = [Path(path) for path in os.get_exec_path(env)]
    env["PATH"] = os.pathsep.join(str(path) for path in paths if path.is_absolute()
                                  and not path.resolve().is_relative_to(ws))
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_NO_REPLACE_OBJECTS="1",
               GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0",
               GH_PROMPT_DISABLED="1", LC_ALL="C")
    # Environment config also applies to Git's child processes, including local receive-pack.
    config = {
        "core.hooksPath": os.devnull, "core.fsmonitor": "false", "core.untrackedCache": "false",
        "protocol.allow": "never", "protocol.file.allow": "always", "protocol.ssh.allow": "always",
        "protocol.https.allow": "always", "http.followRedirects": "false",
        "push.followTags": "false", "gc.auto": "0", "maintenance.auto": "false",
    }
    env["GIT_CONFIG_COUNT"] = str(len(config))
    for i, (key, value) in enumerate(config.items()):
        env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"] = key, value
    return env


def _run(args, cwd, env, *, data=None, before=None, timeout=TIMEOUT):
    if not Path(args[0]).is_absolute():
        # On Windows the executable search can otherwise consider the current directory first.
        executable = next((found for path in os.get_exec_path(env)
                           if (found := shutil.which(str(Path(path) / args[0])))), None)
        if executable is None:
            raise PublishError(CHECK_FAILED)
        args = [executable, *args[1:]]
    if before is None:
        options = {"input": data} if data is not None else {"stdin": subprocess.DEVNULL}
        return subprocess.run(args, cwd=cwd, env=env, capture_output=True, timeout=timeout, **options)
    with before():
        child = subprocess.Popen(args, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL)
    with child:
        try:
            out, err = child.communicate(data, timeout=timeout)
        except subprocess.TimeoutExpired:
            child.kill()
            raise
    return subprocess.CompletedProcess(args, child.returncode, out, err)


def _output(result, *, codes=(0,)):
    if result.returncode not in codes:
        raise PublishError(CHECK_FAILED)
    return result.stdout


def _remote_address(ws, address, env):
    if any(ord(c) < 32 or ord(c) == 127 for c in address) or address.startswith("-"):
        raise PublishError("The branch has no single safe remote address.")
    scp = re.fullmatch(rf"(git)@({HOST}):(.+)", address)
    parsed = urlsplit(f"ssh://{scp[1]}@{scp[2]}/{scp[3]}" if scp else address) if scp or "://" in address else None
    if parsed and parsed.scheme in {"https", "ssh"}:
        if (not re.fullmatch(HOST, parsed.hostname or "") or parsed.password is not None
                or parsed.username not in ({None} if parsed.scheme == "https" else {"git"})
                or parsed.query or parsed.fragment or not parsed.path or parsed.path.startswith("//")):
            raise PublishError("The branch has no single safe remote address.")
        # Git and gh must name the same repository for a release.
        match = REPO.fullmatch(parsed.path.removesuffix(".git"))
        port = 443 if parsed.scheme == "https" else 22
        repo = (f"{parsed.hostname}/{match[1]}" if match and parsed.port in (None, port)
                and match[1].split("/")[1] not in {".", ".."} else None)
        return address, repo, ()
    if parsed and parsed.scheme == "file" and parsed.netloc in {"", "localhost"} and not (parsed.query or parsed.fragment):
        address, parsed = url2pathname(parsed.path), None
    if parsed or "::" in address or not address:
        raise PublishError("The branch has no single safe remote address.")
    local = (ws / address).resolve(strict=True)
    if local.is_relative_to(ws) or not (local / "objects").is_dir() or not (local / "HEAD").is_file():
        raise PublishError("The branch has no single safe remote address.")
    config, hooks = local / "config", local / "hooks"
    common = local / "commondir"
    if config.is_symlink() or hooks.is_symlink() or common.exists() or common.is_symlink():
        raise PublishError("The local remote is configured to run programs.")
    result = _run(["git", "config", "--file", str(config), "--no-includes", "--null", "--list"], ws, env)
    settings = _output(result).split(b"\0")[:-1]
    keys = [setting.partition(b"\n")[0] for setting in settings]
    if ([item for item in settings if item.partition(b"\n")[0] == b"core.bare"] != [b"core.bare\ntrue"]
            or any(key.startswith((b"include.", b"includeif.", b"filter.")) or b"hook" in key or b"command" in key
                   or key in {b"extensions.worktreeconfig", b"core.worktree"} for key in keys)
            or hooks.is_dir() and any(not hook.name.endswith(".sample") for hook in hooks.iterdir())):
        raise PublishError("The local remote is configured to run programs.")
    info = local.stat()
    return str(local), None, (info.st_dev, info.st_ino)


class Repository:
    def __init__(self, ws, env, *, branch=None):
        self.ws, self.env = ws, env
        self.branch, self.head = self.position(branch)
        self.ref = "refs/heads/" + self.branch
        self.common = (ws / os.fsdecode(self.source("rev-parse", "--git-common-dir").rstrip(b"\n"))).resolve()
        self.outgoing = set()
        self.address, self.gh_repo, self.destination = self.remote()

    def prepare(self, scratch):
        self.scratch = scratch
        self.index = (self.ws / os.fsdecode(self.source("rev-parse", "--git-path", "index").rstrip(b"\n"))).resolve()
        self.git("init", "--bare", "--template=", f"--object-format={'sha1' if len(self.head) == 40 else 'sha256'}")
        if os.name == "nt":
            self.git("config", "core.autocrlf", "input")
        objects = os.fsencode(str(self.common / "objects"))
        if b"\n" in objects or b"\r" in objects:
            raise PublishError(CHECK_FAILED)
        (scratch / "objects/info/alternates").write_bytes(objects + b"\n")
        self.git("update-ref", "--no-deref", "HEAD", self.head)
        exclude = self.common / "info/exclude"
        if exclude.is_file() and not exclude.is_symlink():
            (scratch / "info").mkdir(exist_ok=True)
            (scratch / "info/exclude").write_bytes(exclude.read_bytes())
        if self.address.startswith("https://"):
            # Keep operator-configured credential helpers, with project config and URL rewrites excluded.
            auth_env = {k: v for k, v in self.env.items() if k not in {"GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM"}}
            result = _run(["git", "config", "--no-includes", "--null", "--get-regexp",
                           r"^credential\.(.*\.)?(helper|username|usehttppath)$"], scratch, auth_env)
            for item in _output(result, codes=(0, 1)).split(b"\0")[:-1]:
                key, separator, value = os.fsdecode(item).partition("\n")
                if separator or key.endswith(".usehttppath"):
                    self.git("config", "--local", "--add", key, value if separator else "true")

    def source(self, *args, codes=(0,)):
        return _output(_run(["git", *args], self.ws, self.env), codes=codes)

    def git(self, *args, data=None, worktree=False, index=None):
        env = self.env if index is None else {**self.env, "GIT_INDEX_FILE": str(index)}
        options = [f"--git-dir={self.scratch}", f"--work-tree={self.ws}"] if worktree else []
        return _output(_run(["git", *options, *args], self.scratch, env, data=data))

    def position(self, branch=None):
        if branch is None:
            ref = os.fsdecode(self.source("symbolic-ref", "--quiet", "HEAD", codes=(0, 1)).rstrip(b"\n"))
            branch = ref.removeprefix("refs/heads/")
        else:
            ref = "refs/heads/" + branch
        head = self.source("rev-parse", "--verify", ref + "^{commit}", codes=(0, 128)).strip()
        if ref == branch or branch.startswith("-") or not BRANCH.fullmatch(branch) or not OID.fullmatch(head):
            raise PublishError("Publishing needs a named branch with a commit.")
        self.source("check-ref-format", ref)
        return branch, head.decode("ascii")

    def remote(self):
        worktree = Path(os.fsdecode(self.source("rev-parse", "--absolute-git-dir").rstrip(b"\n"))) / "config.worktree"
        values = defaultdict(list)
        for config in (self.common / "config", worktree):
            if config == worktree and (not worktree.exists() or values["extensions.worktreeconfig"] != ["true"]):
                break
            if config.is_symlink():
                raise PublishError(CHECK_FAILED)
            raw = self.source("config", "--no-includes", "--file", str(config), "--null", "--list")
            for entry in raw.split(b"\0")[:-1]:
                key, _, value = entry.partition(b"\n")
                values[os.fsdecode(key)].append(os.fsdecode(value))

        remotes = values[f"branch.{self.branch}.remote"]
        merges = values[f"branch.{self.branch}.merge"]
        if len(remotes) != 1 or remotes[0] in ("", ".") or (merges and merges != [self.ref]):
            raise PublishError(NO_UPSTREAM)
        name = remotes[0]
        urls, push_urls = values[f"remote.{name}.url"], values[f"remote.{name}.pushurl"]
        if len(urls) != 1 or len(push_urls) > 1:
            raise PublishError("The branch has no single safe remote address.")
        address, repo, identity = _remote_address(self.ws, urls[0], self.env)
        if push_urls and _remote_address(self.ws, push_urls[0], self.env) != (address, repo, identity):
            raise PublishError("The branch has no single safe remote address.")
        destination = hashlib.sha256(os.fsencode(json.dumps([name, address, identity]))).hexdigest()
        self.remote_name, self.remote_url = name, (push_urls or urls)[0]
        return address, repo, destination

    def recheck(self):
        if self.position() != (self.branch, self.head):
            raise PublishError("The checked branch or commit changed. Ask again when it is ready.")
        if self.remote()[2] != self.destination:
            raise PublishError(REMOTE_CHANGED)

    def refs(self, *refs):
        raw = self.git("ls-remote", "--refs", "--", self.address, *refs)
        result = {}
        for line in raw.splitlines():
            oid, name = line.split(b"\t")
            name = os.fsdecode(name)
            if OID.fullmatch(oid) and (name in refs or any(
                    ref.endswith("/*") and name.startswith(ref[:-1]) for ref in refs)):
                result[name] = oid.decode("ascii")
        return result

    def dirty(self):
        # A fresh index exposes changes hidden by assume-unchanged or skip-worktree bits.
        self.git("read-tree", "HEAD", worktree=True)
        raw = self.git("status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all",
                       "--ignore-submodules=all", worktree=True)
        staged = self.git("diff-index", "--cached", "--name-only", "--no-renames", "-z", "HEAD", "--",
                          worktree=True, index=self.index)
        return {os.fsdecode(item[3:]) for item in raw.split(b"\0") if item} | {
            os.fsdecode(item) for item in staged.split(b"\0") if item
        }

    def pre_push(self, ref, oid, previous, authorize):
        # Ask Git only for the path, including user config and linked worktrees.
        # The actual push still runs in isolation. Give the hook no inherited credentials.
        keep = {"HOME", "USERPROFILE", "PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "APPDATA",
                "LOCALAPPDATA", "XDG_CONFIG_HOME", "TMPDIR", "TEMP", "TMP", "LC_ALL", "GIT_TERMINAL_PROMPT"}
        env = {k: v for k, v in self.env.items() if k.upper() in keep}
        raw = _output(_run(["git", "rev-parse", "--git-path", "hooks/pre-push"], self.ws, env))
        hook = self.ws / os.fsdecode(raw.rstrip(b"\r\n"))
        if not hook.is_file() or (os.name != "nt" and not os.access(hook, os.X_OK)):
            result = _run(["git", "grep", "--quiet", "-iE", r"^[[:space:]]*[^#[:space:]].*[[:space:]]filter=lfs([[:space:]]|$)",
                           self.head, "--", ".gitattributes", "**/.gitattributes"], self.scratch, self.env)
            _output(result, codes=(0, 1))
            if not result.returncode:
                raise PublishError(_message(self.ws, "Git LFS needs a pre-push hook. Install it and push by hand."))
            return

        # Include the wrapper directory (Husky uses .husky/_), and both ends of a symlink.
        for path in (Path(os.path.abspath(hook)), hook.resolve()):
            if not path.is_relative_to(self.ws):
                continue
            folder = path.parent
            if folder.name == "_" and folder.parent.name.casefold() == ".husky":
                folder = folder.parent
            root = (path if folder == self.ws else folder).relative_to(self.ws).as_posix().casefold()
            if any(receipt.owns(name.casefold(), [root]) or receipt.owns(root, [name.casefold()]) for name in self.outgoing):
                raise PublishError(_message(self.ws, "The pre-push hook changed in this work. Review it and push by hand."))

        args = [str(hook), self.remote_name, self.remote_url]
        data = os.fsencode(f"{ref} {oid} {ref} {previous or '0' * len(oid)}\n")
        if ref != self.ref:  # The new annotated tag exists only in the temporary object store.
            env["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = str(self.scratch / "objects")
        if os.name == "nt":
            # Git for Windows knows how to launch extensionless scripts and their interpreters.
            updates = self.scratch / "updates"
            updates.write_bytes(data)
            args = ["git", "-c", f"core.hooksPath={hook.parent}", "hook", "run", f"--to-stdin={updates}",
                    "pre-push", "--", *args[1:]]
            data = None
        try:
            result = _run(args, self.ws, env, data=data, before=authorize, timeout=HOOK_TIMEOUT)
        except subprocess.TimeoutExpired as exc:
            raise PublishError(_message(self.ws, "The pre-push hook timed out. Push by hand.")) from exc
        except OSError as exc:
            raise PublishError(_message(self.ws, "Could not run the pre-push hook. Push by hand.")) from exc
        if result.returncode:
            detail = receipt.redact((result.stderr + b"\n" + result.stdout).decode("utf-8", "replace").strip())
            raise PublishError(_message(self.ws, "The pre-push hook failed. Check it before pushing again.") + " " + detail[-500:])
        self.recheck()

    def send(self, ref, oid, previous, authorize):
        self.pre_push(ref, oid, previous, authorize)
        # The exact lease seals the checked remote tip against a concurrent rewind.
        # Branch callers prove fast-forward ancestry before this command can run.
        args = ["git", "push", "--no-follow-tags", f"--force-with-lease={ref}:{previous or ''}",
                "--", self.address, f"{oid}:{ref}"]
        try:
            _run(args, self.scratch, self.env, before=authorize)
        except subprocess.TimeoutExpired:
            pass  # A timed-out push can have updated the server.
        try:
            return self.refs(ref).get(ref) == oid
        except (OSError, PublishError, subprocess.SubprocessError):
            return False

    def gh(self, *args, data=None, before=None):
        return _run(["gh", "release", *args, "--repo", self.gh_repo], self.scratch, self.env,
                    data=data, before=before)

    def release_exists(self, tag):
        result = self.gh("view", tag, "--json", "tagName")
        if result.returncode == 0:
            if json.loads(result.stdout).get("tagName") == tag:
                return True
        elif result.returncode == 1 and result.stderr.strip() == b"release not found":
            return False
        raise PublishError(RELEASE_UNCONFIRMED)


def _accepted(ws):
    rows = unit.load_units(safe_output(ws, unit.LOG))
    return [row for row in reversed(rows.values()) if row.get("result") == "accepted"]


def _verify_receipts(ws, accepted, needed):
    # Several units may own the same file. A valid proof of each outgoing version suffices.
    missing = {}
    for row in accepted:
        if not needed:
            return
        names = [name for name in needed if receipt.owns(name, row["owned"])]
        if not names or not row.get("receipt"):
            continue
        try:
            path = receipt.receipt_path(ws, row["id"])
            proof = receipt.read_receipt(path, row["id"])
            if (row["receipt"] != path.relative_to(ws).as_posix() or proof["base"] != row["base"]
                    or proof["owned"] != row["owned"] or proof["verdict"] != "proven"):
                raise ValueError
        except (OSError, ValueError):
            for name in names:
                missing.setdefault(name, row)
            continue
        for name in names:
            if name in proof["fingerprints"]:
                digest = proof["fingerprints"][name]
                needed[name] = [choices for choices in needed[name] if digest not in choices]
                if not needed[name]:
                    del needed[name]
    for name in needed:
        if name in missing:
            row = missing[name]
            args = [sys.executable, "-I", "-B", receipt.__file__, "run", "--unit", row["id"], "--base", row["base"],
                    "--owned", *row["owned"], "--check", "<your check>"]
            command = subprocess.list2cmdline(args) if os.name == "nt" else shlex.join(args)
            word = _message(ws, "The receipt for {0} is missing or invalid. Run your check again.")
            raise PublishError(word.format(row["id"]) + "\n" + command)
    if needed:
        raise PublishError(UNACCEPTED)


def _secret(text):
    if match := KEY_FORMAT.search(text):
        return match["url_password"] or match[0]
    for match in SECRET_LITERAL.finditer(text):
        value = match[1] or match[2]
        if re.search(r"[A-Za-z]", value) and re.search(r"[0-9]", value) and not PLACEHOLDER.match(value):
            return value
    return None


def _scan(data, name):
    texts = [data.decode("utf-8", "replace")]
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        texts.append(data.decode("utf-16", "replace"))
    for text in texts:
        if found := _secret(text):
            label = name.replace(found, "[REDACTED]")
            label = "[REDACTED]" if _secret(label) else label
            raise PublishError(f"{SECRET} {label!r}")


def _check_history(repo, previous, accepted, granted_head):
    if previous:
        result = _run(["git", "merge-base", "--is-ancestor", previous, repo.head], repo.scratch, repo.env)
        if result.returncode:
            raise PublishError("Update this branch from its remote before pushing.")
    published = set(repo.refs("refs/heads/*", "refs/tags/*").values())
    if previous:
        published.add(previous)
    raw = repo.git("cat-file", "--batch-check", data="".join(oid + "\n" for oid in published).encode("ascii"))
    missing = [line.split()[0].decode("ascii") for line in raw.splitlines() if line.endswith(b" missing")]
    if missing:
        # Read unfetched tips in isolation so their published ancestors can be excluded.
        repo.git("fetch", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head", "--", repo.address, *missing)
    revisions = "\n".join([repo.head, *("^" + oid for oid in published)]).encode("ascii") + b"\n"
    commits = repo.git("rev-list", "--stdin", data=revisions).splitlines()
    needs_proof = set(repo.git("rev-list", "--ignore-missing", *(["^" + granted_head] if granted_head else []), "--stdin",
                               data=revisions).splitlines())
    seen = {}
    needed = defaultdict(list)
    for commit_oid in commits:
        commit = commit_oid.decode("ascii")
        require_proof = commit_oid in needs_proof
        _scan(repo.git("cat-file", "commit", commit), f"commit {commit}")
        data = repo.git("diff-tree", "-c", "--root", "-r", "--no-commit-id", "--no-renames",
                        "--no-abbrev", "--raw", "-z", commit, "--")
        fields = iter(data.split(b"\0")[:-1])
        for info, path in zip(fields, fields):
            name = os.fsdecode(path)
            repo.outgoing.add(name)
            # Combined records have one leading colon and old mode per parent.
            meta = info.lstrip(b":")
            parts = meta.split()
            modes = parts[:len(info) - len(meta) + 1]
            mode, oid = modes[-1], parts[-2]
            if require_proof and b"160000" in modes:
                raise PublishError(UNACCEPTED)
            digests = {None}
            if mode != b"000000":
                _scan(path, name)
                if _secret_path(name):
                    raise PublishError(f"{SECRET} {name!r}")
            if mode not in {b"000000", b"160000"}:
                key = (mode, oid)
                if key not in seen:
                    if int(repo.git("cat-file", "-s", oid.decode("ascii"))) > 16 * 1024 * 1024:
                        raise PublishError("A committed file is too large to check for secrets.")
                    blob = repo.git("cat-file", "blob", oid.decode("ascii"))
                    _scan(blob, name)
                    seen[key] = {hashlib.sha256((b"link\0" if mode == b"120000" else b"") + blob).hexdigest()}
                    if mode != b"120000" and b"\r" not in blob and b"\0" not in blob and b"\n" in blob:
                        seen[key].add(hashlib.sha256(blob.replace(b"\n", b"\r\n")).hexdigest())
                digests = seen[key]
            if require_proof:
                needed[name].append(digests)
    _verify_receipts(repo.ws, accepted, needed)


@contextmanager
def _publishing(ws, what, approved):
    """Publish what the user approved, given as preview() described it, or what full access allows."""
    grant = None if approved else relay_state.grants(ws)

    def authorize():
        if not approved and (not grant or relay_state.grants(ws) != grant or not relay_state.allowed(ws, grant["branch"])):
            raise PublishError(PUSH_PERMISSION if what == "push" else RELEASE_PERMISSION)

    authorize()
    folder = relay_state.folder(ws)
    path = safe_output(folder, "publish.json")

    @contextmanager
    def launch():
        with state_lock(safe_output(folder, "state.json")):
            authorize()
            yield

    with state_lock(path), TemporaryDirectory(prefix="git-", dir=folder) as scratch:
        repo = Repository(ws, _env(ws))
        if approved and [repo.branch, repo.head, repo.destination] != approved[:3]:
            raise PublishError(CHANGED)
        if grant and repo.branch != grant["branch"]:
            raise PublishError("Switch to the branch authorized for pushing.")
        if grant and (repo.address, repo.destination) != (grant["remote"], grant["destination"]):
            raise PublishError(REMOTE_CHANGED)
        repo.prepare(Path(scratch))
        journal = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

        def save():
            write_file(path, journal)

        yield repo, journal.setdefault("tags", {}), save, launch, approved[1] if approved else grant["head"]


def _finished(repo, accepted):
    repo.recheck()
    owned = [root for row in accepted for root in row["owned"]]
    if any(receipt.owns(name, owned) for name in repo.dirty()):
        raise PublishError("A file from an accepted unit has uncommitted changes.")


def preview(ws, what):
    """Check that this can work before the user is asked. Return what the user should see and what must stay the same."""
    ws = Path(ws).resolve(strict=True)
    try:
        with TemporaryDirectory(prefix="git-", dir=relay_state.folder(ws)) as scratch:
            repo = Repository(ws, _env(ws))
            repo.prepare(Path(scratch))
            facts = {"target": (repo.gh_repo or repo.address).removeprefix("github.com/"), "branch": repo.branch,
                     "github": (repo.gh_repo or "").startswith("github.com/")}
            previous = repo.refs(repo.ref).get(repo.ref)
            if what == "release":
                if not repo.gh_repo:
                    raise PublishError("The branch must point to a GitHub repository to create a release.")
                if previous != repo.head:
                    raise PublishError(UNPUSHED)
                _release_clean(repo)
            else:
                if previous == repo.head:
                    raise PublishError("The branch is already pushed.")
                accepted = _accepted(ws)
                _check_history(repo, previous, accepted, repo.head)
                _finished(repo, accepted)
                try:
                    _check_history(repo, previous, accepted, None)
                    facts["checked"] = True
                except PublishError:
                    facts["checked"] = False  # The user may still allow it, but must know it.
                if previous:
                    rows = [line.split(b"\t")[:2] for line in repo.git(
                        "diff", "--no-ext-diff", "--no-textconv", "--numstat", previous, repo.head).splitlines()]
                    facts.update(commits=int(repo.git("rev-list", "--count", previous + ".." + repo.head)), count=len(rows),
                                 lines=[sum(int(row[i]) for row in rows if row[i].isdigit()) for i in (0, 1)])
            return facts, [repo.branch, repo.head, repo.destination, previous]
    except (OSError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        raise PublishError(CHECK_FAILED) from exc


def push(ws, approved=None):
    """Push the checked object to the branch that the user allowed."""
    ws = Path(ws)
    try:
        ws = ws.resolve(strict=True)
        with _publishing(ws, "push", approved) as (repo, _, _, authorize, head):
            previous = repo.refs(repo.ref).get(repo.ref)
            if previous == repo.head:
                return True, "The branch is already pushed."
            if approved and previous != approved[3]:
                raise PublishError(CHANGED)
            accepted = _accepted(ws)
            _check_history(repo, previous, accepted, head)
            _finished(repo, accepted)
            if not repo.send(repo.ref, repo.head, previous, authorize):
                raise PublishError(PUSH_UNCONFIRMED)
            return True, "The branch was pushed."
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        return False, str(exc) if isinstance(exc, PublishError) else CHECK_FAILED


def _release_clean(repo):
    tree = repo.git("ls-tree", "-rz", "HEAD")
    if repo.dirty() or any(line.startswith(b"160000 ") for line in tree.split(b"\0")):
        raise PublishError("Commit or remove all pending changes before releasing.")
    repo.recheck()


def _tag_object(repo, tag, attempt):
    # A unique annotated tag distinguishes this operation from someone else's tag at the same commit.
    data = (f"object {attempt['head']}\ntype commit\ntag {tag}\n"
            "tagger Quebee Relay <relay@localhost> 0 +0000\n\n"
            f"Release {tag}\n\n{attempt['nonce']}\n").encode("ascii")
    return repo.git("mktag", data=data).strip().decode("ascii")


def release(ws, version, notes, approved=None):
    """Create a new tag and GitHub release for the already-pushed branch tip."""
    ws = Path(ws)
    try:
        if not isinstance(version, str) or not VERSION.fullmatch(version) or not isinstance(notes, str):
            raise PublishError("Use a version such as 1.2.3 and provide release notes as text.")
        ws = ws.resolve(strict=True)
        tag = "v" + version.removeprefix("v")
        ref = "refs/tags/" + tag
        with _publishing(ws, "release", approved) as (repo, tags, save, authorize, _):
            if not repo.gh_repo:
                raise PublishError("The branch must point to a GitHub repository to create a release.")
            refs = repo.refs(repo.ref, ref)
            remote_tag = refs.get(ref)
            key = f"{repo.destination}:{tag}"
            attempt = tags.get(key)
            if attempt and attempt["head"] != repo.head:
                raise PublishError(VERSION_EXISTS)
            oid = _tag_object(repo, tag, attempt) if attempt else None
            if remote_tag and remote_tag != oid:
                raise PublishError(TAG_EXISTS)
            exists = repo.release_exists(tag)
            if exists:
                if not remote_tag:
                    raise PublishError(TAG_EXISTS)
                return True, "The release already exists."
            if not remote_tag and repo.source("show-ref", "--verify", "--hash", ref, codes=(0, 128)).strip():
                raise PublishError(TAG_EXISTS)
            if refs.get(repo.ref) != repo.head:
                raise PublishError(UNPUSHED)
            _scan(notes.encode("utf-8"), "release notes")
            _release_clean(repo)
            if not remote_tag:
                if attempt is None:
                    attempt = tags[key] = {"head": repo.head, "nonce": uuid4().hex}
                    oid = _tag_object(repo, tag, attempt)
                    save()
                if repo.refs(repo.ref, ref) != {repo.ref: repo.head}:
                    raise PublishError(RELEASE_UNCONFIRMED)
                if not repo.send(ref, oid, None, authorize):
                    raise PublishError(RELEASE_UNCONFIRMED)
            if repo.refs(repo.ref, ref) != {repo.ref: repo.head, ref: oid}:
                raise PublishError(RELEASE_UNCONFIRMED)
            _release_clean(repo)
            try:
                result = repo.gh("create", tag, "--verify-tag", "--target", repo.head, "--title", tag, "--notes-file", "-",
                                 data=notes.encode("utf-8"), before=authorize)
                if result.returncode == 0 and repo.refs(ref).get(ref) == oid:
                    return True, "The release was created."
            except subprocess.TimeoutExpired:
                pass
            if repo.release_exists(tag) and repo.refs(ref).get(ref) == oid:
                return True, "The release was created."
            raise PublishError(RELEASE_UNCONFIRMED)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        return False, str(exc) if isinstance(exc, PublishError) else CHECK_FAILED
