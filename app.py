import os, re, json, time, uuid, secrets, shutil, sqlite3, threading, math, datetime, random
from flask import (Flask, request, jsonify, render_template, render_template_string,
                   send_file, abort, session, redirect, url_for)
from werkzeug.security import generate_password_hash, check_password_hash
from pypdf import PdfReader, PdfWriter, Transformation
from converter import to_pdf, ALLOWED
from checker import fix_photo, check_pdf, warnings_text
import layouts
import advertise
from markupsafe import escape

BASE = os.path.dirname(os.path.abspath(__file__))
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(BASE, ".env"))
except ImportError:
    print("python-dotenv install aagala: pip install python-dotenv")

app = Flask(__name__)
UPLOADS = os.path.join(BASE, "uploads")
DB = os.path.join(BASE, "orders.db")
os.makedirs(UPLOADS, exist_ok=True)
ADS_DIR = os.path.join(BASE, "ad_images")      # ad images thani folder (uploads cleanup-la azhiyaadhu)
os.makedirs(ADS_DIR, exist_ok=True)

app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-change-me")
SUPER_PASSWORD = os.environ.get("SUPER_PASSWORD", "")          # blank = super admin off
DEFAULT_ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin123")
DEFAULT_AGENT_KEY = os.environ.get("AGENT_KEY", "change-me")
SUPER_UPI = os.environ.get("SUPER_UPI", "").strip()          # owners coin recharge-ku kaasu anuppura UPI ID
COIN_PRICE = float(os.environ.get("COIN_PRICE", "1"))        # 1 coin = evlo rupees
PLATFORM_FEE = float(os.environ.get("PLATFORM_FEE", "1"))    # customer-ku oru file-ku (coin on aana shop mattum)
EXPRESS_SHARE = float(os.environ.get("EXPRESS_SHARE", "50"))   # express fee-la super admin pangu (%)
REQUIRE_AGENT = os.environ.get("REQUIRE_AGENT", "0") == "1"    # 1 = agent offline na shop auto close
AGENT_TIMEOUT = 90          # seconds
STUCK_AFTER = 300           # printing-la 5 min mela nikkudhuna requeue
MAX_ATTEMPTS = 3
FILE_TTL = 24 * 3600        # 24 hr-ku mela ulla files delete
ORPHAN_AFTER = 3600         # order-oda link illaadha file 1 hr-ku mela irundha delete (upload nadakkura file thodaadhu)
CLEANUP_EVERY = 600         # cleanup evlo seconds-ku oru thadava odum
DONE_VISIBLE_MIN = 30       # printed / cancelled orders owner list-la evlo min theriyum
READY_VISIBLE_HR = 12       # Ready (kudukkala) orders list-la evlo hr theriyum (card count-um idhe dhaan)
PAGES_PER_MIN = float(os.environ.get("PAGES_PER_MIN", "15"))   # ETA estimate-ku (printer speed)
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024
MAX_FILES = 20              # oru order-la max files
COUPONS_PER_ORDER = 1      # paid aana oru order-ku super admin create panna coupons-la irundhu ORU random coupon mattum


# ---------------- database ----------------
def db():
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    return c


