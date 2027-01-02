"""Common credential names and text patterns. Keep this module usable by the isolated memory reader."""

import re


SECRET_OPTION = r"--[\w-]*(?:token|password|passwd|secret|api[_-]?key|private[_-]?key)"
# "Basic" is also an ordinary word. Alone it counts only before Base64: long text with digits or mixed case,
# or a name in ASCII and a colon. A colon has its own characters at each of the three places in a group.
_GROUP = "[A-Za-f][A-HQ-Xg-nw-z0-3][ABEFIJMNQRUVYZcdghklopstwx014589][A-Za-z0-9+/]"
_COLON = f"(?:[A-Za-f][DTjz][opqr]|[A-Za-f][A-HQ-Xg-nw-z0-3][AEIMQUYcgkosw048]6|{_GROUP}O[g-v])"
BASIC = (rf"\bbasic(?=\s+[\"']?(?:(?=[a-z0-9+/]{{6}})(?-i:(?:{_GROUP})*{_COLON})"
         r"|(?=\S*(?:[0-9=+]|(?-i:[a-z][A-Z])))[a-z0-9+/]{12,}={0,2}(?![\w~-]|\.\w)))")
SECRET = re.compile(
    rf"""(?ix)
    (?:\b[\w-]*(?:token|password|passwd|secret|api[_-]?key|access[_-]?key(?:[_-]?id)?|private[_-]?key|pwd)
       ["'\s*_`]*[:=][\s*_`]*|(?:\bbearer|\bauthorization["'\s*_`]*[:=]["'\s*_`]*basic|{SECRET_OPTION}|{BASIC})\s+)
    (?:"[^"\n]*"|'[^'\n]*'|[^\s,;"']+)
    |\b(?:sk-|gsk_|hf_|sk_(?:live|test)_|ya29\.|gh[pousr]_|github_pat_|xox[baprs]-|AKIA|ASIA|AIza)[\w.-]{{8,}}
    |\beyJ[\w-]{{6,}}\.[\w-]+\.[\w-]{{8,}}
    |://[^/\s:@]*:[^/\s@]+@
    |-----BEGIN[ ][\w ]*PRIVATE[ ]KEY(?:[ ]BLOCK)?-----[\s\S]*?(?:-----END[ ][\w ]*PRIVATE[ ]KEY(?:[ ]BLOCK)?-----|\Z)
    """
)


def redact(text):
    return SECRET.sub("[REDACTED]", text)


def key_file(base):
    if base.endswith((".pem", ".key", ".p12", ".pfx")):
        return "private key or certificate"
    if base in (".netrc", ".git-credentials", ".npmrc", ".pypirc"):
        return base
    if base.startswith("service-account") and base.endswith(".json"):
        return "service-account*.json"
    return None


def secret_path(name):
    parts = name.lower().replace("\\", "/").split("/")
    base = parts[-1]
    return (bool({"secrets", ".ssh", ".aws"} & set(parts))
            or (base == ".env" or base.startswith(".env.")) and not base.endswith((".example", ".sample", ".template"))
            or bool(key_file(base)))
