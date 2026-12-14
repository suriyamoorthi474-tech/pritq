"""PDF / ad image files-a Supabase Storage-la vaikkum.

.env-la SUPABASE_URL + SUPABASE_SECRET_KEY irundhaa Storage, illana pazhaya maathiri local folder.
Key server-la mattum irukkanum (customer page / shop PC-la podadheenga).
"""
import datetime
import os

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
KEY = os.environ.get("SUPABASE_SECRET_KEY", "").strip()
BUCKET = os.environ.get("SUPABASE_BUCKET", "printfiles").strip()
if bool(URL) != bool(KEY):
    raise RuntimeError("SUPABASE_URL, SUPABASE_SECRET_KEY rendum .env-la podunga")
ON = bool(URL)
TIMEOUT = 60

_http = requests.Session()
# summa irundha connection-a remote side cut pannidum (Windows error 10054): pudhu connection-la thirumba try.
# Upload x-upsert, so POST-um thirumba anuppalaam
_retry = HTTPAdapter(max_retries=Retry(total=3, backoff_factor=0.5, allowed_methods=None))
_http.mount("https://", _retry)
_http.mount("http://", _retry)
if ON:
    _http.headers["apikey"] = KEY
    if KEY.startswith("eyJ"):                       # pazhaya service_role (JWT) key
        _http.headers["Authorization"] = f"Bearer {KEY}"


def _key(folder, name):
    return f"{os.path.basename(folder)}/{os.path.basename(name)}"


def _object(folder, name):
    return f"{URL}/storage/v1/object/{BUCKET}/{_key(folder, name)}"


def _missing(r):
    return r.status_code == 404 or (r.status_code == 400 and "not_found" in r.text.lower().replace(" ", "_"))


def init():
    """Private bucket illana create pannum."""
    if not ON:
        return
    r = _http.get(f"{URL}/storage/v1/bucket/{BUCKET}", timeout=TIMEOUT)
    if r.ok:
        if r.json().get("public"):
            raise RuntimeError(f"Bucket '{BUCKET}' public-a irukku. Supabase-la private aakkunga")
        return
    r = _http.post(f"{URL}/storage/v1/bucket", timeout=TIMEOUT,
                   json={"id": BUCKET, "name": BUCKET, "public": False})
    if not r.ok and "exist" not in r.text.lower():
        raise RuntimeError(f"Supabase Storage connect aagala ({r.status_code}): {r.text[:200]}")


def put(folder, name):
    """Local file-a upload panni, local copy-a azhikkum. Fail aanaa exception."""
    if not ON:
        return
    path = os.path.join(folder, name)
    ext = name.rsplit(".", 1)[-1].lower()
    mime = {"pdf": "application/pdf", "png": "image/png",
            "jpg": "image/jpeg", "webp": "image/webp"}.get(ext, "application/octet-stream")
    with open(path, "rb") as fh:
        r = _http.post(_object(folder, name), data=fh.read(), timeout=TIMEOUT,
                       headers={"Content-Type": mime, "x-upsert": "true"})
    if not r.ok:
        raise RuntimeError(f"Storage upload fail ({r.status_code}): {r.text[:200]}")
    os.remove(path)


def read(folder, name):
    """File bytes. Illana None."""
    if not name:
        return None
    if ON:
        r = _http.get(_object(folder, name), timeout=TIMEOUT)
        if r.ok:
            return r.content
        if not _missing(r):
            raise RuntimeError(f"Storage download fail ({r.status_code}): {r.text[:200]}")
    try:
        with open(os.path.join(folder, name), "rb") as fh:
            return fh.read()
    except (FileNotFoundError, IsADirectoryError, PermissionError):
        return None


def exists(folder, name):
    """File irukka nu mattum paakkum (download pannaadhu)."""
    if not name:
        return False
    if ON:
        r = _http.post(f"{URL}/storage/v1/object/list/{BUCKET}", timeout=TIMEOUT,
                       json={"prefix": os.path.basename(folder), "search": name, "limit": 10})
        r.raise_for_status()
        if any(x.get("name") == name for x in r.json()):
            return True
    return os.path.isfile(os.path.join(folder, name))


def fetch(folder, name):
    """Edit panna local-ku kondu varum. Return: path, illana None."""
    data = read(folder, name)
    if data is None:
        return None
    path = os.path.join(folder, name)
    with open(path, "wb") as fh:
        fh.write(data)
    return path


def listing(folder):
    """[(name, size, modified epoch)]"""
    if not ON:
        out = []
        for e in os.scandir(folder):
            try:
                if e.is_file():
                    info = e.stat()
                    out.append((e.name, info.st_size, info.st_mtime))
            except FileNotFoundError:
                continue
        return out
    out, offset = [], 0
    while True:
        r = _http.post(f"{URL}/storage/v1/object/list/{BUCKET}", timeout=TIMEOUT,
                       json={"prefix": os.path.basename(folder), "limit": 1000, "offset": offset})
        r.raise_for_status()
        rows = r.json()
        for x in rows:
            if not x.get("id"):                       # sub folder
                continue
            when = x.get("updated_at") or x.get("created_at")
            stamp = datetime.datetime.fromisoformat(when.replace("Z", "+00:00")).timestamp()
            out.append((x["name"], (x.get("metadata") or {}).get("size", 0), stamp))
        if len(rows) < 1000:
            return out
        offset += 1000


def delete(folder, name):
    """Local-um Storage-um. Net problem-na vittudum; apram cleanup azhikkum."""
    if not name:
        return
    try:
        os.remove(os.path.join(folder, name))
    except OSError:
        pass
    if ON:
        try:
            r = _http.delete(_object(folder, name), timeout=TIMEOUT)
            if not r.ok and not _missing(r):
                print(f"Storage delete fail ({r.status_code}): {name}")
        except requests.RequestException as e:
            print(f"Storage delete fail: {name}: {e}")