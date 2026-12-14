import hashlib
import json
import re
import subprocess
import sys
import tarfile
import time
from pathlib import Path

TTL = 48 * 3600
MAX_BYTES = 800 * 1024 * 1024
MAX_COUNT = 64
PACKAGE = re.compile(r"[A-Za-z0-9@._+:-]{1,220}\.pkg\.tar\.(zst|xz|gz)")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def current_packages(directory):
    current = set()
    with tarfile.open(directory / "pacman-repo.db.tar.gz") as database:
        for member in database:
            if not member.isfile() or not member.name.endswith("/desc"):
                continue
            fields = database.extractfile(member).read().decode().splitlines()
            name = fields[fields.index("%FILENAME%") + 1]
            if not PACKAGE.fullmatch(name) or not (directory / name).is_file():
                raise ValueError(f"Missing or invalid indexed package: {name}")
            current.add(name)
    if not current:
        raise ValueError("Empty repository database")
    return current


def retain(site, previous, base, run, now):
    directory = site / "x86_64"
    current = current_packages(directory)
    remaining = MAX_BYTES - sum((directory / name).stat().st_size for name in current)
    candidates = json.loads(previous.read_text()) if previous.exists() else {}
    if not isinstance(candidates, dict) or len(candidates) > MAX_COUNT:
        raise ValueError("Invalid retention manifest")
    for path in directory.glob("*.pkg.tar.*"):
        if PACKAGE.fullmatch(path.name) and path.name not in current:
            candidates[path.name] = [now, path.stat().st_size, digest(path)]

    retained = {}
    for name, entry in sorted(candidates.items(), key=lambda item: item[1][0], reverse=True):
        retired, size, sha256 = entry
        if not PACKAGE.fullmatch(name) or name in current:
            continue
        path = directory / name
        if not (0 <= now - retired < TTL and 0 < size <= remaining and len(retained) < MAX_COUNT):
            path.unlink(missing_ok=True)
            continue
        if not path.exists():
            subprocess.run([
                "curl", "-fsSL", "--retry", "2", "--max-time", "60",
                "--max-filesize", str(size), "-o", str(path),
                f"{base}/x86_64/{name}?run={run}",
            ], check=True)
        if path.stat().st_size != size or digest(path) != sha256:
            raise ValueError(f"Retained package mismatch: {name}")
        retained[name] = entry
        remaining -= size
    (site / "retained.json").write_text(json.dumps(retained, indent=2) + "\n")
    print(f"Retained {len(retained)} superseded packages")


if __name__ == "__main__":
    retain(Path("site"), Path(sys.argv[1]), sys.argv[2], sys.argv[3], int(time.time()))
