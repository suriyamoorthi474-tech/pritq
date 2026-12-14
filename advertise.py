"""Ad / coupon kudukka virumbura business-kaana contact page + super admin list."""
import os, re, time
from flask import request, session, redirect, url_for, render_template_string

WANTS = ("Ad", "Coupon / offer", "Rendum")
HITS = {}       # ip -> request times (spam thadukka)

# ad slot keezha "contact pannunga" link (oru page-ku oru thadava)
LINK_JS = r"""
(function(){
var b=document.querySelectorAll('[data-ad]'); if(/^\/(shops|join)?$/.test(location.pathname)||!b.length||document.querySelector('a[href="/advertise"]'))return;
var a=document.createElement('a');
a.href='/advertise'; a.target='_blank'; a.rel='noopener';
a.textContent='Unga ad / offer inga podanuma? Contact pannunga';
a.style.cssText='display:block;text-align:center;font-size:12px;margin:8px 0;color:inherit;opacity:.75';
var last=b[b.length-1]; last.parentNode.insertBefore(a,last.nextSibling);
})();"""

STYLE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<style>*{box-sizing:border-box}body{font-family:sans-serif;max-width:480px;margin:24px auto;padding:0 16px}
input,select,textarea{width:100%;padding:11px;margin:6px 0;font-size:16px}
button,.wa{display:block;width:100%;padding:12px;font-size:16px;text-align:center;margin:8px 0}
.wa{background:#25d366;color:#000;border-radius:8px;text-decoration:none;font-weight:700}
.r{border:1px solid #ccc;border-radius:8px;padding:12px;margin:10px 0;overflow-wrap:anywhere}.d{opacity:.55}
.e{color:#c00}</style>"""

FORM = STYLE + """<title>Advertise with us</title>
<h2>Unga business-a inga vilambaram pannunga</h2>
<p>Print panna varra customers-ku unga ad / offer kaattalaam.</p>
{% if sent %}<p><b>Vandhuduchu! Seekiram call panrom.</b></p>{% else %}
{% if wa %}<a class=wa href="https://wa.me/{{ wa }}?text=Enakku%20ad%20%2F%20coupon%20podanum" target=_blank rel=noopener>WhatsApp-la pesunga</a>
<p style="text-align:center"><a href="tel:+{{ wa }}">Call: {{ wa[-10:] }}</a><br>illa details anuppunga</p>{% endif %}
{% if error %}<p class=e>{{ error }}</p>{% endif %}
<form method=post>
<input name=business placeholder="Business peru" maxlength=60 required value="{{ f.business }}">
<input name=owner placeholder="Unga peru" maxlength=50 value="{{ f.owner }}">
<input name=phone type=tel placeholder="Mobile number" maxlength=20 required value="{{ f.phone }}">
<input name=area placeholder="Area / ooru" maxlength=80 value="{{ f.area }}">
<select name=want>{% for w in wants %}<option {{ 'selected' if w == f.want }}>{{ w }}</option>{% endfor %}</select>
<textarea name=message rows=3 maxlength=300 placeholder="Enna offer / ad? (optional)">{{ f.message }}</textarea>
<input name=website style="display:none" tabindex=-1 autocomplete=off>
<button>Anuppunga</button></form>{% endif %}
"""

LIST = STYLE + """<title>Ad requests</title>
<p><a href="/super">&larr; Super admin</a></p><h2>Ad / coupon requests</h2>
{% for r in rows %}<div class="r {{ 'd' if r.done }}">
<b>{{ r.business }}</b> {% if r.owner %}&mdash; {{ r.owner }} {% endif %}({{ r.want }})<br>
<a href="tel:+91{{ r.phone }}">{{ r.phone }}</a> |
<a href="https://wa.me/91{{ r.phone }}" target=_blank rel=noopener>WhatsApp</a><br>
{{ r.area }}<br><small>{{ r.when }}</small>
{% if r.message %}<p>{{ r.message }}</p>{% endif %}
<form method=post action="/super/ad-requests/{{ r.id }}"><button>{{ 'Thirumba pending' if r.done else 'Pesiyaachu' }}</button></form>
</div>{% else %}<p>Innum request varala.</p>{% endfor %}
"""


# "/" and "/shops" pages-la theriyura chinna form (template maatha thevai illa)
WIDGET = """<style>
#adw{position:fixed;right:14px;bottom:calc(92px + env(safe-area-inset-bottom));z-index:50;font:600 15px system-ui,sans-serif;text-align:right}
#adw summary{display:inline-block;list-style:none;cursor:pointer;background:#c8ff3d;color:#12143a;border-radius:99px;padding:12px 18px;font-weight:800;box-shadow:0 6px 20px #0006}
#adw summary::-webkit-details-marker{display:none}
#adw[open] summary::after{content:" \\2715"}
#adw form{position:absolute;right:0;bottom:56px;width:min(320px,calc(100vw - 28px));max-height:65vh;overflow:auto;background:#fff;color:#12143a;border-radius:20px;padding:16px;text-align:left;box-shadow:0 14px 40px #0008}
.adf .t{display:flex;gap:6px;margin-bottom:10px}
.adf .t label{flex:1;cursor:pointer}
.adf .t input{position:absolute;opacity:0}
.adf .t span{display:block;text-align:center;border:2px solid #12143a;border-radius:12px;padding:9px 4px}
.adf .t input:checked+span{background:#12143a;color:#c8ff3d}
.adf .t input:focus-visible+span{outline:3px solid #7aa800}
.adf .f{display:block;width:100%;box-sizing:border-box;margin:0 0 8px;padding:12px;font:16px system-ui;border:1.5px solid #cfd3ea;border-radius:12px;background:#fff;color:#12143a}
.adf button{width:100%;border:0;border-radius:12px;padding:13px;font:800 16px system-ui;background:#12143a;color:#fff;cursor:pointer}
.adf p{margin:8px 0 0;text-align:center}
.adf p a{color:#12143a}
.adsw{display:flex;gap:4px;background:#12143a;border-radius:99px;padding:5px;margin:0 0 12px}
.adsw button{flex:1;border:0;border-radius:99px;padding:12px 6px;font:800 14px system-ui;background:transparent;color:#fff;cursor:pointer}
.adsw button[aria-pressed=true]{background:#c8ff3d;color:#12143a}
.adbox>.adf{background:#fff;color:#12143a;border-radius:20px;padding:16px;font:600 15px system-ui,sans-serif;box-shadow:0 10px 30px #0004;text-align:left}
</style>
<details id="adw"><summary>&#128226; Ad / Coupon</summary>
<form class="adf" method="post" action="/advertise">
<div class="t">
<label><input type="radio" name="want" value="Ad" checked><span>Ad</span></label>
<label><input type="radio" name="want" value="Coupon / offer"><span>Coupon</span></label>
<label><input type="radio" name="want" value="Rendum"><span>Rendum</span></label>
</div>
<input class="f" name="business" placeholder="Business peru" maxlength="60" required>
<input class="f" name="phone" type="tel" placeholder="Mobile number" maxlength="20" required>
<input name="website" style="display:none" tabindex="-1" autocomplete="off">
<button>Anuppunga</button>
<p id="adwm" role="status"></p>
<p><a href="https://wa.me/WANUM" target="_blank" rel="noopener">WhatsApp</a> &middot; <a href="tel:+WANUM">Call WASHOW</a></p>
</form></details>
<script>
var adform=document.querySelector('#adw form');
adform.onsubmit=function(e){
  e.preventDefault();
  var f=this,m=document.getElementById('adwm'),b=f.querySelector('button');
  b.disabled=true;m.textContent='';
  fetch('/advertise',{method:'POST',body:new FormData(f)}).then(function(r){
    return r.text().then(function(t){
      if(r.ok&&r.url.indexOf('sent=1')>0){f.reset();m.textContent='Vandhuduchu! Seekiram call panrom.';return}
      var x=new DOMParser().parseFromString(t,'text/html').querySelector('.e');
      m.textContent=x?x.textContent:'Thirumba try pannunga';
    });
  }).catch(function(){m.textContent='Net check pannunga'}).then(function(){b.disabled=false});
};
// shop join form irundha: adhu pakkathula switch, floating button venam
(function(){
  var n=document.querySelector('form [name="shop_name"]'); if(!n)return;
  var join=n.form, box=document.createElement('div'), sw=document.createElement('div');
  box.className='adbox'; sw.className='adsw';
  join.parentNode.insertBefore(box,join);
  box.appendChild(sw); box.appendChild(join); box.appendChild(adform);
  document.getElementById('adw').remove();
  var btns=['\\uD83C\\uDFEA Shop serkka','\\uD83D\\uDCE2 Ad / Coupon'].map(function(t,i){
    var b=document.createElement('button'); b.type='button'; b.textContent=t;
    b.onclick=function(){show(i)}; sw.appendChild(b); return b;
  });
  function show(i){
    join.style.display=i?'none':'';
    adform.style.display=i?'':'none';
    btns.forEach(function(b,k){b.setAttribute('aria-pressed',k===i)});
  }
  show(location.hash==='#advertise'?1:0);
})();
</script>"""


def init(app, db):
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS ad_requests(
            id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            business TEXT, owner TEXT, phone TEXT, area TEXT, want TEXT,
            message TEXT DEFAULT '', done INTEGER DEFAULT 0,
            created TIMESTAMP DEFAULT (now() at time zone 'utc'))""")
        # public API key vechu yaarum padikka koodaadhu
        c.execute("ALTER TABLE ad_requests ENABLE ROW LEVEL SECURITY")

    @app.after_request
    def add_widget(resp):
        if (request.path in ("/", "/join", "/shops")
                and resp.status_code == 200 and resp.mimetype == "text/html"):
            num = re.sub(r"\D", "", os.environ.get("CONTACT_WHATSAPP") or "918667694224")
            box = WIDGET.replace("WANUM", num).replace("WASHOW", num[-10:])
            if 'id="adform"' in resp.get_data(as_text=True):   # landing-la sondha form irukku
                return resp
            page = re.sub(r'<section class="adv".*?</section>\s*', "", resp.get_data(as_text=True), flags=re.S)
            head, tag, tail = page.rpartition("</body>")
            if tag:
                resp.set_data(head + box + tag + tail)
        return resp

    @app.context_processor
    def contact_number():   # landing advertise form-oda WhatsApp / call number
        return {"contact_wa": re.sub(r"\D", "", os.environ.get("CONTACT_WHATSAPP") or "918667694224")}

    @app.context_processor
    def ad_pending():       # super dashboard badge-kaaga
        if session.get("super") is not True:
            return {}
        with db() as c:
            return {"ad_pending": c.execute("SELECT COUNT(*) FROM ad_requests WHERE done=0").fetchone()[0]}

    @app.route("/advertise", methods=["GET", "POST"])
    def advertise_page():
        f, error = {}, None
        if request.method == "POST":
            limits = dict(business=60, owner=50, phone=20, area=80, want=20, message=300)
            f = {k: " ".join(request.form.get(k, "").split())[:n] for k, n in limits.items()}
            m = re.fullmatch(r"(?:\+91|91|0)?([6-9][0-9]{9})", re.sub(r"[\s()-]", "", f["phone"]))
            ip, now = request.remote_addr, time.time()
            hits = [t for t in HITS.get(ip, []) if now - t < 3600]
            f = {k: f.get(k, "") for k in limits}
            if not f["business"]:
                error = "Business peru podunga"
            elif not m:
                error = "10 digit mobile number podunga"
            elif len(hits) >= 5:
                error = "Neraya thadava anuppiteenga. Apram try pannunga"
            else:
                if not request.form.get("website"):     # bot mattum dhaan fill pannum
                    want = f["want"] if f["want"] in WANTS else WANTS[0]
                    with db() as c:
                        if not c.execute("SELECT 1 FROM ad_requests WHERE phone=? AND done=0",
                                         (m.group(1),)).fetchone():
                            c.execute("INSERT INTO ad_requests(business,owner,phone,area,want,message) "
                                      "VALUES(?,?,?,?,?,?)",
                                      (f["business"], f["owner"], m.group(1), f["area"], want, f["message"]))
                    HITS[ip] = hits + [now]
                return redirect(url_for("advertise_page", sent=1))
        wa = re.sub(r"\D", "", os.environ.get("CONTACT_WHATSAPP") or "918667694224")
        return render_template_string(FORM, f=f, error=error, wants=WANTS, wa=wa,
                                      sent=request.args.get("sent") == "1")

    @app.route("/super/ad-requests")
    def ad_requests():
        if session.get("super") is not True:
            return redirect("/super")
        with db() as c:
            rows = c.execute("""SELECT *, to_char(created + interval '330 minutes', 'YYYY-MM-DD HH24:MI:SS') "when" FROM ad_requests
                                ORDER BY done, id DESC LIMIT 200""").fetchall()
        return render_template_string(LIST, rows=rows)

    @app.route("/super/ad-requests/<int:rid>", methods=["POST"])
    def ad_request_done(rid):
        if session.get("super") is not True:
            return redirect("/super")
        with db() as c:
            c.execute("UPDATE ad_requests SET done=1-done WHERE id=?", (rid,))
        return redirect(url_for("ad_requests"))