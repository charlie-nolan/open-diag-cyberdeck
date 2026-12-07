#!/usr/bin/env python3
"""
Fetch every OBDb repo (github.com/OBDb, one per make-model, signalset JSON) into raw/obdb/repos/ as shallow git
clones; a rerun pulls the ones already there. Writes raw/obdb/LICENSES.tsv (repo, license from GitHub, the LICENSE
file's first line, commit) and raw/obdb/ATTRIBUTION.md. The data is CC-BY-SA (share-alike): it stays in raw/ and kb/,
never in the app's code.

  python3 tools/obdb_fetch.py [--only Make-Model ...]
"""
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "raw", "obdb")
REPOS = os.path.join(OUT, "repos")


def api(url):
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                                       "User-Agent": "cyberdeck-obdb-fetch"})
            with urllib.request.urlopen(req, timeout=30) as f:
                return json.load(f)
        except Exception as e:
            print(f"  api retry {attempt + 1}: {e}", flush=True)
            time.sleep(2 ** (attempt + 1))
    sys.exit(f"GitHub API unreachable: {url}")


def git(*args, cwd=None):
    for attempt in range(4):
        r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
        if r.returncode == 0:
            return r.stdout.strip()
        time.sleep(2 ** (attempt + 1))
    print(f"  git {' '.join(args)} failed: {r.stderr.strip()[:200]}", flush=True)
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args()
    os.makedirs(REPOS, exist_ok=True)
    repos, page = [], 1
    while True:
        got = api(f"https://api.github.com/orgs/OBDb/repos?per_page=100&page={page}&type=public")
        if not got:
            break
        repos += got
        page += 1
    repos = [r for r in repos if not r.get("archived") and (not a.only or r["name"] in a.only)]
    print(f"{len(repos)} repos", flush=True)
    rows = []
    for i, r in enumerate(sorted(repos, key=lambda r: r["name"]), 1):
        name, dst = r["name"], os.path.join(REPOS, r["name"])
        if os.path.isdir(os.path.join(dst, ".git")):
            git("pull", "-q", "--ff-only", cwd=dst)
        else:
            git("clone", "-q", "--depth", "1", r["clone_url"], dst)
        sha = git("rev-parse", "HEAD", cwd=dst) if os.path.isdir(dst) else None
        first = ""
        lic = os.path.join(dst, "LICENSE")
        if os.path.isfile(lic):
            with open(lic, errors="replace") as f:
                first = next((ln.strip() for ln in f if ln.strip()), "")
        has = os.path.isfile(os.path.join(dst, "signalsets", "v3", "default.json"))
        rows.append((name, (r.get("license") or {}).get("spdx_id") or "", first, sha or "", int(has)))
        if i % 50 == 0:
            print(f"  {i}/{len(repos)}", flush=True)
    with open(os.path.join(OUT, "LICENSES.tsv"), "w") as f:
        f.write("repo\tlicense\tlicense_file\tcommit\thas_signalset\n")
        for row in rows:
            f.write("\t".join(map(str, row)) + "\n")
    lic = {}
    for row in rows:
        lic[row[1] or "(none)"] = lic.get(row[1] or "(none)", 0) + 1
    with open(os.path.join(OUT, "ATTRIBUTION.md"), "w") as f:
        f.write("# OBDb signal definitions\n\n"
                f"Source: https://github.com/OBDb ({len(rows)} repositories, fetched {time.strftime('%Y-%m-%d')}).\n"
                "Licenses (GitHub's reading of each repo's LICENSE): "
                + ", ".join(f"{k} x{v}" for k, v in sorted(lic.items())) + ".\n\n"
                "CC-BY-SA-4.0: attribution to the OBDb contributors; anything built from this data (kb/obdb/obdb.db, the\n"
                "telem_* rows with source 'obdb') is shared under the same license. Per-repo commits: LICENSES.tsv.\n"
                "Changes made: signal definitions copied into SQLite tables, nothing edited.\n")
    print(f"done: {sum(r[4] for r in rows)} with a signalset; licenses {lic}", flush=True)


if __name__ == "__main__":
    main()
