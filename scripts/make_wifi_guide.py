"""Make the one-page customer guide (Dutch and English) for one sensor, with a QR code.

    python scripts/make_wifi_guide.py --name blissplot-4821 --password k7mpx3w9ta

Writes wifi-guides/<name>.html (gitignored: it holds the sensor's password). Open it and print.
Needs qrcode from requirements-dev.txt; run it on your PC, not on the Pi.
"""
from __future__ import annotations

import argparse
import base64
import re
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "wifi_setup" / "static"

GUIDE = {
    "nl": {
        "title": "Zet je sensor op de wifi",
        "steps": [
            "Steek de stekker van de sensor in het stopcontact en wacht 2 minuten.",
            "Scan de QR-code met de camera van je telefoon, of kies zelf het netwerk hierboven. "
            "Meldt je telefoon dat er geen internet is? Blijf dan verbonden.",
            "De pagina “Kies je wifi” opent meestal vanzelf. Zo niet, ga in je browser naar <b>http://10.41.0.1</b>.",
            "Kies je eigen wifi, vul het wachtwoord in en tik op <b>Verbinden</b>.",
        ],
        "done": "Het netwerk van de sensor verdwijnt. Blijft het weg, dan ben je klaar.",
        "help": "Komt het na een paar minuten terug? Begin dan opnieuw bij stap 2 en controleer het wachtwoord. "
                "Netwerken met een inlogpagina werken niet. Nieuwe router of nieuw wachtwoord? Herhaal deze stappen.",
        "network": "Netwerk", "password": "Wachtwoord",
    },
    "en": {
        "title": "Connect your sensor to WiFi",
        "steps": [
            "Plug in the sensor and wait 2 minutes.",
            "Scan the QR code with your phone's camera, or choose the network above yourself. "
            "If your phone says there is no internet, stay connected.",
            "The page “Choose your WiFi” usually opens by itself. If not, go to <b>http://10.41.0.1</b> in your browser.",
            "Choose your own WiFi, enter the password and tap <b>Connect</b>.",
        ],
        "done": "The sensor's network disappears. If it stays away, you're done.",
        "help": "Does it come back after a few minutes? Start again at step 2 and check the password. "
                "Networks with a login page don't work. New router or new password? Repeat these steps.",
        "network": "Network", "password": "Password",
    },
}

CSS = """
@page{size:A4;margin:14mm}
*{box-sizing:border-box;margin:0;padding:0}
body{font:10.5pt/1.5 "Plus Jakarta Sans",sans-serif;color:#2a2a33;max-width:182mm;margin:0 auto;padding:8mm 0}
@media print{body{padding:0}}
header{display:flex;align-items:center;gap:3mm;margin-bottom:8mm}
header img{width:11mm;height:11mm}
.wordmark{font:22pt/1.6 "Pacifico",cursive}.wordmark i{font-style:normal;color:#5ccb9f}
.join{display:flex;align-items:center;gap:8mm;border:.4mm solid #cbd5e1;border-radius:5mm;padding:5mm 7mm;margin-bottom:9mm}
.join svg{width:42mm;height:42mm;flex:none}
dt{color:#5b6b80;font-size:9.5pt}dd{font-weight:700;font-size:16pt;letter-spacing:.02em;margin-bottom:3mm}
dd:last-child{margin-bottom:0}
.guides{display:grid;grid-template-columns:1fr 1fr;gap:10mm}
h1{font-size:15pt;line-height:1.25;margin-bottom:4mm}
ol{padding-left:5.5mm;margin-bottom:4mm}li{margin-bottom:2.5mm;padding-left:1mm}li::marker{font-weight:700}
.done{font-weight:700;margin-bottom:3mm}.help{color:#4a5768;font-size:9.5pt}
"""


def qr_svg(name: str, password: str) -> str:
    import qrcode
    from qrcode.image.svg import SvgPathImage

    code = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=4)
    code.add_data(f"WIFI:T:WPA;S:{name};P:{password};;")
    return code.make_image(image_factory=SvgPathImage).to_string(encoding="unicode")


def _data_uri(path: str, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode((STATIC / path).read_bytes()).decode()}"


def build_guide(name: str, password: str) -> str:
    """One self-contained HTML page."""
    if not re.fullmatch(r"[A-Za-z0-9-]{1,32}", name):
        raise ValueError("The name may only have letters, digits and dashes (at most 32).")
    if not re.fullmatch(r"[A-Za-z0-9-]{8,63}", password):
        raise ValueError("The password needs 8-63 letters, digits or dashes.")
    fonts = "".join(
        f'@font-face{{font-family:"{family}";font-weight:{weight};src:url({_data_uri(path, "font/woff2")}) format("woff2")}}'
        for family, weight, path in (("Plus Jakarta Sans", "400 700", "fonts/plus-jakarta-sans.woff2"),
                                     ("Pacifico", "400", "fonts/pacifico-wordmark.woff2")))
    columns = "".join(
        f'<section lang="{lang}"><h1>{escape(t["title"])}</h1>'
        f'<ol>{"".join(f"<li>{step}</li>" for step in t["steps"])}</ol>'
        f'<p class="done">{escape(t["done"])}</p><p class="help">{escape(t["help"])}</p></section>'
        for lang, t in GUIDE.items())
    nl, en = GUIDE["nl"], GUIDE["en"]
    return f"""<!doctype html>
<html lang="nl"><head><meta charset="utf-8"><title>{name} · blissplot wifi</title>
<style>{fonts}{CSS}</style></head><body>
<header><img src="{_data_uri("logo.svg", "image/svg+xml")}" alt=""><span class="wordmark">blissplot<i>.</i></span></header>
<div class="join">{qr_svg(name, password)}<dl>
<dt>{nl["network"]} / {en["network"]}</dt><dd>{name}</dd>
<dt>{nl["password"]} / {en["password"]}</dt><dd>{password}</dd></dl></div>
<div class="guides">{columns}</div>
</body></html>
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--name", required=True, help="the sensor's setup network")
    parser.add_argument("--password", required=True, help="its password, as printed by install_wifi_setup.sh")
    parser.add_argument("--out", type=Path, default=ROOT / "wifi-guides", help="output folder")
    args = parser.parse_args()
    try:
        page = build_guide(args.name, args.password)
    except ValueError as exc:
        parser.error(str(exc))
    args.out.mkdir(parents=True, exist_ok=True)
    target = args.out / f"{args.name}.html"
    target.write_text(page, encoding="utf-8")
    print(f"Wrote {target}. Open it in a browser and print it.")


if __name__ == "__main__":
    main()