def add_col(c, table, name, decl):
    cols = [r["name"] for r in c.execute(f"PRAGMA table_info({table})")]
    if name not in cols:
        c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def init_db():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS shops(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT, slug TEXT UNIQUE, phone TEXT DEFAULT '',
            agent_key TEXT UNIQUE, password_hash TEXT,
            bw_rate REAL DEFAULT 1.0, color_rate REAL DEFAULT 5.0,
            duplex_discount REAL DEFAULT 0.2, max_pages INTEGER DEFAULT 100,
            shop_open INTEGER DEFAULT 1, auto_queue INTEGER DEFAULT 1,
            status TEXT DEFAULT 'active',
            agent_seen REAL DEFAULT 0, printer_problem TEXT DEFAULT '',
            created TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        # customer star rating: oru order-ku oru rating
        c.execute("""CREATE TABLE IF NOT EXISTS ratings(
            order_id INTEGER PRIMARY KEY, shop_id INTEGER, stars INTEGER,
            created TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        c.execute("""CREATE TABLE IF NOT EXISTS orders(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            token TEXT, filename TEXT, stored TEXT,
            pages INTEGER, color TEXT, sides TEXT, copies INTEGER,
            price REAL, status TEXT DEFAULT 'queued',
            created TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        add_col(c, "orders", "note", "TEXT DEFAULT ''")
        add_col(c, "orders", "warn", "TEXT DEFAULT ''")
        add_col(c, "orders", "shop_id", "INTEGER DEFAULT 1")
        add_col(c, "orders", "attempts", "INTEGER DEFAULT 0")
        add_col(c, "orders", "started", "REAL DEFAULT 0")
        add_col(c, "orders", "hidden", "INTEGER DEFAULT 0")
        add_col(c, "orders", "addons", "TEXT DEFAULT ''")
        add_col(c, "orders", "priority", "INTEGER DEFAULT 0")
        add_col(c, "orders", "nup", "INTEGER DEFAULT 1")
        add_col(c, "orders", "delivered_at", "TIMESTAMP")
        add_col(c, "orders", "paid", "INTEGER DEFAULT 0")
        add_col(c, "orders", "pay_mode", "TEXT DEFAULT ''")
        add_col(c, "orders", "paid_at", "TIMESTAMP")
        add_col(c, "orders", "place", "TEXT DEFAULT ''")      # home / shop
        add_col(c, "orders", "parts", "TEXT DEFAULT ''")      # ovvoru file-oda pages (edit-ku)
        add_col(c, "orders", "specs", "TEXT DEFAULT ''")      # ovvoru file: name, pages, colour, copies
        add_col(c, "shops", "username", "TEXT DEFAULT ''")
        add_col(c, "shops", "photo_rate", "REAL DEFAULT 30")
        add_col(c, "shops", "area", "TEXT DEFAULT ''")
        add_col(c, "shops", "address", "TEXT DEFAULT ''")
        add_col(c, "shops", "lat", "REAL")
        add_col(c, "shops", "lng", "REAL")
        add_col(c, "shops", "bulk_min", "INTEGER DEFAULT 0")
        add_col(c, "shops", "bulk_bw", "REAL DEFAULT 0")
        add_col(c, "shops", "bulk_color", "REAL DEFAULT 0")
        add_col(c, "shops", "addon_staple", "REAL DEFAULT 0")
        add_col(c, "shops", "addon_spiral", "REAL DEFAULT 0")
        add_col(c, "shops", "addon_lam", "REAL DEFAULT 0")
        add_col(c, "shops", "express_fee", "REAL DEFAULT 0")
        add_col(c, "orders", "express_amt", "REAL DEFAULT 0")   # indha order-la vaangina express fee
        c.execute("""CREATE TABLE IF NOT EXISTS coupons(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT, kind TEXT, value REAL, min_amount REAL DEFAULT 0,
            valid_days INTEGER DEFAULT 30, shop_id INTEGER DEFAULT 0,
            active INTEGER DEFAULT 1,
            created TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        c.execute("""CREATE TABLE IF NOT EXISTS coupon_issues(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            coupon_id INTEGER, code TEXT UNIQUE, order_id INTEGER,
            expires TIMESTAMP, used INTEGER DEFAULT 0, used_at TIMESTAMP,
            created TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(coupon_id, order_id))""")
        # brand (GPay etc.) coupons: unique code pool
        c.execute("""CREATE TABLE IF NOT EXISTS brand_codes(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            coupon_id INTEGER, code TEXT, issue_id INTEGER,
            UNIQUE(coupon_id, code))""")
        add_col(c, "coupons", "brand", "TEXT DEFAULT ''")
        add_col(c, "coupons", "details", "TEXT DEFAULT ''")
        add_col(c, "coupons", "link", "TEXT DEFAULT ''")
        add_col(c, "coupons", "shared_code", "TEXT DEFAULT ''")
        add_col(c, "coupon_issues", "reward_code", "TEXT DEFAULT ''")
        # pazhaya DB-la order_id UNIQUE irukkum: oru order-ku pala coupons kudukka adha maathuvom
        old_sql = (c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='coupon_issues'")
                   .fetchone() or [""])[0] or ""
        if "order_id INTEGER UNIQUE" in old_sql:
            c.execute("ALTER TABLE coupon_issues RENAME TO coupon_issues_old")
            c.execute("""CREATE TABLE coupon_issues(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                coupon_id INTEGER, code TEXT UNIQUE, order_id INTEGER,
                expires TIMESTAMP, used INTEGER DEFAULT 0, used_at TIMESTAMP,
                created TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                reward_code TEXT DEFAULT '',
                UNIQUE(coupon_id, order_id))""")
            c.execute("""INSERT INTO coupon_issues(id,coupon_id,code,order_id,expires,used,used_at,created,reward_code)
                         SELECT id,coupon_id,code,order_id,expires,used,used_at,created,COALESCE(reward_code,'')
                         FROM coupon_issues_old""")
            c.execute("DROP TABLE coupon_issues_old")
        c.execute("CREATE INDEX IF NOT EXISTS idx_issue_order ON coupon_issues(order_id)")
        # coins: coin_cost = oru file-ku evlo coin (0 = andha shop-ku coin system off)
        add_col(c, "shops", "coins", "INTEGER DEFAULT 0")
        add_col(c, "shops", "coin_cost", "INTEGER DEFAULT 0")
        # paid "Featured" (Ad) shop: indha date varai
        add_col(c, "shops", "featured_until", "TEXT DEFAULT ''")
        c.execute("""CREATE TABLE IF NOT EXISTS featured_log(
            id INTEGER PRIMARY KEY AUTOINCREMENT, shop_id INTEGER, days INTEGER, amount REAL,
            until TEXT, created TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        add_col(c, "orders", "coins_used", "INTEGER DEFAULT 0")
        c.execute("""CREATE TABLE IF NOT EXISTS coin_log(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_id INTEGER, change INTEGER, balance INTEGER, reason TEXT,
            created TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        # file vandhadhum coin kazhiyum, cancel aanaalum refund illa (pazhaya refund trigger-a edukkurom)
        c.execute("DROP TRIGGER IF EXISTS coin_refund")
        add_col(c, "shops", "upi_id", "TEXT DEFAULT ''")      # customer kaasu neraa owner-ku
        add_col(c, "orders", "fee", "REAL DEFAULT 0")
        # landing page-la irundhu varra "shop join" requests
        c.execute("""CREATE TABLE IF NOT EXISTS join_requests(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_name TEXT, owner TEXT, phone TEXT, area TEXT, address TEXT DEFAULT '',
            printer TEXT DEFAULT '', daily TEXT DEFAULT '', message TEXT DEFAULT '',
            done INTEGER DEFAULT 0, created TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        # local ads: super admin enga / entha area-la kaattanum nu mudivu pannuvaar
        c.execute("""CREATE TABLE IF NOT EXISTS ads(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT, text TEXT DEFAULT '', link TEXT DEFAULT '', image TEXT DEFAULT '',
            places TEXT DEFAULT '', areas TEXT DEFAULT '', starts TEXT DEFAULT '', ends TEXT DEFAULT '',
            active INTEGER DEFAULT 1, views INTEGER DEFAULT 0, clicks INTEGER DEFAULT 0,
            created TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        # pazhaya single-shop data -> shop #1
        if not c.execute("SELECT 1 FROM shops LIMIT 1").fetchone():
            c.execute("""INSERT INTO shops(name,slug,agent_key,password_hash)
                         VALUES(?,?,?,?)""",
                      ("My Shop", "default", DEFAULT_AGENT_KEY,
                       generate_password_hash(DEFAULT_ADMIN_PASSWORD)))
            try:
                old = {r["k"]: r["v"] for r in c.execute("SELECT k,v FROM settings")}
                for k in ("bw_rate", "color_rate", "duplex_discount", "max_pages"):
                    if k in old:
                        c.execute(f"UPDATE shops SET {k}=? WHERE id=1", (float(old[k]),))
            except sqlite3.OperationalError:
                pass
        c.execute("UPDATE shops SET username='admin' WHERE id=1 AND (username IS NULL OR username='')")
        c.execute("UPDATE shops SET username=slug WHERE username IS NULL OR username=''")


def get_shop(slug):
    with db() as c:
        s = c.execute("SELECT * FROM shops WHERE slug=?", (slug,)).fetchone()
    if not s:
        abort(404)
    return s


def shop_is_open(s):
    if s["status"] != "active" or not s["shop_open"]:
        return False
    if REQUIRE_AGENT and time.time() - (s["agent_seen"] or 0) > AGENT_TIMEOUT:
        return False
    return True


def calc_price(s, pages, color, sides, copies):
    per = s["bw_rate"] if color == "bw" else s["color_rate"]
    # bulk rate: total pages (pages x copies) bulk_min-ku mela pona kammi rate
    bmin = s["bulk_min"] or 0
    if bmin > 0 and pages * copies >= bmin:
        b = s["bulk_bw"] if color == "bw" else s["bulk_color"]
        if b and b > 0:
            per = b
    if sides == "double":
        per -= s["duplex_discount"]
    return round(max(per, 0) * pages * copies, 2)


def platform_fee(s, nfiles):
    return round(PLATFORM_FEE * nfiles, 2) if (s["coin_cost"] or 0) > 0 else 0


# ---------------- star rating + best seller ----------------
BEST_DAYS = 30          # evlo naal orders vechu best seller
BEST_MIN = 5            # kammi patcham evlo orders irundhaa dhaan badge


def shop_ratings(c):
    """{shop_id: (average, evlo per)}"""
    rows = c.execute("SELECT shop_id, AVG(stars) a, COUNT(*) n FROM ratings GROUP BY shop_id").fetchall()
    return {r["shop_id"]: (round(r["a"], 1), r["n"]) for r in rows}


def best_seller_id(c):
    """Kadaisi BEST_DAYS naal-la adhigam online orders mudicha active shop (walk-in serkkaadhu)."""
    r = c.execute("""SELECT o.shop_id, COUNT(*) n FROM orders o JOIN shops s ON s.id=o.shop_id
                     WHERE s.status='active' AND o.status IN ('ready','delivered') AND o.filename!=?
                       AND o.created >= datetime('now', ?)
                     GROUP BY o.shop_id ORDER BY n DESC, o.shop_id LIMIT 1""",
                  (WALKIN, f"-{BEST_DAYS} days")).fetchone()
    return r["shop_id"] if r and r["n"] >= BEST_MIN else None


# ---------------- coupons ----------------
def coupon_text(kind, value, min_amount=0):
    off = f"{value:g}% off" if kind == "percent" else f"₹{value:g} off"
    return off + (f" (min order ₹{min_amount:g})" if min_amount else "")


def issue_coupon(c, order):
    """Order paid aana udane: active coupons-la irundhu COUPONS_PER_ORDER random coupons
    (own discount / brand reward). Oru coupon oru order-ku oru thadava mattum."""
    if c.execute("SELECT 1 FROM coupon_issues WHERE order_id=?", (order["id"],)).fetchone():
        return
    cands = c.execute("""SELECT * FROM coupons k WHERE active=1 AND shop_id IN (0,?)
                         AND (kind!='brand' OR COALESCE(shared_code,'')!=''
                              OR EXISTS(SELECT 1 FROM brand_codes b
                                        WHERE b.coupon_id=k.id AND b.issue_id IS NULL))
                         ORDER BY RANDOM()""", (order["shop_id"],)).fetchall()
    given = 0
    for k in cands:
        if given >= COUPONS_PER_ORDER:
            break
        reward, pool_id = "", None
        if k["kind"] == "brand":
            if k["shared_code"]:
                reward = k["shared_code"]
            else:
                b = c.execute("SELECT id, code FROM brand_codes WHERE coupon_id=? "
                              "AND issue_id IS NULL LIMIT 1", (k["id"],)).fetchone()
                if not b:
                    continue
                reward, pool_id = b["code"], b["id"]
        for _ in range(5):
            code = "CP" + secrets.token_hex(3).upper()
            try:
                cur = c.execute("INSERT INTO coupon_issues(coupon_id,code,order_id,expires,reward_code) "
                                "VALUES(?,?,?,datetime('now', ?),?)",
                                (k["id"], code, order["id"],
                                 f"+{int(k['valid_days'] or 30)} days", reward))
            except sqlite3.IntegrityError:
                continue
            if pool_id and c.execute("UPDATE brand_codes SET issue_id=? WHERE id=? AND issue_id IS NULL",
                                     (cur.lastrowid, pool_id)).rowcount == 0:
                c.execute("DELETE FROM coupon_issues WHERE id=?", (cur.lastrowid,))
                break           # andha code vera order-ku poiduchu, next coupon try pannu
            given += 1
            break


def find_coupon(c, s, code, price):
    """(row, discount, error). Code valid-ah, use aagaadhadha, expire aagaadhadha, min order ok-ah."""
    code = "".join(ch for ch in (code or "").upper() if ch.isalnum())[:12]
    if not code:
        return None, 0.0, None
    row = c.execute("""SELECT i.id, k.kind, k.value, k.min_amount FROM coupon_issues i
                       JOIN coupons k ON k.id=i.coupon_id
                       WHERE i.code=? AND i.used=0 AND i.expires>datetime('now')
                         AND k.kind IN ('percent','flat')
                         AND k.shop_id IN (0,?)""", (code, s["id"])).fetchone()
    if not row:
        return None, 0.0, "Coupon thappu / mudinjidhu / already use aayiduchu"
    if price < (row["min_amount"] or 0):
        return None, 0.0, f"Indha coupon-ku minimum order ₹{row['min_amount']:g} venum"
    off = price * row["value"] / 100 if row["kind"] == "percent" else row["value"]
    return row, round(min(off, price), 2), None


def coupon_report():
    with db() as c:
        return c.execute("""SELECT k.*, COALESCE(sh.name,'Ellaa shops') shop_name,
                   (SELECT COUNT(*) FROM coupon_issues WHERE coupon_id=k.id) issued,
                   (SELECT COUNT(*) FROM coupon_issues WHERE coupon_id=k.id AND used=1) used,
                   (SELECT COUNT(*) FROM brand_codes WHERE coupon_id=k.id) total_codes,
                   (SELECT COUNT(*) FROM brand_codes WHERE coupon_id=k.id AND issue_id IS NULL) left_codes
                FROM coupons k LEFT JOIN shops sh ON sh.id=k.shop_id
                ORDER BY k.id DESC""").fetchall()


WALKIN = "Walk-in xerox"
# key: (label, shop column, "copy" = ovvoru copy-kum, "page" = ovvoru page-kum)
ADDONS = {"staple": ("Stapling", "addon_staple", "copy"),
          "spiral": ("Spiral binding", "addon_spiral", "copy"),
          "lam": ("Lamination", "addon_lam", "page")}


def read_addons(s):
    """Form-la select panna add-ons (shop-la rate > 0 irukkuradhu mattum)."""
    raw = []
    for v in request.form.getlist("addons"):
        raw += v.split(",")
    return [k for k in ADDONS if k in raw and (s[ADDONS[k][1]] or 0) > 0]


def addon_cost(s, keys, pages, copies):
    total = 0.0
    for k in keys:
        _, col, per = ADDONS[k]
        total += (s[col] or 0) * copies * (pages if per == "page" else 1)
    return round(total, 2)


def order_price(s, counts, color, sides, copies, addons, express):
    """Upload-kum owner edit-kum ore price kanakku. counts = ovvoru file-oda pages."""
    pages = sum(counts)
    price = calc_price(s, pages, color, sides, copies)
    if sides == "double" and 1 in counts:       # 1 page file-ku duplex discount illa
        extra = (calc_price(s, pages, color, "single", copies) - price) / pages
        price = round(price + extra * counts.count(1), 2)
    if addons:
        price = round(price + addon_cost(s, addons, pages, copies), 2)
    if express:
        price = round(price + s["express_fee"], 2)
    return price


def is_mixed(items):
    return len({(x["color"], x["copies"]) for x in items}) > 1


def items_price(s, items, sides, addons, express):
    """items = [{pages, color, copies}] (ovvoru file). Ellaam ore setting-na pazhaya kanakku dhaan."""
    if not is_mixed(items):
        return order_price(s, [x["pages"] for x in items], items[0]["color"], sides,
                           items[0]["copies"], addons, express)
    total = sum(x["pages"] * x["copies"] for x in items)
    bulk = (s["bulk_min"] or 0) > 0 and total >= s["bulk_min"]      # bulk: order motha pages
    price = 0.0
    for x in items:
        bw = x["color"] == "bw"
        per = s["bw_rate"] if bw else s["color_rate"]
        b = s["bulk_bw"] if bw else s["bulk_color"]
        if bulk and b and b > 0:
            per = b
        if sides == "double" and x["pages"] > 1:
            per -= s["duplex_discount"]
        price += max(per, 0) * x["pages"] * x["copies"]
    sets = max(x["copies"] for x in items)      # staple / spiral: adhigapatcha copies kanakku
    for k in addons:
        _, col, unit = ADDONS[k]
        price += (s[col] or 0) * (total if unit == "page" else sets)
    if express:
        price += s["express_fee"]
    return round(price, 2)


def order_fields(items):
    """DB-la podura (pages, color, copies). Mixed-na pages = motham print aagura pages, copies = 1."""
    if is_mixed(items):
        return sum(x["pages"] * x["copies"] for x in items), "mixed", 1
    return sum(x["pages"] for x in items), items[0]["color"], items[0]["copies"]


MAX_ITEMS = 30      # oru order-la max pieces (separator slip-la ellaam kaattanum)


def colour_runs(n, flagged, base):
    """n pages-la 'flagged' (0-based) pages opposite colour. Thodarchiyaana same colour = oru piece.
    Return: [[start, count, colour], ...]"""
    other = "color" if base == "bw" else "bw"
    runs = []
    for k in range(n):
        c = other if k in flagged else base
        if runs and runs[-1][2] == c:
            runs[-1][1] += 1
        else:
            runs.append([k, 1, c])
    return runs


@app.template_filter("specs")
def load_specs(text):
    try:
        return json.loads(text) if text else []
    except (TypeError, ValueError):
        return []


def addon_note(keys):
    return ("ADD-ON: " + ", ".join(ADDONS[k][0] for k in keys) + ". ") if keys else ""


# ---------------- pdf helpers ----------------
def parse_range(text, total):
    text = text.replace(" ", "")
    if not text:
        return list(range(total))
    picked = set()
    for part in text.split(","):
        a, dash, b = part.partition("-")
        start = int(a)
        end = int(b) if dash else start
        if not 1 <= start <= end <= total:
            raise ValueError("bad range")
        picked.update(range(start - 1, end))
    return sorted(picked)


def keep_pages(path, picked):
    reader = PdfReader(path)
    writer = PdfWriter()
    for i in picked:
        writer.add_page(reader.pages[i])
    with open(path + ".tmp", "wb") as out:
        writer.write(out)
    os.replace(path + ".tmp", path)


def needs_blank(i, n, files, duplex, copies):
    """i-th file (n pages) apram blank page venuma? (kadaisi file-ku copies 1-ku mela irundha mattum)"""
    return bool(duplex and n % 2 and (i < files - 1 or (copies > 1 and files > 1)))


def add_part(writer, pgs, blank):
    for pg in pgs:
        writer.add_page(pg)
    if blank:
        last = writer.pages[-1]
        w, h = float(last.mediabox.width), float(last.mediabox.height)
        if last.rotation % 180 == 90:
            w, h = h, w
        writer.add_blank_page(width=w, height=h)


def remerge(path, counts, old, new):
    """Serntha PDF-a pudhu (duplex, copies)-ku etha maari blank pages maathi thirumba ezhudhum."""
    pgs = list(PdfReader(path).pages)
    writer = PdfWriter()
    at = 0
    for i, n in enumerate(counts):
        part = pgs[at:at + n]
        at += n + needs_blank(i, n, len(counts), *old)
        add_part(writer, part, needs_blank(i, n, len(counts), *new))
    if at != len(pgs):
        raise ValueError("page count match aagala")
    with open(path + ".tmp", "wb") as out:
        writer.write(out)
    os.replace(path + ".tmp", path)


def merge_parts(parts, out_path, duplex, copies):
    """Pala PDF-a oru PDF-a serkkum. Double side-na ovvoru file-um pudhu paper-la aarambikkum."""
    writer = PdfWriter()
    for i, part in enumerate(parts):
        pgs = PdfReader(part).pages
        add_part(writer, pgs, needs_blank(i, len(pgs), len(parts), duplex, copies))
    with open(out_path, "wb") as out:
        writer.write(out)


def fit_page(sheet, src, x0, y0, cw, ch, m):
    """src page-a sheet-la (x0, y0, cw x ch) edathukkulla fit panni nadula vaikkum."""
    if src.get("/Rotate"):
        src.transfer_rotation_to_content()
    box = src.mediabox
    pw, ph = float(box.width), float(box.height)
    sc = min((cw - 2 * m) / pw, (ch - 2 * m) / ph)
    x = x0 + (cw - pw * sc) / 2 - float(box.left) * sc
    y = y0 + (ch - ph * sc) / 2 - float(box.bottom) * sc
    sheet.merge_transformed_page(src, Transformation().scale(sc, sc).translate(x, y))


def nup_pages(path, n):
    """N pages-a oru sheet-la serkkum. 2 = A4 landscape (side by side), 4 = A4 portrait (2x2)."""
    reader = PdfReader(path)
    W, H = 595.28, 841.89
    sw, sh = (H, W) if n == 2 else (W, H)
    cols = 2
    rows = n // cols
    cw, ch = sw / cols, sh / rows
    writer = PdfWriter()
    pgs = list(reader.pages)
    for start in range(0, len(pgs), n):
        sheet = writer.add_blank_page(width=sw, height=sh)
        for i, src in enumerate(pgs[start:start + n]):
            col, row = i % cols, i // cols
            fit_page(sheet, src, col * cw, sh - (row + 1) * ch, cw, ch, 10)
    with open(path + ".tmp", "wb") as out:
        writer.write(out)
    os.replace(path + ".tmp", path)


def orient_pages(path, orient):
    """Ellaa pages-um A4 portrait / landscape sheet-la fit aagum (content thirumbaadhu)."""
    W, H = 595.28, 841.89
    if orient == "landscape":
        W, H = H, W
    writer = PdfWriter()
    for src in list(PdfReader(path).pages):
        fit_page(writer.add_blank_page(width=W, height=H), src, 0, 0, W, H, 0)
    with open(path + ".tmp", "wb") as out:
        writer.write(out)
    os.replace(path + ".tmp", path)


def image_pdf(src, out, orient):
    """Photo-a neraa A4 portrait / landscape page-la fit pannum (200 dpi)."""
    from PIL import Image, ImageOps
    W, H, m = 1654, 2339, 50
    if orient == "landscape":
        W, H = H, W
    with Image.open(src) as raw:
        im = ImageOps.exif_transpose(raw).convert("RGBA")
    sc = min((W - 2 * m) / im.width, (H - 2 * m) / im.height)
    im = im.resize((max(1, round(im.width * sc)), max(1, round(im.height * sc))))
    page = Image.new("RGB", (W, H), "white")
    page.paste(im, ((W - im.width) // 2, (H - im.height) // 2), im)
    page.save(out, "PDF", resolution=200)


def blank_pages(path):
    """Text / image / annotation illaadha, content-um illaadha pages (Word-la vara extra blank pages)."""
    out = []
    for i, p in enumerate(PdfReader(path).pages, 1):
        try:
            if (p.extract_text() or "").strip() or p.get("/Annots"):
                continue
            res = p.get("/Resources")
            res = res.get_object() if res is not None else {}
            xo = res.get("/XObject")
            if xo is not None and len(xo.get_object()) > 0:
                continue
            data = p.get_contents()
            if (len(data.get_data()) if data is not None else 0) < 60:
                out.append(i)
        except Exception:
            continue
    return out


def remove_file(stored):
    if not stored:          # walk-in orders-la file illa
        return
    try:
        os.remove(os.path.join(UPLOADS, stored))
    except FileNotFoundError:
        pass


# ---------------- customer side ----------------
@app.errorhandler(413)
def too_big(e):
    return jsonify(error="Files motham 25 MB-ku mela irukku"), 413


@app.route("/shops")
def home():
    with db() as c:
        rows = c.execute("SELECT * FROM shops WHERE status='active' ORDER BY name").fetchall()
        ratings, best = shop_ratings(c), best_seller_id(c)
    shops = [dict(rating=ratings.get(r["id"], (0, 0))[0], nrating=ratings.get(r["id"], (0, 0))[1],
                  best=r["id"] == best, featured=is_featured(r), name=r["name"], slug=r["slug"], area=r["area"] or "", address=r["address"] or "",
                  lat=r["lat"], lng=r["lng"], open=shop_is_open(r),
                  bw=r["bw_rate"], color=r["color_rate"], problem=r["printer_problem"] or "")
             for r in rows]
    return render_template("home.html", shops=shops)


@app.route("/s/<slug>/")
def shop_page(slug):
    s = get_shop(slug)
    if s["status"] != "active":
        abort(404)
    # template-la {{ base }} and {{ shop.name }} use pannalam
    return render_template("upload.html", shop=s, base=f"/s/{slug}",
                           is_open=shop_is_open(s), problem=s["printer_problem"])


@app.route("/s/<slug>/api/shop")
def shop_status(slug):
    s = get_shop(slug)
    return jsonify(open=shop_is_open(s), name=s["name"], problem=s["printer_problem"],
                   bw_rate=s["bw_rate"], color_rate=s["color_rate"],
                   duplex_discount=s["duplex_discount"], max_pages=s["max_pages"],
                   photo_rate=s["photo_rate"], bulk_min=s["bulk_min"], bulk_bw=s["bulk_bw"],
                   bulk_color=s["bulk_color"], addon_staple=s["addon_staple"],
                   addon_spiral=s["addon_spiral"], addon_lam=s["addon_lam"],
                   express_fee=s["express_fee"])


IMG_EXT = {".jpg", ".jpeg", ".png"}
NO_COINS = "Indha shop-la ippo online order edukka mudiyala. Shop-la sollunga."


def read_options():
    color = request.form.get("color", "bw")
    sides = request.form.get("sides", "single")
    try:
        copies = max(1, min(int(request.form.get("copies", 1)), 50))
    except ValueError:
        copies = 1
    if color not in ("bw", "color") or sides not in ("single", "double"):
        return None
    note = " ".join(request.form.get("note", "").split())[:150]
    return color, sides, copies, note


def save_order(s, filename, stored, pages, color, sides, copies, price, note, warn,
               addons="", priority=0, nup=1, parts="", specs="", nfiles=1):
    token = uuid.uuid4().hex[:6].upper()
    place = request.form.get("place", "")
    if place not in ("home", "shop"):
        place = ""
    # auto print: kadai-la irundhu (place == "shop") vara orders-ku mattum.
    # Home / vera place-na owner Print azhuthanum
    status = "queued" if (s["auto_queue"] and place == "shop") else "waiting"
    with db() as c:
        row, off, err = find_coupon(c, s, request.form.get("coupon", ""), price)
        if err:
            return jsonify(error=err), 400
        if row:
            # use-aana-a mark panni paarkkurom: rendu orders-la ore code use aagaadhu
            if c.execute("UPDATE coupon_issues SET used=1, used_at=CURRENT_TIMESTAMP "
                         "WHERE id=? AND used=0", (row["id"],)).rowcount == 0:
                return jsonify(error="Coupon already use aayiduchu"), 400
            price = round(price - off, 2)
            note = (f"COUPON -₹{off:g}. " + note)[:150]
        # coins: balance pothumaana irundhaa mattum kazhikkum (ore neraththula rendu order vandhaalum safe)
        cost = (s["coin_cost"] or 0) * nfiles
        if cost and priority:       # express-na enga pangu coins-a kazhiyum
            cost += math.ceil((s["express_fee"] or 0) * EXPRESS_SHARE / 100 / COIN_PRICE)
        if cost:
            if c.execute("UPDATE shops SET coins=coins-? WHERE id=? AND coins>=?",
                         (cost, s["id"], cost)).rowcount == 0:
                c.rollback()            # coupon use aana mark-um thirumbum
                remove_file(stored)
                return jsonify(error=NO_COINS), 403
            c.execute("INSERT INTO coin_log(shop_id,change,balance,reason) "
                      "SELECT id, ?, coins, ? FROM shops WHERE id=?",
                      (-cost, f"Order {token} ({nfiles} file{', express' if priority else ''})", s["id"]))
        fee = platform_fee(s, nfiles)
        price = round(price + fee, 2)
        c.execute("""INSERT INTO orders(shop_id,token,filename,stored,pages,color,sides,copies,
                                        price,note,warn,status,addons,priority,nup,place,parts,specs)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (s["id"], token, filename, stored, pages, color, sides, copies,
                   price, note, warn, status, addons, priority, nup, place, parts, specs))
        if cost:
            c.execute("UPDATE orders SET coins_used=? WHERE shop_id=? AND token=?", (cost, s["id"], token))
        if fee:
            c.execute("UPDATE orders SET fee=? WHERE shop_id=? AND token=?", (fee, s["id"], token))
        if priority:        # fee apram maarinaalum indha order-oda amount maaraadhu
            c.execute("UPDATE orders SET express_amt=? WHERE shop_id=? AND token=?",
                      (s["express_fee"], s["id"], token))
    return jsonify(token=token, fee=fee, pages=pages, price=price, warn=warn, status=status, discount=off)


def upload_special(s, mode, color, copies, note, addons=None, express=False):
    """Aadhaar / ID card (front+back) and passport photo sheets."""
    # id mode: file = card 1 front, file2 = card 1 back, file3 = card 2 front, file4 = card 2 back
    names = ("file", "file2", "file3", "file4") if mode == "id" else ("file",)
    slots = [request.files.get(n) for n in names]
    slots = [f if (f and f.filename) else None for f in slots]
    if not slots[0]:
        return jsonify(error="Photo select pannunga"), 400
    exts = [os.path.splitext(f.filename)[1].lower() if f else "" for f in slots]
    if any(f and e not in IMG_EXT for f, e in zip(slots, exts)):
        return jsonify(error="JPG / PNG photo mattum upload pannunga"), 400
    uid = uuid.uuid4().hex
    stored = uid + ".pdf"
    path = os.path.join(UPLOADS, stored)
    raws = []
    raw_slots = [None] * len(slots)
    try:
        for i, (f, e) in enumerate(zip(slots, exts)):
            if not f:
                continue
            raw = os.path.join(UPLOADS, f"{uid}_raw{i}{e}")
            f.save(raw)
            raws.append(raw)
            raw_slots[i] = raw
        if mode == "id":
            if any(raw_slots[2:]):
                layouts.id_cards_pdf(raw_slots, path)
                label = f"2 ID cards ({len(raws)} sides)"
                note = ("2 ID CARDS, ORU PAGE. " + note)[:150]
            else:
                layouts.id_card_pdf([r for r in raw_slots[:2] if r], path)
                label = "ID card (front + back)" if len(raws) == 2 else "ID card (front mattum)"
                note = ("ID CARD, ORU PAGE. " + note)[:150]
            price = calc_price(s, 1, color, "single", copies)
            if addons:
                price = round(price + addon_cost(s, addons, 1, copies), 2)
                note = (addon_note(addons) + note)[:150]
        else:
            size = request.form.get("psize", "35x45")
            try:
                count = int(request.form.get("pcount", 8))
            except ValueError:
                count = 8
            layouts.passport_pdf(raws[0], path, size, count)
            color = "color"
            label = f"Passport photos {size} mm x{count}"
            note = (f"PASSPORT PHOTOS {size}MM x{count}. " + note)[:150]
            price = round(s["photo_rate"] * copies, 2)
    except ValueError as e:
        if os.path.exists(path):
            os.remove(path)
        return jsonify(error=str(e)), 400
    except Exception as e:
        app.logger.warning("Special layout failed: %s", e)
        if os.path.exists(path):
            os.remove(path)
        return jsonify(error="Photo read panna mudiyala (corrupt file?)"), 400
    finally:
        for raw in raws:
            if os.path.exists(raw):
                os.remove(raw)
    priority = 0
    if express:
        price = round(price + s["express_fee"], 2)
        priority = 1
        note = ("EXPRESS. " + note)[:150]
    names = ", ".join(ADDONS[k][0] for k in (addons or [])) if mode == "id" else ""
    return save_order(s, label, stored, 1, color, "single", copies, price, note, "",
                      addons=names, priority=priority, nfiles=len(raws))


@app.route("/s/<slug>/api/count", methods=["POST"])
def count_pages(slug):
    """Preview-ku: oru Word / PDF file-a PDF-a maathi thirumba anuppum (X-Pages = page count).
    Order save aagaadhu; temp files udane delete aagum."""
    s = get_shop(slug)
    if not shop_is_open(s):
        return jsonify(error="Shop ippo close-la irukku"), 403
    f = request.files.get("file")
    ext = os.path.splitext(f.filename)[1].lower() if f and f.filename else ""
    if ext not in ALLOWED or ext in IMG_EXT:
        return jsonify(error="PDF / Word file mattum"), 400
    uid = uuid.uuid4().hex
    raw = os.path.join(UPLOADS, f"{uid}_raw0{ext}")
    part = os.path.join(UPLOADS, f"{uid}_part0.pdf")
    try:
        f.save(raw)
        to_pdf(raw, part)
        pages = len(PdfReader(part).pages)
        with open(part, "rb") as fh:
            data = fh.read()
    except Exception as e:
        app.logger.warning("Count failed: %s", e)
        return jsonify(error="File read panna mudiyala (corrupt / password protected?)"), 400
    finally:
        for t in (raw, part):
            if os.path.exists(t):
                os.remove(t)
    resp = app.response_class(data, mimetype="application/pdf")
    resp.headers["X-Pages"] = str(pages)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/s/<slug>/api/price", methods=["POST"])
def price_quote(slug):
    """Preview-ku price. Upload-la use aagura adhe functions, so rate maaraadhu."""
    s = get_shop(slug)
    q = request.get_json(silent=True)
    if not isinstance(q, dict):
        return jsonify(error="Invalid request"), 400
    mode = q.get("mode", "normal")
    sides = "double" if q.get("sides") == "double" else "single"
    raw = q.get("addons") if isinstance(q.get("addons"), list) else []
    addons = [k for k in ADDONS if k in raw and (s[ADDONS[k][1]] or 0) > 0]
    express = bool(q.get("express")) and (s["express_fee"] or 0) > 0
    nfiles = 0
    try:
        nup = int(q.get("nup", 1))
        nup = nup if nup in (1, 2, 4) else 1
        items = []
        for x in q["items"][:MAX_FILES]:
            n = max(1, min(int(x["pages"]), 100000))
            base = "color" if x.get("color") == "color" else "bw"
            copies = max(1, min(int(x.get("copies") or 1), 50))
            cp = x.get("cp") if isinstance(x.get("cp"), list) else []
            flagged = {int(k) - 1 for k in cp[:5000] if 1 <= int(k) <= n}
            nfiles += 1
            if flagged and nup == 1:
                for _, cnt, col in colour_runs(n, flagged, base):
                    items.append(dict(pages=cnt, color=col, copies=copies))
            else:
                items.append(dict(pages=-(-n // nup), color=base, copies=copies))
    except (KeyError, TypeError, ValueError, AttributeError):
        return jsonify(error="Invalid request"), 400
    if not items or len(items) > MAX_ITEMS:
        return jsonify(error="Invalid request (colour pages romba neraya)"), 400

    def with_coupon(price, **kw):
        with db() as c:
            row, off, err = find_coupon(c, s, q.get("coupon"), round(price, 2))
        try:
            n = nfiles if mode == "normal" else max(1, min(int(q.get("nfiles") or 1), 4))
        except (TypeError, ValueError):
            n = 1
        fee = platform_fee(s, n)
        return jsonify(price=round(price - off + fee, 2), fee=fee, discount=off, coupon_error=err, **kw)

    if mode in ("id", "passport"):
        copies, sides = items[0]["copies"], "single"
        if mode == "id":
            price = calc_price(s, 1, items[0]["color"], sides, copies) + addon_cost(s, addons, 1, copies)
        else:
            price = s["photo_rate"] * copies
        if express:
            price += s["express_fee"]
        return with_coupon(price, pages=1, printed=copies, sheets=copies, over=False)

    counts = [x["pages"] for x in items]
    if max(counts) < 2:
        sides = "single"
    # sheets = paper count (double side-na ovvoru file-um pudhu paper-la aarambikkum)
    sheets = sum((-(-x["pages"] // 2) if sides == "double" else x["pages"]) * x["copies"] for x in items)
    return with_coupon(items_price(s, items, sides, addons, express),
                       pages=sum(counts), printed=sum(x["pages"] * x["copies"] for x in items),
                       sheets=sheets, over=sum(counts) > s["max_pages"], max_pages=s["max_pages"])


@app.route("/s/<slug>/api/upload", methods=["POST"])
def upload(slug):
    s = get_shop(slug)
    if not shop_is_open(s):
        return jsonify(error="Shop ippo close-la irukku. Konjam neram kazhichu try pannunga."), 403
    if (s["coin_cost"] or 0) > (s["coins"] or 0):      # file convert panna munnadiye niruththu
        return jsonify(error=NO_COINS), 403
    opts = read_options()
    if not opts:
        return jsonify(error="Invalid options"), 400
    color, sides, copies, note = opts
    mode = request.form.get("mode", "normal")
    addons = read_addons(s)
    express = request.form.get("express") == "1" and (s["express_fee"] or 0) > 0
    with db() as c:
        _, _, cerr = find_coupon(c, s, request.form.get("coupon", ""), 0)
    if cerr and "minimum" not in cerr:      # min-order check price theriyaama panna mudiyaadhu, save_order-la nadakkum
        return jsonify(error=cerr), 400
    if mode in ("id", "passport"):
        return upload_special(s, mode, color, copies, note, addons, express)

    files = [f for f in request.files.getlist("file") if f and f.filename]
    if not files or any(os.path.splitext(f.filename)[1].lower() not in ALLOWED for f in files):
        return jsonify(error="PDF, JPG, PNG, Word file mattum upload pannunga"), 400
    if len(files) > MAX_FILES:
        return jsonify(error=f"Oru order-la max {MAX_FILES} files mattum"), 400
    rng = request.form.get("range", "").strip()
    if rng and len(files) > 1:
        return jsonify(error="Page range oru file-ku mattum. Pala files-na range-a kaaliya vidunga"), 400
    nup = int(request.form.get("nup", "1")) if request.form.get("nup") in ("1", "2", "4") else 1

    orient = request.form.get("orient", "auto")
    if orient not in ("portrait", "landscape") or nup > 1:      # N-up-ku layout fixed
        orient = "auto"
    # ovvoru file-kum thani colour / copies (kaali-na common setting)
    fcolor, fcopies = request.form.getlist("fcolor"), request.form.getlist("fcopies")
    fcp = request.form.getlist("fcp")       # ovvoru file-oda opposite colour pages (ex: "5,9")
    per = []
    for i in range(len(files)):
        fc = fcolor[i] if i < len(fcolor) and fcolor[i] in ("bw", "color") else color
        try:
            fk = max(1, min(int(fcopies[i]), 50))
        except (IndexError, ValueError):
            fk = copies
        per.append((fc, fk))

    uid = uuid.uuid4().hex
    stored = uid + ".pdf"
    path = os.path.join(UPLOADS, stored)
    temps, parts, counts, warns = [], [], [], []
    runs_all, nruns = [], 0
    total = 0
    try:
        for i, f in enumerate(files):
            label = f"{f.filename[:40]}: " if len(files) > 1 else ""
            ext = os.path.splitext(f.filename)[1].lower()
            raw = os.path.join(UPLOADS, f"{uid}_raw{i}{ext}")
            part = os.path.join(UPLOADS, f"{uid}_part{i}.pdf")
            temps += [raw, part]
            try:
                f.save(raw)
                try:
                    fix_photo(raw)
                except Exception as e:
                    app.logger.warning("Photo rotate failed: %s", e)
                if orient != "auto" and ext in IMG_EXT:
                    image_pdf(raw, part, orient)
                else:
                    to_pdf(raw, part)
                pages = len(PdfReader(part).pages)
            except Exception as e:
                app.logger.warning("Convert failed: %s", e)
                return jsonify(error=label + "File read panna mudiyala (corrupt / password protected?)"), 400
            try:
                picked = parse_range(rng, pages)
            except ValueError:
                return jsonify(error=f"Page range thappu. 1 - {pages} kulla kudunga (ex: 1-3,5)"), 400
            cpos = []           # opposite colour pages (picked-la position)
            cp_text = (fcp[i] if i < len(fcp) else "").strip()
            if cp_text:
                if nup > 1:
                    return jsonify(error=label + "Colour pages, 1 page per sheet-la mattum"), 400
                try:
                    want = set(parse_range(cp_text, pages))
                except ValueError:
                    return jsonify(error=label + f"Colour pages thappu. 1 - {pages} kulla kudunga (ex: 5,9)"), 400
                cpos = [k for k, idx in enumerate(picked) if idx in want]
            if len(picked) < pages:
                keep_pages(part, picked)
                pages = len(picked)
            # N-up munnadiye limit check (periya file-ku neram waste aagaama)
            total += -(-pages // nup)
            if total > s["max_pages"]:
                return jsonify(error=f"Max {s['max_pages']} pages mattum"), 400
            if orient != "auto" and ext not in IMG_EXT:
                try:
                    orient_pages(part, orient)
                except Exception as e:
                    app.logger.warning("Orientation failed: %s", e)
                    return jsonify(error=label + "Portrait / Landscape panna mudiyala, Auto-va try pannunga"), 400
            try:
                w = warnings_text(check_pdf(part), per[i][0])   # A4 fit + blank page check
            except Exception as e:
                app.logger.warning("Check failed: %s", e)
                w = "File check panna mudiyala, thirandhu paarunga"
            if w:
                warns.append(label + w)
            if nup > 1:
                try:
                    nup_pages(part, nup)
                except Exception as e:
                    app.logger.warning("N-up failed: %s", e)
                    return jsonify(error=label + "Layout (pages per sheet) panna mudiyala, Normal-a try pannunga"), 400
            parts.append(part)
            counts.append(len(PdfReader(part).pages))
            runs = colour_runs(len(picked), cpos, per[i][0]) if cpos else None
            runs_all.append(runs)
            nruns += len(runs) if runs else 1
            if nruns > MAX_ITEMS:
                return jsonify(error=f"Colour pieces romba neraya (max {MAX_ITEMS})"), 400

        items = []
        for i, (f, n) in enumerate(zip(files, counts)):
            rs = runs_all[i] or [[0, n, per[i][0]]]
            for st, cnt, col in rs:
                name = f.filename[:40] if len(rs) == 1 else (
                    f"{f.filename[:30]} pg {st + 1}" + (f"-{st + cnt}" if cnt > 1 else ""))
                items.append(dict(name=name, pages=cnt, color=col, copies=per[i][1]))
        pages, color, copies = order_fields(items)     # price-ku: serkkura blank pages kanakku illa
        if max(counts) < 2:             # ovvoru file-um 1 pakkam dhaan -> double side illa
            sides = "single"
        try:
            # mixed-na agent ovvoru file-um thaniya print pannum, blank page thevai illa
            merge_parts(parts, path, sides == "double" and color != "mixed", copies)
        except Exception as e:
            app.logger.warning("Merge failed: %s", e)
            if os.path.exists(path):
                os.remove(path)
            return jsonify(error="Files-a serkka mudiyala, thani thaniya try pannunga"), 400
    finally:
        for t in temps:
            for name in (t, t + ".tmp"):
                if os.path.exists(name):
                    os.remove(name)
    warn = " | ".join(warns)
    filename = files[0].filename
    if len(files) > 1:
        filename = f"{len(files)} files: " + ", ".join(f.filename for f in files)
        filename = filename[:150]

    price = items_price(s, items, sides, addons, express)
    if addons:
        note = (addon_note(addons) + note)[:150]
    if len(files) > 1:
        note = (f"{len(files)} FILES. " + note)[:150]
    if nup > 1:
        note = (f"{nup}-IN-1 SHEET. " + note)[:150]
    if orient != "auto":
        note = (f"{orient.upper()}. " + note)[:150]
    priority = 0
    if express:
        priority = 1
        note = ("EXPRESS. " + note)[:150]
    names = ", ".join(ADDONS[k][0] for k in addons)
    return save_order(s, filename, stored, pages, color, sides, copies, price, note, warn,
                      addons=names, priority=priority, nup=nup,
                      parts=",".join(map(str, counts)), specs=json.dumps(items), nfiles=len(files))


@app.route("/s/<slug>/api/status/<token>")
def status(slug, token):
    s = get_shop(slug)
    with db() as c:
        r = c.execute("SELECT id,status,pages,copies,price,priority,paid FROM orders "
                      "WHERE shop_id=? AND token=?", (s["id"], token.upper())).fetchone()
        if not r:
            abort(404)
        out = dict(status=r["status"], pages=r["pages"], price=r["price"], paid=bool(r["paid"]))
        rated = c.execute("SELECT stars FROM ratings WHERE order_id=?", (r["id"],)).fetchone()
        out["rated"] = rated["stars"] if rated else 0
        if r["status"] == "queued":
            pr = r["priority"] or 0
            a = c.execute("""SELECT COUNT(*) n, COALESCE(SUM(pages*copies),0) pg FROM orders
                             WHERE shop_id=? AND id!=? AND (status='printing' OR
                                   (status='queued' AND (priority>? OR (priority=? AND id<?))))""",
                          (s["id"], r["id"], pr, pr, r["id"])).fetchone()
            mins = (a["pg"] + r["pages"] * r["copies"]) / PAGES_PER_MIN + (a["n"] + 1) * 0.3
            out.update(ahead=a["n"], eta_min=max(1, math.ceil(mins)))
        if r["paid"]:
            cps = c.execute("""SELECT i.code, i.used, i.expires, i.reward_code,
                                      k.kind, k.value, k.min_amount, k.name, k.brand, k.details, k.link
                               FROM coupon_issues i JOIN coupons k ON k.id=i.coupon_id
                               WHERE i.order_id=? ORDER BY i.id""", (r["id"],)).fetchall()
            lst = []
            for cp in cps:
                brand = cp["kind"] == "brand"
                lst.append(dict(
                    code=cp["code"], used=bool(cp["used"]), expires=cp["expires"],
                    kind=cp["kind"], brand=cp["brand"] or "", title=cp["name"],
                    reward_code=cp["reward_code"] or "", details=cp["details"] or "",
                    link=cp["link"] or "",
                    text=(f"{cp['brand']}: {cp['name']}" if brand
                          else coupon_text(cp["kind"], cp["value"], cp["min_amount"]))))
            if lst:
                out["coupons"] = lst
                out["coupon"] = lst[0]      # pazhaya page-kaaga
    return jsonify(out)


@app.route("/s/<slug>/api/rate/<token>", methods=["POST"])
def rate_order(slug, token):
    """Print ready / kuduthaana order-ku mattum, oru thadava mattum."""
    s = get_shop(slug)
    q = request.get_json(silent=True)
    stars = q.get("stars") if isinstance(q, dict) else None
    if type(stars) is not int or not 1 <= stars <= 5:
        return jsonify(error="1 - 5 star kudunga"), 400
    with db() as c:
        r = c.execute("SELECT id FROM orders WHERE shop_id=? AND token=? AND status IN ('ready','delivered')",
                      (s["id"], token.upper())).fetchone()
        if not r:
            return jsonify(error="Print mudinja apram rating kudunga"), 400
        if c.execute("INSERT OR IGNORE INTO ratings(order_id,shop_id,stars) VALUES(?,?,?)",
                     (r["id"], s["id"], stars)).rowcount == 0:
            return jsonify(error="Already rating kuduthuteenga"), 400
    return jsonify(ok=True)


@app.route("/s/<slug>/api/cancel/<token>", methods=["POST"])
def customer_cancel(slug, token):
    """Customer thaane cancel (print aaga aarambikkaadha orders mattum)."""
    s = get_shop(slug)
    with db() as c:
        r = c.execute("SELECT id,stored FROM orders WHERE shop_id=? AND token=? "
                      "AND status IN ('waiting','queued') AND paid=0", (s["id"], token.upper())).fetchone()
        if not r:
            return jsonify(error="Cancel panna mudiyaadhu"), 400
        c.execute("UPDATE orders SET status='cancelled' WHERE id=? AND status IN ('waiting','queued')",
                  (r["id"],))
    remove_file(r["stored"])
    return jsonify(ok=True)


# ---------------- print agent ----------------
def agent_shop():
    """X-Agent-Key-ah vechu shop-ah kandupidikkum. Agent seen time-um update aagum."""
    key = request.headers.get("X-Agent-Key", "")
    if not key:
        abort(401)
    with db() as c:
        s = c.execute("SELECT * FROM shops WHERE agent_key=?", (key,)).fetchone()
        if not s or s["status"] != "active":
            abort(401)
        c.execute("UPDATE shops SET agent_seen=? WHERE id=?", (time.time(), s["id"]))
    return s


@app.route("/agent/heartbeat", methods=["POST"])
def agent_heartbeat():
    s = agent_shop()
    problem = str((request.json or {}).get("problem") or "")[:100]
    with db() as c:
        c.execute("UPDATE shops SET printer_problem=? WHERE id=?", (problem, s["id"]))
    return jsonify(ok=True)


@app.route("/agent/next")
def agent_next():
    s = agent_shop()
    now = time.time()
    with db() as c:
        # agent crash aana stuck jobs-ah thirumba queue-ku
        c.execute("UPDATE orders SET status='queued' WHERE shop_id=? AND status='printing' "
                  "AND started>0 AND started<? AND attempts<?",
                  (s["id"], now - STUCK_AFTER, MAX_ATTEMPTS))
        c.execute("UPDATE orders SET status='failed' WHERE shop_id=? AND status='printing' "
                  "AND started>0 AND started<? AND attempts>=?",
                  (s["id"], now - STUCK_AFTER, MAX_ATTEMPTS))
        # pazhaya agent mixed order-a thappa print pannum, adhunaala avanukku kudukka koodaadhu
        can_mix = "files" in request.headers.get("X-Agent-Features", "")
        r = c.execute("SELECT * FROM orders WHERE shop_id=? AND status='queued' "
                      + ("" if can_mix else "AND color!='mixed' ")
                      + "ORDER BY priority DESC, id LIMIT 1", (s["id"],)).fetchone()
        if not r:
            return jsonify(job=None)
        c.execute("UPDATE orders SET status='printing', started=?, attempts=attempts+1 WHERE id=?",
                  (now, r["id"]))
    job = {k: r[k] for k in ("id", "token", "color", "sides", "copies", "pages", "note")}
    job.update(binding=r["addons"] or "", urgent=r["priority"] or 0, nup=r["nup"] or 1,
               attempt=(r["attempts"] or 0) + 1)
    if r["color"] == "mixed":
        at, segs = 0, []
        for x in load_specs(r["specs"]):
            segs.append(dict(x, start=at))
            at += x["pages"]
        job["files"] = segs
    return jsonify(job=job)


@app.route("/agent/file/<int:oid>")
def agent_file(oid):
    s = agent_shop()
    with db() as c:
        r = c.execute("SELECT stored FROM orders WHERE id=? AND shop_id=?", (oid, s["id"])).fetchone()
    if not r:
        abort(404)
    return send_file(os.path.join(UPLOADS, r["stored"]))


@app.route("/agent/done/<int:oid>", methods=["POST"])
def agent_done(oid):
    s = agent_shop()
    ok = (request.json or {}).get("ok", False)
    with db() as c:
        r = c.execute("SELECT stored,attempts,status FROM orders WHERE id=? AND shop_id=?",
                      (oid, s["id"])).fetchone()
        if not r:
            abort(404)
        # owner munnadiye Print over / cancel pannirundhaa agent report status-a maatha koodaadhu
        # (illana fail report order-a thirumba queue-ku anuppi double print aagum)
        if r["status"] not in (("printing", "queued", "failed") if ok else ("printing",)):
            return jsonify(ok=True)
        if ok:
            new = "ready"
        elif r["attempts"] < MAX_ATTEMPTS:
            new = "queued"          # auto-retry
        else:
            new = "failed"
        c.execute("UPDATE orders SET status=? WHERE id=?", (new, oid))
    if ok or new == "failed":
        # success-na privacy-ku delete; failed-na admin retry pannum varai file irukkanum
        if ok:
            remove_file(r["stored"])
    return jsonify(ok=True)


# ---------------- shop admin ----------------
FAILS = {}   # ip -> [count, first_time]


def locked_out(ip):
    n, t = FAILS.get(ip, [0, 0])
    if time.time() - t > 600:
        FAILS.pop(ip, None)
        return False
    return n >= 5


def note_fail(ip):
    n, t = FAILS.get(ip, [0, time.time()])
    FAILS[ip] = [n + 1, t]


def admin_shop(slug):
    s = get_shop(slug)
    if session.get("admin_shop") != s["id"]:
        abort(401)
    return s


@app.route("/s/<slug>/admin")
def admin(slug):
    s = get_shop(slug)
    if session.get("admin_shop") != s["id"]:
        return redirect(url_for("login"))
    today = time.strftime("%Y-%m-%d")
    q = "".join(ch for ch in request.args.get("q", "").upper() if ch.isalnum())[:10]
    with db() as c:
        # active orders eppavum theriyum. Printed / cancelled 30 min-la maraiyum
        # (rows delete aagaadhu, revenue kanakku-kaaga DB-la irukkum)
        if q:     # token search: ella status-um, pazhaya orders-um
            rows = c.execute("SELECT * FROM orders WHERE shop_id=? AND token LIKE ? "
                             "ORDER BY id DESC LIMIT 50", (s["id"], f"%{q}%")).fetchall()
        else:     # Ready (kudukkala) orders READY_VISIBLE_HR hr irukkum. Kuduthadhu / cancelled DONE_VISIBLE_MIN min
            # FIX: delivered orders 30 min "kuduthu" neram (delivered_at) vechu kanakku; create neram illa
            rows = c.execute("""SELECT * FROM orders WHERE shop_id=? AND hidden=0 AND
                                (status IN ('waiting','queued','printing','failed')
                                 OR ((status='ready' OR (status='delivered' AND paid=0))
                                     AND created >= datetime('now', ?))
                                 OR COALESCE(delivered_at, created) >= datetime('now', ?))
                                ORDER BY id DESC LIMIT 100""",
                             (s["id"], f"-{READY_VISIBLE_HR} hours",
                              f"-{DONE_VISIBLE_MIN} minutes")).fetchall()
        t = c.execute("""SELECT COUNT(*) n, COALESCE(SUM(pages*copies),0) pg, COALESCE(SUM(price),0) rev
                         FROM orders WHERE shop_id=? AND date(created,'localtime')=? AND status IN ('ready','delivered','printing','queued')""",
                      (s["id"], today)).fetchone()
        money = c.execute("""SELECT
                  COALESCE(SUM(CASE WHEN pay_mode='cash' THEN price END),0) cash,
                  COALESCE(SUM(CASE WHEN pay_mode='upi' THEN price END),0) upi
                  FROM orders WHERE shop_id=? AND paid=1 AND date(paid_at,'localtime')=?""",
                  (s["id"], today)).fetchone()
        due = c.execute("""SELECT COALESCE(SUM(price),0) FROM orders WHERE shop_id=? AND paid=0
                  AND date(created,'localtime')=? AND status IN ('ready','delivered','printing','queued')""",
                  (s["id"], today)).fetchone()[0]
        # FIX: list-oda same window (READY_VISIBLE_HR) + hidden=0, so card count = list count
        pending = c.execute("SELECT COUNT(*) FROM orders WHERE shop_id=? AND status='ready' "
                            "AND hidden=0 AND created >= datetime('now', ?)",
                            (s["id"], f"-{READY_VISIBLE_HR} hours")).fetchone()[0]
    with db() as c:
        rating = shop_ratings(c).get(s["id"], (0, 0))
        best = best_seller_id(c) == s["id"]
    cfg = {k: s[k] for k in ("bw_rate", "color_rate", "duplex_discount", "max_pages", "name",
                             "auto_queue", "area", "address", "lat", "lng", "photo_rate",
                             "bulk_min", "bulk_bw", "bulk_color",
                             "addon_staple", "addon_spiral", "addon_lam", "express_fee", "upi_id")}
    agent_online = time.time() - (s["agent_seen"] or 0) < AGENT_TIMEOUT
    return render_template("admin.html", featured_until=s["featured_until"] if is_featured(s) else "",
                           featured_price=FEATURED_PRICE, rating=rating, best=best, super_upi=SUPER_UPI, coin_price=COIN_PRICE, rows=rows, cfg=cfg, is_open=shop_is_open(s),
                           shop=s, base=f"/s/{slug}", today=dict(t), money=dict(money), due=due, done_min=DONE_VISIBLE_MIN,
                           agent_online=agent_online, problem=s["printer_problem"],
                           msg=session.pop("admin_msg", None), q=q, pending=pending)


@app.route("/s/<slug>/admin/login", methods=["POST"])
def admin_login(slug):
    s = get_shop(slug)
    ip = request.remote_addr
    if locked_out(ip):
        return redirect(url_for("admin", slug=slug, e="Too many attempts. 10 min kazhichu try pannunga"))
    if check_password_hash(s["password_hash"], request.form.get("password", "")):
        session["admin_shop"] = s["id"]
        FAILS.pop(ip, None)
        return redirect(url_for("admin", slug=slug))
    note_fail(ip)
    return redirect(url_for("admin", slug=slug, e="Wrong password"))


@app.route("/s/<slug>/admin/logout")
def admin_logout(slug):
    session.pop("admin_shop", None)
    return redirect(url_for("admin", slug=slug))


@app.route("/s/<slug>/admin/toggle", methods=["POST"])
def admin_toggle(slug):
    s = admin_shop(slug)
    with db() as c:
        c.execute("UPDATE shops SET shop_open=? WHERE id=?", (0 if s["shop_open"] else 1, s["id"]))
    return redirect(url_for("admin", slug=slug))


@app.route("/s/<slug>/admin/settings", methods=["POST"])
def admin_settings(slug):
    s = admin_shop(slug)
    with db() as c:
        # express_fee inga illa: adhu super admin mattum (/super/express)
        for k in ("bw_rate", "color_rate", "duplex_discount", "max_pages", "photo_rate",
                  "bulk_min", "bulk_bw", "bulk_color", "addon_staple", "addon_spiral", "addon_lam"):
            try:
                v = float(request.form.get(k, ""))
                if v >= 0:
                    c.execute(f"UPDATE shops SET {k}=? WHERE id=?", (v, s["id"]))
            except ValueError:
                pass
        if "upi_id" in request.form:
            upi = request.form["upi_id"].strip()
            if not upi or re.fullmatch(r"[A-Za-z0-9._-]{2,100}@[A-Za-z][A-Za-z0-9.-]{1,60}", upi):
                c.execute("UPDATE shops SET upi_id=? WHERE id=?", (upi, s["id"]))
            else:
                session["admin_msg"] = "UPI ID thappu (ex: shopname@okaxis). Save aagala"
        name = " ".join(request.form.get("name", "").split())[:60]
        if name:
            c.execute("UPDATE shops SET name=? WHERE id=?", (name, s["id"]))
        c.execute("UPDATE shops SET auto_queue=? WHERE id=?",
                  (1 if request.form.get("auto_queue") else 0, s["id"]))
        for k in ("area", "address"):
            c.execute(f"UPDATE shops SET {k}=? WHERE id=?",
                      (" ".join(request.form.get(k, "").split())[:120], s["id"]))
        try:
            lat, lng = float(request.form.get("lat", "")), float(request.form.get("lng", ""))
            if -90 <= lat <= 90 and -180 <= lng <= 180:
                c.execute("UPDATE shops SET lat=?, lng=? WHERE id=?", (lat, lng, s["id"]))
        except ValueError:
            if not request.form.get("lat", "").strip() and not request.form.get("lng", "").strip():
                c.execute("UPDATE shops SET lat=NULL, lng=NULL WHERE id=?", (s["id"],))
    return redirect(url_for("admin", slug=slug))


@app.route("/s/<slug>/admin/password", methods=["POST"])
def admin_password(slug):
    s = admin_shop(slug)
    new = request.form.get("password", "")
    if len(new) >= 6:
        with db() as c:
            c.execute("UPDATE shops SET password_hash=? WHERE id=?",
                      (generate_password_hash(new), s["id"]))
    return redirect(url_for("admin", slug=slug))


@app.route("/s/<slug>/admin/order/<int:oid>/<action>", methods=["POST"])
def admin_order(slug, oid, action):
    s = admin_shop(slug)
    with db() as c:
        r = c.execute("SELECT * FROM orders WHERE id=? AND shop_id=?", (oid, s["id"])).fetchone()
        if not r:
            abort(404)
        path = os.path.join(UPLOADS, r["stored"])
        walkin = r["status"] == "delivered" and r["filename"] == WALKIN
        if action in ("paid_cash", "paid_upi") and r["status"] != "cancelled" and not r["paid"]:
            c.execute("UPDATE orders SET paid=1, pay_mode=?, paid_at=CURRENT_TIMESTAMP WHERE id=?",
                      (action[5:], oid))
            issue_coupon(c, r)
        elif action == "unpaid" and r["paid"]:
            c.execute("UPDATE orders SET paid=0, pay_mode='', paid_at=NULL WHERE id=?", (oid,))
            # thappa paid mark pannina, use aagaadha coupon-a edukkanum (brand code thirumba pool-ku povum)
            c.execute("UPDATE brand_codes SET issue_id=NULL WHERE issue_id IN "
                      "(SELECT id FROM coupon_issues WHERE order_id=? AND used=0)", (oid,))
            c.execute("DELETE FROM coupon_issues WHERE order_id=? AND used=0", (oid,))
        elif (action == "cancel" and not r["paid"]         # paid-na mudhalla Paid undo pannanum
                and (r["status"] in ("waiting", "queued", "failed") or walkin)):
            c.execute("UPDATE orders SET status='cancelled' WHERE id=?", (oid,))
            remove_file(r["stored"])
        elif action == "markdone" and r["status"] in ("waiting", "queued", "printing", "failed"):
            c.execute("UPDATE orders SET status='ready' WHERE id=? "
                      "AND status IN ('waiting','queued','printing','failed')", (oid,))
            remove_file(r["stored"])
        elif action == "print" and r["status"] == "waiting" and os.path.isfile(path):
            c.execute("UPDATE orders SET status='queued' WHERE id=? AND status='waiting'", (oid,))
        elif action == "retry" and r["status"] == "failed" and os.path.isfile(path):
            c.execute("UPDATE orders SET status='queued', attempts=0 WHERE id=?", (oid,))
        elif action == "deliver" and r["status"] == "ready":
            c.execute("UPDATE orders SET status='delivered', delivered_at=CURRENT_TIMESTAMP WHERE id=?",
                      (oid,))
        elif action == "undeliver" and r["status"] == "delivered" and r["filename"] != WALKIN:
            c.execute("UPDATE orders SET status='ready', delivered_at=NULL WHERE id=?", (oid,))
    q = "".join(ch for ch in request.form.get("q", "").upper() if ch.isalnum())[:10]
    return redirect(url_for("admin", slug=slug, q=q) if q else url_for("admin", slug=slug))


@app.route("/s/<slug>/admin/edit/<int:oid>", methods=["POST"])
def admin_edit(slug, oid):
    """Waiting order-oda colour / side / copies-a owner maathuvaar. Price pudhusa kanakku aagum."""
    s = admin_shop(slug)
    q = "".join(ch for ch in request.form.get("q", "").upper() if ch.isalnum())[:10]
    back = redirect(url_for("admin", slug=slug, q=q) if q else url_for("admin", slug=slug))
    with db() as c:
        r = c.execute("SELECT * FROM orders WHERE id=? AND shop_id=?", (oid, s["id"])).fetchone()
    if not r:
        abort(404)
    path = os.path.join(UPLOADS, r["stored"])
    if r["status"] != "waiting" or r["paid"] or not os.path.isfile(path):
        session["admin_msg"] = f"{r['token']}: edit panna mudiyaadhu (Waiting + Paid illaadha order mattum)"
        return back
    sides = request.form.get("sides", r["sides"])
    passport = re.fullmatch(r"Passport photos \d+x\d+ mm x\d+", r["filename"]) is not None
    if not r["parts"] and re.match(r"\d+ files: ", r["filename"]):
        session["admin_msg"] = f"{r['token']}: pazhaya multi-file order, edit panna mudiyaadhu"
        return back
    counts = [int(n) for n in r["parts"].split(",")] if r["parts"] else [r["pages"]]
    items = load_specs(r["specs"])
    try:
        if len(items) > 1:                  # pala files: ovvonnukkum colour / copies
            fcolor, fcopies = request.form.getlist("fcolor"), request.form.getlist("fcopies")
            if len(fcolor) != len(items) or len(fcopies) != len(items):
                raise ValueError
            new = [dict(x, color=c_, copies=int(k)) for x, c_, k in zip(items, fcolor, fcopies)]
        else:
            new = [dict(items[0] if items else {"pages": r["pages"]},
                        color=request.form.get("color", r["color"]),
                        copies=int(request.form.get("copies", r["copies"])))]
        if (sides not in ("single", "double")
                or any(x["color"] not in ("bw", "color") or not 1 <= x["copies"] <= 50 for x in new)):
            raise ValueError
    except ValueError:
        session["admin_msg"] = f"{r['token']}: details thappu (copies 1 - 50)"
        return back
    if passport:
        new[0]["color"], sides = "color", "single"
    elif max(counts) < 2:
        sides = "single"
    pages, color, copies = order_fields(new)
    unchanged = (new == items) if len(items) > 1 else (color, copies) == (r["color"], r["copies"])
    if unchanged and sides == r["sides"]:
        session["admin_msg"] = f"{r['token']}: maatham edhuvum illa"
        return back
    express = bool(r["priority"])
    if r["express_amt"]:            # order potta appo irundha express fee dhaan
        s = dict(s, express_fee=r["express_amt"])
    if passport:
        price = round(s["photo_rate"] * copies + (s["express_fee"] if express else 0), 2)
    else:
        chosen = (r["addons"] or "").split(", ")
        addons = [k for k in ADDONS if ADDONS[k][0] in chosen]
        price = items_price(s, new if len(items) > 1 else [dict(new[0], pages=n) for n in counts],
                            sides, addons, express)
    price = round(price + (r["fee"] or 0), 2)
    if len(counts) > 1:
        try:
            remerge(path, counts, (r["sides"] == "double" and r["color"] != "mixed", r["copies"]),
                    (sides == "double" and color != "mixed", copies))
        except Exception as e:
            app.logger.warning("Edit remerge failed: %s", e)
            session["admin_msg"] = f"{r['token']}: file-a maatha mudiyala"
            return back
    with db() as c:
        c.execute("UPDATE orders SET color=?, sides=?, copies=?, price=?, pages=?, specs=? "
                  "WHERE id=? AND status='waiting' AND paid=0",
                  (color, sides, copies, price, pages, json.dumps(new) if items else "", oid))
    session["admin_msg"] = f"{r['token']} maathiyaachu. Pudhu price ₹{price:g}"
    return back


@app.route("/s/<slug>/admin/walkin", methods=["POST"])
def admin_walkin(slug):
    """Counter-la xerox edukkura walk-in customer-ku bill. File illa, price + record mattum."""
    s = admin_shop(slug)
    color = request.form.get("color", "bw")
    sides = request.form.get("sides", "single")
    try:
        pages = int(request.form.get("pages", ""))
        copies = int(request.form.get("copies", "1") or 1)
    except ValueError:
        pages = copies = 0
    if (not 1 <= pages <= 5000 or not 1 <= copies <= 500
            or color not in ("bw", "color") or sides not in ("single", "double")):
        session["admin_msg"] = "Walk-in details thappu (pages / copies check pannunga)"
        return redirect(url_for("admin", slug=slug))
    if pages < 2:
        sides = "single"
    pay = request.form.get("pay", "")
    if pay not in ("cash", "upi"):
        pay = ""
    addons = read_addons(s)
    price = round(calc_price(s, pages, color, sides, copies)
                  + addon_cost(s, addons, pages, copies), 2)
    token = uuid.uuid4().hex[:6].upper()
    note = (WALKIN.upper() + ". " + addon_note(addons))[:150]
    with db() as c:
        c.execute("""INSERT INTO orders(shop_id,token,filename,stored,pages,color,sides,copies,
                                        price,note,warn,status)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,'delivered')""",
                  (s["id"], token, WALKIN, "", pages, color, sides, copies, price, note, ""))
        if pay:
            c.execute("UPDATE orders SET paid=1, pay_mode=?, paid_at=CURRENT_TIMESTAMP WHERE token=? AND shop_id=?",
                      (pay, token, s["id"]))
    session["admin_msg"] = f"Walk-in saved: {pages} pages x {copies} = ₹{price:g}"
    return redirect(url_for("admin", slug=slug))


@app.route("/s/<slug>/admin/clear", methods=["POST"])
def admin_clear(slug):
    """Printed / cancelled orders-ah list-la irundhu udane maraikkum."""
    s = admin_shop(slug)
    with db() as c:
        c.execute("UPDATE orders SET hidden=1 WHERE shop_id=? "
                  "AND (status='cancelled' OR (status='delivered' AND paid=1))",
                  (s["id"],))
    return redirect(url_for("admin", slug=slug))


@app.route("/s/<slug>/admin/deliver-all", methods=["POST"])
def admin_deliver_all(slug):
    """Ready orders ellathaiyum ore click-la 'Handed over' aakkum."""
    s = admin_shop(slug)
    with db() as c:
        c.execute("UPDATE orders SET status='delivered', delivered_at=CURRENT_TIMESTAMP "
                  "WHERE shop_id=? AND status='ready'", (s["id"],))
    return redirect(url_for("admin", slug=slug))


@app.route("/s/<slug>/admin/file/<int:oid>")
def admin_file(slug, oid):
    s = admin_shop(slug)
    with db() as c:
        r = c.execute("SELECT stored FROM orders WHERE id=? AND shop_id=?", (oid, s["id"])).fetchone()
    path = os.path.join(UPLOADS, r["stored"]) if r else ""
    if not os.path.isfile(path):
        abort(404)
    res = send_file(path, mimetype="application/pdf", max_age=0)
    res.headers["Cache-Control"] = "no-store"
    return res


QR_HTML = """
<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>{{ name }} QR</title>
<style>body{font-family:sans-serif;text-align:center;margin:30px 14px}#qr{display:inline-block;margin:20px}
button{padding:12px 24px;font-size:16px}@media print{button,.no{display:none}}</style>
<h1>{{ name }}</h1><h2>Scan pannunga, print pannunga</h2><div id=qr></div>
<p>1. QR scan &nbsp; 2. File anuppunga &nbsp; 3. Token kaattunga</p><p><small>{{ url }}</small></p>
{% if local %}<p class=no style="color:#c00">Indha link phone-la open aagaadhu. .env-la PUBLIC_URL podunga.</p>{% endif %}
<button onclick="print()">Print pannu</button>
<script src="https://cdnjs.cloudflare.com/ajax/libs/qrcodejs/1.0.0/qrcode.min.js"></script>
<script>new QRCode(document.getElementById('qr'),{text:{{ url|tojson }},width:300,height:300})</script>
"""


@app.route("/s/<slug>/admin/qr")
def admin_qr(slug):
    """Shop-la ottura QR poster. Scan pannaa andha shop-oda customer page open aagum."""
    s = get_shop(slug)
    if session.get("admin_shop") != s["id"] and session.get("super") is not True:
        return redirect(url_for("login"))
    root = os.environ.get("PUBLIC_URL", "").strip() or request.host_url
    url = f"{root.rstrip('/')}/s/{slug}/"
    return render_template_string(QR_HTML, name=s["name"], url=url,
                                  local="127.0.0.1" in url or "localhost" in url)


LOGIN_HTML = """
<!doctype html><meta name=viewport content="width=device-width,initial-scale=1">
<title>Owner login</title>
<body style="font-family:sans-serif;max-width:320px;margin:60px auto;padding:0 14px">
<h2>Shop owner login</h2>
{% if error %}<p style="color:#c00">{{ error }}</p>{% endif %}
<form method=post>
<p><input name=username placeholder="Username" required autofocus style="width:100%;padding:10px"></p>
<p><input type=password name=password placeholder="Password" required style="width:100%;padding:10px"></p>
<button style="width:100%;padding:10px">Login</button>
</form></body>
"""


@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        ip = request.remote_addr
        if locked_out(ip):
            error = "Too many attempts. 10 min kazhichu try pannunga"
        else:
            u = request.form.get("username", "").strip().lower()
            with db() as c:
                s = c.execute("SELECT * FROM shops WHERE lower(username)=?", (u,)).fetchone()
            if (s and s["status"] == "active"
                    and check_password_hash(s["password_hash"], request.form.get("password", ""))):
                session["admin_shop"] = s["id"]
                FAILS.pop(ip, None)
                return redirect(url_for("admin", slug=s["slug"]))
            note_fail(ip)
            error = "Username / password thappu"
    return render_template_string(LOGIN_HTML, error=error)


@app.route("/admin")
def old_admin_redirect():
    sid = session.get("admin_shop")
    if sid:
        with db() as c:
            s = c.execute("SELECT slug FROM shops WHERE id=?", (sid,)).fetchone()
        if s:
            return redirect(url_for("admin", slug=s["slug"]))
    return redirect(url_for("login"))


# ---------------- super admin (neenga mattum) ----------------
SUPER_USER = os.environ.get("SUPER_USER", "superadmin")

def super_only():
    if not SUPER_PASSWORD or session.get("super") is not True:
        abort(401)


@app.route("/super")
def super_panel():
    if not SUPER_PASSWORD:
        abort(404)
    if session.get("super") is not True:
        return render_template("super_login.html", error=session.pop("super_err", None))
    live = "status NOT IN ('cancelled','failed')"
    today = "date(created,'localtime')=date('now','localtime')"
    with db() as c:
        rows = c.execute("SELECT * FROM shops ORDER BY id").fetchall()
        jreqs = c.execute("""SELECT *, datetime(created,'localtime') "when" FROM join_requests
                             WHERE done=0 ORDER BY id DESC LIMIT 20""").fetchall()
        # request-la irundhu one-click shop create: slug / password suggest panrom (maathalaam)
        adrows = c.execute("SELECT * FROM ads ORDER BY active DESC, id DESC").fetchall()
        jreqs = [dict(r, slug=re.sub(r"[^a-z0-9]+", "-", (r["shop_name"] or "").lower()).strip("-")[:30],
                      pw=secrets.token_urlsafe(6)) for r in jreqs]
        st = {r["shop_id"]: r for r in c.execute(f"""
            SELECT shop_id,
                   SUM(CASE WHEN {live} THEN 1 ELSE 0 END) total,
                   SUM(CASE WHEN {live} AND {today} THEN 1 ELSE 0 END) tn,
                   COALESCE(SUM(CASE WHEN {live} AND {today} THEN price END),0) trev,
                   SUM(CASE WHEN status IN ('waiting','queued','printing') THEN 1 ELSE 0 END) q
            FROM orders GROUP BY shop_id""")}
    now = time.time()
    shops, t = [], dict(shops=len(rows), active=0, online=0, tn=0, trev=0.0, q=0, total=0)
    for r in rows:
        x = st.get(r["id"])
        d = dict(r, online=now - (r["agent_seen"] or 0) < AGENT_TIMEOUT,
                 total=(x["total"] if x else 0) or 0, tn=(x["tn"] if x else 0) or 0,
                 trev=(x["trev"] if x else 0) or 0, q=(x["q"] if x else 0) or 0)
        shops.append(d)
        if r["status"] == "active":
            t["active"] += 1
            t["online"] += 1 if d["online"] else 0
        for k in ("tn", "trev", "q", "total"):
            t[k] += d[k]
    with db() as c:
        ratings, best = shop_ratings(c), best_seller_id(c)
        flog = c.execute("""SELECT l.*, date(l.created,'localtime') "when", s.name FROM featured_log l
                            JOIN shops s ON s.id=l.shop_id ORDER BY l.id DESC LIMIT 50""").fetchall()
        ftotal = c.execute("SELECT COALESCE(SUM(amount),0) FROM featured_log").fetchone()[0]
    for d in shops:
        d["rating"], d["nrating"] = ratings.get(d["id"], (0, 0))
        d["best"] = d["id"] == best
        d["featured"] = is_featured(d)
        d["fdays"] = ((datetime.date.fromisoformat(d["featured_until"]) - datetime.date.today()).days + 1
                      if d["featured"] else 0)
    days = request.args.get("days", 7, type=int)
    if days not in (7, 30, 90):
        days = 7
    sid = request.args.get("shop", 0, type=int)
    ex = express_report()
    return render_template("super_dashboard.html", flog=flog, ftotal=ftotal, fprice=FEATURED_PRICE, shops=shops, t=t, jreqs=jreqs, msg=session.pop("super_msg", None),
                           daily=daily_orders(days, sid), days=days, sid=sid, store=storage_info(),
                           coupons=coupon_report(),
                           ads=ads_report(adrows), places=AD_PLACES, place_names=dict(AD_PLACES),
                           areas=sorted({(r["area"] or "").strip() for r in rows if (r["area"] or "").strip()}),
                           ex=ex, ext={k: sum(x[k] for x in ex.values()) for k in EXPRESS_KEYS})


EXPRESS_KEYS = ("today_n", "today", "month", "month_paid", "last", "last_paid")


def express_report():
    """Shop vaariya express amount: innaikku, indha maasam, pona maasam (cancel / fail serkaadhu)."""
    today = "date(created,'localtime')=date('now','localtime')"
    month = "date(created,'localtime')>=date('now','localtime','start of month')"
    last = ("date(created,'localtime')>=date('now','localtime','start of month','-1 month') AND "
            "date(created,'localtime')<date('now','localtime','start of month')")

    def total(cond, value="express_amt"):
        return f"COALESCE(SUM(CASE WHEN {cond} THEN {value} END),0)"

    with db() as c:
        found = {r["shop_id"]: dict(r) for r in c.execute(f"""
            SELECT shop_id, {total(today, 1)} today_n, {total(today)} today,
                   {total(month)} month, {total(month + ' AND paid=1')} month_paid,
                   {total(last)} last, {total(last + ' AND paid=1')} last_paid
            FROM orders WHERE express_amt>0 AND status NOT IN ('cancelled','failed')
            GROUP BY shop_id""")}
        ids = [r["id"] for r in c.execute("SELECT id FROM shops")]
    return {i: found.get(i, dict.fromkeys(EXPRESS_KEYS, 0)) for i in ids}


@app.route("/super/express", methods=["POST"])
def super_express():
    """Express fee set pannum. shop = 0 na ellaa shops-kum."""
    super_only()
    sid = request.form.get("shop", -1, type=int)
    fee = request.form.get("fee", type=float)
    if sid < 0 or fee is None or not 0 <= fee <= 1000:
        session["super_msg"] = "Express fee thappu (0 - 1000)"
        return redirect(url_for("super_panel"))
    with db() as c:
        n = c.execute("UPDATE shops SET express_fee=? WHERE ?=0 OR id=?", (fee, sid, sid)).rowcount
    session["super_msg"] = f"{n} shop-ku express fee ₹{fee:g} set aachu" + (" (express off)" if fee == 0 else "")
    return redirect(url_for("super_panel"))


def daily_orders(days, shop_id=0):
    """Kadaisi N naal: naal vaariya upload / print order count (shop_id 0 = ellaa shops).
    Walk-in xerox-la upload illa, adhanaala serkkaadhu."""
    first = datetime.date.today() - datetime.timedelta(days=days - 1)
    done = "status IN ('ready','delivered')"
    with db() as c:
        found = {r["d"]: dict(r) for r in c.execute(f"""
            SELECT date(created,'localtime') d,
                   COUNT(*) up,
                   SUM(CASE WHEN {done} THEN 1 ELSE 0 END) pr,
                   SUM(CASE WHEN {done} THEN pages*copies ELSE 0 END) pg,
                   SUM(CASE WHEN status IN ('waiting','queued','printing') THEN 1 ELSE 0 END) wait,
                   SUM(CASE WHEN status IN ('cancelled','failed') THEN 1 ELSE 0 END) bad
            FROM orders WHERE filename!=? AND date(created,'localtime')>=? AND (?=0 OR shop_id=?)
            GROUP BY d""", (WALKIN, first.isoformat(), shop_id, shop_id))}
    out = []
    for i in range(days):
        d = datetime.date.today() - datetime.timedelta(days=i)
        row = found.get(d.isoformat(), dict(up=0, pr=0, pg=0, wait=0, bad=0))
        out.append(dict(row, d=d.strftime("%d-%m-%Y (%a)")))
    return out


# ---------------- coins ----------------
COINS_HTML = """
<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Coins</title>
<style>body{font-family:sans-serif;max-width:640px;margin:24px auto;padding:0 14px}
.box{border:1px solid #ccc;border-radius:8px;padding:12px;margin:12px 0}
input{padding:8px;width:110px}button{padding:8px 12px}td{padding:4px 8px;border-bottom:1px solid #eee}</style>
<p><a href="/super">&larr; Super admin</a></p><h2>Shop coins</h2>
{% if msg %}<p><b>{{ msg }}</b></p>{% endif %}
{% for s in shops %}
<div class=box><b>{{ s.name }}</b> &mdash; balance <b>{{ s.coins }}</b> coins
<form method=post action="/super/coins/{{ s.id }}">
<p>Add coins <input type=number name=add placeholder="100"> (kuraikka -50)</p>
<p>1 file-ku <input type=number name=cost min=0 value="{{ s.coin_cost }}"> coins (0 = off)</p>
<button>Save</button></form></div>
{% endfor %}
<h3>Kadaisi 50 entries</h3>
<table>{% for r in log %}<tr><td>{{ r.when }}</td><td>{{ r.name }}</td><td>{{ '%+d' % r.change }}</td>
<td>{{ r.balance }}</td><td>{{ r.reason }}</td></tr>{% endfor %}</table>
"""


@app.route("/super/coins")
def super_coins():
    if session.get("super") is not True:
        return redirect(url_for("super_panel"))
    super_only()
    with db() as c:
        shops = c.execute("SELECT * FROM shops ORDER BY id").fetchall()
        log = c.execute("""SELECT l.*, datetime(l.created,'localtime') "when", s.name FROM coin_log l
                           JOIN shops s ON s.id=l.shop_id ORDER BY l.id DESC LIMIT 50""").fetchall()
    return render_template_string(COINS_HTML, shops=shops, log=log, msg=session.pop("coin_msg", None))


@app.route("/super/coins/<int:sid>", methods=["POST"])
def super_coins_save(sid):
    super_only()
    add = request.form.get("add", 0, type=int)
    cost = request.form.get("cost", -1, type=int)
    msg = "Save aachu"
    with db() as c:
        if 0 <= cost <= 1000:
            c.execute("UPDATE shops SET coin_cost=? WHERE id=?", (cost, sid))
        if add and abs(add) <= 100000:
            if c.execute("UPDATE shops SET coins=coins+? WHERE id=? AND coins+?>=0",
                         (add, sid, add)).rowcount:
                c.execute("INSERT INTO coin_log(shop_id,change,balance,reason) "
                          "SELECT id, ?, coins, ? FROM shops WHERE id=?",
                          (add, "Super admin add" if add > 0 else "Super admin kuraippu", sid))
            else:
                msg = "Balance-a vida adhigama kuraikka mudiyaadhu"
    if request.form.get("back") == "dash":      # dashboard-la irundhu save pannina angaye thirumbum
        session["super_msg"] = msg
        return redirect(url_for("super_panel", _anchor="coins"))
    session["coin_msg"] = msg
    return redirect(url_for("super_coins"))


# ---------------- featured (paid ad) shops ----------------
FEATURED_PRICE = float(os.environ.get("FEATURED_PRICE", "199"))     # 30 naal-ku rupees


def is_featured(s):
    return (s["featured_until"] or "") >= datetime.date.today().isoformat()


FEATURED_HTML = """
<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Featured shops</title>
<style>body{font-family:sans-serif;max-width:640px;margin:24px auto;padding:0 14px}
.box{border:1px solid #ccc;border-radius:8px;padding:12px;margin:12px 0;overflow-wrap:anywhere}
.on{border:2px solid #e69500;background:#fff8e8}
input{padding:8px;width:90px}button{padding:8px 12px}td{padding:4px 8px;border-bottom:1px solid #eee}</style>
<p><a href="/super">&larr; Super admin</a></p><h2>Featured (Ad) shops</h2>
<p>Shop owner kaasu anuppina apram inga add pannunga. 30 naal = &#8377;{{ '%g' % price }}</p>
{% if msg %}<p><b>{{ msg }}</b></p>{% endif %}
{% for s in shops %}
<div class="box {{ 'on' if s.featured_until >= today }}"><b>{{ s.name }}</b>
{% if s.featured_until >= today %} &mdash; Featured, {{ s.featured_until }} varai{% endif %}
<form method=post action="/super/featured/{{ s.id }}">
<p>Naal <input type=number name=days min=1 max=365 value=30 required>
Vaangina &#8377; <input type=number name=amount min=0 step=any value="{{ '%g' % price }}" required></p>
<button>Add / neettu</button></form>
{% if s.featured_until >= today %}<form method=post action="/super/featured/{{ s.id }}"
 onsubmit="return confirm('Featured-a niruthanuma?')"><input type=hidden name=stop value=1><button>Niruthu</button></form>{% endif %}
</div>
{% endfor %}
<h3>Vaangina kaasu: &#8377;{{ '%g' % total }}</h3>
<table>{% for r in log %}<tr><td>{{ r.when }}</td><td>{{ r.name }}</td><td>{{ r.days }} naal</td>
<td>&#8377;{{ '%g' % r.amount }}</td><td>{{ r.until }} varai</td></tr>{% endfor %}</table>
"""


@app.route("/super/featured")
def super_featured():
    if session.get("super") is not True:
        return redirect(url_for("super_panel"))
    super_only()
    with db() as c:
        shops = c.execute("SELECT id,name,COALESCE(featured_until,'') featured_until FROM shops "
                          "WHERE status='active' ORDER BY name").fetchall()
        log = c.execute("""SELECT l.*, date(l.created,'localtime') "when", s.name FROM featured_log l
                           JOIN shops s ON s.id=l.shop_id ORDER BY l.id DESC LIMIT 50""").fetchall()
        total = c.execute("SELECT COALESCE(SUM(amount),0) FROM featured_log").fetchone()[0]
    return render_template_string(FEATURED_HTML, shops=shops, log=log, total=total, price=FEATURED_PRICE,
                                  today=datetime.date.today().isoformat(),
                                  msg=session.pop("featured_msg", None))


def featured_back(msg):
    if request.form.get("back") == "dash":      # dashboard-la irundhu vandha angaye thirumbum
        session["super_msg"] = msg
        return redirect(url_for("super_panel", _anchor="featured"))
    session["featured_msg"] = msg
    return redirect(url_for("super_featured"))


@app.route("/super/featured/<int:sid>", methods=["POST"])
def super_featured_save(sid):
    super_only()
    with db() as c:
        s = c.execute("SELECT featured_until FROM shops WHERE id=?", (sid,)).fetchone()
        if not s:
            abort(404)
        if request.form.get("stop"):
            c.execute("UPDATE shops SET featured_until='' WHERE id=?", (sid,))
            return featured_back("Niruthiyaachu")
        days = request.form.get("days", 0, type=int)
        amount = request.form.get("amount", -1, type=float)
        if not (1 <= days <= 365 and 0 <= amount <= 1000000):
            return featured_back("Naal / amount thappu")
        today = datetime.date.today()
        # innum mudiyalana pazhaya date-la irundhu neettum; start naal-um serthu 'days' naal
        start = today
        if (s["featured_until"] or "") >= today.isoformat():
            start = datetime.date.fromisoformat(s["featured_until"]) + datetime.timedelta(days=1)
        until = (start + datetime.timedelta(days=days - 1)).isoformat()
        c.execute("UPDATE shops SET featured_until=? WHERE id=?", (until, sid))
        c.execute("INSERT INTO featured_log(shop_id,days,amount,until) VALUES(?,?,?,?)",
                  (sid, days, amount, until))
    return featured_back(f"Save aachu: {until} varai")


# ---------------- storage ----------------
PENDING = ("waiting", "queued", "printing", "failed")    # indha orders-ku file innum venum
FRESH = 3600        # order-la serkkaadha file 1 hr-kulla irundhaa upload nadakkudhu, thodaadhu


@app.template_filter("size")
def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def upload_files():
    """uploads folder files: (name, size, kind). kind = pending / junk / fresh"""
    with db() as c:
        owner = {r["stored"]: r["status"] for r in
                 c.execute("SELECT stored,status FROM orders WHERE stored!=''")}
    out = []
    for e in os.scandir(UPLOADS):
        try:
            if not e.is_file():
                continue
            info = e.stat()
        except FileNotFoundError:
            continue
        status = owner.get(e.name)
        if status in PENDING:
            kind = "pending"
        elif status or time.time() - info.st_mtime > FRESH:
            kind = "junk"
        else:
            kind = "fresh"
        out.append((e.name, info.st_size, kind))
    return out


def storage_info():
    files = upload_files()
    info = {k: dict(n=0, size=0) for k in ("pending", "junk", "fresh")}
    for _, size, kind in files:
        info[kind]["n"] += 1
        info[kind]["size"] += size
    disk = shutil.disk_usage(BASE)
    with db() as c:
        records = c.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    info.update(files=len(files), total=sum(f[1] for f in files), records=records,
                db=os.path.getsize(DB), free=disk.free, disk=disk.total)
    return info


@app.route("/super/clean", methods=["POST"])
def super_clean():
    """Upload files delete. done = thevai illaadha files mattum, all = pending orders files-um."""
    super_only()
    mode = request.form.get("mode", "done")
    n = freed = 0
    if mode == "all":
        if request.form.get("confirm", "").strip() != "DELETE":
            session["super_msg"] = "DELETE nu type pannaadhadhaala edhuvum azhikkala"
            return redirect(url_for("super_panel"))
        # print aagittu irukkura order-a thodaadhu; matha pending: paid -> failed, illana cancelled
        with db() as c:
            c.execute("BEGIN IMMEDIATE")        # naduvula agent job edukka koodaadhu
            where = "status IN ('waiting','queued','failed') AND stored!=''"
            names = [r["stored"] for r in c.execute(f"SELECT stored FROM orders WHERE {where}")]
            c.execute("UPDATE orders SET status=CASE WHEN paid=1 THEN 'failed' ELSE 'cancelled' END, "
                      f"stored='' WHERE {where}")
        for name in names:
            path = os.path.join(UPLOADS, name)
            if os.path.isfile(path):
                n, freed = n + 1, freed + os.path.getsize(path)
                remove_file(name)
    for name, size, kind in upload_files():
        if kind != "junk":
            continue
        try:
            os.remove(os.path.join(UPLOADS, name))
        except OSError:
            continue
        with db() as c:
            c.execute("UPDATE orders SET stored='' WHERE stored=?", (name,))
        n += 1
        freed += size
    session["super_msg"] = f"{n} files delete aachu, {human_size(freed)} free"
    return redirect(url_for("super_panel"))


@app.route("/super/purge", methods=["POST"])
def super_purge():
    """Pazhaya order records-a database-la irundhu nirandharama azhikkum."""
    super_only()
    days = request.form.get("days", 0, type=int)
    if days not in (30, 90, 180, 365) or request.form.get("confirm", "").strip() != "DELETE":
        session["super_msg"] = "DELETE nu type pannaadhadhaala edhuvum azhikkala"
        return redirect(url_for("super_panel"))
    # pending orders-um, kaasu vaangi print aagaadha (failed + paid) orders-um irukkum
    where = ("status IN ('ready','delivered','cancelled','failed') AND NOT (status='failed' AND paid=1) "
             "AND created < datetime('now', ?)")
    arg = (f"-{days} days",)
    with db() as c:
        for r in c.execute(f"SELECT stored FROM orders WHERE {where}", arg).fetchall():
            remove_file(r["stored"])
        n = c.execute(f"DELETE FROM orders WHERE {where}", arg).rowcount
    try:
        v = sqlite3.connect(DB, timeout=10, isolation_level=None)
        v.execute("VACUUM")             # database file size kuraiya
        v.close()
    except sqlite3.Error as e:
        app.logger.warning("Vacuum failed: %s", e)
    session["super_msg"] = f"{days} naalaikku munnadi irundha {n} order records delete aachu"
    return redirect(url_for("super_panel"))


@app.route("/super/login", methods=["POST"])
def super_login():
    if not SUPER_PASSWORD:
        abort(404)
    ip = request.remote_addr
    if locked_out(ip):
        session["super_err"] = "Too many attempts. 10 min kazhichu try pannunga"
        return redirect(url_for("super_panel"))
    ok_user = secrets.compare_digest(request.form.get("username", "").strip(), SUPER_USER)
    ok_pass = secrets.compare_digest(request.form.get("password", ""), SUPER_PASSWORD)
    if ok_user and ok_pass:
        session["super"] = True
        FAILS.pop(ip, None)
    else:
        note_fail(ip)
        session["super_err"] = "Username / password thappu"
    return redirect(url_for("super_panel"))


@app.route("/super/new", methods=["POST"])
def super_new():
    super_only()
    name = " ".join(request.form.get("name", "").split())[:60]
    slug = request.form.get("slug", "").strip().lower()
    username = request.form.get("username", "").strip().lower()
    pw = request.form.get("password", "")
    if (not name or not slug or not username or len(pw) < 6
            or not all(ch.isalnum() or ch == "-" for ch in slug)
            or not all(ch.isalnum() or ch in "-_." for ch in username)):
        session["super_msg"] = "Invalid details"
        return redirect(url_for("super_panel"))
    key = secrets.token_urlsafe(16)
    try:
        with db() as c:
            if c.execute("SELECT 1 FROM shops WHERE lower(username)=?", (username,)).fetchone():
                session["super_msg"] = "Andha username already irukku"
                return redirect(url_for("super_panel"))
            c.execute("""INSERT INTO shops(name,slug,username,phone,area,address,agent_key,
                                           password_hash,auto_queue) VALUES(?,?,?,?,?,?,?,?,0)""",
                      (name, slug, username, request.form.get("phone", "")[:20],
                       " ".join(request.form.get("area", "").split())[:80],
                       " ".join(request.form.get("address", "").split())[:120],
                       key, generate_password_hash(pw)))
            rid = request.form.get("req_id", 0, type=int)      # join request-la irundhu vandhaa done-nu mark
            if rid:
                c.execute("UPDATE join_requests SET done=1 WHERE id=?", (rid,))
        session["super_msg"] = (f"Created <b>{name}</b><br>Owner login: /login &nbsp; username: <code>{username}</code><br>"
                                f"Customer URL: /s/{slug}/<br>"
                                f"Agent key (shop PC .env-la podunga): <code>{key}</code>")
    except sqlite3.IntegrityError:
        session["super_msg"] = "Andha slug already irukku"
    return redirect(url_for("super_panel"))


@app.route("/super/reset/<int:sid>", methods=["POST"])
def super_reset(sid):
    super_only()
    pw = request.form.get("password", "")
    if len(pw) >= 6:
        with db() as c:
            c.execute("UPDATE shops SET password_hash=? WHERE id=?", (generate_password_hash(pw), sid))
        session["super_msg"] = "Password maathiyaachu"
    return redirect(url_for("super_panel"))


@app.route("/super/toggle/<int:sid>", methods=["POST"])
def super_toggle(sid):
    super_only()
    with db() as c:
        c.execute("UPDATE shops SET status=CASE status WHEN 'active' THEN 'suspended' ELSE 'active' END "
                  "WHERE id=?", (sid,))
    return redirect(url_for("super_panel"))


@app.route("/super/delete/<int:sid>", methods=["POST"])
def super_delete(sid):
    super_only()
    with db() as c:
        s = c.execute("SELECT name, slug FROM shops WHERE id=?", (sid,)).fetchone()
        if not s:
            abort(404)
        if request.form.get("confirm", "").strip().lower() != s["slug"].lower():
            session["super_msg"] = "Delete aagala: shop slug-a sariyaa type pannunga"
            return redirect(url_for("super_panel") + "#shops")
        # kadaisi shop-um poita restart-la default shop thirumba uruvaagum
        if c.execute("SELECT COUNT(*) FROM shops").fetchone()[0] <= 1:
            session["super_msg"] = "Ore oru shop dhaan irukku, adha delete panna mudiyaadhu (Suspend pannunga)"
            return redirect(url_for("super_panel") + "#shops")
        files = [r["stored"] for r in c.execute("SELECT stored FROM orders WHERE shop_id=? AND stored!=''", (sid,))]
        c.execute("DELETE FROM coupon_issues WHERE order_id IN (SELECT id FROM orders WHERE shop_id=?) "
                  "OR coupon_id IN (SELECT id FROM coupons WHERE shop_id=?)", (sid, sid))
        c.execute("DELETE FROM brand_codes WHERE coupon_id IN (SELECT id FROM coupons WHERE shop_id=?)", (sid,))
        for table in ("coupons", "ratings", "coin_log", "orders"):     # featured_log: kaasu kanakku, irukkattum
            c.execute(f"DELETE FROM {table} WHERE shop_id=?", (sid,))
        c.execute("DELETE FROM shops WHERE id=?", (sid,))
    for f in files:
        remove_file(f)
    session["super_msg"] = f"{escape(s['name'])} shop delete aachu"
    return redirect(url_for("super_panel") + "#shops")


@app.route("/super/coupon/new", methods=["POST"])
def super_coupon_new():
    super_only()
    name = " ".join(request.form.get("name", "").split())[:40]
    kind = request.form.get("kind", "")
    value = request.form.get("value", type=float)
    minimum = request.form.get("min_amount", 0, type=float)
    days = request.form.get("valid_days", 30, type=int)
    shop = request.form.get("shop", 0, type=int)
    brand = details = link = shared = ""
    codes = []
    if kind == "brand":
        brand = " ".join(request.form.get("brand", "").split())[:40]
        details = " ".join(request.form.get("details", "").split())[:150]
        link = request.form.get("link", "").strip()[:200]
        shared = request.form.get("shared_code", "").strip()[:60]
        seen = set()
        for ln in request.form.get("codes", "").splitlines():
            ln = ln.strip()[:60]
            if ln and ln not in seen:
                seen.add(ln)
                codes.append(ln)
        codes = codes[:5000]
        value, minimum = 0, 0
        ok = bool(name and brand and (shared or codes) and 1 <= days <= 365
                  and (not link or link.startswith(("http://", "https://"))))
    else:
        ok = bool(name and kind in ("percent", "flat") and value and value > 0
                  and (kind == "flat" or value <= 100) and minimum is not None and minimum >= 0
                  and 1 <= days <= 365)
    if ok and shop:
        with db() as c:
            ok = c.execute("SELECT 1 FROM shops WHERE id=?", (shop,)).fetchone() is not None
    if not ok:
        session["super_msg"] = ("Coupon details thappu (percent 1-100, days 1-365; "
                                "brand-na brand peru + code / codes venum, link http-la aarambikkanum)")
        return redirect(url_for("super_panel"))
    with db() as c:
        cur = c.execute("INSERT INTO coupons(name,kind,value,min_amount,valid_days,shop_id,"
                        "brand,details,link,shared_code) VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (name, kind, value, minimum, days, shop, brand, details, link, shared))
        for cd in codes:
            c.execute("INSERT OR IGNORE INTO brand_codes(coupon_id,code) VALUES(?,?)", (cur.lastrowid, cd))
    if kind == "brand":
        session["super_msg"] = (f"Brand coupon <b>{name}</b> ({brand}) ready: "
                                + ("ore shared code" if shared else f"{len(codes)} unique codes"))
    else:
        session["super_msg"] = f"Coupon <b>{name}</b> ready: {coupon_text(kind, value, minimum)}"
    return redirect(url_for("super_panel"))


@app.route("/super/coupon/toggle/<int:cid>", methods=["POST"])
def super_coupon_toggle(cid):
    """Off pannina pudhu codes kudukkaadhu. Munnadiye kuduthadhu use pannalam."""
    super_only()
    with db() as c:
        c.execute("UPDATE coupons SET active=1-active WHERE id=?", (cid,))
    return redirect(url_for("super_panel"))


@app.route("/super/coupon/delete/<int:cid>", methods=["POST"])
def super_coupon_delete(cid):
    """Brand coupon-la customers-ku code already kuduthirundha delete aagaadhu (Off mattum pannalam)."""
    super_only()
    with db() as c:
        c.execute("DELETE FROM coupon_issues WHERE coupon_id=? AND used=0 AND "
                  "coupon_id IN (SELECT id FROM coupons WHERE kind!='brand')", (cid,))
        c.execute("DELETE FROM coupons WHERE id=? AND "
                  "NOT EXISTS(SELECT 1 FROM coupon_issues WHERE coupon_id=?)", (cid, cid))
        c.execute("DELETE FROM brand_codes WHERE coupon_id=? AND "
                  "NOT EXISTS(SELECT 1 FROM coupons WHERE id=?)", (cid, cid))
    return redirect(url_for("super_panel"))


@app.route("/super/logout")
def super_logout():
    session.pop("super", None)
    return redirect(url_for("super_panel"))


# ---------------- landing page + shop join form ----------------
APP_NAME = os.environ.get("APP_NAME", "PrintToken")
JOIN_HITS = {}              # ip -> request times (spam thadukka)
PRINTERS = ("Laser B&W", "Laser colour", "Inkjet / ink tank", "Xerox machine", "Theriyala")
DAILY = ("20-ku kammi", "20 - 50", "50 - 150", "150-ku mela")


@app.route("/", methods=["GET", "POST"])
@app.route("/join", methods=["GET", "POST"])
def join():
    form, errors, sent = {}, {}, request.args.get("sent") == "1"
    if request.method == "POST":
        limits = dict(shop_name=60, owner=50, phone=20, area=80, address=150,
                      printer=30, daily=20, message=300)
        form = {k: " ".join(request.form.get(k, "").split())[:n] for k, n in limits.items()}
        phone = re.sub(r"[\s()-]", "", form["phone"])
        m = re.fullmatch(r"(?:\+91|91|0)?([6-9][0-9]{9})", phone)
        for k, msg in (("shop_name", "Shop peru podunga"), ("owner", "Unga peru podunga"),
                       ("area", "Area / ooru podunga")):
            if not form[k]:
                errors[k] = msg
        if not m:
            errors["phone"] = "10 digit mobile number podunga"
        ip, now = request.remote_addr, time.time()
        hits = [t for t in JOIN_HITS.get(ip, []) if now - t < 3600]
        if len(hits) >= 5:
            errors["form"] = "Neraya thadava anuppiteenga. Oru mani neram kazhichu try pannunga"
        if not errors:
            if not request.form.get("website"):      # hidden field: bot mattum dhaan fill pannum
                with db() as c:
                    if not c.execute("SELECT 1 FROM join_requests WHERE phone=? AND done=0",
                                     (m.group(1),)).fetchone():
                        c.execute("""INSERT INTO join_requests(shop_name,owner,phone,area,address,
                                     printer,daily,message) VALUES(?,?,?,?,?,?,?,?)""",
                                  (form["shop_name"], form["owner"], m.group(1), form["area"],
                                   form["address"], form["printer"], form["daily"], form["message"]))
                JOIN_HITS[ip] = hits + [now]
            return redirect(url_for("join", sent=1, _anchor="join"))
    ltotal, lopen = landing_counts()
    return render_template("landing.html", app_name=APP_NAME, form=form, errors=errors, sent=sent,
                           printers=PRINTERS, daily=DAILY, ltotal=ltotal, lopen=lopen)


REQUESTS_HTML = """
<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Join requests</title>
<style>body{font-family:sans-serif;max-width:640px;margin:24px auto;padding:0 14px}
.r{border:1px solid #ccc;border-radius:8px;padding:12px;margin:10px 0;overflow-wrap:anywhere}.d{opacity:.55}
button{padding:7px 14px}</style>
<p><a href="/super">&larr; Super admin</a></p><h2>Shop join requests</h2>
{% for r in rows %}<div class="r {{ 'd' if r.done }}">
<b>{{ r.shop_name }}</b> &mdash; {{ r.owner }}<br>
<a href="tel:+91{{ r.phone }}">{{ r.phone }}</a> |
<a href="https://wa.me/91{{ r.phone }}" target=_blank rel=noopener>WhatsApp</a><br>
{{ r.area }}{% if r.address %}, {{ r.address }}{% endif %}<br>
<small>{{ r.printer }} {% if r.daily %}| Dhinamum: {{ r.daily }}{% endif %} | {{ r.when }}</small>
{% if r.message %}<p>{{ r.message }}</p>{% endif %}
<form method=post action="/super/requests/{{ r.id }}"><button>{{ 'Thirumba pending' if r.done else 'Pesiyaachu' }}</button></form>
</div>{% else %}<p>Innum request varala.</p>{% endfor %}
"""


@app.route("/super/requests")
def super_requests():
    super_only()
    with db() as c:
        rows = c.execute("""SELECT *, datetime(created,'localtime') "when" FROM join_requests
                            ORDER BY done, id DESC LIMIT 200""").fetchall()
    return render_template_string(REQUESTS_HTML, rows=rows)


@app.route("/super/requests/count")
def super_requests_count():
    super_only()
    with db() as c:
        n = c.execute("SELECT COUNT(*) FROM join_requests WHERE done=0").fetchone()[0]
    return jsonify(pending=n)


@app.route("/super/requests/<int:rid>", methods=["POST"])
def super_request_done(rid):
    super_only()
    with db() as c:
        c.execute("UPDATE join_requests SET done=1-done WHERE id=?", (rid,))
    if request.form.get("next") == "dash":          # dashboard-la irundhu vandha dashboard-kae thirumbum
        return redirect(url_for("super_panel", _anchor="requests"))
    return redirect(url_for("super_requests"))


# ---------------- landing page shop count ----------------
def landing_counts():
    """Landing-la number mattum: (total active shops, ippo open shops). Shops list kaattaadhu."""
    with db() as c:
        rows = c.execute("SELECT * FROM shops WHERE status='active'").fetchall()
    return len(rows), sum(1 for r in rows if shop_is_open(r))


# ---------------- local ads ----------------
# placement = page-la entha idam. Antha page template-la <div data-ad="wait"></div> vechaa dhaan kaattum.
AD_PLACES = (("wait", "Token / waiting page"), ("upload", "Upload page"),
             ("shops", "Shops list"), ("coupons", "Coupons tab"), ("landing", "Landing page"),
             ("bottom", "Bottom of page (ellaa pages)"))
AD_IMG_MAX = 300 * 1024


def clean_link(v):
    """10 digit number -> WhatsApp link; http(s) link -> as is; illana '' (sariyilla)."""
    v = (v or "").strip()
    m = re.fullmatch(r"(?:\+?91|0)?([6-9][0-9]{9})", re.sub(r"[\s()-]", "", v))
    if m:
        return "https://wa.me/91" + m.group(1)
    if re.fullmatch(r"https?://[^\s]+", v, re.I):
        return v[:300]
    return ""


def img_ext(data):
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return ""


def drop_ad_img(name):
    if name:
        try:
            os.remove(os.path.join(ADS_DIR, os.path.basename(name)))
        except OSError:
            pass


def fetch_image(url):
    """Image link-la irundhu server-ae download panni namma folder-la save (hotlink illa). https mattum, public host mattum."""
    import urllib.request, urllib.parse, socket, ipaddress
    u = urllib.parse.urlparse(url)
    if u.scheme != "https" or not u.hostname:
        return None, "Image link https:// nu aarambikkanum"
    try:
        for ai in socket.getaddrinfo(u.hostname, u.port or 443, proto=socket.IPPROTO_TCP):
            if not ipaddress.ip_address(ai[4][0]).is_global:
                return None, "Andha image link allow illa"

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kw):
                return None
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.build_opener(NoRedirect).open(req, timeout=8) as r:
            return r.read(AD_IMG_MAX + 1), ""
    except Exception:
        return None, "Image link-la irundhu edukka mudiyala. Direct image link (.jpg/.png) podunga"


def good_date(s):
    try:
        datetime.date.fromisoformat(s)
        return s
    except ValueError:
        return ""


def ads_report(adrows):
    today = datetime.date.today().isoformat()
    out = []
    for r in adrows:
        st = ("off" if not r["active"] else "scheduled" if r["starts"] and r["starts"] > today
              else "expired" if r["ends"] and r["ends"] < today else "live")
        out.append(dict(r, state=st, place_list=[p for p in (r["places"] or "").split(",") if p],
                        ctr=(r["clicks"] * 100.0 / r["views"]) if r["views"] else 0))
    return out


def ads_for(place, area):
    area = (area or "").strip().lower()
    with db() as c:
        rows = c.execute("""SELECT * FROM ads WHERE active=1 AND (',' || places || ',') LIKE ?
                            AND (starts='' OR starts<=date('now','localtime'))
                            AND (ends='' OR ends>=date('now','localtime'))""",
                         (f"%,{place},%",)).fetchall()
    out = []
    for r in rows:
        wanted = [x.strip().lower() for x in (r["areas"] or "").split(",") if x.strip()]
        if not wanted or area == "*" or (area and any(x in area for x in wanted)):    # areas blank = ellaa idam
            out.append(r)
    random.shuffle(out)
    return out


@app.route("/api/ads")
def api_ads():
    place = request.args.get("placement", "")
    if place not in dict(AD_PLACES):
        return jsonify(ads=[])
    area, slug = request.args.get("area", "")[:80], request.args.get("shop", "")
    if slug:                                    # shop page: andha shop-oda area dhaan
        with db() as c:
            s = c.execute("SELECT area FROM shops WHERE slug=? AND status='active'", (slug,)).fetchone()
        area = (s["area"] if s else "") or ""
    skip = {int(x) for x in request.args.get("skip", "").split(",") if x.isdigit()}
    picked = [r for r in ads_for(place, area) if r["id"] not in skip][:min(max(request.args.get("max", 2, type=int), 1), 3)]
    if picked:
        with db() as c:
            c.executemany("UPDATE ads SET views=views+1 WHERE id=?", [(r["id"],) for r in picked])
    resp = jsonify(ads=[dict(id=r["id"], title=r["title"], text=r["text"],
                             img=bool(r["image"]), go=bool(r["link"])) for r in picked])
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/ad/<int:aid>/img")
def ad_img(aid):
    with db() as c:
        r = c.execute("SELECT image FROM ads WHERE id=?", (aid,)).fetchone()
    path = os.path.join(ADS_DIR, os.path.basename(r["image"])) if r and r["image"] else ""
    if not path or not os.path.isfile(path):
        abort(404)
    mime = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}[path.rsplit(".", 1)[-1]]
    resp = send_file(path, mimetype=mime, max_age=3600)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@app.route("/ad/<int:aid>/go")
def ad_go(aid):
    with db() as c:
        r = c.execute("SELECT link FROM ads WHERE id=? AND active=1", (aid,)).fetchone()
        if not r or not r["link"]:
            abort(404)
        c.execute("UPDATE ads SET clicks=clicks+1 WHERE id=?", (aid,))
    return redirect(r["link"])


ADS_JS = r"""(function(){
var css=document.createElement('style');
css.textContent='.lad{display:flex;gap:12px;align-items:center;margin:12px 0;padding:10px 12px;border-radius:18px;overflow:hidden;'
+'background:linear-gradient(160deg,var(--panel2,#1b2150),var(--panel,#151a3d));color:var(--txt,#eef0ff);border:1px solid var(--line,#2c3366);text-decoration:none;position:relative}'
+'.lad img{flex:none;width:56px;height:56px;border-radius:12px;object-fit:cover}'
+'.lad b{display:block;font-size:14px;line-height:1.3;padding-right:34px}.lad span{display:block;font-size:13px;color:var(--dim,#9aa1cf);font-weight:600}'
+'.lad small{position:absolute;top:8px;right:10px;font-size:9px;font-weight:800;letter-spacing:.08em;color:var(--lime,#c8ff3d);background:#ffffff14;border-radius:99px;padding:2px 7px}';
document.head.appendChild(css);
var m=location.pathname.match(/^\/s\/([^\/]+)/), slug=m?decodeURIComponent(m[1]):'';
var seen=[],chain=Promise.resolve();
function load(box){
  if(box.getAttribute('data-ad-done'))return Promise.resolve();
  box.setAttribute('data-ad-done','1');
  var q='placement='+encodeURIComponent(box.getAttribute('data-ad'))+'&max='+(box.getAttribute('data-max')||2);
  var shop=box.getAttribute('data-shop')||slug; if(shop)q+='&shop='+encodeURIComponent(shop);
  var ar=box.getAttribute('data-area'); if(ar)q+='&area='+encodeURIComponent(ar);
  return (seen.length&&(q+='&skip='+seen.join(',')),fetch('/api/ads?'+q,{cache:'no-store'})).then(function(r){return r.json()}).then(function(d){
    (d.ads||[]).forEach(function(a){seen.push(a.id);
      var el=document.createElement(a.go?'a':'div'); el.className='lad';
      if(a.go){el.href='/ad/'+a.id+'/go';el.target='_blank';el.rel='sponsored noopener'}
      if(a.img){var im=document.createElement('img');im.src='/ad/'+a.id+'/img';im.alt='';im.loading='lazy';el.appendChild(im)}
      var t=document.createElement('div'),b=document.createElement('b'),s=document.createElement('span'),g=document.createElement('small');
      b.textContent=a.title; s.textContent=a.text||''; g.textContent='AD';
      t.appendChild(b); t.appendChild(s); el.appendChild(t); el.appendChild(g); box.appendChild(el);
    });
  }).catch(function(){});
}
window.loadAds=function(root){[].slice.call((root||document).querySelectorAll('[data-ad]')).forEach(function(b){chain=chain.then(function(){return load(b)})})};
window.loadAds();
})();"""


@app.route("/ads.js")
def ads_js():
    resp = app.response_class(ADS_JS + advertise.LINK_JS, mimetype="application/javascript")
    resp.headers["Cache-Control"] = "public, max-age=3600"
    return resp


@app.route("/super/ads/save", methods=["POST"])
def super_ad_save():
    super_only()
    f = request.form
    aid = f.get("id", 0, type=int)
    title = " ".join(f.get("title", "").split())[:60]
    text = " ".join(f.get("text", "").split())[:140]
    link_raw = f.get("link", "").strip()
    link = clean_link(link_raw)
    places = ",".join(k for k, _ in AD_PLACES if k in f.getlist("places"))
    areas = ",".join(x.strip() for x in f.get("areas", "").split(",") if x.strip())[:200]
    starts, ends = good_date(f.get("starts", "")), good_date(f.get("ends", ""))
    back = redirect(url_for("super_panel", _anchor="ads"))
    err = ("Title podunga" if not title else "Enga kaattanum nu onnavadhu select pannunga" if not places
           else "Link / number sariyilla (10 digit number illa https:// link podunga)" if link_raw and not link
           else "End date, start date-kku munnaadi irukku" if starts and ends and ends < starts else "")
    name, img, url, data = "", request.files.get("image"), f.get("image_url", "").strip(), None
    if not err and img and img.filename:
        data = img.read(AD_IMG_MAX + 1)
    elif not err and url:
        data, err = fetch_image(url)
    if not err and data is not None:
        if len(data) > AD_IMG_MAX:
            err = "Image 300 KB-ku kammiya irukkanum"
        elif not img_ext(data):
            err = "Image jpg / png / webp mattum"
        else:
            name = uuid.uuid4().hex + "." + img_ext(data)
            with open(os.path.join(ADS_DIR, name), "wb") as fh:
                fh.write(data)
    if err:
        session["super_msg"] = err
        return back
    with db() as c:
        if aid:
            old = c.execute("SELECT image FROM ads WHERE id=?", (aid,)).fetchone()
            if not old:
                session["super_msg"] = "Andha ad illa"
                drop_ad_img(name)
                return back
            keep = "" if (name or f.get("remove_img")) else old["image"]
            if keep != old["image"]:
                drop_ad_img(old["image"])
            c.execute("""UPDATE ads SET title=?,text=?,link=?,image=?,places=?,areas=?,starts=?,ends=?
                         WHERE id=?""", (title, text, link, keep or name, places, areas, starts, ends, aid))
            session["super_msg"] = "Ad update aachu"
        else:
            c.execute("""INSERT INTO ads(title,text,link,image,places,areas,starts,ends)
                         VALUES(?,?,?,?,?,?,?,?)""", (title, text, link, name, places, areas, starts, ends))
            session["super_msg"] = "Ad add aachu"
    return back


@app.route("/super/ads/<int:aid>/toggle", methods=["POST"])
def super_ad_toggle(aid):
    super_only()
    with db() as c:
        c.execute("UPDATE ads SET active=1-active WHERE id=?", (aid,))
    return redirect(url_for("super_panel", _anchor="ads"))


@app.route("/super/ads/<int:aid>/delete", methods=["POST"])
def super_ad_delete(aid):
    super_only()
    with db() as c:
        r = c.execute("SELECT image FROM ads WHERE id=?", (aid,)).fetchone()
        if r:
            drop_ad_img(r["image"])
            c.execute("DELETE FROM ads WHERE id=?", (aid,))
    session["super_msg"] = "Ad delete aachu"
    return redirect(url_for("super_panel", _anchor="ads"))


# ---------------- background cleanup ----------------
def sweep_orphans():
    """uploads folder-la order-oda link illaadha (DB-la stored-ah illaadha) files-a delete pannum.
    ORPHAN_AFTER-ku mela pazhaya files mattum, so ippo upload aagittu irukkura file thodaadhu."""
    with db() as c:
        known = {r["stored"] for r in c.execute("SELECT stored FROM orders WHERE stored!=''")}
    now = time.time()
    for e in os.scandir(UPLOADS):
        try:
            if e.is_file() and e.name not in known and now - e.stat().st_mtime > ORPHAN_AFTER:
                os.remove(e.path)
        except OSError:
            continue


def cleanup_loop():
    while True:
        try:
            cutoff = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() - FILE_TTL))
            with db() as c:
                rows = c.execute("""SELECT id,stored FROM orders WHERE stored!='' AND
                                    (status IN ('cancelled','ready') OR created<?)""", (cutoff,)).fetchall()
                for r in rows:
                    remove_file(r["stored"])
                    c.execute("UPDATE orders SET stored='' WHERE id=?", (r["id"],))
                c.execute("UPDATE orders SET status='failed' WHERE paid=1 AND created<? AND status IN ('waiting','queued')",
                          (cutoff,))
                c.execute("UPDATE orders SET status='cancelled' WHERE created<? AND status IN ('waiting','queued')",
                          (cutoff,))
            with db() as c:
                # expired aana customer coupons mattum delete (expire aagaadhadhu, use aanaalum irukkum)
                c.execute("DELETE FROM coupon_issues WHERE expires<datetime('now')")
            sweep_orphans()         # DB-la illaadha pazhaya files-um 24 hr-kulla poidum
        except Exception as e:
            app.logger.warning("Cleanup failed: %s", e)
        time.sleep(CLEANUP_EVERY)


init_db()
advertise.init(app, db)
threading.Thread(target=cleanup_loop, daemon=True).start()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)

from werkzeug.middleware.proxy_fix import ProxyFix
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)