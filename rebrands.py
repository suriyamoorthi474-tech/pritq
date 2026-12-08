#!/usr/bin/env python3
"""PrintQ rebrand: ella templates-layum ore font (Space Grotesk + DM Sans) + PrintQ peru.

Use:   python rebrand.py            (templates folder-a thaanaa kandupidikkum)
       python rebrand.py path/to/templates

- Ovvoru maatharadhu file-kum  <file>.bak backup edukkum (munnadiye .bak irundha thodaadhu).
- Thirumba run pannaalum problem illa (already maathina file-a maathaadhu).
"""
import os
import re
import sys

FONT_LINK = ('<link href="https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@500;600;700'
             '&family=DM+Sans:wght@400;500;600;700;800&display=swap" rel="stylesheet">')

# (pazhaya, pudhusu) - order mukkiyam (pair mudhalla)
FONT_SWAPS = [
    ('"DM Mono",monospace', '"Space Grotesk",sans-serif'),
    ("'DM Mono',monospace", "'Space Grotesk',sans-serif"),
    ('"DM Mono"', '"Space Grotesk"'),
    ("'DM Mono'", "'Space Grotesk'"),
    ('"Unbounded"', '"Space Grotesk"'),
    ("'Unbounded'", "'Space Grotesk'"),
    ('"Plus Jakarta Sans"', '"DM Sans"'),
    ("'Plus Jakarta Sans'", "'DM Sans'"),
    ('"Bricolage Grotesque"', '"DM Sans"'),
    ("'Bricolage Grotesque'", "'DM Sans'"),
]

# file vaariya PrintQ peru maatrangal
BRAND = {
    "home.html": [
        ("<title>Print shops</title>", "<title>{{ app_name }} · Print shops</title>"),
        ("</span> Print shops</b>", "</span> {{ app_name }}</b>"),
    ],
    "upload.html": [
        ("<title>{{ shop.name }}</title>", "<title>{{ shop.name }} · {{ app_name }}</title>"),
    ],
    "admin.html": [
        ("<title>{{ shop.name }} - Owner</title>", "<title>{{ shop.name }} - Owner · {{ app_name }}</title>"),
    ],
    "super_dashboard.html": [
        ("<title>Super admin</title>", "<title>{{ app_name }} · Super admin</title>"),
        ("</span> Super admin <small>CONTROL</small>", "</span> {{ app_name }} <small>CONTROL</small>"),
    ],
}
OLD_FONTS = ("Unbounded", "Plus Jakarta", "Plus+Jakarta", "Bricolage", "DM Mono", "DM+Mono")


def main():
    folder = sys.argv[1] if len(sys.argv) > 1 else "templates"
    if not os.path.isdir(folder):
        raise SystemExit(f"'{folder}' folder kidaikkala. Project folder-la irundhu run pannunga, illa path kudunga.")
    changed = 0
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".html"):
            continue
        path = os.path.join(folder, name)
        with open(path, encoding="utf-8") as fh:
            old = text = fh.read()
        notes = []
        text, n = re.subn(r'<link href="https://fonts\.googleapis\.com/css2\?[^"]*" rel="stylesheet">',
                          lambda m: FONT_LINK, text)
        if n:
            notes.append("font link")
        for a, b in FONT_SWAPS:
            if a in text:
                text = text.replace(a, b)
                notes.append(f"{a} -> {b}")
        for a, b in BRAND.get(name, []):
            if b in text:
                continue                      # already maathiyaachu
            if a in text:
                text = text.replace(a, b)
                notes.append("PrintQ peru")
            else:
                print(f"  ! {name}: '{a[:45]}' kidaikkala (neenga maathirukkalaam), kai-yaala paarunga")
        left = [f for f in OLD_FONTS if f in text]
        if text != old:
            bak = path + ".bak"
            if not os.path.exists(bak):
                with open(bak, "w", encoding="utf-8") as fh:
                    fh.write(old)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
            changed += 1
            print(f"✔ {name}: maathiyaachu")
        else:
            print(f"- {name}: maatha onnum illa")
        if left:
            print(f"  ! {name}: pazhaya font innum irukku: {', '.join(left)}")
    print(f"\n{changed} file(s) maathiyaachu. Browser-la hard refresh (Ctrl+F5) pannunga.")


if __name__ == "__main__":
    main()