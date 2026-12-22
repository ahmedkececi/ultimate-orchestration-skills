"""Token-safe, zero-dependency JSON path/filter/truncation query helper.

Python 3.9+ stdlib CLI (`python3 -I -B`) for inspecting large JSON files without
flooding agent context windows:
- Traverse dot-separated keys and list indices (`--path a.b.0.c`).
- Traverse literal segments (`--key a --key b.c`) or a JSON Pointer (`--pointer /a/b.c`).
- Filter objects/arrays by an ID field (`--id <val> [--id-field id]`).
- Project selected keys (`--fields a,b`), inspect shape (`--keys`, `--count`), or
  bound list length (`--first N`).
- Guarantee UTF-8 codepoint-safe byte truncation (`--max-bytes N`), with a
  truncation marker when the budget allows it.
"""

import argparse
import json
from pathlib import Path
import re
import sys


INT_RE = re.compile(r"^\d+$")
POINTER_INDEX_RE = re.compile(r"(?:0|[1-9][0-9]*)\Z")
INVALID_POINTER_ESCAPE_RE = re.compile(r"~(?![01])")


class _Object(dict):
    """A JSON object that remembers which member names occurred more than once."""

    duplicates = frozenset()


def _build_object(pairs):
    result = _Object(pairs)
    if len(result) != len(pairs):
        seen = set()
        result.duplicates = frozenset(name for name, _ in pairs if name in seen or seen.add(name))
    return result


class QueryError(Exception):
    """Raised on usage, file, JSON parse, or path-resolution errors (exit 2)."""


class AmbiguousMember(QueryError):
    pass


def _configure_stdio():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _is_container(value):
    return isinstance(value, (dict, list))


