#!/usr/bin/env python3
"""Certificate-verified FTPS releases. Never falls back to plaintext or SSH."""
import argparse
from contextlib import contextmanager
import ftplib
import io
import json
import os
from pathlib import Path
import re
import secrets
import ssl
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import quote

from site_package import LEGACY, load, safe_path, sha256

STATE = ".deploy/state.json"
MAINTENANCE = ".deploy/maintenance"
LOCK = ".deploy/lock"
PROTECTION = b"Require all denied\n"


def encoded(value):
    return json.dumps(value, sort_keys=True).encode() + b"\n"


class FTPS:
    def __init__(self):
        self.ftp = None
        self.connect()

    def connect(self):
        self.close()
        self.ftp = ftplib.FTP_TLS(context=ssl.create_default_context(), timeout=30)
        self.ftp.connect(os.environ.get("DEPLOY_FTPS_HOST", "cpanel122.dnscpanel.com"), int(os.environ.get("DEPLOY_FTPS_PORT", "21")))
        self.ftp.auth()
        self.ftp.login(os.environ["DEPLOY_FTPS_USER"], os.environ["DEPLOY_FTPS_PASSWORD"])
        self.ftp.prot_p()
        self.ftp.set_pasv(True)
        self.ftp.cwd("/")
        if self.ftp.pwd() != "/":
            raise RuntimeError("Deployment account must be jailed to the website root")

    def close(self):
        if self.ftp:
            try:
                self.ftp.close()
            except OSError:
                pass

    def mkdir(self, path):
        safe_path(path)
        self.ftp.mkd(path)

    def ensure(self, path):
        if "/" not in path:
            return
        parts = path.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            directory = "/".join(parts[:i])
            try:
                self.mkdir(directory)
            except ftplib.error_perm as error:
                # A failed MKD is acceptable only if the existing path is a directory.
                if not str(error).startswith("550"):
                    raise
                self.ftp.cwd("/" + directory)
                self.ftp.cwd("/")

    def read(self, path):
        safe_path(path)
        for attempt in range(3):
            data = io.BytesIO()
            try:
                self.ftp.retrbinary("RETR " + path, data.write)
                return data.getvalue()
            except ftplib.error_perm as error:
                if str(error).startswith("550"):
                    return None
                raise
            except (OSError, EOFError, ftplib.error_temp):
                if attempt == 2:
                    raise
                print(f"FTPS download interrupted for {path}; reconnecting", flush=True)
                self.connect()

    def put(self, path, data):
        safe_path(path)
        for attempt in range(3):
            temp = path + ".upload-" + secrets.token_hex(6)
            try:
                self.ensure(path)
                self.ftp.storbinary("STOR " + temp, io.BytesIO(data), blocksize=262144)
                self.ftp.rename(temp, path)
                return
            except (OSError, EOFError, ftplib.error_temp):
                print(f"FTPS upload interrupted for {path}; reconnecting ({attempt + 1}/3)", flush=True)
                try:
                    # Preserve a useful server-side reason (quota, connection drop, etc.).
                    self.ftp.sock.settimeout(2)
                    self.ftp.getresp()
                except Exception as reply:
                    print(f"FTP response: {reply}", flush=True)
                self.connect()
                self.delete(temp)
                if attempt == 2:
                    raise RuntimeError(f"FTPS upload failed after retries: {path}")

    def rename(self, source, target):
        safe_path(source)
        safe_path(target)
        self.ensure(target)
        self.ftp.rename(source, target)

    def delete(self, path):
        safe_path(path)
        try:
            self.ftp.delete(path)
        except ftplib.error_perm as error:
            if not str(error).startswith("550"):
                raise

    def rmdir(self, path):
        safe_path(path)
        self.ftp.rmd(path)

    def files(self, directory=""):
        result = []
        for name, facts in self.ftp.mlsd(directory):
            if name in (".", "..") or facts.get("type") in ("cdir", "pdir"):
                continue
            if not directory and name in (".ftpquota", ".nocache"):
                # Pure-FTPd and the hosting cache manager maintain these files.
                continue
            path = (directory + "/" if directory else "") + name
            safe_path(path)
            if facts.get("type") == "dir":
                if not directory and name in (".deploy", ".well-known", "cgi-bin"):
                    continue
                result.extend(self.files(path))
            else:
                result.append(path)
        return result


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request(base, path, *, headers=None, redirect=False):
    opener = urllib.request.build_opener() if redirect else urllib.request.build_opener(NoRedirect())
    req = urllib.request.Request(base.rstrip("/") + "/" + path.lstrip("/"), headers={"Cache-Control": "no-cache", **(headers or {})})
    try:
        with opener.open(req, timeout=30) as response:
            return response.status, response.read(), response.headers
    except urllib.error.HTTPError as error:
        return error.code, error.read(), error.headers


