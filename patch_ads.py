"""Ads patch (Coupons tab slot + /shops page-la area ads). app.py irukkura folder-la run pannunga:  python patch_ads.py"""
import os, sys

HOME = os.path.join("templates", "home.html")
AREA_JS = '''<script>
/* area ads: last use panna shop / favourite shop-oda area; theriyalana "*" = ellaa ads */
(function(){var s=null;try{
  var o=JSON.parse(localStorage.getItem("myorders"))||[], f=JSON.parse(localStorage.getItem("favs"))||[];
  var slug=o.length?String(o[0].base).replace("/s/",""):(f[0]||"");
  s=SHOPS.filter(function(x){return x.slug===slug})[0];}catch(e){}
  var area=(s&&s.area)||"*";
  [].forEach.call(document.querySelectorAll("[data-ad]"),function(b){
    if(!b.getAttribute("data-area")&&!b.getAttribute("data-shop"))b.setAttribute("data-area",area)});
})();
</script>
<script src="/ads.js"></script>'''

EDITS = [
    ("app.py",
     '("shops", "Shops list"), ("landing", "Landing page"),',
     '("shops", "Shops list"), ("coupons", "Coupons tab"), ("landing", "Landing page"),',
     '("coupons", "Coupons tab")'),
    ("app.py",
     'if not wanted or (area and any(x in area for x in wanted)):',
     'if not wanted or area == "*" or (area and any(x in area for x in wanted)):',
     'area == "*"'),
    (HOME,
     '<h1>Coupons</h1><div id="coupons"></div></main>',
     '<h1>Coupons</h1><div data-ad="coupons"></div><div id="coupons"></div></main>',
     'data-ad="coupons"'),
    (HOME,
     '<script src="/ads.js"></script>',
     AREA_JS,
     'area ads: last use panna'),
    # ---- same ad ore page-la rendu thadava varaadhu ----
    ("app.py",
     "function load(box){",
     "var seen=[],chain=Promise.resolve();\nfunction load(box){",
     "var seen=[],chain="),
    ("app.py",
     "if(box.getAttribute('data-ad-done'))return;",
     "if(box.getAttribute('data-ad-done'))return Promise.resolve();",
     "return Promise.resolve();"),
    ("app.py",
     "fetch('/api/ads?'+q,{cache:'no-store'}).then(function(r){return r.json()}).then(function(d){",
     "return (seen.length&&(q+='&skip='+seen.join(',')),fetch('/api/ads?'+q,{cache:'no-store'})).then(function(r){return r.json()}).then(function(d){",
     "'&skip='+seen.join"),
    ("app.py",
     "(d.ads||[]).forEach(function(a){",
     "(d.ads||[]).forEach(function(a){seen.push(a.id);",
     "seen.push(a.id)"),
    ("app.py",
     "window.loadAds=function(root){[].slice.call((root||document).querySelectorAll('[data-ad]')).forEach(load)};",
     "window.loadAds=function(root){[].slice.call((root||document).querySelectorAll('[data-ad]')).forEach(function(b){chain=chain.then(function(){return load(b)})})};",
     "chain=chain.then"),
    ("app.py",
     'picked = ads_for(place, area)[:min(max(request.args.get("max", 2, type=int), 1), 3)]',
     'skip = {int(x) for x in request.args.get("skip", "").split(",") if x.isdigit()}\n'
     '    picked = [r for r in ads_for(place, area) if r["id"] not in skip][:min(max(request.args.get("max", 2, type=int), 1), 3)]',
     'if r["id"] not in skip'),
    # ---- ad card style: dark theme-oda blend aaganum (white box illa) ----
    ("app.py",
     "margin:10px 0;padding:11px 13px;border-radius:16px;'",
     "margin:12px 0;padding:10px 12px;border-radius:18px;overflow:hidden;'",
     "margin:12px 0;padding:10px 12px"),
    ("app.py",
     "+'background:var(--cd,#fff);color:var(--ink,#12143a);border:1px solid var(--ln,#d5daee);text-decoration:none;position:relative}'",
     "+'background:linear-gradient(160deg,var(--panel2,#1b2150),var(--panel,#151a3d));color:var(--txt,#eef0ff);border:1px solid var(--line,#2c3366);text-decoration:none;position:relative}'",
     "var(--panel2,#1b2150)"),
    ("app.py",
     ".lad b{display:block;font-size:14px;line-height:1.3}",
     ".lad b{display:block;font-size:14px;line-height:1.3;padding-right:34px}",
     "line-height:1.3;padding-right:34px"),
    ("app.py",
     "color:var(--mut,#575e82);font-weight:600}'",
     "color:var(--dim,#9aa1cf);font-weight:600}'",
     "color:var(--dim,#9aa1cf);font-weight:600"),
    ("app.py",
     "top:6px;right:10px;font-size:10px;font-weight:800;letter-spacing:.06em;color:var(--mut,#575e82);opacity:.8}'",
     "top:8px;right:10px;font-size:9px;font-weight:800;letter-spacing:.08em;color:var(--lime,#c8ff3d);background:#ffffff14;border-radius:99px;padding:2px 7px}'",
     "border-radius:99px;padding:2px 7px"),
]

ok = True
for path, old, new, marker in EDITS:
    if not os.path.isfile(path):
        print(f"X {path} kedaikkala. app.py irukkura folder-la run pannunga"); ok = False; continue
    with open(path, encoding="utf-8", newline="") as f:
        text = f.read()
    if marker in text:
        print(f"= {path}: already patch aayiduchu ({marker[:25]})"); continue
    if text.count(old) != 1:
        print(f"X {path}: expected line kedaikkala ({old[:40]}...)"); ok = False; continue
    if not os.path.exists(path + ".bak"):
        with open(path + ".bak", "w", encoding="utf-8", newline="") as f:
            f.write(text)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text.replace(old, new))
    print(f"✓ {path} update aachu")
# ---- ovvoru ad slot-lum 1 ad mattum (top / bottom-la vera vera ads varum) ----
import re
SLOT = re.compile(r'<div data-ad="(\w+)"></div>')
for path in (os.path.join("templates", n) for n in ("home.html", "upload.html", "landing.html")):
    if not os.path.isfile(path):
        print(f"- {path} kedaikkala, skip"); continue
    with open(path, encoding="utf-8", newline="") as f:
        text = f.read()
    new, n = SLOT.subn(r'<div data-ad="\1" data-max="1"></div>', text)
    if not n:
        print(f"= {path}: slots-ku already data-max irukku (illa slot illa)"); continue
    if not os.path.exists(path + ".bak"):
        with open(path + ".bak", "w", encoding="utf-8", newline="") as f:
            f.write(text)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(new)
    print(f"✓ {path}: {n} slot(s)-ku data-max=1 add aachu")

print("\nApp-a restart pannunga." if ok else "\nSila edits aagala, mela paarunga.")
sys.exit(0 if ok else 1)