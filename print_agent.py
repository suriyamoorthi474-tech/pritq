"""Shop PC-la run pannu:  python print_agent.py
Server-a poll panni, queued jobs-a download panni, printer-ku anuppum.
Printer problem (paper illa, jam...) irundha server-ku solli, owner/customer-ku kaattum.

.env (print_agent.py irukkura same folder):
    SERVER=https://ungal-server
    AGENT_KEY=<long random key - server key-oda same>
    PRINTER=              # blank = default printer
    SUMATRA=C:\\Program Files\\SumatraPDF\\SumatraPDF.exe
    SEPARATOR=1           # 0 = separator slip off
    DUPLEX_LANDSCAPE=short
    PAPER=A4              # blank = printer default
    SCALE=fit             # fit / shrink / noscale (blank = Sumatra default)
Log: agent.log (same folder, auto-rotate)
"""
import os
import sys
import time
import shutil
import logging
import subprocess
import tempfile
import platform
import textwrap
from logging.handlers import RotatingFileHandler

import requests
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from pypdf import PdfReader, PdfWriter

BASE = os.path.dirname(os.path.abspath(__file__))

try:  # .env file (print_agent.py irukkura same folder) padikkum
    from dotenv import load_dotenv
    load_dotenv(os.path.join(BASE, ".env"))
except ImportError:
    pass

# ---------- Logging (console + agent.log, 1MB x 3 files) ----------
log = logging.getLogger("agent")
log.setLevel(logging.INFO)
_fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
_fh = RotatingFileHandler(os.path.join(BASE, "agent.log"), maxBytes=1_000_000,
                          backupCount=3, encoding="utf-8")
_fh.setFormatter(_fmt)
_sh = logging.StreamHandler()
_sh.setFormatter(_fmt)
log.addHandler(_fh)
log.addHandler(_sh)

# ---------- Config ----------
SERVER = os.environ.get("SERVER", "http://localhost:5000").rstrip("/")
KEY = os.environ.get("AGENT_KEY", "change-me")
PRINTER = os.environ.get("PRINTER", "")          # blank = default printer
SUMATRA = os.environ.get("SUMATRA", r"C:\Program Files\SumatraPDF\SumatraPDF.exe")
SEPARATOR = os.environ.get("SEPARATOR", "1") == "1"   # 0 = off
# 2-in-1 (landscape) sheets double side-la back side thalai keezha vandhaa "short" nu maathunga
DUPLEX_LANDSCAPE = os.environ.get("DUPLEX_LANDSCAPE", "short")
PAPER = os.environ.get("PAPER", "A4")            # blank = printer default
SCALE = os.environ.get("SCALE", "fit")           # fit / shrink / noscale, blank = default
H = {"X-Agent-Key": KEY, "X-Agent-Features": "files"}   # files = thani colour / copies theriyum

http = requests.Session()                        # connection reuse

# Windows printer error codes (printing-a nirutthum)
ERRORS = {"4": "paper illa", "6": "toner illa", "7": "door open", "8": "paper jam",
          "9": "offline", "10": "service venum", "11": "output tray full"}
# Warning mattum (printing nikkaadhu)
WARNINGS = {"3": "paper kammiya irukku", "5": "toner kammiya irukku"}


class BadFile(Exception):
    """PDF-la thappu (corrupt / encrypted / pages mismatch). Retry panninaalum fix aagaadhu."""


def startup_checks():
    if KEY == "change-me":
        raise SystemExit("AGENT_KEY maathunga (.env file-la server key-oda same-a podunga)")
    if platform.system() == "Windows":
        if not os.path.exists(SUMATRA):
            raise SystemExit(f"SumatraPDF kidaikala: {SUMATRA}  (.env-la SUMATRA path set pannunga)")
    elif not shutil.which("lp"):
        raise SystemExit("'lp' (CUPS) install aagala")
    if SERVER.startswith("http://") and "localhost" not in SERVER and "127.0.0.1" not in SERVER:
        log.warning("SERVER http-la irukku - HTTPS use pannunga (key plain-a pogum)")


# ---------- Printer status ----------
def _check_printer():
    """(problem, warning). Problem = print nirutthanum, warning = mattum solla. (Windows mattum)"""
    if platform.system() != "Windows":
        return None, None
    script = ("$p = Get-CimInstance Win32_Printer | Where-Object { "
              "if ($env:PRINTER) { $_.Name -eq $env:PRINTER } else { $_.Default } }; "
              "if ($p) { \"$($p.WorkOffline),$($p.DetectedErrorState)\" } else { 'missing' }")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                             capture_output=True, text=True, check=True, timeout=30).stdout.strip()
    except Exception as e:
        log.warning("Printer status check panna mudiyala: %s", e)
        return None, None
    if out == "missing":
        return "printer kandupidikka mudiyala", None
    offline, _, code = out.partition(",")
    if offline == "True":
        return "offline", None
    return ERRORS.get(code), WARNINGS.get(code)


_status_cache = (0.0, (None, None))


