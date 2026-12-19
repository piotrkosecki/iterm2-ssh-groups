"""Build the unsigned iTerm2 archive from an explicit list of tracked files."""

import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = ("metadata.json", "setup.cfg", "SSHGroups/SSHGroups.py")


def build():
    output = ROOT / "dist" / "SSHGroups.zip"
    output.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(output, "w") as archive:
        for name in FILES:
            entry = zipfile.ZipInfo(f"SSHGroups/{name}")
            entry.external_attr = 0o100644 << 16
            archive.writestr(
                entry, (ROOT / name).read_bytes(), compress_type=zipfile.ZIP_DEFLATED
            )
    print(output)


if __name__ == "__main__":
    build()
