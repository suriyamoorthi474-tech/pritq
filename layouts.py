"""Special print layouts: Aadhaar / ID card (front+back one A4) and passport photo sheets.
Pillow + reportlab use pannudhu. OpenCV irundha card-a neraa panni crop pannum (optional)."""
import io
from PIL import Image, ImageOps, ImageChops, ImageFilter, ImageEnhance
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader

try:
    import numpy as np
    import cv2
except ImportError:
    cv2 = None

MM = 72 / 25.4
A4 = (595.28, 841.89)
CARD_MM = (85.6, 54.0)                       # ID-1 card size (Aadhaar, PAN, Voter ID, DL)
PHOTO_SIZES = {"35x45": (35, 45),            # passport size
               "51x51": (51, 51),            # 2 x 2 inch
               "20x25": (20, 25)}            # stamp size
GAP_MM = 3
MARGIN_MM = 10


def _load(path, max_side=2600):
    im = Image.open(path)
    im = ImageOps.exif_transpose(im)          # phone photo rotation sari pannum
    if im.mode != "RGB":
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, "white")
        bg.paste(im, mask=im.split()[3])
        im = bg
    im.thumbnail((max_side, max_side))
    return im


def _reader(im):
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=95, subsampling=0)
    buf.seek(0)
    return ImageReader(buf)


def _enhance(im):
    """Scan maathiri clear-a: contrast + sharpen."""
    im = ImageOps.autocontrast(im, cutoff=1)
    im = ImageEnhance.Contrast(im).enhance(1.15)
    return im.filter(ImageFilter.UnsharpMask(radius=2, percent=130, threshold=3))


def _cut_box(c, x, y, w, h):
    c.setStrokeColorRGB(0.6, 0.6, 0.6)
    c.setLineWidth(0.4)
    c.setDash(2, 2)
    c.rect(x, y, w, h)
    c.setDash()


def _autocrop_old(im):
    """Pazhaya method (fallback): photo-oda ora colour-a background-a eduthu crop pannum.
    Card kandupidikka mudiyala-na original image-ye thirumbi tharum."""
    w, h = im.size
    small = im.copy()
    small.thumbnail((500, 500))
    sw, sh = small.size
    px = small.load()
    edge = ([px[x, 0] for x in range(sw)] + [px[x, sh - 1] for x in range(sw)] +
            [px[0, y] for y in range(sh)] + [px[sw - 1, y] for y in range(sh)])
    bgc = tuple(sorted(p[i] for p in edge)[len(edge) // 2] for i in range(3))   # median colour
    diff = ImageChops.difference(small, Image.new("RGB", small.size, bgc)).convert("L")
    mask = diff.point(lambda v: 255 if v > 35 else 0).filter(ImageFilter.MedianFilter(5))
    box = mask.getbbox()
    if not box:
        return im
    l, t, r, b = box
    frac = ((r - l) * (b - t)) / float(sw * sh)
    if frac < 0.12 or frac > 0.95:            # romba chinna / full image -> card illa nu artham
        return im
    sx, sy = w / float(sw), h / float(sh)
    pad_x, pad_y = (r - l) * 0.01, (b - t) * 0.01
    crop = (max(0, int((l - pad_x) * sx)), max(0, int((t - pad_y) * sy)),
            min(w, int((r + pad_x) * sx)), min(h, int((b + pad_y) * sy)))
    return im.crop(crop)


def _order(pts):
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    return np.array([pts[np.argmin(s)], pts[np.argmin(d)],
                     pts[np.argmax(s)], pts[np.argmax(d)]], dtype="float32")


def _warp_card(im):
    """Card-a kandupidichu neraa aakki crop pannum. Kandupidikka mudiyala-na None."""
    if cv2 is None:
        return None
    arr = np.array(im)
    H, W = arr.shape[:2]
    k = 800.0 / max(H, W)
    small = cv2.resize(arr, (int(W * k), int(H * k)))
    gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_RGB2GRAY), (7, 7), 0)
    edges = cv2.Canny(gray, 30, 100)
    edges = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    cnts, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return None
    (cx, cy), (rw, rh), ang = cv2.minAreaRect(max(cnts, key=cv2.contourArea))
    if rw < 1 or rh < 1:
        return None
    frac = rw * rh / float(small.shape[0] * small.shape[1])
    ratio = max(rw, rh) / min(rw, rh)
    if not (0.15 < frac < 0.97 and 1.3 < ratio < 1.9):    # card shape illa
        return None
    rect = ((cx, cy), (rw * 0.985, rh * 0.985), ang)        # ora konjam ulla trim
    box = _order(cv2.boxPoints(rect)) / k
    tl, tr, br, bl = box
    wd = int(max(np.linalg.norm(br - bl), np.linalg.norm(tr - tl)))
    ht = int(max(np.linalg.norm(tr - br), np.linalg.norm(tl - bl)))
    dst = np.array([[0, 0], [wd, 0], [wd, ht], [0, ht]], dtype="float32")
    out = cv2.warpPerspective(arr, cv2.getPerspectiveTransform(box, dst), (wd, ht))
    out = Image.fromarray(out)
    return out.rotate(90, expand=True) if ht > wd else out


