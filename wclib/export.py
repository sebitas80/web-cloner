"""
Otras salidas a partir de un clon ya hecho: ZIP, WARC, un solo archivo HTML,
texto en Markdown y codigo fuente reconstruido desde los source maps.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import json
import mimetypes
import os
import re
import uuid
import zipfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import unquote, urljoin

PRIVATE_DIRS = ("_webcloner/originales", "_webcloner/exportado")
PRIVATE_FILES = ("_webcloner/estado.json",)


def _walk(root: str):
    for base, _, files in os.walk(root):
        for name in files:
            path = os.path.join(base, name)
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            if rel.startswith(PRIVATE_DIRS) or rel in PRIVATE_FILES:
                continue
            yield rel, path


def _out(root: str, name: str) -> str:
    path = os.path.join(root, "_webcloner", "exportado", name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return path


def make_zip(root: str) -> str:
    path = _out(root, "clon.zip")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for rel, full in _walk(root):
            archive.write(full, rel)
    return path


def make_warc(root: str, records) -> str:
    """
    WARC 1.0 (formato de archivado web). El contenido es el del clon y las
    cabeceras HTTP se reconstruyen a partir del manifiesto.
    """
    path = _out(root, "clon.warc.gz")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    done = set()
    with open(path, "wb") as handle:
        for record in records:
            if record.error or not record.local or record.url in done:
                continue
            done.add(record.url)
            try:
                with open(os.path.join(root, *record.local.split("/")), "rb") as source:
                    body = source.read()
            except OSError:
                continue
            payload = ("HTTP/1.1 %d OK\r\nContent-Type: %s\r\nContent-Length: %d\r\n\r\n"
                       % (record.status or 200, record.content_type or "application/octet-stream",
                          len(body))).encode("utf-8") + body
            head = ("WARC/1.0\r\nWARC-Type: response\r\nWARC-Record-ID: <urn:uuid:%s>\r\n"
                    "WARC-Date: %s\r\nWARC-Target-URI: %s\r\n"
                    "Content-Type: application/http; msgtype=response\r\nContent-Length: %d\r\n\r\n"
                    % (uuid.uuid4(), now, record.url.replace("\r", "").replace("\n", ""),
                       len(payload))).encode("utf-8")
            handle.write(gzip.compress(head + payload + b"\r\n\r\n"))
    return path


# -- un solo archivo -----------------------------------------------------------
def _local_file(root: str, base_rel: str, ref: str) -> str:
    """Ruta en disco de una referencia local, o '' si sale del clon o no existe."""
    ref = unquote(ref.split("#")[0].split("?")[0]).strip()
    if not ref or re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:|^//", ref):
        return ""
    base = root if ref.startswith("/") else os.path.join(root, os.path.dirname(base_rel))
    path = os.path.normpath(os.path.join(base, ref.lstrip("/")))
    if not path.startswith(os.path.abspath(root) + os.sep) or not os.path.isfile(path):
        return ""
    return path


def _data_uri(path: str) -> str:
    mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
    with open(path, "rb") as handle:
        return "data:%s;base64,%s" % (mime, base64.b64encode(handle.read()).decode("ascii"))


def _inline_css(root: str, css_rel: str, text: str, depth: int = 0) -> str:
    def url(match):
        path = _local_file(root, css_rel, match.group(2))
        if not path:
            return match.group(0)
        if path.endswith(".css") and depth < 3:
            return match.group(0)
        return 'url("%s")' % _data_uri(path)

    def imported(match):
        path = _local_file(root, css_rel, match.group(1))
        if not path or depth >= 3:
            return match.group(0)
        with open(path, encoding="utf-8", errors="replace") as handle:
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            return _inline_css(root, rel, handle.read(), depth + 1)

    text = re.sub(r"""@import\s+(?:url\()?\s*["']([^"']+)["']\s*\)?\s*;""", imported, text)
    return re.sub(r"""url\(\s*(["']?)([^"')]+(?:\([^)]*\)[^"')]*)*)\1\s*\)""", url, text)


def single_file(root: str, page_rel: str) -> str:
    """Mete CSS, JS, imagenes y fuentes dentro del HTML: un archivo autonomo."""
    with open(os.path.join(root, *page_rel.split("/")), encoding="utf-8", errors="replace") as handle:
        text = handle.read()

    def stylesheet(match):
        tag = match.group(0)
        href = re.search(r"""\bhref\s*=\s*["']([^"']+)["']""", tag, re.I)
        if not href or "stylesheet" not in tag.lower():
            return tag
        path = _local_file(root, page_rel, href.group(1))
        if not path:
            return tag
        rel = os.path.relpath(path, root).replace(os.sep, "/")
        with open(path, encoding="utf-8", errors="replace") as handle:
            return "<style>%s</style>" % _inline_css(root, rel, handle.read())

    def script(match):
        path = _local_file(root, page_rel, match.group(2))
        if not path:
            return match.group(0)
        with open(path, encoding="utf-8", errors="replace") as handle:
            code = re.sub(r"(?i)</script", r"<\\/script", handle.read())
        attrs = (match.group(1) + match.group(3)).replace(" defer", "").replace(" async", "")
        return "<script%s>%s</script>" % (attrs, code)

    def resource(match):
        path = _local_file(root, page_rel, match.group(3))
        return match.group(1) + match.group(2) + (_data_uri(path) if path else match.group(3)) \
            + match.group(2)

    text = re.sub(r"(?is)<link\b[^>]*>", stylesheet, text)
    text = re.sub(r"""(?is)(<(?:img|source|video|audio|input)\b[^>]*?)\s(?:srcset|sizes)\s*=\s*(["']).*?\2""",
                  r"\1", text)
    text = re.sub(r"""(?i)(\s(?:src|poster)\s*=\s*)(["'])(?![^"']*\.js\b)([^"']+)\2""", resource, text)
    text = re.sub(r"(?is)(<style\b[^>]*>)(.*?)(</style>)",
                  lambda m: m.group(1) + _inline_css(root, page_rel, m.group(2)) + m.group(3), text)
    text = re.sub(r"""(?is)<script\b([^>]*?)\ssrc\s*=\s*["']([^"']+)["']([^>]*)>\s*</script>""",
                  script, text)
    name = page_rel.rsplit(".", 1)[0].replace("/", "__") + ".html"
    path = _out(root, os.path.join("un-archivo", name))
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


# -- Markdown ------------------------------------------------------------------
class _Markdown(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "template", "iframe"}
    BLOCK = {"p", "div", "section", "article", "br", "tr", "ul", "ol", "table", "header",
             "footer", "nav", "main", "figure", "blockquote"}

    def __init__(self, base: str) -> None:
        super().__init__()
        self.base, self.out, self.skip, self.links = base, [], 0, []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in self.SKIP:
            self.skip += 1
        elif self.skip:
            return
        elif re.match(r"h[1-6]$", tag):
            self.out.append("\n\n%s " % ("#" * int(tag[1])))
        elif tag == "li":
            self.out.append("\n- ")
        elif tag == "a":
            href = attrs.get("href") or ""
            self.links.append(urljoin(self.base, href) if href and not href.startswith("#") else "")
            self.out.append("[" if self.links[-1] else "")
        elif tag == "img" and attrs.get("src"):
            self.out.append("![%s](%s)" % (attrs.get("alt") or "", urljoin(self.base, attrs["src"])))
        elif tag in self.BLOCK:
            self.out.append("\n\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag == "a" and self.links and not self.skip:
            href = self.links.pop()
            if href:
                self.out.append("](%s)" % href)

    def handle_data(self, data):
        if not self.skip:
            self.out.append(re.sub(r"\s+", " ", data))


def make_markdown(root: str, pages) -> str:
    """Un .md por pagina con el texto legible. `pages` = [(rel, html, url)]."""
    folder = _out(root, os.path.join("markdown", "x"))
    folder = os.path.dirname(folder)
    for rel, text, url in pages:
        parser = _Markdown(url)
        parser.feed(text)
        body = re.sub(r"\n[ \t]+", "\n", "".join(parser.out))
        body = re.sub(r"\n{3,}", "\n\n", body).strip()
        name = rel.rsplit(".", 1)[0].replace("/", "__") + ".md"
        with open(os.path.join(folder, name), "w", encoding="utf-8") as handle:
            handle.write("<!-- %s -->\n\n%s\n" % (url, body))
    return folder


# -- source maps ---------------------------------------------------------------
def write_sources(root: str, map_bytes: bytes, safe_segment) -> int:
    """
    Escribe el codigo original que trae un source map. Los nombres vienen del
    sitio, asi que cada tramo se limpia y nunca se sale de la carpeta.
    """
    try:
        data = json.loads(map_bytes.decode("utf-8", "replace"))
        names, contents = data["sources"], data["sourcesContent"]
    except (ValueError, KeyError, TypeError):
        return 0
    base = os.path.join(root, "_webcloner", "exportado", "fuentes")
    written = 0
    for name, content in zip(names, contents):
        if not isinstance(name, str) or not isinstance(content, str):
            continue
        name = re.sub(r"^[a-zA-Z][\w+.\-]*:/*", "", name.split("?")[0])
        parts = [safe_segment(p) for p in re.split(r"[\\/]+", name) if p not in ("", ".", "..")]
        if not parts:
            continue
        path = os.path.join(base, *parts)
        if len(path) > 250:
            digest = hashlib.sha1(name.encode("utf-8", "replace")).hexdigest()[:10]
            path = os.path.join(base, "largos", digest + os.path.splitext(parts[-1])[1][:8])
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8", errors="replace") as handle:
                handle.write(content)
            written += 1
        except OSError:
            continue
    return written
