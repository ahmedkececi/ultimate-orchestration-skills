"""Build the archive and checksum for a tagged release."""

import argparse
import gzip
import hashlib
from pathlib import Path
import re
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", args.tag):
        parser.error("expected a tag like vX.Y.Z")

    name = "uos-" + args.tag[1:]
    # Git uses the commit time. Fix the file modes and omit the gzip name and clock.
    tar = subprocess.check_output([
        "git", "-c", "tar.umask=0022", "archive", "--format=tar", f"--prefix={name}/",
        f"refs/tags/{args.tag}^{{commit}}",
    ])
    args.out.mkdir(parents=True, exist_ok=True)
    archive = args.out / f"{name}.tar.gz"
    with archive.open("wb") as output:
        with gzip.GzipFile(filename="", mode="wb", fileobj=output, compresslevel=9, mtime=0) as compressed:
            compressed.write(tar)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    (args.out / "SHA256SUMS").write_bytes(f"{digest}  {archive.name}\n".encode("ascii"))


if __name__ == "__main__":
    main()
