"""Action rules for one unwrapped shell command or client tool call."""

import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat


_COMMANDS = {
    "publish": (
        "npm publish", "pnpm publish", "yarn publish", "twine upload", "cargo publish", "gem push",
        "docker push", "gh release create", "gh release edit", "gh release delete",
    ),
    "merge": ("gh pr merge",),
    "deploy": (
        "terraform apply", "terraform destroy", "kubectl apply", "kubectl delete", "helm install",
        "helm upgrade", "helm uninstall", "fly deploy", "firebase deploy", "wrangler deploy",
        "pulumi up", "pulumi destroy", "railway up",
    ),
    "live-db": ("supabase db push", "prisma migrate deploy"),
    "delete": ("git stash drop", "git stash clear", "docker volume rm", "shred", "unlink",
               "aws s3 rb", "gh repo delete"),
    "message": ("mail", "sendmail", "gh issue comment", "gh issue create", "gh pr comment", "gh pr create"),
    "spend": ("gh codespace create",),
}
_PREFIXES = {tuple(cmd.split()): (kind, cmd) for kind, commands in _COMMANDS.items() for cmd in commands}
_GLOBAL_VALUES = {
    "-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "-R", "--repo",
    "--context", "--kube-context", "--kubeconfig", "-n", "--project", "--profile",
    "--prefix", "--registry", "--workspace", "-w", "--config", "--cwd", "--host", "--region",
}
_SHORT_VALUES = {"curl": "AbcCdDeEFHhKmoPQrtTuUwXxyYz", "wget": "aABDeiIlOoPQRtTUwX"}
_REQUEST_DATA = {
    "data", "data-raw", "data-binary", "data-ascii", "data-urlencode", "json", "form", "form-string",
    "upload-file", "post-data", "post-file", "body-data", "body-file",
}
_REQUEST_VALUES = _REQUEST_DATA | set("""
    request method url
    abstract-unix-socket alt-svc aws-sigv4 cacert capath cert cert-type ciphers config connect-timeout
    connect-to continue-at cookie cookie-jar create-file-mode crlfile curves delegation dns-interface
    dns-ipv4-addr dns-ipv6-addr dns-servers doh-url dump-header ech egd-file engine etag-compare etag-save
    expect100-timeout ftp-account ftp-alternative-to-user ftp-method ftp-port ftp-ssl-ccc-mode
    happy-eyeballs-timeout-ms haproxy-clientip header hostpubmd5 hostpubsha256 hsts interface ip-tos
    ipfs-gateway keepalive-cnt keepalive-time key key-type knownhosts krb libcurl limit-rate local-port
    login-options mail-auth mail-from mail-rcpt max-filesize max-redirs max-time netrc-file noproxy
    oauth2-bearer output output-dir parallel-max parallel-max-host pass pinnedpubkey preproxy proto
    proto-default proto-redir proxy proxy-cacert proxy-capath proxy-cert proxy-cert-type proxy-ciphers
    proxy-crlfile proxy-header proxy-key proxy-key-type proxy-pass proxy-pinnedpubkey proxy-service-name
    proxy-tls13-ciphers proxy-tlsauthtype proxy-tlspassword proxy-tlsuser proxy-user proxy1.0 pubkey
    quote random-file range rate referer request-target resolve retry retry-delay retry-max-time
    sasl-authzid service-name sigalgs socks4 socks4a socks5 socks5-gssapi-service socks5-hostname
    speed-limit speed-time ssl-sessions stderr telnet-option tftp-blksize time-cond tls-max tls13-ciphers
    tlsauthtype tlspassword tlsuser trace trace-ascii trace-config unix-socket upload-flags url-query
    user user-agent variable vlan-priority write-out
    accept accept-regex append-output base bind-address bind-dns-address ca-certificate ca-directory
    certificate certificate-type compression cut-dirs directory-prefix dns-timeout domains exclude-directories
    exclude-domains execute ftp-password ftp-user hsts-file http-password http-user ignore-tags include-directories
    input-file level load-cookies local-encoding max-redirect output-document output-file password prefer-family
    private-key private-key-type progress proxy-password quota read-timeout regex-type reject reject-regex
    remote-encoding restrict-file-names retry-on-http-error save-cookies secure-protocol timeout tries wait waitretry
""".split())
_OUTPUT_DIRS = {
    "build", "dist", "target", "cache", ".cache", "__pycache__", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", "tmp", "temp", "node_modules", "out", "coverage", ".next", ".turbo", ".venv", "venv",
}
_SQL_DATA = re.compile(r"""--[^\n]*|/\*.*?\*/|'(?:''|[^'])*'|"(?:""|[^"])*"|`[^`]*`""", re.S)
_CODE_STRINGS = re.compile(r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')""")

_NODE_FS = re.compile(r"""\brequire\(\s*["'](?:node:)?fs(?:/promises)?["']\s*\)""")


_INLINE_ACTIONS = {
    "mongo": (("--eval",), r"(?:dropDatabase|drop)", "live-db", "drop"),
    "python": (("-c",), r"(?:shutil\s*\.\s*rmtree|os\s*\.\s*(?:remove|unlink)|Path\s*\([^)]*\)\s*\.\s*unlink)",
               "delete", "file removal"),
    "node": (("-e", "--eval"), r"fs\s*\.\s*(?:promises\s*\.\s*)?(?:rm|unlink)\w*", "delete", "file removal"),
}
_INLINE_ACTIONS.update(mongosh=_INLINE_ACTIONS["mongo"], python3=_INLINE_ACTIONS["python"])


def _sql_action(args):
    rest = iter(args)
    for arg in rest:
        if arg in ("-f", "--file", "-U", "--username", "-h", "--host", "-d", "--dbname"):
            next(rest, "")
            continue
        sql = _SQL_DATA.sub(" ", re.sub(r"^(?:-[ce]|--(?:command|execute)=)", "", arg))
        for statement in sql.upper().split(";"):
            # A filter in a subquery does not limit the outer write.
            words = []
            depth = 0
            for word in re.findall(r"[A-Z_]\w*|[()]", statement):
                if word == "(":
                    depth += 1
                elif word == ")":
                    depth -= 1
                elif depth == 0:
                    words.append(word)
            verb = words[0] if words else ""
            if verb == "WITH":
                verb = next((w for w in words if w in ("SELECT", "INSERT", "DELETE", "UPDATE")), "")
            if verb in ("DROP", "TRUNCATE", "ALTER", "GRANT", "REVOKE"):
                return verb
            if verb in ("DELETE", "UPDATE") and "WHERE" not in words:
                return verb + " without WHERE"
    return None


def _remote(url):
    from ipaddress import ip_address
    from urllib.parse import urlsplit

    try:
        host = urlsplit(url if "://" in url else "//" + url).hostname
    except ValueError:
        return False
    if not host or host.rstrip(".") == "localhost" or host.rstrip(".").endswith(".localhost"):
        return False
    try:
        address = ip_address(host)
    except ValueError:
        return True
    return not (address.is_loopback or address.is_unspecified)


def _writes_remote(program, args):
    method = ""
    data = False
    urls = []
    rest = iter(args)
    for arg in rest:
        if arg == "--":
            urls.extend(rest)
            break
        if arg.startswith("--"):
            key, sep, value = arg[2:].partition("=")
            if not sep and key in _REQUEST_VALUES:
                value = next(rest, "")
        elif arg.startswith("-"):
            # The first short option taking a value ends the cluster.
            for i, flag in enumerate(arg[1:], 2):
                if flag in _SHORT_VALUES[program]:
                    key, value = flag, arg[i:] or next(rest, "")
                    break
                if program == "curl" and flag in "GI":
                    method = method or "GET"
            else:
                continue
        else:
            urls.append(arg)
            continue
        if key in ("request", "method") or (program == "curl" and key == "X"):
            method = value
        elif key == "url":
            urls.append(value)
        elif key in _REQUEST_DATA or (program == "curl" and key in ("d", "F", "T")):
            data = True
        elif program == "curl" and key in ("get", "head"):
            method = method or "GET"
    writes = method.upper() in ("POST", "PUT", "PATCH", "DELETE") if method else data
    return writes and any(_remote(url) for url in urls)


def _output_dir(workspace, arg, *, nested=False):
    path = Path(arg)
    names = path.parts if nested else (path.name,)
    if (_OUTPUT_DIRS.isdisjoint(names) or PureWindowsPath(arg).anchor or ".." in path.parts
            or arg.startswith("~") or any(c in arg for c in "*?[]{}$%`()\\\0")):
        return False
    folder = Path(workspace)
    try:
        for part in path.parts:
            folder /= part
            if not stat.S_ISDIR(folder.lstat().st_mode):
                return False
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return True


def _file_removal(workspace, directory, arg):
    if workspace is None:
        return True
    path = Path(directory) / arg
    target = Path(workspace) / path
    try:
        if stat.S_ISDIR(target.lstat().st_mode):
            return False
        if path.is_absolute():
            import tempfile

            parent = path.parent.resolve()
            temps = (tempfile.gettempdir(), "/tmp", "/var/tmp")
            if any(parent.is_relative_to(Path(tmp).resolve()) for tmp in temps):
                return False
            root = Path(workspace).absolute()
            if not path.is_relative_to(root):
                return True
            path = path.relative_to(root)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except (OSError, RuntimeError, ValueError) as err:
        # Windows rejects names such as *.txt, so no such file exists.
        return getattr(err, "winerror", None) != 123
    return not _output_dir(workspace, path.parent.as_posix(), nested=True)


def _empties_file(workspace, directory, target):
    folder = Path(workspace) / directory
    if not (folder / target).is_file():
        return False
    import subprocess

    try:
        result = subprocess.run(["git", "--literal-pathspecs", "ls-files", "--error-unmatch", "--", target],
                                cwd=folder, capture_output=True, timeout=1,
                                env={**os.environ, "GIT_ALLOW_PROTOCOL": ""})
        if result.returncode in (0, 1):
            return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        pass
    return _file_removal(workspace, directory, target)


def _expand(workspace, directory, arg):
    """The argument as written, plus the files that a shell would put in its place."""
    arg = os.path.expanduser(arg)
    yield arg
    if workspace is not None and any(c in arg for c in "*?["):
        from glob import escape, iglob

        base = os.path.join(os.path.abspath(workspace), directory)
        for name in iglob(os.path.join(escape(base), arg)):
            yield name if os.path.isabs(arg) else os.path.relpath(name, base)


def _checkout_paths(options, workspace, directory):
    if any(a.split("=", 1)[0] == "--pathspec-from-file" for a in options):
        return True
    if any(a.startswith("--orphan") or re.match(r"^-[^-]*b", a) for a in options):
        return False
    names = [arg for prev, arg in zip(options, options[1:])
             if prev != "--conflict" and (arg == "-" or not arg.startswith("-"))]
    if len(names) > 1 or any(name == "." or name.startswith(":") or any(c in name for c in "*?[")
                             for name in names):
        return True
    if not names or workspace is None:
        return False
    root = Path(workspace) / directory
    # Only one bare name can also be a branch. Git prefers the revision in that case.
    name = names[0]
    if not os.path.lexists(root / name):
        return False
    if name.startswith(("/", "./", "../")) or name.endswith(("/", ".")):
        return True
    import subprocess

    try:
        return subprocess.run(["git", "rev-parse", "--verify", "--quiet", "--end-of-options", name],
                              cwd=root, capture_output=True, timeout=1,
                              env={**os.environ, "GIT_ALLOW_PROTOCOL": ""}).returncode != 0
    except (OSError, subprocess.TimeoutExpired):
        return True


def _deletion(program, args, workspace, directory, xargs):
    if program == "find":
        if "-delete" in args:
            return "find -delete"
        for flag, command in zip(args, args[1:]):
            if flag in ("-exec", "-execdir") and Path(command).name == "rm":
                return "find " + flag + " rm"
    if program == "dd" and any(a.startswith("of=") and a[3:] for a in args):
        return "dd of="
    end = args.index("--") if "--" in args else len(args)
    options = args[:end]
    if program == "truncate":
        for i, arg in enumerate(options):
            if arg in ("-s", "--size") and i + 1 < end:
                arg = "-s" + args[i + 1]
            if re.fullmatch(r"(?:-s|--size=)0+", arg):
                return "truncate to zero"
    if program == "git" and args[:1] == ("clean",):
        options = list(_options(options[1:], ("-e", "--exclude")))
        options = [a if a.startswith("--") else a.partition("e")[0] for a in options]
    flags = set("".join(a[1:] for a in options if a.startswith("-") and not a.startswith("--")))
    if program == "rm":
        if xargs:
            return "xargs rm"
        paths = [a for a in options if a == "-" or not a.startswith("-")]
        paths.extend(args[end + 1:])
        if "--recursive" in options or flags.intersection("rR"):
            if workspace is None or not paths or not all(
                    _output_dir(Path(workspace) / directory, arg) for arg in paths):
                return "recursive removal"
        elif any(_file_removal(workspace, directory, name) for arg in paths
                 for name in _expand(workspace, directory, arg)):
            return "file removal"
    if program == "docker":
        if args[:2] == ("system", "prune") and "--volumes" in options:
            return "docker system prune --volumes"
        if args[:2] == ("compose", "down") and ("-v" in options or "--volumes" in options):
            return "docker compose down --volumes"
    if program == "git" and args:
        if args[0] == "restore":
            staged = "--staged" in options or "S" in flags
            if not staged or "--worktree" in options or "W" in flags:
                return "git restore"
        if args[0] in ("checkout", "switch"):
            if any(a.split("=", 1)[0] in ("--force", "--discard-changes", "--force-create")
                   or re.match(r"^-[^-bcBC]*[fBC]", a)
                   for a in options):
                return "forced git " + args[0]
            if args[0] == "checkout" and (args[end + 1:] or
                                          end == len(args) and _checkout_paths(options, workspace, directory)):
                return "git checkout paths"
        if args[0] == "clean" and "n" not in flags and ("f" in flags or "--force" in options):
            return "git clean -f"
        if args[0] == "reset" and "--hard" in options:
            return "git reset --hard"
        if args[0] == "branch":
            delete = "d" in flags or "--delete" in options
            force = "f" in flags or "--force" in options
            if "D" in flags or (delete and force):
                return "git branch -D"
    return None


def _skip_options(args, values):
    idx = 0
    while idx < len(args) and args[idx].startswith("-"):
        if args[idx] == "--":
            return args[idx + 1:]
        idx += 2 if args[idx] in values else 1
    return args[idx:]


def _command_args(program, args):
    if program in ("rm", "find", "curl", "wget", "psql", "mysql", "sqlite3"):
        return args
    return _skip_options(args, _GLOBAL_VALUES)


def _options(args, values):
    """Skip operands, option values and everything after the option terminator."""
    rest = iter(args)
    for arg in rest:
        if arg == "--":
            break
        if arg.startswith("-"):
            yield arg
            if arg in values:
                next(rest, None)


def push_preview(args):
    return any(flag in ("-n", "--dry-run", "--help") for flag in _options(
        args, ("-o", "--push-option", "--receive-pack", "--exec", "--repo")))


def _preview(program, args, original):
    # Only options of a known command can signal a preview. In particular, exec passes its
    # arguments to another program, and git clean is checked for its own -n in _deletion.
    if not (program in ("shred", "gh", "twine", "helm")
            or program in ("npm", "pnpm", "yarn", "cargo") and args[:1] == ("publish",)
            or program == "git" and args and args[0] != "clean"
            or program == "kubectl" and args and args[0] in ("apply", "delete")
            or program == "docker" and (args[:1] in (("push",), ("volume",), ("system",))
                                        or args[:2] == ("compose", "down"))):
        return False
    flags = set(_options(original, _GLOBAL_VALUES | {"-f", "--file", "--tag", "--set", "--values", "--namespace",
                                                    "--body", "--title", "-b", "-t", "--message", "-m"}))
    if "--help" in flags:
        return True
    if program == "kubectl":
        return bool(flags & {"--dry-run=client", "--dry-run=server"})
    if program == "helm":
        return bool(flags & {"--dry-run", "--dry-run=client", "--dry-run=server"})
    if program == "docker":
        return args[:2] == ("compose", "down") and "--dry-run" in flags
    return program in ("npm", "pnpm", "yarn", "cargo") and bool(flags & {"--dry-run", "--dry-run=true"})


def _split_script(text):
    """Split a short script into commands. The local parser of the hook does more, this is one level."""
    import shlex

    lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    commands = [[]]
    try:
        for word in lexer:
            if word and not word.strip(";&|()"):
                commands.append([])
            else:
                commands[-1].append(word)
    except ValueError:
        return []
    return [words for words in commands if words]


def _remote_commands(program, args):
    if program == "awk":
        return [words for arg in args for script in re.findall(r'\bsystem\s*\(\s*"([^"]+)"', arg)
                for words in _split_script(script)]
    if program == "ssh":
        return _split_script(" ".join(_skip_options(
            args, ("-p", "-i", "-l", "-o", "-J", "-F", "-L", "-R", "-D", "-W"))[1:]))
    if program == "docker" and args[:1] == ("compose",):
        args = args[1:]
    if args[:1] != ("exec",):
        return []
    if program == "kubectl" and "--" in args:
        words = args[args.index("--") + 1:]
    else:
        values = ("-e", "--env", "--env-file", "-u", "--user", "-w", "--workdir", "--index",
                  "-c", "--container", "-n", "--namespace", "--context")
        words = _skip_options(args[1:], values)[1:]
    if words and Path(words[0]).name in ("sh", "bash", "ash", "dash", "zsh"):
        for flag, script in zip(words[1:], words[2:]):
            if re.fullmatch(r"-[a-z]*c", flag):
                return _split_script(script)
    return [words] if words else []


def _inline_code(args, flags):
    rest = iter(args)
    for arg in rest:
        if arg == "--":
            break
        flag, sep, code = arg.partition("=")
        if flag in flags:
            code = _NODE_FS.sub("fs", code if sep else next(rest, ""))
            yield _CODE_STRINGS.sub(" ", code)


_RUNNERS = {"npx": (), "bunx": (), "uvx": (), "pnpm": ("exec", "dlx"), "yarn": ("dlx",),
            "poetry": ("run",), "uv": ("run",)}


def _package_command(program, args):
    if program in _RUNNERS:
        commands = _RUNNERS[program]
        words = args
        if commands:
            words = _skip_options(words, _GLOBAL_VALUES | {"--filter", "--directory"})
            if not words or words[0] not in commands:
                return program, args
            words = words[1:]
        words = _skip_options(words, {"-p", "--package", "--with", "--from", "--python", "--project"})
        if words:
            name = PureWindowsPath(words[0]).name.lower()
            return re.sub(r"\.(exe|cmd|bat)$", "", name.split("@", 1)[0]), words[1:]
    return program, args


def classify(program, args, **context):
    """Return (class, reason) pairs for the hook's cmd.prog and cmd.args."""
    return _classify(*_package_command(program, tuple(args)), **context)


def _classify(program, args, *, workspace=".", directory="", xargs=False, stdin=(), redirs=()):
    if program in ("", ":") and workspace is not None and any(
            op in (">", ">|", "&>") and _empties_file(workspace, directory, target) for op, target in redirs):
        return [("delete", "empty file")]
    script, script_args = program, args
    if program in ("python", "python3"):
        words = _skip_options(args, ("-W", "-X"))
        if words:
            script, script_args = PureWindowsPath(words[0]).name, words[1:]
    if script.lower() == "connect_ai.py" and "allow" in script_args and {"checks", "workers"}.intersection(script_args):
        return [("review-off", "allow a project setting for checks or workers")]
    if script in ("uos", "uos.py", "unit.py"):
        command = "review-mode" if script == "unit.py" else "review"
        words = _skip_options(script_args, ("--workspace", "--lang"))
        if script == "unit.py" and "finish" in script_args and any(
                arg.startswith("--rev") and "--review-waived".startswith(arg.partition("=")[0]) for arg in script_args):
            return [("review-off", "waive independent review")]
        if words[:1] == (command,) and _skip_options(words[1:], ("--workspace",))[:1] == ("off",):
            return [("review-off", "turn off independent review")]
    options = args[:args.index("--")] if "--" in args else args
    if program in ("curl", "wget"):
        return [("message", program + " remote write")] if _writes_remote(program, args) else []
    if program in ("psql", "mysql", "sqlite3"):
        action = _sql_action(args) or _sql_action(stdin)
        return [("live-db", action)] if action else []
    if program == "redis-cli":
        command = _skip_options(args, ("-h", "-p", "-n", "-s", "-a", "-u", "--user", "--pass"))
        if command and command[0].upper() in ("FLUSHALL", "FLUSHDB"):
            return [("live-db", command[0].upper())]
    if program in _INLINE_ACTIONS:
        flags, pattern, kind, reason = _INLINE_ACTIONS[program]
        for code in _inline_code(args, flags):
            if re.search(r"\b" + pattern + r"\s*\(", code):
                return [(kind, program + " " + reason)]
    original = args
    if program not in ("ssh", "dd", "truncate"):
        args = _command_args(program, args)
    if program == "docker" and args[:1] == ("compose",):
        values = ("-f", "--file", "-p", "--project-name", "--profile", "--project-directory", "--env-file")
        args = ("compose", *_skip_options(args[1:], values))
    if _preview(program, args, original):
        return []
    # Unwrap once. A remote path has no local workspace or cleanup exemptions.
    if workspace is not None and program in ("ssh", "docker", "kubectl", "awk"):
        remote = _remote_commands(program, args)
        if remote:
            hits = (classify(Path(words[0]).name, words[1:], workspace=None, stdin=stdin) for words in remote)
            return next((hit for hit in hits if hit), [])
    words = (program, *args)
    if program in ("npm", "pnpm", "yarn", "bun") and args[:1] == ("run",):
        scripts = _skip_options(args[1:], _GLOBAL_VALUES)
        if scripts and scripts[0].startswith(("deploy", "publish", "release")):
            kind = "deploy" if scripts[0].startswith("deploy") else "publish"
            return [(kind, program + " run " + scripts[0])]
    if words[:3] == ("supabase", "db", "reset") and "--linked" in options:
        return [("live-db", "supabase db reset --linked")]
    if words[:3] == ("aws", "s3", "rm") and "--recursive" in options:
        return [("delete", "aws s3 rm --recursive")]
    if program == "heroku" and any(arg.split(":")[-1] == "destroy" for arg in args[:3]):
        return [("delete", "heroku destroy")]
    if program == "gcloud" and "delete" in args:
        return [("delete", "gcloud delete")]
    for size in (3, 2, 1):
        hit = _PREFIXES.get(words[:size])
        if hit:
            return [hit]
    if program == "vercel" and args and args[0] in ("list", "ls", "inspect", "logs", "help"):
        return []
    if "--prod" in options and (program == "vercel" or words[:2] == ("netlify", "deploy")):
        return [("deploy", program + " --prod")]
    if program in ("git", "rm", "find", "docker", "dd", "truncate"):
        action = _deletion(program, args, workspace, directory, xargs)
        if action:
            return [("delete", action)]
    if program in ("stripe", "paypal", "square", "braintree"):
        if any(word in ("get", "list", "show", "retrieve", "search", "help") for word in args[:2]):
            return []
        for word in args[:2]:
            if word in ("create", "charge", "confirm", "capture", "pay", "refund", "transfer", "send"):
                return [("spend", program + " " + word)]
    return []


def classify_tool(tool_name, args):
    """Match the action in the tool name, ignoring server names and message contents."""
    if args and (args.get("dry_run") is True or args.get("dryRun") is True):
        return []
    name = re.split(r"__|[.:/]", tool_name)[-1]
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).lower().replace("-", "_")
    if name.startswith(("delete_", "remove_")):
        return [("delete", name)]
    if name.startswith("publish_") or name in ("create_release", "create_github_release"):
        return [("publish", name)]
    if name in ("merge_pull_request", "merge_pr", "merge_merge_request", "merge_mr"):
        return [("merge", name)]
    if (re.fullmatch(r"(?:send|post)_(?:[a-z]+_)?(?:message|mail|email|sms)", name)
            or re.fullmatch(r"(?:post|create|add)_(?:(?:issue|pr|pull_request)_)?comment", name)):
        return [("message", name)]
    return []


