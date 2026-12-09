#!/usr/bin/env python3
"""Build and validate the explicit static-site deployment archive (stdlib only)."""
import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import unquote, urljoin, urlsplit
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
LEGACY = json.loads((ROOT / "scripts/legacy.json").read_text())
CORE = {".htaccess", "index.html", "404.html", "politica-de-privacidade.html",
        "styles.css", "main.js", "favicon.svg", "robots.txt", "sitemap.xml", "maintenance.html"}
PDFS = set(LEGACY["menus"].values()) | {LEGACY["project_document"]}
EXTENSIONS = {".html", ".css", ".js", ".svg", ".txt", ".xml", ".json", ".jpg", ".jpeg", ".png", ".webp", ".woff2", ".pdf"}


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def safe_path(name):
    p = PurePosixPath(name)
    if not name or p.is_absolute() or any(x in ("", ".", "..") for x in name.split("/")) or "\\" in name:
        raise ValueError(f"Unsafe path: {name!r}")
    return name


def allowed(name):
    safe_path(name)
    return name in CORE | {"deployment.json"} or name in PDFS or (
        name.startswith("public/") and PurePosixPath(name).suffix.lower() in EXTENSIONS
        and not any(x.startswith(".") for x in name.split("/")))


class HTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids, self.refs = set(), []

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        if "id" in d:
            if d["id"] in self.ids:
                raise ValueError(f"Duplicate HTML ID: {d['id']}")
            self.ids.add(d["id"])
        for key in ("src", "href", "action", "data-full", "poster"):
            if d.get(key):
                self.refs.append(d[key])
        if d.get("srcset"):
            self.refs.extend(x.strip().split()[0] for x in d["srcset"].split(","))


def validate(files):
    missing = (CORE | PDFS | {"deployment.json"}) - files.keys()
    if missing:
        raise ValueError(f"Missing required files: {sorted(missing)}")
    for name in files:
        if not allowed(name):
            raise ValueError(f"File outside deployment allowlist: {name}")
    for name in PDFS:
        if not files[name].startswith(b"%PDF-"):
            raise ValueError(f"Not a PDF: {name}")
    documents = {}
    for name, data in files.items():
        if name.endswith(".html"):
            p = HTML()
            p.feed(data.decode())
            documents[name] = p
    for name, doc in documents.items():
        for ref in doc.refs:
            parsed = urlsplit(urljoin("https://greenbar.pt/" + name, ref))
            if parsed.scheme != "https" or parsed.netloc != "greenbar.pt":
                continue
            target = unquote(parsed.path).lstrip("/") or "index.html"
            if target not in files:
                raise ValueError(f"Broken reference in {name}: {ref}")
            if parsed.fragment and target in documents and unquote(parsed.fragment) not in documents[target].ids:
                raise ValueError(f"Broken anchor in {name}: {ref}")
    for name, data in files.items():
        if name.endswith(".css"):
            for ref in re.findall(r"url\(\s*['\"]?([^)'\"\s]+)", data.decode()):
                parsed = urlsplit(urljoin("https://greenbar.pt/" + name, ref))
                if parsed.netloc == "greenbar.pt" and unquote(parsed.path).lstrip("/") not in files:
                    raise ValueError(f"Broken CSS reference: {ref}")
    config = files[".htaccess"].decode()
    for name in documents:
        for attrs, code in re.findall(r"<script([^>]*)>(.*?)</script>", files[name].decode(), re.S | re.I):
            if re.search(r"\bsrc\s*=|application/ld\+json", attrs):
                continue
            digest = "sha256-" + base64.b64encode(hashlib.sha256(code.encode()).digest()).decode()
            if digest not in config:
                raise ValueError(f"CSP does not allow executable inline script in {name}")
    sitemap = ET.fromstring(files["sitemap.xml"])
    for loc in sitemap.findall(".//{http://www.sitemaps.org/schemas/sitemap/0.9}loc"):
        if not loc.text.startswith("https://greenbar.pt/"):
            raise ValueError("Sitemap uses a noncanonical origin")
        if (urlsplit(loc.text).path.lstrip("/") or "index.html") not in files:
            raise ValueError(f"Broken sitemap URL: {loc.text}")
    if "Sitemap: https://greenbar.pt/sitemap.xml" not in files["robots.txt"].decode():
        raise ValueError("robots.txt must advertise the canonical sitemap")