def printer_status(ttl=10):
    """PowerShell ovvoru 3 sec-ku run aagaama, 'ttl' sec-ku cache pannum."""
    global _status_cache
    now = time.time()
    if now - _status_cache[0] >= ttl:
        _status_cache = (now, _check_printer())
    return _status_cache[1]


_last_sent = None       # server-ku last anuppina (problem, warning); ("","") = ellam OK
_last_sent_at = 0.0


def send_status(problem, warning=None):
    """Printer problem / warning-a server-ku solludhu (owner admin + customer page-la kaattum).
    Problem/warning irukkumbodhu 15 sec-ku oru dhadava anuppum (agent online-nu kaatta).
    Ellam OK-na maarum bodhu mattum anuppum."""
    global _last_sent, _last_sent_at
    state = (problem or "", warning or "")
    now = time.time()
    if state == ("", "") and _last_sent == ("", ""):
        return
    if state == _last_sent and now - _last_sent_at < 15:
        return
    try:
        http.post(f"{SERVER}/agent/heartbeat",
                  json={"problem": state[0], "warning": state[1]},
                  headers=H, timeout=10).raise_for_status()
        _last_sent, _last_sent_at = state, now
    except Exception as e:
        log.warning("Heartbeat anuppa mudiyala: %s", e)   # fail aanaalum print velai nikka koodadhu


def wait_until_printed(timeout=900):
    """Spooler queue empty aagura varai wait (Sumatra spool panna udane return aagidum).
    Wait-la problem vandha server-ku solli, fix aagura varai wait pannum.
    Timeout-la fail-nu report pannaadhu (appadi panna retry-la duplicate print aagum)."""
    if platform.system() != "Windows":
        return True
    script = ("$n = if ($env:PRINTER) { $env:PRINTER } else { "
              "(Get-CimInstance Win32_Printer | Where-Object Default).Name }; "
              "(Get-PrintJob -PrinterName $n | Measure-Object).Count")
    time.sleep(2)                        # job queue-la varadhukku konjam time
    end = time.time() + timeout
    while time.time() < end:
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                                 capture_output=True, text=True, timeout=30).stdout.strip()
        except Exception as e:
            log.warning("Queue check panna mudiyala: %s", e)
            return True
        if not out.isdigit():            # Get-PrintJob illa / error -> block pannaadhey
            return True
        if out == "0":
            return True
        problem, warning = printer_status()
        send_status(problem, warning)
        time.sleep(10)
    log.warning("Print %s sec-kku mela aachu, queue innum empty aagala (problem server-ku theriyum)", timeout)
    return True