def smoke(base, manifest, files, *, canonical=False):
    for path, data in files.items():
        if path == ".htaccess":
            continue
        status, body, headers = request(base, quote(path))
        if status != 200 or sha256(body) != sha256(data):
            raise RuntimeError(f"Live checksum/status mismatch: {path} (HTTP {status})")
        if "no-cache" not in headers.get("Cache-Control", ""):
            raise RuntimeError(f"Mutable asset is cached: {path}")
    for path in ("", "politica-de-privacidade.html"):
        status, body, headers = request(base, path)
        for header in ("Content-Security-Policy", "X-Content-Type-Options", "Referrer-Policy", "X-Frame-Options"):
            if not headers.get(header):
                raise RuntimeError(f"Missing {header} on {path or '/'}")
    for path, target in LEGACY["redirects"].items():
        status, _, headers = request(base, path)
        if status != 301 or not headers.get("Location", "").endswith(target):
            raise RuntimeError(f"Legacy redirect failed: {path}")
    for key, target in LEGACY["menus"].items():
        status, _, headers = request(base, "?r3d=" + key)
        if status != 301 or not headers.get("Location", "").endswith("/" + target):
            raise RuntimeError(f"Menu redirect failed: {key}")
    status, _, _ = request(base, "missing-page-" + secrets.token_hex(6))
    if status != 404:
        raise RuntimeError("Unknown URLs must return HTTP 404")
    for path in (".deploy/state.json", ".deploy/releases/" + manifest["sha"] + "/site.tar.gz", ".git/config", "wp-login.php"):
        if request(base, path)[0] not in (403, 404):
            raise RuntimeError(f"Private or retired path is exposed: {path}")
    if canonical:
        for origin in ("http://greenbar.pt", "http://www.greenbar.pt", "https://www.greenbar.pt"):
            status, _, headers = request(origin, "")
            if status != 301 or headers.get("Location") != "https://greenbar.pt/":
                raise RuntimeError(f"Canonical redirect failed: {origin}")
    print(f"Public smoke checks passed for {manifest['sha']}")


def checked_smoke(base, manifest, files, *, canonical=False):
    for attempt in range(3):
        try:
            smoke(base, manifest, files, canonical=canonical)
            return
        except (RuntimeError, OSError):
            if attempt == 2:
                raise
            print("Waiting briefly before retrying public health checks")
            time.sleep(2)


def maintenance_smoke(base):
    for path in ("", "index.html", "main.js"):
        status, _, headers = request(base, path)
        if status != 503 or headers.get("Retry-After") != "60":
            raise RuntimeError(f"Maintenance gate did not protect {path or '/'}")


