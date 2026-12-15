"""Temporary: which official Blender sources a GitHub runner can read, with the check's own client."""
import os, time, urllib.error, urllib.request

UA = "sqag-blender-helper-update-check/1"
BASE = "https://download.blender.org/release/"
URLS = {
    "folder": BASE + "Blender5.2/",
    "sha256": BASE + "Blender5.2/blender-5.2.5.sha256",
    "next404": BASE + "Blender5.2/blender-5.2.6.sha256",
    "forge-tags": "https://projects.blender.org/api/v1/repos/blender/blender/tags?limit=50",
    "builder": "https://builder.blender.org/download/daily/?format=json&v=1",
    "github-tags": "https://api.github.com/repos/blender/blender/git/matching-refs/tags/v5.2.",
    "extensions": "https://extensions.blender.org/api/v1/extensions/?blender_version=5.2.5&platform=linux-x64",
}
for round_ in range(4):
    for name, url in URLS.items():
        headers, size = {}, 0
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=30) as r:
                status, headers, size = r.status, r.headers, len(r.read())
        except urllib.error.HTTPError as e:
            body = e.read(3000)
            status, headers, size = e.code, e.headers, len(body)
            if e.code != 404:
                print("BODY", name, body[:400])
        except OSError as e:
            status = repr(e)[:200]
        keep = {k: headers.get(k) for k in ("server", "cf-ray", "cf-mitigated", "cf-cache-status", "retry-after") if headers.get(k)}
        print("PROBE", os.environ.get("RUNNER_NAME"), round_, name, status, size, keep, flush=True)
    time.sleep(3)
