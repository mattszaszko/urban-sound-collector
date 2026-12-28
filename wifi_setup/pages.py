"""HTML for the setup page. Everything that comes from outside goes through ``esc``."""
from __future__ import annotations

from html import escape as esc
from urllib.parse import urlencode

from .backend import Network
from .texts import TEXTS


def _link(path: str, **params: str) -> str:
    return esc(f"{path}?{urlencode(params)}")


def _page(lang: str, heading: str, body: str, switch: dict[str, str] | None = None) -> str:
    """``switch`` holds the path and parameters that show this page in another language."""
    t = TEXTS[lang]
    languages = ""
    if switch is not None:
        params = dict(switch)
        path = params.pop("path")
        links = "".join(_language_link(path, params, code, lang) for code in TEXTS)
        languages = f'<nav class="languages" aria-label="{esc(t["language"])}">{links}</nav>'
    return f"""<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(t["title"])} · blissplot</title>
<link rel="icon" href="/static/logo.svg" type="image/svg+xml">
<link rel="stylesheet" href="/static/style.css">
</head>
<body>
<header>
<span class="brand"><img src="/static/logo.svg" alt="" width="32" height="32"><span class="wordmark">blissplot<i>.</i></span></span>
{languages}
</header>
<main>
<h1>{esc(heading)}</h1>
{body}
</main>
<script src="/static/page.js"></script>
</body>
</html>
"""


def _language_link(path: str, params: dict[str, str], code: str, current: str) -> str:
    mark = ' aria-current="true"' if code == current else ""
    href = _link(path, **{**params, "lang": code})
    return f'<a href="{href}" lang="{code}"{mark}>{code.upper()}</a>'


def _alert(message: str) -> str:
    return f'<p class="alert" role="alert">{esc(message)}</p>' if message else ""


def _bars(level: int, label: str) -> str:
    bars = "".join(
        f'<rect x="{i * 5}" y="{12 - i * 4}" width="3.5" height="{4 + i * 4}" rx="1"'
        f'{"" if i < level else " class=off"}/>'
        for i in range(4)
    )
    return f'<svg class="bars" viewBox="0 0 19 16" role="img" aria-label="{esc(label)}">{bars}</svg>'


def choose_page(lang: str, networks: list[Network] | None, failed_ssid: str = "") -> str:
    """``networks`` is None when the scan itself failed."""
    t = TEXTS[lang]
    rows = "".join(
        f'<li><a href="{_link("/password", ssid=n.ssid, open="0" if n.secured else "1", lang=lang)}">'
        f'<span class="ssid">{esc(n.ssid)}<small>{esc(t["secured"] if n.secured else t["open"])}</small></span>'
        f'{_bars(n.level, t["signal"].format(level=n.level))}</a></li>'
        for n in networks or []
    )
    if rows:
        listing = f'<ul class="networks">{rows}</ul>'
    else:
        listing = f'<p class="empty">{esc(t["scan_failed"] if networks is None else t["none_found"])}</p>'
    failed = t["failed"].format(ssid=failed_ssid) if failed_ssid else ""
    body = f"""{_alert(failed)}
<p>{esc(t["choose_intro"])}</p>
{listing}
<a class="button quiet" href="{_link("/", lang=lang)}">{esc(t["refresh"])}</a>
<a class="textlink" href="{_link("/password", lang=lang)}">{esc(t["other"])}</a>"""
    return _page(lang, t["choose_title"], body, {"path": "/"})


def password_page(lang: str, ssid: str = "", is_open: bool = False, manual: bool = False, error: str = "") -> str:
    """Password form for a listed network, or name and password for one that isn't listed."""
    t = TEXTS[lang]
    if manual:
        heading = t["other_title"]
        name = f"""<label for="ssid">{esc(t["ssid_label"])}</label>
<input id="ssid" name="ssid" value="{esc(ssid)}" required autocomplete="off" autocapitalize="none" autocorrect="off" spellcheck="false" aria-describedby="ssid-hint">
<p class="hint" id="ssid-hint">{esc(t["ssid_hint"])}</p>
<input type="hidden" name="manual" value="1">"""
        switch = {"path": "/password"}
    else:
        heading = t["open_title"] if is_open else t["password_title"]
        name = f"""<p class="chosen">{esc(t["network"])}<strong>{esc(ssid)}</strong></p>
<input type="hidden" name="ssid" value="{esc(ssid)}">"""
        switch = {"path": "/password", "ssid": ssid, "open": "1" if is_open else "0"}
    password = f"""<div id="password-field"><label for="password">{esc(t["password_label"])}</label>
<div class="reveal"><input id="password" name="password" type="password" maxlength="64" autocomplete="off" autocapitalize="none" autocorrect="off" spellcheck="false" aria-describedby="password-hint">
<button type="button" id="reveal" hidden data-show="{esc(t["show"])}" data-hide="{esc(t["hide"])}">{esc(t["show"])}</button></div>
<p class="hint" id="password-hint">{esc(t["password_hint"])}</p></div>"""
    checked = " checked" if is_open else ""
    if manual:
        password += f'<label class="check"><input type="checkbox" name="open" id="open" value="1"{checked}> {esc(t["open_label"])}</label>'
    elif is_open:
        password = f'<p>{esc(t["open_intro"])}</p><input type="hidden" name="open" value="1">'
    body = f"""{_alert(error)}
<form method="post" action="/connect">
<input type="hidden" name="lang" value="{lang}">
{name}
{password}
<button class="button" type="submit">{esc(t["connect"])}</button>
</form>
<a class="textlink" href="{_link("/", lang=lang)}">{esc(t["back"])}</a>"""
    return _page(lang, heading, body, switch)


def connecting_page(lang: str, ssid: str, ap_name: str) -> str:
    t = TEXTS[lang]
    body = f"""<p class="chosen">{esc(t["network"])}<strong>{esc(ssid)}</strong></p>
<p>{esc(t["connecting_intro"].format(ap=ap_name))}</p>
<p><strong>{esc(t["connecting_ok"])}</strong></p>
<p>{esc(t["connecting_fail"])}</p>"""
    return _page(lang, t["connecting_title"], body)