def _scalar_to_str(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _parse_float(text):
    """Refuse a number that this program would print as another value."""
    value = float(text)
    mantissa = re.split("[eE]", text)[0]
    if value in (float("inf"), float("-inf")) or (value == 0.0 and re.search("[1-9]", mantissa)):
        raise ValueError(f"the number {text[:40]} is outside the supported range")
    return value


def _refuse_constant(name):
    raise ValueError(f"{name} is not a JSON value")


def load_json_file(file_path):
    path = Path(file_path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError as exc:
        raise QueryError(f"File not found: {file_path}") from exc
    except (OSError, UnicodeError) as exc:
        raise QueryError(f"Could not read file {file_path}: {exc}") from exc
    try:
        return json.loads(
            text, object_pairs_hook=_build_object, parse_float=_parse_float, parse_constant=_refuse_constant)
    except (ValueError, RecursionError) as exc:
        raise QueryError(f"Invalid JSON in {file_path}: {exc}") from exc


def _check_unique(value, name=None):
    """Refuse a member that occurs more than once, or any such member below value when name is None."""
    duplicates = getattr(value, "duplicates", ())
    if name in duplicates or (name is None and duplicates):
        raise AmbiguousMember(f"Ambiguous path: the object has more than one {name or min(duplicates)!r} member.")
    if name is None and _is_container(value):
        for item in value.values() if isinstance(value, dict) else value:
            _check_unique(item)


def _resolve_segments(root, segments, index_pattern=INT_RE):
    current = root
    for segment in segments:
        _check_unique(current, segment)
        if isinstance(current, dict) and segment in current:
            current = current[segment]
        elif isinstance(current, list) and index_pattern.match(segment):
            try:
                current = current[int(segment)]
            except (IndexError, ValueError) as exc:
                raise QueryError(f"Path not found at segment: {segment!r}") from exc
        else:
            raise QueryError(f"Path not found at segment: {segment!r}")
    return current


def resolve_segments(root, segments):
    """Resolve literal object keys and array indices from string segments."""
    return _resolve_segments(root, segments)


def resolve_path(root, dot_path):
    if dot_path is None:
        return root
    if dot_path == "":
        raise QueryError("Path cannot be empty.")
    try:
        return resolve_segments(root, dot_path.split("."))
    except AmbiguousMember:
        raise
    except QueryError as exc:
        raise QueryError(f"Path not found: {dot_path}") from exc


def resolve_pointer(root, pointer):
    """Resolve an RFC 6901 JSON Pointer from its string representation."""
    if pointer == "":
        return root
    if not isinstance(pointer, str) or not pointer.startswith("/"):
        raise QueryError("Invalid JSON Pointer: expected a leading '/' or an empty string.")
    if INVALID_POINTER_ESCAPE_RE.search(pointer):
        raise QueryError("Invalid JSON Pointer: '~' must be followed by '0' or '1'.")
    segments = (segment.replace("~1", "/").replace("~0", "~") for segment in pointer[1:].split("/"))
    return _resolve_segments(root, segments, POINTER_INDEX_RE)


def _validate_path_selectors(path, pointer, segments):
    if sum(selector is not None for selector in (path, pointer, segments)) > 1:
        raise QueryError("Use only one of --path, --pointer, and --key.")


def filter_by_id(target, field_name, wanted):
    if not _is_container(target):
        return []
    for name in getattr(target, "duplicates", ()):
        _check_unique(target, name)
    items = target if isinstance(target, list) else list(target.values())
    matched = []
    for item in items:
        if not isinstance(item, dict) or field_name not in item:
            continue
        _check_unique(item, field_name)
        val = item[field_name]
        if _is_container(val):
            continue
        if _scalar_to_str(val) == wanted:
            matched.append(item)
    return matched


def select_fields(item, fields):
    if not isinstance(item, dict):
        return {}
    for field in fields:
        _check_unique(item, field)
    return {field: item[field] for field in fields if field in item}


def query_value(
    root,
    *,
    path=None,
    segments=None,
    pointer=None,
    id_val=None,
    id_field=None,
    fields=None,
    keys=False,
    count=False,
    first=5,
):
    _validate_path_selectors(path, pointer, segments)
    if pointer is not None:
        target = resolve_pointer(root, pointer)
    elif segments is not None:
        target = resolve_segments(root, segments)
    else:
        target = resolve_path(root, path)
    if id_val is not None:
        target = filter_by_id(target, "id" if id_field is None else id_field, id_val)

    is_list = isinstance(target, list)
    if count:
        if is_list or isinstance(target, dict):
            return len(target)
        return 1

    if keys:
        if is_list:
            first_keys = list(target[0].keys()) if target and isinstance(target[0], dict) else []
            return {"length": len(target), "keys": first_keys}
        if isinstance(target, dict):
            return list(target.keys())
        return []

    result = target[:first] if is_list else target
    if fields is None:
        return result

    field_list = [f.strip() for f in fields.split(",") if f.strip()] if isinstance(fields, str) else list(fields)
    if is_list:
        return [select_fields(item, field_list) for item in result]
    return select_fields(result, field_list)


def format_single_line(value, max_bytes=4000):
    """Serialize value as compact UTF-8 JSON with codepoint-safe byte truncation."""
    if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes < 1:
        raise ValueError("max_bytes must be an integer >= 1.")

    # A lone surrogate has no UTF-8 form; backslashreplace restores its JSON escape.
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8", errors="backslashreplace")
    if len(raw) <= max_bytes:
        return raw.decode("utf-8")

    marker = f"…[truncated: {len(raw)} bytes]".encode("utf-8")
    if len(marker) > max_bytes:
        ellipsis = "…".encode("utf-8")
        marker = ellipsis if len(ellipsis) <= max_bytes else b""
    limit = max_bytes - len(marker)
    # Never slice inside a UTF-8 multi-byte sequence (continuation bytes match 10xxxxxx).
    while limit > 0 and (raw[limit] & 0xC0) == 0x80:
        limit -= 1
    return (raw[:limit] + marker).decode("utf-8")


def _parse_int(raw, flag_name, minimum):
    if not isinstance(raw, str) or not INT_RE.match(raw):
        raise QueryError(f"{flag_name} requires an integer >= {minimum} (got {raw!r}).")
    val = int(raw)
    if val < minimum:
        raise QueryError(f"{flag_name} requires an integer >= {minimum} (got {raw!r}).")
    return val


def build_parser():
    parser = argparse.ArgumentParser(
        description="Token-safe JSON query helper with UTF-8 codepoint-safe byte truncation."
    )
    parser.add_argument("file", help="Path to JSON file.")
    parser.add_argument("--path", default=None, help="Dot-separated path into JSON (e.g., a.b.0.c).")
    parser.add_argument("--key", dest="segments", action="append", help="Literal path segment (repeatable).")
    parser.add_argument("--pointer", help="RFC 6901 JSON Pointer (e.g., /a/b/0/c).")
    parser.add_argument("--id", dest="id_val", default=None, help="Filter list/object entries matching this ID.")
    parser.add_argument("--id-field", default=None, help="Field name for --id matching (default: id).")
    parser.add_argument("--fields", default=None, help="Comma-separated keys to keep from matched object(s).")
    parser.add_argument("--keys", action="store_true", help="Return object keys (or array length + first element keys).")
    parser.add_argument("--count", action="store_true", help="Return element/key count (takes precedence over --keys).")
    parser.add_argument("--first", default="5", help="Max array elements to return (default: 5).")
    parser.add_argument("--max-bytes", default="4000", help="Max UTF-8 output bytes excluding the newline (default: 4000).")
    return parser


def main(argv=None):
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        _validate_path_selectors(args.path, args.pointer, args.segments)
        if args.id_field is not None and args.id_val is None:
            raise QueryError("--id-field requires --id.")
        first = _parse_int(args.first, "--first", 0)
        max_bytes = _parse_int(args.max_bytes, "--max-bytes", 1)
        data = load_json_file(args.file)
        result = query_value(
            data,
            path=args.path,
            segments=args.segments,
            pointer=args.pointer,
            id_val=args.id_val,
            id_field=args.id_field,
            fields=args.fields,
            keys=args.keys,
            count=args.count,
            first=first,
        )
        _check_unique(result)
        print(format_single_line(result, max_bytes=max_bytes))
        return 0
    except QueryError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
