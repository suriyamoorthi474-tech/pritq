"""Print-ku munnadi file check: photo rotate, A4 fit, blank page, color check."""
import os
import pypdfium2 as pdfium
from PIL import Image, ImageOps
from pypdf import PdfReader, PdfWriter, Transformation
from pypdf.generic import RectangleObject

A4 = (595.28, 841.89)          # points


def fix_photo(path):
    """Phone photo-va EXIF rotate info padi nera thiruppum. to_pdf-ku MUNNADI koopidanum."""
    if os.path.splitext(path)[1].lower() not in (".jpg", ".jpeg", ".png"):
        return
    with Image.open(path) as im:
        if im.getexif().get(0x0112, 1) == 1:      # thiruppa vendaam
            return
        fixed = ImageOps.exif_transpose(im)
    fixed.save(path, quality=95)


def fit_a4(path):
    """Ovvoru page-ayum A4-kulla fit panni center pannum (landscape na landscape A4)."""
    writer = PdfWriter()
    changed, rotated = [], False
    for no, src in enumerate(PdfReader(path).pages, 1):
        page = writer.add_page(src)
        if page.rotation:
            page.transfer_rotation_to_content()
            rotated = True
        box = page.cropbox
        w, h = float(box.width), float(box.height)
        tw, th = (A4[1], A4[0]) if w > h else A4
        if abs(w - tw) < 3 and abs(h - th) < 3:   # already A4
            continue
        s = min(tw / w, th / h)
        dx = (tw - w * s) / 2 - float(box.left) * s
        dy = (th - h * s) / 2 - float(box.bottom) * s
        page.add_transformation(Transformation().scale(s).translate(dx, dy))
        for name in ("/MediaBox", "/CropBox", "/TrimBox", "/BleedBox", "/ArtBox"):
            if name in page:
                del page[name]
        page.mediabox = RectangleObject((0, 0, tw, th))
        changed.append(no)
    if changed or rotated:
        with open(path + ".tmp", "wb") as out:
            writer.write(out)
        os.replace(path + ".tmp", path)
    return changed


def scan_pages(path):
    """(blank page numbers, color page numbers). Page-a chinna image-a render panni paakkum."""
    blank, color = [], []
    doc = pdfium.PdfDocument(path)
    try:
        for i in range(len(doc)):
            page = doc[i]
            scale = 400 / max(page.get_size())
            img = page.render(scale=scale).to_pil().convert("RGB")
            total = img.width * img.height
            # Blank: vellai illaadha pixel kittathatta illa
            ink = sum(img.convert("L").histogram()[:245])
            if ink / total < 0.0002:
                blank.append(i + 1)
                continue
            # Color: saturation + brightness rendum irukkara pixels
            _, s, v = img.convert("HSV").split()
            s = s.point(lambda x: 255 if x > 60 else 0)
            v = v.point(lambda x: 255 if x > 60 else 0)
            both = Image.composite(s, Image.new("L", img.size, 0), v)
            if both.histogram()[255] / total > 0.001:
                color.append(i + 1)
    finally:
        doc.close()
    return blank, color


def check_pdf(path):
    """A4 fit panni, scan panni, report tharum."""
    resized = fit_a4(path)
    blank, color = scan_pages(path)
    pages = len(PdfReader(path).pages)
    bw = [n for n in range(1, pages + 1) if n not in color and n not in blank]
    return {"pages": pages, "resized": resized, "blank": blank,
            "color_pages": color, "bw_pages": bw}


def warnings_text(r, choice):
    """Blank page warning mattum. Colour / B&W customer choice, adhula warning illa."""
    if r["blank"]:
        return "Blank page: " + ", ".join(map(str, r["blank"]))
    return ""