# ---------- Separator slip ----------
def make_separator(path, job):
    w, h = A4
    c = canvas.Canvas(path, pagesize=A4)
    c.setFont("Helvetica-Bold", 80)
    c.drawCentredString(w / 2, h - 220, str(job["token"]))
    c.setFont("Helvetica-Bold", 30)
    files = job.get("files") or []
    lines = [f"COPIES: {job['copies']}",
             "COLOUR" if job["color"] == "color" else "B/W",
             "DOUBLE SIDE" if job["sides"] == "double" else "SINGLE SIDE"]
    if files:
        lines[:2] = [f"{len(files)} FILES - MIXED"]
    step = 40 if files else 55
    if job.get("pages"):
        lines.append(f"PAGES: {job['pages']}")
    if job.get("binding"):
        lines.append(str(job["binding"]).upper())
    if job.get("nup", 1) > 1:
        lines.append(f"{job['nup']} PAGES PER SHEET")
    if job.get("urgent"):
        lines.insert(0, "*** URGENT ***")
    for i, line in enumerate(lines):
        c.drawCentredString(w / 2, h - 340 - i * step, line)
    y = h - 340 - len(lines) * step - 10
    if job.get("note"):
        c.setFont("Helvetica-Bold", 20)
        for line in textwrap.wrap("NOTE: " + job["note"], 36):
            c.drawCentredString(w / 2, y, line)
            y -= 24
    c.setFont("Helvetica", 11)
    for i, f in enumerate(files):          # 2 columns, 20 files varai
        colour = "COLOUR" if f["color"] == "color" else "B/W"
        c.drawString(40 + (i % 2) * 265, y - 10 - (i // 2) * 14,
                     f"File {i + 1}: {f['pages']} pg, {colour} x {f['copies']}")
    c.save()


# ---------- PDF helpers ----------
def open_pdf(path):
    """PDF open pannum. Corrupt / password-protected-na BadFile."""
    try:
        reader = PdfReader(path)
        if reader.is_encrypted and not reader.decrypt(""):
            raise BadFile("PDF password-protected")
        return reader
    except BadFile:
        raise
    except Exception as e:
        raise BadFile(f"PDF padikka mudiyala: {e}")


def check_pdf(path, job):
    """Print-ku munnaadi PDF sari-nu paakkum."""
    n = len(open_pdf(path).pages)
    if n == 0:
        raise BadFile("PDF-la page illa")
    files = job.get("files")
    if files:
        need = max(f["start"] + f["pages"] for f in files)
        if need > n:
            raise BadFile(f"PDF-la {n} pages mattum irukku, job-ku {need} venum")


def is_landscape(path):
    """First page landscape-a nu paakkum (rotation-um serthu)."""
    try:
        page = PdfReader(path).pages[0]
        w, h = float(page.mediabox.width), float(page.mediabox.height)
        if (page.get("/Rotate") or 0) % 180 == 90:
            w, h = h, w
        return w > h
    except Exception as e:
        log.warning("Orientation check panna mudiyala: %s", e)
        return False


def print_pdf(path, job):
    copies = job["copies"]
    short = (job["sides"] == "double" and DUPLEX_LANDSCAPE == "short"
             and is_landscape(path))
    if platform.system() == "Windows":
        duplex = ("duplexshort" if short else "duplex") if job["sides"] == "double" else "simplex"
        settings = [f"{copies}x", duplex,
                    "color" if job["color"] == "color" else "monochrome"]
        if PAPER:
            settings.append(f"paper={PAPER}")
        if SCALE:
            settings.append(SCALE)
        cmd = [SUMATRA]
        cmd += ["-print-to", PRINTER] if PRINTER else ["-print-to-default"]
        cmd += ["-print-settings", ",".join(settings), "-silent", path]
    else:  # Linux / Mac (CUPS)
        cmd = ["lp", "-n", str(copies)]
        if PRINTER:
            cmd += ["-d", PRINTER]
        sides_opt = ("two-sided-short-edge" if short else "two-sided-long-edge") \
            if job["sides"] == "double" else "one-sided"
        cmd += ["-o", "sides=" + sides_opt]
        cmd += ["-o", "print-color-mode=color" if job["color"] == "color" else "print-color-mode=monochrome"]
        if PAPER:
            cmd += ["-o", f"media={PAPER}"]
        cmd += ["-o", "collate=true", path]
    subprocess.run(cmd, check=True, timeout=300)


def split_files(path, job, folder):
    """Mixed order: ovvoru file-aiyum thani PDF + athoda print settings."""
    reader = open_pdf(path)
    out = []
    for i, f in enumerate(job["files"]):
        writer = PdfWriter()
        for n in range(f["start"], f["start"] + f["pages"]):
            writer.add_page(reader.pages[n])
        part = os.path.join(folder, f"file{i}.pdf")
        with open(part, "wb") as fh:
            writer.write(fh)
        out.append((part, {"copies": f["copies"], "color": f["color"],
                           "sides": job["sides"] if f["pages"] > 1 else "single"}))
    return out


# ---------- Job processing ----------
def process(job):
    """Download + print + queue empty aagura varai wait.
    Return: "ok" / "fail" (retry pannalaam) / "bad" (file thappu, retry-la payan illa)."""
    try:
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "job.pdf")
            r = http.get(f"{SERVER}/agent/file/{job['id']}", headers=H, timeout=60)
            r.raise_for_status()          # error page print aagama thadukkum
            with open(p, "wb") as f:
                f.write(r.content)
            check_pdf(p, job)
            work = split_files(p, job, d) if job.get("files") else [(p, job)]
            if SEPARATOR and job.get("attempt", 1) <= 1:      # retry-la thirumba slip print aagaadhu
                s = os.path.join(d, "separator.pdf")
                make_separator(s, job)
                print_pdf(s, {"copies": 1, "sides": "single", "color": "bw"})
            for part, settings in work:
                print_pdf(part, settings)
            wait_until_printed()
        return "ok"
    except BadFile as e:
        log.error("Job %s file problem: %s", job.get("token"), e)
        return "bad"
    except Exception:
        log.exception("Print failed (job %s)", job.get("token"))
        return "fail"


def report(job_id, ok):
    """Net poyiduchuna thirumba try pannum (job 'printing'-la nikkaama)."""
    for _ in range(60):
        try:
            http.post(f"{SERVER}/agent/done/{job_id}", json={"ok": ok},
                      headers=H, timeout=10).raise_for_status()
            return
        except Exception as e:
            log.warning("Status anuppa mudiyala: %s", e)
            time.sleep(5)


def main():
    startup_checks()
    log.info("Print agent started -> %s", SERVER)
    while True:
        try:
            problem, warning = printer_status()
            send_status(problem, warning)    # problem irundhaalum illa-naalum server-ku therinjidum
            if problem:
                print("\a", end="")
                log.warning("PAUSE: %s - sari pannunga", problem)
                time.sleep(15)
                continue
            res = http.get(f"{SERVER}/agent/next", headers=H, timeout=10)
            res.raise_for_status()
            job = res.json()["job"]
            if not job:
                time.sleep(10)
                continue
            log.info("Job %s (attempt %s)", job["token"], job.get("attempt", 1))
            result = process(job)
            report(job["id"], result == "ok")
            if result == "fail":
                print("\a", end="")
                log.warning("60 seconds pause...")
                time.sleep(60)
        except KeyboardInterrupt:
            log.info("Agent stopped")
            sys.exit(0)
        except Exception as e:
            log.error("Agent error: %s", e)
            time.sleep(5)


if __name__ == "__main__":
    main()