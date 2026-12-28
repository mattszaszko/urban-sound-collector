"""Every sentence on the setup page, in Dutch and English."""
from __future__ import annotations

DEFAULT_LANG = "nl"

TEXTS: dict[str, dict[str, str]] = {
    "nl": {
        "title": "Wifi instellen",
        "choose_title": "Kies je wifi",
        "choose_intro": "Zo komt je blissplot-sensor online.",
        "none_found": "Geen netwerken gevonden. Zoek opnieuw of vul de naam zelf in.",
        "scan_failed": "Zoeken naar netwerken lukte niet. Zoek opnieuw of vul de naam zelf in.",
        "refresh": "Opnieuw zoeken",
        "other": "Mijn netwerk staat er niet bij",
        "other_title": "Vul je wifi in",
        "ssid_label": "Naam van het netwerk",
        "ssid_hint": "Let op hoofdletters en spaties.",
        "open_label": "Dit netwerk heeft geen wachtwoord",
        "secured": "beveiligd",
        "open": "zonder wachtwoord",
        "signal": "signaal {level} van 4",
        "password_title": "Vul het wachtwoord in",
        "password_label": "Wifi-wachtwoord",
        "password_hint": "Het wachtwoord wordt alleen op deze sensor bewaard.",
        "show": "Toon",
        "hide": "Verberg",
        "open_title": "Verbinden zonder wachtwoord",
        "open_intro": "Dit netwerk heeft geen wachtwoord. Netwerken met een inlogpagina werken niet.",
        "network": "Netwerk",
        "connect": "Verbinden",
        "back": "Ander netwerk kiezen",
        "connecting_title": "De sensor maakt verbinding",
        "connecting_intro": "Het netwerk {ap} verdwijnt nu. Dat hoort zo.",
        "connecting_ok": "Blijft het weg? Dan is de sensor verbonden en ben je klaar.",
        "connecting_fail": "Komt het na een paar minuten terug? Maak er dan opnieuw verbinding mee en controleer het wachtwoord.",
        "failed": "Verbinden met {ssid} lukte niet. Controleer het wachtwoord en probeer het opnieuw.",
        "error_ssid": "Vul een geldige netwerknaam in (maximaal 32 tekens).",
        "error_password": "Een wifi-wachtwoord heeft 8 tot 63 tekens.",
        "error_connect": "De sensor kon niet beginnen met verbinden. Probeer het opnieuw.",
        "language": "Taal",
    },
    "en": {
        "title": "WiFi setup",
        "choose_title": "Choose your WiFi",
        "choose_intro": "This gets your blissplot sensor online.",
        "none_found": "No networks found. Search again or enter the name yourself.",
        "scan_failed": "Searching for networks didn't work. Search again or enter the name yourself.",
        "refresh": "Search again",
        "other": "My network isn't listed",
        "other_title": "Enter your WiFi",
        "ssid_label": "Network name",
        "ssid_hint": "Capitals and spaces matter.",
        "open_label": "This network has no password",
        "secured": "secured",
        "open": "no password",
        "signal": "signal {level} of 4",
        "password_title": "Enter the password",
        "password_label": "WiFi password",
        "password_hint": "The password is stored only on this sensor.",
        "show": "Show",
        "hide": "Hide",
        "open_title": "Connect without a password",
        "open_intro": "This network has no password. Networks with a login page don't work.",
        "network": "Network",
        "connect": "Connect",
        "back": "Choose another network",
        "connecting_title": "The sensor is connecting",
        "connecting_intro": "The network {ap} now disappears. That's normal.",
        "connecting_ok": "Does it stay away? Then the sensor is connected and you're done.",
        "connecting_fail": "Does it come back after a few minutes? Join it again and check the password.",
        "failed": "Couldn't connect to {ssid}. Check the password and try again.",
        "error_ssid": "Enter a valid network name (at most 32 characters).",
        "error_password": "A WiFi password has 8 to 63 characters.",
        "error_connect": "The sensor couldn't start connecting. Please try again.",
        "language": "Language",
    },
}


def pick_language(requested: str | None, accept_language: str | None) -> str:
    """The language chosen on the page, else the phone's first supported one, else Dutch."""
    if requested in TEXTS:
        return requested
    ranked: list[tuple[float, int, str]] = []
    for position, part in enumerate((accept_language or "").split(",")):
        tag, _, params = part.strip().partition(";")
        lang = tag.strip().lower().split("-")[0]
        quality = 1.0
        if params.strip().startswith("q="):
            try:
                quality = float(params.strip()[2:])
            except ValueError:
                quality = 0.0
        if lang in TEXTS and quality > 0:
            ranked.append((-quality, position, lang))
    return min(ranked)[2] if ranked else DEFAULT_LANG