class Deployment:
    def __init__(self, store, check):
        self.store, self.check = store, check

    @contextmanager
    def acquire(self):
        self.store.ensure(".deploy/provisioned")
        try:
            self.store.mkdir(LOCK)
        except Exception as error:
            raise RuntimeError("Deployment lock exists or could not be acquired; inspect the runbook") from error
        try:
            self.store.put(LOCK + "/owner.json", encoded({"run": os.environ.get("GITHUB_RUN_URL", "local")}))
            yield
        finally:
            try:
                self.store.delete(LOCK + "/owner.json")
                self.store.rmdir(LOCK)
            except Exception:
                try:
                    self.store.connect()
                    self.store.delete(LOCK + "/owner.json")
                    self.store.rmdir(LOCK)
                except Exception:
                    print("Lock cleanup failed; inspect .deploy/lock before retrying", file=sys.stderr)

    def state(self):
        data = self.store.read(STATE)
        if data is None:
            return None
        state = json.loads(data)
        retained = state.get("retained")
        if (not isinstance(retained, list) or not 1 <= len(retained) <= 5
                or any(not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha) for sha in retained)
                or len(set(retained)) != len(retained) or state.get("current") not in retained
                or (state.get("previous") is not None and state["previous"] not in retained)):
            raise RuntimeError("Invalid deployment state; inspect hosting before continuing")
        return state

    def archive(self, sha):
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise ValueError("Invalid release SHA")
        data = self.store.read(f".deploy/releases/{sha}/site.tar.gz")
        if data is None:
            raise RuntimeError(f"Retained release is missing: {sha}")
        manifest, files = load(data)
        if manifest["sha"] != sha:
            raise ValueError("Retained release identity mismatch")
        return data, manifest, files

    def prepare(self, data, confirmed_backup=False, verify=None):
        if not confirmed_backup:
            raise RuntimeError("Preparing cutover requires --backup-verified after verifying the off-webroot WordPress backup")
        manifest, files = load(data)
        with self.acquire():
            if self.state():
                raise RuntimeError("Cutover preparation is only for the first WordPress migration")
            original_config = self.store.read(".htaccess")
            self.store.put(".deploy/.htaccess", PROTECTION)
            try:
                self.store.put(MAINTENANCE, b"First cutover in progress\n")
                self.store.put("maintenance.html", files["maintenance.html"])
                self.store.put(".htaccess", files[".htaccess"])
                if verify:
                    verify()
                self.store.put(".deploy/bootstrap.json", encoded({"sha": manifest["sha"]}))
            except BaseException:
                self.store.connect()
                if original_config is not None:
                    self.store.put(".htaccess", original_config)
                else:
                    self.store.delete(".htaccess")
                self.store.delete(MAINTENANCE)
                raise
        print("Maintenance enabled. Archive/move WordPress using the runbook, then run bootstrap for this exact SHA.")

    def restore_files(self, files, remove):
        self.store.put(MAINTENANCE, b"Recovery in progress\n")
        ordered = sorted(set(files) - {".htaccess", "deployment.json"}) + [".htaccess", "deployment.json"]
        for path in ordered:
            self.store.put(path, files[path])
        for path in sorted(set(remove) - set(files)):
            self.store.delete(path)

    def publish(self, data=None, *, bootstrap=False, rollback=None):
        with self.acquire():
            previous_state = self.state()
            previous = self.archive(previous_state["current"]) if previous_state else None
            if rollback:
                if not previous_state or rollback not in previous_state["retained"]:
                    raise RuntimeError("Rollback target must be a retained successful release")
                data, manifest, files = self.archive(rollback)
            else:
                manifest, files = load(data)
            sha = manifest["sha"]
            if previous_state and previous_state["current"] == sha and not rollback:
                payload = {p: h for p, h in manifest["files"].items() if p != "deployment.json"}
                retained_payload = {p: h for p, h in previous[1]["files"].items() if p != "deployment.json"}
                if payload != retained_payload:
                    raise RuntimeError("The same commit SHA produced different website files")
                # A rerun has a new build timestamp/run URL; verify the artifact
                # actually published for this commit rather than its new metadata.
                self.check(previous[1], previous[2])
                print("Release is already live; no changes made")
                return
            if not previous_state:
                prepared = self.store.read(".deploy/bootstrap.json")
                if not bootstrap or not prepared or json.loads(prepared)["sha"] != sha:
                    raise RuntimeError("No static release exists. Follow the verified-backup/prepare/bootstrap runbook first")
                unknown = set(self.store.files()) - set(files)
                if unknown:
                    raise RuntimeError(f"WordPress/unmanaged files still present: {sorted(unknown)[:10]}")
            elif not rollback:
                for path, expected in previous[1]["files"].items():
                    current = self.store.read(path)
                    if current is None or sha256(current) != expected:
                        raise RuntimeError(f"Live file drift detected: {path}; restore or reconcile before publishing")
            self.store.put(".deploy/.htaccess", PROTECTION)
            incoming = f".deploy/incoming/{sha}"
            for path, body in files.items():
                target = incoming + "/" + path
                self.store.put(target, body)
                if self.store.read(target) != body:
                    raise RuntimeError(f"Staged upload checksum mismatch: {path}")
            print(f"Staged and verified {len(files)} files for {sha}", flush=True)
            archive_path = f".deploy/releases/{sha}/site.tar.gz"
            self.store.put(archive_path, data)
            if self.store.read(archive_path) != data:
                raise RuntimeError("Retained archive checksum mismatch")
            print("Stored and verified the retained release archive", flush=True)
            touched = False
            try:
                self.store.put(MAINTENANCE, b"Publication in progress\n")
                touched = True
                print("Maintenance enabled; promoting the validated files", flush=True)
                ordered = sorted(set(files) - {".htaccess", "deployment.json"}) + [".htaccess", "deployment.json"]
                for path in ordered:
                    self.store.rename(incoming + "/" + path, path)
                for path in sorted(set(previous[2] if previous else {}) - set(files)):
                    self.store.delete(path)
                self.store.delete(MAINTENANCE)
                self.check(manifest, files)
                retained = [sha] + [x for x in (previous_state or {}).get("retained", []) if x != sha]
                self.store.put(STATE, encoded({"current": sha, "previous": previous_state["current"] if previous_state else None, "retained": retained[:5]}))
            except BaseException:
                if touched:
                    try:
                        self.store.connect()
                        self.store.put(MAINTENANCE, b"Publication failed; recovering\n")
                        if previous:
                            self.restore_files(previous[2], files)
                            self.store.delete(MAINTENANCE)
                            self.check(previous[1], previous[2])
                            self.store.put(STATE, encoded(previous_state))
                            print("Previous successful static release restored", file=sys.stderr)
                        else:
                            print("FIRST CUTOVER FAILED: maintenance remains enabled; restore WordPress using cPanel", file=sys.stderr)
                    except BaseException:
                        try:
                            self.store.put(MAINTENANCE, b"Recovery failed; operator action required\n")
                        except BaseException:
                            pass
                        print("RECOVERY FAILED: inspect hosting immediately; follow emergency restoration steps", file=sys.stderr)
                raise
            # Cleanup is after the new state is durable; failures here must not undo a healthy release.
            for old in retained[5:]:
                try:
                    self.store.delete(f".deploy/releases/{old}/site.tar.gz")
                    self.store.rmdir(f".deploy/releases/{old}")
                except Exception:
                    print(f"Retained-release cleanup deferred: {old}", file=sys.stderr)
            print(f"Published {sha}")


