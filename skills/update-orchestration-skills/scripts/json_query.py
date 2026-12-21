"""Token-safe, zero-dependency JSON path/filter/truncation query helper.

Python 3.9+ stdlib CLI (`python3 -I -B`) for inspecting large JSON files without
flooding agent context windows:
- Traverse dot-separated keys and list indices (`--path a.b.0.c`).
- Filter objects/arrays by an ID field (`--id <val> [--id-field id]`).
- Project selected keys (`--fields a,b`), inspect shape (`--keys`, `--count`), or
  bound list length (`--first N`).
- Guarantee UTF-8 codepoint-safe byte truncation (`--max-bytes N`) ending with
  `…[truncated: N bytes]`.
"""

import argparse
import json
from pathlib import Path
import re
import sys


INT_RE = re.compile(r"^\d+$")


class QueryError(Exception):
    """Raised on usage, file, JSON parse, or path-resolution errors (exit 2)."""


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


def load_json_file(file_path):
    path = Path(file_path)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise QueryError(f"File not found: {file_path}") from exc
    except OSError as exc:
        raise QueryError(f"Could not read file {file_path}: {exc}") from exc
    try:
        return json.loads(text)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise QueryError(f"Invalid JSON in {file_path}: {exc}") from exc


def resolve_path(root, dot_path):
    if dot_path is None:
        return root
    if dot_path == "":
        raise QueryError("Path cannot be empty.")
    current = root
    for segment in dot_path.split("."):
        if isinstance(current, dict):
            if segment not in current:
                raise QueryError(f"Path not found: {dot_path}")
            current = current[segment]
        elif isinstance(current, list):
            if not INT_RE.match(segment):
                raise QueryError(f"Path not found: {dot_path}")
            idx = int(segment)
            if idx < 0 or idx >= len(current):
                raise QueryError(f"Path not found: {dot_path}")
            current = current[idx]
        else:
            raise QueryError(f"Path not found: {dot_path}")
    return current


def filter_by_id(target, field_name, wanted):
    if not _is_container(target):
        return []
    items = target if isinstance(target, list) else list(target.values())
    matched = []
    for item in items:
        if not isinstance(item, dict) or field_name not in item:
            continue
        val = item[field_name]
        if _is_container(val):
            continue
        if _scalar_to_str(val) == wanted:
            matched.append(item)
    return matched


def select_fields(item, fields):
    if not isinstance(item, dict):
        return {}
    return {field: item[field] for field in fields if field in item}


def query_value(
    root,
    *,
    path=None,
    id_val=None,
    id_field=None,
    fields=None,
    keys=False,
    count=False,
    first=5,
):
    target = resolve_path(root, path)
    if id_val is not None:
        target = filter_by_id(target, id_field or "id", id_val)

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
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(raw) <= max_bytes:
        return raw.decode("utf-8")

    marker = f"…[truncated: {len(raw)} bytes]"
    marker_bytes = marker.encode("utf-8")
    limit = max(0, max_bytes - len(marker_bytes))
    # Never slice inside a UTF-8 multi-byte sequence (continuation bytes match 10xxxxxx).
    while limit > 0 and (raw[limit] & 0xC0) == 0x80:
        limit -= 1
    return raw[:limit].decode("utf-8") + marker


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
    parser.add_argument("--id", dest="id_val", default=None, help="Filter list/object entries matching this ID.")
    parser.add_argument("--id-field", default=None, help="Field name for --id matching (default: id).")
    parser.add_argument("--fields", default=None, help="Comma-separated keys to keep from matched object(s).")
    parser.add_argument("--keys", action="store_true", help="Return object keys (or array length + first element keys).")
    parser.add_argument("--count", action="store_true", help="Return element/key count (takes precedence over --keys).")
    parser.add_argument("--first", default="5", help="Max array elements to return (default: 5).")
    parser.add_argument("--max-bytes", default="4000", help="Max UTF-8 output bytes before truncation (default: 4000).")
    return parser


def main(argv=None):
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.id_field is not None and args.id_val is None:
            raise QueryError("--id-field requires --id.")
        first = _parse_int(args.first, "--first", 0)
        max_bytes = _parse_int(args.max_bytes, "--max-bytes", 1)
        data = load_json_file(args.file)
        result = query_value(
            data,
            path=args.path,
            id_val=args.id_val,
            id_field=args.id_field,
            fields=args.fields,
            keys=args.keys,
            count=args.count,
            first=first,
        )
        print(format_single_line(result, max_bytes=max_bytes))
        return 0
    except QueryError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