def _autocrop_card(im):
    try:
        out = _warp_card(im)
        if out is not None:
            return out
    except Exception:
        pass
    return _autocrop_old(im)


def _prepare_card(path):
    """Load -> card crop -> scan maathiri enhance."""
    return _enhance(_autocrop_card(_load(path)))


def id_card_pdf(paths, out):
    """1 or 2 images -> oru A4 page. Front mela, back keezha, card original size."""
    w, h = A4
    cw, ch = CARD_MM[0] * MM, CARD_MM[1] * MM
    x = (w - cw) / 2
    top = h - 30 * MM
    c = canvas.Canvas(out, pagesize=A4)
    for i, p in enumerate(paths[:2]):
        im = _prepare_card(p)
        y = top - ch - i * (ch + 14 * MM)
        iw, ih = im.size
        sc = min(cw / iw, ch / ih)            # box-kulla fit
        dw, dh = iw * sc, ih * sc
        c.drawImage(_reader(im), x + (cw - dw) / 2, y + (ch - dh) / 2, dw, dh)
    c.showPage()
    c.save()


def _draw_card(c, path, x, y, cw, ch):
    im = _prepare_card(path)
    iw, ih = im.size
    sc = min(cw / iw, ch / ih)
    dw, dh = iw * sc, ih * sc
    c.drawImage(_reader(im), x + (cw - dw) / 2, y + (ch - dh) / 2, dw, dh)


def id_cards_pdf(slots, out):
    """2 ID cards oru A4-la. slots = [card1 front, card1 back, card2 front, card2 back] (None = illa).
    Row 1: card 1 (front | back). Row 2: card 2 (front | back)."""
    w, h = A4
    cw, ch = CARD_MM[0] * MM, CARD_MM[1] * MM
    gap = 6 * MM
    x0 = (w - 2 * cw - gap) / 2
    top = h - 30 * MM
    c = canvas.Canvas(out, pagesize=A4)
    for i, p in enumerate(slots[:4]):
        if not p:
            continue
        col, row = i % 2, i // 2
        _draw_card(c, p, x0 + col * (cw + gap), top - ch - row * (ch + 14 * MM), cw, ch)
    c.showPage()
    c.save()


def photo_capacity(size):
    pw, ph = PHOTO_SIZES[size]
    cols = int((A4[0] / MM - 2 * MARGIN_MM + GAP_MM) // (pw + GAP_MM))
    rows = int((A4[1] / MM - 2 * MARGIN_MM + GAP_MM) // (ph + GAP_MM))
    return cols, rows


def passport_pdf(path, out, size, count):
    """Oru photo -> A4 page-la 'count' photos (center crop, face-ku konjam mela focus)."""
    if size not in PHOTO_SIZES:
        raise ValueError("Photo size thappu")
    pw, ph = PHOTO_SIZES[size]
    cols, rows = photo_capacity(size)
    if not 1 <= count <= cols * rows:
        raise ValueError(f"Indha size-ku max {cols * rows} photos mattum")
    px = 11.81                                # ~300 dpi
    im = ImageOps.fit(_load(path, 2400), (int(pw * px), int(ph * px)),
                      Image.LANCZOS, centering=(0.5, 0.4))
    reader = _reader(im)
    used_cols = min(cols, count)
    block_w = (used_cols * pw + (used_cols - 1) * GAP_MM) * MM
    x0 = (A4[0] - block_w) / 2
    y_top = A4[1] - MARGIN_MM * MM
    c = canvas.Canvas(out, pagesize=A4)
    for n in range(count):
        r, col = divmod(n, cols)
        x = x0 + col * (pw + GAP_MM) * MM
        y = y_top - (r + 1) * ph * MM - r * GAP_MM * MM
        c.drawImage(reader, x, y, pw * MM, ph * MM)
        _cut_box(c, x, y, pw * MM, ph * MM)
    c.showPage()
    c.save()