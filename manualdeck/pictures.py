"""
Pictures for the viewer. CHARM page pictures live in the 650 GB images LMDB on an external drive (CHARM_LMDB), handed out one at a
time by tools/charm_pic_server.py (127.0.0.1 on the PC, Tailscale for the deck). A picture fetched once is kept in
cache/charm/ (the same cache the Home app uses, app/charm_pics.cache_path), so it shows offline afterwards.
Nothing here writes to kb/ or the LMDB.
"""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from .store import ROOT

import charm_pics

CACHE = os.path.join(ROOT, "cache")
LMDB = os.environ.get("CHARM_LMDB", "")
MAGIC = (b"\x89PNG", b"GIF8", b"\xff\xd8\xff", b"RIFF", b"BM", b"II*\x00", b"MM\x00*")
_down = {}
_env = {}


def is_picture(data):
    """Only picture bytes are cached: another program answering on the port (seen 11-28: a web page on
    127.0.0.1:8765) must not end up in cache/charm as a 'picture'."""
    return bool(data) and data[:4].startswith(MAGIC) or data[:3] == b"\xff\xd8\xff"


def _lmdb_get(name):
    """The picture straight from the CHARM images LMDB when CHARM_LMDB points at it on this machine (read-only,
    no lock, the same way charm_pic_server.py opens it). None when it isn't here or has no such key."""
    if not LMDB or not os.path.isfile(os.path.join(LMDB, "data.mdb")):
        return None
    try:
        import lmdb
        if "env" not in _env:
            _env["env"] = lmdb.open(LMDB, readonly=True, lock=False, readahead=False, max_readers=16, subdir=True)
        key = name[len("/images"):] if name.startswith("/images/") else name
        with _env["env"].begin(buffers=False) as txn:
            return txn.get(key.encode("utf-8"))
    except Exception:
        return None


def _save(name, data):
    p = charm_pics.cache_path(CACHE, name)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, p)
    return p


def server_urls():
    """Picture servers to try, in order: the app config's pic_url, then this machine."""
    urls = []
    try:
        with open(os.path.join(ROOT, "app", "config.json")) as f:
            u = json.load(f).get("pic_url")
        if u:
            urls.append(u)
    except (OSError, ValueError):
        pass
    for u in ("http://127.0.0.1:8765",):
        if u not in urls:
            urls.append(u)
    return urls


def cached(name):
    p = charm_pics.cache_path(CACHE, name)
    if not os.path.isfile(p):
        return None
    with open(p, "rb") as f:
        return p if is_picture(f.read(8)) else None


def fetch(names, timeout=6):
    """Fetch the CHARM pictures not cached yet. Returns ({name: local path}, problem or '')."""
    have, why = {}, ""
    for n in names:
        p = cached(n)
        if p:
            have[n] = p
            continue
        data = _lmdb_get(n)
        if data and is_picture(data):
            have[n] = _save(n, data)
            continue
        for url in server_urls():
            if _down.get(url, 0) > time.time():
                why = why or "CHARM pictures unavailable (picture server not answering, CHARM_LMDB not set or not mounted)"
                continue
            try:
                q = urllib.parse.urlencode({"k": n})
                with urllib.request.urlopen(f"{url.rstrip('/')}/img?{q}", timeout=timeout) as r:
                    data = r.read()
            except urllib.error.HTTPError as e:
                why = "picture not in the CHARM image set" if e.code == 404 else f"picture server said {e.code}"
                break
            except OSError:
                _down[url] = time.time() + 60
                why = "CHARM pictures unavailable (picture server not answering, CHARM_LMDB not set or not mounted)"
                continue
            if not is_picture(data):
                _down[url] = time.time() + 600
                why = "CHARM pictures unavailable (picture server not answering, CHARM_LMDB not set or not mounted)"
                continue
            have[n] = _save(n, data)
            break
    return have, why
