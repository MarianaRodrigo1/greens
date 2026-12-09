#!/usr/bin/env python3
"""Exercise the packaged Apache rules, including maintenance, on localhost."""
from pathlib import Path
import time
from deploy import request, smoke
from site_package import ROOT, load

base = "http://localhost:8080"
manifest, files = load((ROOT / "out/site.tar.gz").read_bytes())
smoke(base, manifest, files)
for host in ("greenbar.pt", "www.greenbar.pt"):
    status, _, headers = request(base, "", headers={"Host": host})
    assert status == 301 and headers["Location"] == "https://greenbar.pt/", (status, dict(headers))
directory = ROOT / "out/site/.deploy"
directory.mkdir(exist_ok=True)
marker = directory / "maintenance"
try:
    marker.write_text("test")
    for path in ("", "index.html", "main.js", "public/images/hero.jpg"):
        status, body, headers = request(base, path)
        assert status == 503 and headers.get("Retry-After") == "60", (path, status)
        assert "Voltamos já" in body.decode()
    assert request(base, ".well-known/acme-challenge/missing")[0] == 404
    assert request(base, ".deploy/maintenance")[0] == 403
finally:
    marker.unlink(missing_ok=True)
for attempt in range(50):
    # Docker Desktop's host bind mount can take a moment to propagate unlink.
    if all(request(base, path)[0] != 503 for path in ("", "404.html", "main.js")):
        break
    time.sleep(0.1)
smoke(base, manifest, files)
print("Maintenance, private storage, ACME exception, and canonical-host tests passed")