def build(commit, run_url="local", output=ROOT / "out/site.tar.gz"):
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Expected full Git commit SHA")
    names = CORE | PDFS | {p.relative_to(ROOT).as_posix() for p in (ROOT / "public").rglob("*") if p.is_file()}
    files = {}
    for name in sorted(names):
        path = ROOT / name
        if path.is_symlink():
            raise ValueError(f"Symlink is not deployable: {name}")
        files[name] = path.read_bytes()
    # Keep migration rules derived from the same inventory used by checks.
    rules = []
    for key, path in LEGACY["menus"].items():
        rules.extend([f"RewriteCond %{{QUERY_STRING}} (^|&)r3d={key}(&|$) [NC]",
                      f"RewriteRule ^$ /{path} [R=301,L,NE,QSD]"])
    for path, target in LEGACY["redirects"].items():
        pattern = re.escape(path.rstrip("/")) + ("/?" if path.endswith("/") else "")
        rules.append(f"RewriteRule ^{pattern}$ {target} [R=301,L,NE,QSD]")
    files[".htaccess"] = files[".htaccess"].replace(b"# GENERATED_LEGACY_REDIRECTS", "\n".join(rules).encode())
    files["deployment.json"] = json.dumps({"sha": commit, "built_at": datetime.now(timezone.utc).isoformat(), "run_url": run_url}, sort_keys=True).encode() + b"\n"
    validate(files)
    manifest = {"schema": 1, "sha": commit, "files": {p: sha256(b) for p, b in sorted(files.items())}}
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(output, "w:gz") as tar:
        for path, data in {"manifest.json": json.dumps(manifest, sort_keys=True).encode(), **{"site/" + p: b for p, b in files.items()}}.items():
            info = tarfile.TarInfo(path)
            info.size, info.mode = len(data), 0o644
            tar.addfile(info, io.BytesIO(data))
    return output


def load(data):
    if len(data) > 50_000_000:
        raise ValueError("Archive exceeds size limit")
    contents, total = {}, 0
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for item in tar:
            safe_path(item.name)
            total += item.size
            if not item.isfile() or item.name in contents or len(contents) >= 1000 or total > 50_000_000:
                raise ValueError("Unsafe archive member or size")
            contents[item.name] = tar.extractfile(item).read()
    manifest = json.loads(contents.pop("manifest.json"))
    if manifest.get("schema") != 1 or not re.fullmatch(r"[0-9a-f]{40}", manifest.get("sha", "")):
        raise ValueError("Invalid manifest")
    if any(not p.startswith("site/") for p in contents):
        raise ValueError("Unexpected archive member")
    files = {p[5:]: b for p, b in contents.items()}
    if {p: sha256(b) for p, b in files.items()} != manifest["files"]:
        raise ValueError("Archive checksum mismatch")
    if json.loads(files["deployment.json"])["sha"] != manifest["sha"]:
        raise ValueError("Release metadata mismatch")
    validate(files)
    return manifest, files


def main():
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["package", "check", "unpack"])
    p.add_argument("--archive", default=str(ROOT / "out/site.tar.gz"))
    p.add_argument("--sha", default=os.environ.get("GITHUB_SHA"))
    args = p.parse_args()
    if args.command == "package":
        commit = args.sha or subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        build(commit, os.environ.get("GITHUB_RUN_URL", "local"), args.archive)
    manifest, files = load(Path(args.archive).read_bytes())
    if args.command == "unpack":
        dest = ROOT / "out/site"
        if dest.exists():
            import shutil
            for child in dest.iterdir():
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child)
                else:
                    child.unlink()
        for name, data in files.items():
            path = dest / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    print(f"Validated {len(files)} files for {manifest['sha']}")


if __name__ == "__main__":
    main()
