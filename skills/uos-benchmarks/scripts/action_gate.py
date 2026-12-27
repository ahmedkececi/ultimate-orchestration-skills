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
    ),
    "live-db": ("supabase db push", "prisma migrate deploy"),
    "message": ("mail", "sendmail", "gh issue comment", "gh issue create", "gh pr comment", "gh pr create"),
    "spend": ("gh codespace create",),
}
_PREFIXES = {tuple(cmd.split()): (kind, cmd) for kind, commands in _COMMANDS.items() for cmd in commands}
_GLOBAL_VALUES = {
    "-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "-R", "--repo",
    "--context", "--kube-context", "--kubeconfig", "-n", "--project", "--profile",
    "--prefix", "--registry", "--workspace", "-w", "--config", "--cwd", "--host",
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
            if not words:
                continue
            verb = words[0]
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


def _output_dir(workspace, arg):
    path = Path(arg)
    if (path.name not in _OUTPUT_DIRS or PureWindowsPath(arg).anchor or ".." in path.parts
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


def _deletion(program, args, workspace):
    if program == "find" and "-delete" in args:
        return "find -delete"
    end = args.index("--") if "--" in args else len(args)
    options = args[:end]
    flags = set("".join(a[1:] for a in options if a.startswith("-") and not a.startswith("--")))
    if program == "rm" and ("--recursive" in options or flags.intersection("rR")):
        paths = [a for a in options if a == "-" or not a.startswith("-")]
        paths.extend(args[end + 1:])
        if not paths or not all(_output_dir(workspace, arg) for arg in paths):
            return "recursive removal"
    if program == "git" and args:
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


def _command_args(program, args):
    if program in ("rm", "find", "curl", "wget", "psql", "mysql", "sqlite3"):
        return args
    idx = 0
    while idx < len(args) and args[idx].startswith("-"):
        idx += 2 if args[idx] in _GLOBAL_VALUES else 1
    return args[idx:]


def classify(program, args, *, workspace="."):
    """Return (class, reason) pairs for the hook's cmd.prog and cmd.args."""
    args = tuple(args)
    options = args[:args.index("--")] if "--" in args else args
    if any(a in ("--help", "--dry-run", "--dry-run=true", "--dry-run=client", "--dry-run=server")
           for a in options):
        return []
    if program in ("curl", "wget"):
        return [("message", program + " remote write")] if _writes_remote(program, args) else []
    if program in ("psql", "mysql", "sqlite3"):
        action = _sql_action(args)
        return [("live-db", action)] if action else []
    args = _command_args(program, args)
    words = (program, *args)
    for size in (3, 2, 1):
        hit = _PREFIXES.get(words[:size])
        if hit:
            return [hit]
    if program == "vercel" and args and args[0] in ("list", "ls", "inspect", "logs", "help"):
        return []
    if "--prod" in options and (program == "vercel" or words[:2] == ("netlify", "deploy")):
        return [("deploy", program + " --prod")]
    if program in ("git", "rm", "find"):
        action = _deletion(program, args, workspace)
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
    if re.fullmatch(r"(?:send|post)_(?:[a-z]+_)?(?:message|mail|email|sms)", name):
        return [("message", name)]
    if re.fullmatch(r"(?:post|create|add)_(?:(?:issue|pr|pull_request)_)?comment", name):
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


def decide(program, args, rules=None):
    """Pass split command arguments or tool input (dict or None), plus rules from load_rules."""
    rules = rules or {}
    tool = args is None or isinstance(args, dict)
    words = (program,) if tool else (program, *args)
    stripped = (program, *_command_args(program, words[1:])) if rules and not tool else words
    for mode in ("deny", "ask"):
        for prefix in rules.get(mode, ()):
            if words[:len(prefix)] == prefix or stripped[:len(prefix)] == prefix:
                return mode, f"Project {mode} rule for {' '.join(prefix)}"
    hits = classify_tool(program, args) if tool else classify(program, words[1:], workspace=rules.get("workspace", "."))
    allowed = {s.strip() for s in os.environ.get("ORCHESTRATION_ALLOW_ACTIONS", "").split(",")}
    for kind, reason in hits:
        if rules.get("error"):
            return "ask", f"{kind} ({reason}). {rules['error']}"
        if kind not in allowed:
            return "ask", f"{kind} ({reason}) requires approval"
    return "allow", None
