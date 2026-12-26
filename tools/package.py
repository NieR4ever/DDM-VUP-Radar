"""Build a single DD Monitor CE candidate from the current Git commit."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = {"plugin.py", "plugin.json", "README.md", "LICENSE", "NOTICE.md", "CHANGELOG.md"}


def git(*args):
    return subprocess.check_output(["git", "-c", "safe.directory=" + ROOT.as_posix(), *args], cwd=ROOT)


def build(tag=None, owner=None):
    if Path(git("rev-parse", "--show-toplevel").decode().strip()).resolve() != ROOT:
        raise ValueError("Run in the standalone plugin repository")
    commit = git("rev-parse", "HEAD").strip().decode()
    files = {}
    for record in git("ls-tree", "-rz", commit).split(b"\0"):
        if not record:
            continue
        meta, path = record.decode().split("\t", 1)
        if path not in REQUIRED | {"icon.png"} and not path.startswith(("src/", "assets/")):
            continue
        mode, kind, oid = meta.split()
        if mode not in ("100644", "100755") or kind != "blob":
            raise ValueError(path)
        if any(part.startswith(".") or part == "__pycache__" for part in path.split("/")) or path.endswith(".pyc"):
            raise ValueError(path)
        files[path] = git("cat-file", "blob", oid)
    if not REQUIRED <= files.keys() or len(files)>256 or sum(map(len, files.values()))>100*1024**2:
        raise ValueError("Missing required files or oversized package")
    manifest = json.loads(files["plugin.json"])
    pid, version = manifest["id"], manifest["version"]
    if not re.fullmatch("[a-z][a-z0-9_]{0,63}", pid):
        raise ValueError(pid)
    for ver in (version, manifest["min_app_version"]):
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){0,3}", ver):
            raise ValueError(ver)
    if tag and tag != "v" + version:
        raise ValueError("Tag does not match manifest")
    if owner and owner.casefold() != manifest["author"].casefold():
        raise ValueError("Repository owner must match manifest author")
    for key in ("name", "description", "author"):
        if not manifest[key].strip():
            raise ValueError(key)
    for key in ("permissions", "dependencies", "host_capabilities"):
        data = manifest[key]
        if not isinstance(data,list) or not all(isinstance(x,str) and x.strip() for x in data):
            raise ValueError(key)
    if manifest.get("icon") != "icon.png" or "icon.png" not in files:
        raise ValueError("Missing icon")
    out = ROOT / "dist"
    out.mkdir(exist_ok=True)
    archive = out / f"{pid}-{version}.zip"
    with ZipFile(archive, "w") as z:
        for path, data in sorted(files.items()):
            z.writestr(ZipInfo(f"{pid}/{path}"), data, compress_type=ZIP_DEFLATED)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    notes = f"源码提交 `{commit}`\n\n{archive.name} · {archive.stat().st_size} bytes · SHA-256 `{digest}`\n\n"
    (out/"release.md").write_text(notes+files["CHANGELOG.md"].decode(), encoding="utf-8")
    return archive


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--tag")
    parser.add_argument("--owner")
    opts = parser.parse_args()
    print(build(opts.tag, opts.owner))
