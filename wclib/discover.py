"""
Fuentes extra para encontrar paginas que no estan enlazadas. Cada funcion recibe
`get(url)`, que devuelve la respuesta o None.
"""
from __future__ import annotations

import gzip
import html
import json
import re
from urllib.parse import quote, urljoin

FEED_PATHS = ("/feed", "/rss.xml", "/atom.xml", "/feed.xml", "/index.xml")
FEED_LINK_RE = re.compile(r"""(?is)<link\b[^>]*type=["']application/(?:rss|atom)\+xml["'][^>]*>""")
HREF_RE = re.compile(r"""(?i)href=["']([^"']+)["']""")
ITEM_LINK_RE = re.compile(r"""(?is)<link>\s*(?:<!\[CDATA\[)?\s*(https?://[^<\]\s]+)"""
                          r"""|<link\b[^>]*href=["'](https?://[^"']+)["']""")
ABSOLUTE_RE = re.compile(r"""https?://[^\s<>()\[\]"'`]+""")


def decompress(content: bytes) -> str:
    """Texto de un sitemap, venga comprimido (.gz) o no."""
    if content[:2] == b"\x1f\x8b":
        try:
            content = gzip.decompress(content)
        except (OSError, EOFError):
            return ""
    return content.decode("utf-8", "replace")


def feeds(get, origin: str) -> list:
    """Entradas de RSS/Atom: suelen listar articulos que el menu no enlaza."""
    targets = [origin + p for p in FEED_PATHS]
    home = get(origin + "/")
    if home is not None:
        for tag in FEED_LINK_RE.findall(home.text()):
            match = HREF_RE.search(tag)
            if match:
                targets.append(urljoin(origin + "/", html.unescape(match.group(1))))
    found: list = []
    for target in dict.fromkeys(targets):
        response = get(target)
        if response is None or "xml" not in response.mime:
            continue
        found += [html.unescape(a or b) for a, b in ITEM_LINK_RE.findall(response.text())]
    return found


def text_lists(get, origin: str) -> list:
    """sitemap.txt y llms.txt."""
    found: list = []
    for name in ("/sitemap.txt", "/llms.txt"):
        response = get(origin + name)
        if response is not None and not response.is_html:
            found += [u.rstrip(".,;") for u in ABSOLUTE_RE.findall(response.text())]
    return found


def _json(get, url: str):
    response = get(url)
    if response is None or "json" not in response.mime:
        return None
    try:
        return json.loads(response.text())
    except ValueError:
        return None


def wordpress(get, origin: str, pages: int = 30) -> list:
    """Todas las entradas, paginas y categorias de WordPress, paginando la API."""
    found: list = []
    for kind in ("pages", "posts", "categories", "tags", "product"):
        for number in range(1, pages + 1):
            data = _json(get, "%s/wp-json/wp/v2/%s?per_page=100&page=%d&_fields=link"
                         % (origin, kind, number))
            if not isinstance(data, list):
                break
            found += [i["link"] for i in data
                      if isinstance(i, dict) and isinstance(i.get("link"), str)]
            if len(data) < 100:
                break
    return found


def shopify(get, origin: str, pages: int = 20) -> list:
    found: list = []
    for kind in ("products", "collections"):
        for number in range(1, pages + 1):
            data = _json(get, "%s/%s.json?limit=250&page=%d" % (origin, kind, number))
            items = data.get(kind) if isinstance(data, dict) else None
            if not items:
                break
            found += ["%s/%s/%s" % (origin, kind, quote(i["handle"]))
                      for i in items if isinstance(i, dict) and i.get("handle")]
            if len(items) < 250:
                break
    return found


def nextjs(get, origin: str) -> list:
    """Rutas declaradas en el manifiesto de compilacion de Next.js."""
    home = get(origin + "/")
    if home is None:
        return []
    match = re.search(r'"buildId"\s*:\s*"([\w\-.]+)"', home.text())
    if not match:
        return []
    manifest = get("%s/_next/static/%s/_buildManifest.js" % (origin, match.group(1)))
    if manifest is None:
        return []
    routes = re.findall(r'"(/[^"\[\]:*]*)"\s*:', manifest.text())
    return [origin + r for r in routes if not r.startswith(("/_", "/404", "/500"))]


def archived(get, host: str, limit: int = 5000) -> list:
    """Paginas que archive.org conoce del dominio, aunque ya nadie las enlace."""
    data = _json(get, "https://web.archive.org/cdx/search/cdx?url=%s/*&output=json"
                      "&fl=original&collapse=urlkey&filter=statuscode:200"
                      "&filter=mimetype:text/html&limit=%d" % (quote(host), limit))
    if not isinstance(data, list):
        return []
    return [row[0] for row in data[1:] if row]