def load_rules(workspace):
    """Read optional project prefixes. Invalid files disable client approvals."""
    return {"workspace": Path(workspace), **_read_rules(workspace)}


def _read_rules(workspace):
    path = Path(workspace) / ".orchestration" / "action-gate.json"
    try:
        if path.parent.is_symlink() or path.is_symlink():
            return {"error": "action-gate.json or its folder is a symlink"}
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError):
        return {"error": "Cannot read action-gate.json as JSON"}
    if not isinstance(raw, dict) or raw.keys() - {"version", "ask", "deny"}:
        return {"error": "Invalid object or unknown key in action-gate.json"}
    if type(raw.get("version")) is not int or raw["version"] != 1:
        return {"error": "Expected version 1 in action-gate.json"}
    rules = {}
    for mode in ("ask", "deny"):
        entries = raw.get(mode, [])
        if not isinstance(entries, list) or not all(isinstance(s, str) and s.split() for s in entries):
            return {"error": f"Invalid {mode} prefixes in action-gate.json"}
        rules[mode] = [tuple(s.split()) for s in entries]
    return rules


def decide(program, args, rules=None, **context):
    """Pass split command arguments or tool input (dict or None), plus rules from load_rules."""
    rules = rules or {}
    tool = args is None or isinstance(args, dict)
    words = (program,) if tool else (program, *args)
    forms = [words]
    if not tool:
        inner, rest = _package_command(program, words[1:])
        if rules.get("deny") or rules.get("ask"):
            forms.extend(((program, *_command_args(program, words[1:])),
                          (inner, *rest), (inner, *_command_args(inner, rest))))
    for mode in ("deny", "ask"):
        for prefix in rules.get(mode, ()):
            if any(form[:len(prefix)] == prefix for form in forms):
                return mode, f"Project {mode} rule for {' '.join(prefix)}"
    hits = classify_tool(program, args) if tool else _classify(inner, rest, workspace=rules.get("workspace", "."), **context)
    allowed = {s.strip() for s in os.environ.get("ORCHESTRATION_ALLOW_ACTIONS", "").split(",")}
    for kind, reason in hits:
        if rules.get("error"):
            return "ask", f"{kind} ({reason}). {rules['error']}"
        if kind == "review-off" or kind not in allowed:
            return "ask", f"{kind} ({reason}) requires approval"
    return "allow", None
