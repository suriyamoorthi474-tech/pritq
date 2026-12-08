"""Photo / Word file-a PDF-a maathum."""
import os, shutil, subprocess, tempfile
from pathlib import Path
from PIL import Image, ImageOps

SOFFICE = os.environ.get("SOFFICE", "soffice")
IMAGES = {".jpg", ".jpeg", ".png"}
DOCS = {".doc", ".docx"}
ALLOWED = IMAGES | DOCS | {".pdf"}


def image_to_pdf(src, dst):
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im).convert("RGBA")   # phone photo rotate sari pannum
        w, h = (1654, 2339) if im.height >= im.width else (2339, 1654)   # A4, 200 dpi
        im = ImageOps.contain(im, (w - 120, h - 120))      # margin
        page = Image.new("RGB", (w, h), "white")
        page.paste(im, ((w - im.width) // 2, (h - im.height) // 2), im)
        page.save(dst, "PDF", resolution=200)


def doc_to_pdf(src, dst):
    with tempfile.TemporaryDirectory() as d:
        profile = (Path(d) / "profile").as_uri()   # pala uploads serndhu vandhaalum OK
        subprocess.run([SOFFICE, f"-env:UserInstallation={profile}", "--headless",
                        "--convert-to", "pdf", "--outdir", d, os.path.abspath(src)],
                       check=True, timeout=90, capture_output=True)
        out = Path(d) / (Path(src).stem + ".pdf")
        if not out.exists():
            raise ValueError("Word file-a convert panna mudiyala")
        shutil.move(str(out), dst)


def to_pdf(src, dst):
    ext = Path(src).suffix.lower()
    if ext == ".pdf":
        shutil.copyfile(src, dst)
    elif ext in IMAGES:
        image_to_pdf(src, dst)
    elif ext in DOCS:
        doc_to_pdf(src, dst)
    else:
        raise ValueError("PDF, JPG, PNG, Word mattum dhaan")