def preflight(store, base):
    token = "__deployment-preflight-" + secrets.token_hex(6)
    paths = []
    def put(path, data):
        paths.append(path)
        store.put(path, data)
    try:
        # Prove replacement renames work before relying on them for .htaccess.
        put(token + "/one.txt", b"one")
        put(token + "/two.txt", b"two")
        store.rename(token + "/one.txt", token + "/two.txt")
        if store.read(token + "/two.txt") != b"one":
            raise RuntimeError("FTPS replacement rename is unsupported")
        put(token + "/maintenance.html", b"maintenance")
        put(token + "/.htaccess", (f"RewriteEngine On\nErrorDocument 503 /{token}/maintenance.html\nRewriteCond %{{DOCUMENT_ROOT}}/{token}/.maintenance -f\nRewriteCond %{{REQUEST_URI}} !/maintenance\\.html$\nRewriteRule ^ - [R=503,L]\n").encode())
        if request(base, token + "/two.txt")[0] != 200:
            raise RuntimeError("Preflight static file is not publicly reachable")
        put(token + "/.maintenance", b"on")
        if request(base, token + "/two.txt")[0] != 503:
            raise RuntimeError("Host/cache bypasses Apache maintenance rules")
        store.delete(token + "/.maintenance")
        if request(base, token + "/two.txt")[0] != 200:
            raise RuntimeError("Host serves stale maintenance responses")
        put(token + "/.htaccess", PROTECTION)
        if request(base, token + "/two.txt")[0] not in (403, 404):
            raise RuntimeError("Host bypasses staging access restrictions")
        # Install only the protected infrastructure directory; no live WordPress files change.
        store.put(".deploy/.htaccess", PROTECTION)
        store.put(".deploy/preflight-probe.txt", b"private probe")
        if request(base, ".deploy/preflight-probe.txt")[0] not in (403, 404):
            raise RuntimeError("Deployment storage is publicly exposed")
        store.delete(".deploy/preflight-probe.txt")
        print("FTPS and public HTTP preflight passed; no WordPress files changed")
    finally:
        for path in reversed(paths):
            store.delete(path)
        store.rmdir(token)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=["preflight", "prepare", "bootstrap", "deploy", "rollback", "smoke"])
    parser.add_argument("--archive", default="out/site.tar.gz")
    parser.add_argument("--release-sha")
    parser.add_argument("--backup-verified", action="store_true")
    parser.add_argument("--base-url", default="https://greenbar.pt")
    args = parser.parse_args()
    if args.operation == "smoke":
        manifest, files = load(Path(args.archive).read_bytes())
        smoke(args.base_url, manifest, files, canonical=args.base_url == "https://greenbar.pt")
        return
    if os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("GITHUB_REF") != "refs/heads/production":
        raise RuntimeError("Hosting operations are restricted to the production branch")
    store = FTPS()
    try:
        deployment = Deployment(store, lambda m, f: checked_smoke(args.base_url, m, f, canonical=args.base_url == "https://greenbar.pt"))
        if args.operation == "preflight":
            preflight(store, args.base_url)
        elif args.operation == "prepare":
            deployment.prepare(Path(args.archive).read_bytes(), args.backup_verified,
                               lambda: maintenance_smoke(args.base_url))
        elif args.operation == "rollback":
            if os.environ.get("DEPLOY_ENABLED", "true").lower() != "false":
                raise RuntimeError("Pause automatic deployments (DEPLOY_ENABLED=false) before rollback")
            if not args.release_sha:
                raise RuntimeError("Rollback needs --release-sha")
            deployment.publish(rollback=args.release_sha)
        else:
            deployment.publish(Path(args.archive).read_bytes(), bootstrap=args.operation == "bootstrap")
    finally:
        store.close()


if __name__ == "__main__":
    main()
