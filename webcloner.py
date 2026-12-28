#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
  WEBCLONER  ·  Clonador profesional de sitios web
================================================================================

  Descarga un sitio web completo (HTML, CSS, JS, imagenes, fuentes, media) y
  reescribe todos los enlaces para que la copia funcione al 100% OFFLINE.

  Caracteristicas
  ---------------
    * RENDER REAL: abre cada pagina en Chromium headless, ejecuta el JavaScript
      y hace scroll de arriba a abajo para disparar animaciones, lazy-load y
      contenido que aparece al desplazarse. Captura ademas todos los recursos
      que pide el navegador (chunks, fuentes, imagenes cargadas por JS).
    * COMPLETADO DE ENLACES: descarga los enlaces internos que quedaron sueltos
      y, si alguno no se puede clonar, lo manda a una pagina local de aviso, de
      modo que ningun boton del clon termine en un 404 del sitio original.
    * Crawler multi-hilo con profundidad, limite de paginas y rate-limit.
    * Reescritura de href, src, srcset, style inline, url() y @import de CSS,
      meta-refresh, <base>, atributos data-* de lazy-load y Open Graph.
    * Servidor local que resuelve las MISMAS rutas que el sitio original, para
      que hasta la navegacion hecha por JavaScript funcione.
    * Menu final: abrir, revisar, completar o clonar otra web sin reiniciar.
    * Respeta robots.txt (desactivable con --no-robots bajo tu responsabilidad).
    * Reproduccion de API (fetch/XHR) sin red, login manual, reanudar y
      actualizar, clon desde archive.org y exportacion (ZIP, WARC, un archivo,
      Markdown, codigo fuente desde source maps).
    * Reporte en consola + manifiesto JSON. Cero dependencias obligatorias
      (usa `requests` si esta, y `playwright` solo para el modo render).

  Uso responsable
  ---------------
    Cloná unicamente sitios propios o con autorizacion explicita. Respetá los
    terminos de servicio, el copyright y las leyes aplicables. Esta herramienta
    esta pensada para backups, archivado, auditoria y desarrollo offline.

  Autor : WebCloner Toolkit
  Lic.  : MIT
================================================================================
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import importlib.util
import json
import os
import posixpath
import queue
import re
import shutil
import site
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser
from typing import Dict, List, Optional, Sequence, Set, Tuple
from urllib import robotparser
from urllib.parse import quote, unquote, urldefrag, urljoin, urlsplit, urlunsplit

import html as html_mod
import urllib.error
import urllib.request

from wclib import discover as sources
from wclib import export
from wclib.browser import PLAYWRIGHT_INSTALL, BrowserEngine, interactive_login
from wclib.replay import REPLAY_REL, Recorder

APP_NAME = "WebCloner"
APP_VERSION = "5.1.0"
APP_TAG = "Clonador de sitios web con control de fidelidad"

try:  # acelerador opcional: sesiones persistentes, cookies y compresion
    import requests  # type: ignore
    HAS_REQUESTS = True
except Exception:  # pragma: no cover
    requests = None  # type: ignore
    HAS_REQUESTS = False


# ==============================================================================
#  SECCION 1 · CAPA VISUAL (colores, simbolos, paneles, barras de progreso)
# ==============================================================================

def _enable_windows_vt() -> bool:
    """Activa las secuencias ANSI en la consola de Windows (modo VT100)."""
    if os.name != "nt":
        return True
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        for handle_id in (-11, -12):            # STDOUT, STDERR
            handle = kernel32.GetStdHandle(handle_id)
            mode = ctypes.c_uint32()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                kernel32.SetConsoleMode(handle, mode.value | 0x0004)
        return True
    except Exception:
        return False


def _unicode_ok() -> bool:
    """Indica si la consola puede imprimir los caracteres de dibujo."""
    try:
        "─█✔⟳".encode(sys.stdout.encoding or "utf-8")
        return True
    except Exception:
        return False


class Theme:
    """Paleta ANSI de 256 colores con soporte de degradados."""

    CODES = {
        "reset":   "\033[0m",
        "bold":    "\033[1m",
        "dim":     "\033[2m",
        "italic":  "\033[3m",
        "under":   "\033[4m",
        "red":     "\033[38;5;203m",
        "green":   "\033[38;5;114m",
        "yellow":  "\033[38;5;221m",
        "orange":  "\033[38;5;215m",
        "blue":    "\033[38;5;75m",
        "cyan":    "\033[38;5;80m",
        "magenta": "\033[38;5;177m",
        "pink":    "\033[38;5;211m",
        "grey":    "\033[38;5;245m",
        "silver":  "\033[38;5;252m",
        "white":   "\033[38;5;255m",
    }
    GRADIENT = [39, 45, 51, 87, 123, 159, 195, 159, 123, 87, 51, 45]

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled

    def __call__(self, text: str, *styles: str) -> str:
        if not self.enabled or not styles:
            return text
        prefix = "".join(self.CODES.get(s, "") for s in styles)
        return f"{prefix}{text}{self.CODES['reset']}" if prefix else text

    def grad(self, text: str, offset: int = 0) -> str:
        """Pinta el texto con un degradado azul -> celeste."""
        if not self.enabled:
            return text
        out = []
        span = max(len(text) - 1, 1)
        for i, ch in enumerate(text):
            if ch == " ":
                out.append(ch)
                continue
            idx = int(i / span * (len(self.GRADIENT) - 1)) + offset
            out.append("\033[38;5;%dm%s" % (self.GRADIENT[idx % len(self.GRADIENT)], ch))
        out.append(self.CODES["reset"])
        return "".join(out)


class Glyphs:
    """Simbolos Unicode con degradacion automatica a ASCII."""

    def __init__(self, fancy: bool = True) -> None:
        self.fancy = fancy
        u = fancy
        self.tl, self.tr = ("╭", "╮") if u else ("+", "+")
        self.bl, self.br = ("╰", "╯") if u else ("+", "+")
        self.h, self.v = ("─", "│") if u else ("-", "|")
        self.ml, self.mr = ("├", "┤") if u else ("+", "+")
        self.dot = "·" if u else "-"
        self.arrow = "→" if u else "->"
        self.bar_full = "█" if u else "#"
        self.bar_empty = "░" if u else "."
        self.ok = "✔" if u else "+"
        self.fail = "✖" if u else "x"
        self.warn = "▲" if u else "!"
        self.info = "•" if u else "*"
        self.work = "⟳" if u else "~"


# Fuente de bloques propia para el banner (5 filas de alto, 6 de ancho).
_FONT: Dict[str, List[str]] = {
    "W": ["█    █", "█    █", "█ ██ █", "██  ██", "█    █"],
    "E": ["██████", "█     ", "█████ ", "█     ", "██████"],
    "B": ["█████ ", "█    █", "█████ ", "█    █", "█████ "],
    "C": [" █████", "█     ", "█     ", "█     ", " █████"],
    "L": ["█     ", "█     ", "█     ", "█     ", "██████"],
    "O": [" ████ ", "█    █", "█    █", "█    █", " ████ "],
    "N": ["█    █", "██   █", "█ ██ █", "█   ██", "█    █"],
    "R": ["█████ ", "█    █", "█████ ", "█   █ ", "█    █"],
    " ": ["      "] * 5,
}


def render_wordmark(word: str, fancy: bool = True) -> List[str]:
    """Convierte una palabra en arte ASCII usando la fuente de bloques."""
    rows = ["", "", "", "", ""]
    for ch in word.upper():
        art = _FONT.get(ch, _FONT[" "])
        for i in range(5):
            piece = art[i] if fancy else art[i].replace("█", "#")
            rows[i] += piece + " "
    return [r.rstrip() for r in rows]


def term_width(default: int = 90) -> int:
    try:
        return max(62, min(shutil.get_terminal_size((default, 24)).columns, 118))
    except Exception:
        return default


_ANSI_RE = re.compile(r"\033\[[0-9;]*m")


def visible_len(text: str) -> int:
    """Longitud real del texto ignorando los codigos de escape ANSI."""
    return len(_ANSI_RE.sub("", text))


class UI:
    """Unico punto de salida por consola. Thread-safe."""

    LEVELS = {
        "ok":    ("ok", "green"),
        "info":  ("info", "cyan"),
        "warn":  ("warn", "yellow"),
        "error": ("fail", "red"),
        "step":  ("arrow", "magenta"),
        "skip":  ("dot", "grey"),
    }

    def __init__(self, color: bool = True, quiet: bool = False,
                 verbose: bool = False, fancy: bool = True) -> None:
        self.t = Theme(color)
        self.g = Glyphs(fancy)
        self.quiet = quiet
        self.verbose = verbose
        self.lock = threading.RLock()
        self._status = ""
        self.width = term_width()

    # ---- primitivas ---------------------------------------------------------
    def _raw(self, text: str = "") -> None:
        try:
            sys.stdout.write(text)
            sys.stdout.flush()
        except Exception:
            pass

    def _clear_status(self) -> None:
        if self._status:
            self._raw("\r" + " " * min(self.width, visible_len(self._status) + 2) + "\r")

    def out(self, text: str = "") -> None:
        with self.lock:
            self._clear_status()
            self._raw(text + "\n")
            if self._status:
                self._raw(self._status)

    def status(self, text: str) -> None:
        """Linea viva que se sobrescribe a si misma (progreso en vivo)."""
        if self.quiet or not sys.stdout.isatty():
            return
        with self.lock:
            self._clear_status()
            self._status = text
            self._raw(text)

    def clear(self) -> None:
        with self.lock:
            self._clear_status()
            self._status = ""

    # ---- logging ------------------------------------------------------------
    def log(self, level: str, message: str, detail: str = "") -> None:
        if self.quiet and level != "error":
            return
        sym_name, color = self.LEVELS.get(level, ("info", "cyan"))
        symbol = getattr(self.g, sym_name, self.g.info)
        stamp = self.t(datetime.now().strftime("%H:%M:%S"), "grey")
        badge = self.t(symbol, color, "bold")
        line = " %s %s %s" % (stamp, badge, message)
        if detail:
            line += " " + self.t(detail, "grey")
        self.out(line)

    def ok(self, m: str, d: str = "") -> None:    self.log("ok", m, d)
    def info(self, m: str, d: str = "") -> None:  self.log("info", m, d)
    def warn(self, m: str, d: str = "") -> None:  self.log("warn", m, d)
    def error(self, m: str, d: str = "") -> None: self.log("error", m, d)
    def step(self, m: str, d: str = "") -> None:  self.log("step", m, d)

    def trace(self, level: str, message: str, detail: str = "") -> None:
        """Log visible solo con --verbose."""
        if self.verbose:
            self.log(level, message, detail)

    # ---- composicion visual -------------------------------------------------
    def banner(self) -> None:
        if self.quiet:
            return
        g, t = self.g, self.t
        pad = "  "
        self.out()
        for i, row in enumerate(render_wordmark("WEBCLONER", g.fancy)):
            self.out(pad + t.grad(row, offset=i))
        self.out(pad + t("%s  %s  v%s" % (APP_TAG, g.dot, APP_VERSION), "silver"))
        self.out(pad + t("%s Usalo solo en sitios propios o con autorizacion explicita."
                         % g.warn, "grey", "dim"))
        self.out(pad + t(g.h * min(self.width - 4, 70), "grey", "dim"))
        self.out()

    def rule(self, title: str = "", color: str = "cyan") -> None:
        g, t = self.g, self.t
        if not title:
            self.out(" " + t(g.h * (self.width - 2), "grey", "dim"))
            return
        left = " %s%s " % (g.h, g.h)
        label = " %s " % title
        rest = self.width - len(left) - len(label) - 2
        self.out(t(left, "grey") + t(label, color, "bold") + t(g.h * max(rest, 0), "grey", "dim"))

    def panel(self, title: str, rows: Sequence[Tuple[str, str]],
              color: str = "cyan", key_width: int = 20) -> None:
        """Panel enmarcado con pares clave / valor."""
        if self.quiet:
            return
        g, t = self.g, self.t
        inner = min(self.width - 4, 86)
        head = "%s%s %s " % (g.tl, g.h, title)
        head += g.h * max(inner - visible_len(head) + 1, 0) + g.tr
        self.out(" " + t(head, color))
        for key, value in rows:
            if key == "-":                       # separador interno
                self.out(" " + t(g.ml + g.h * inner + g.mr, color))
                continue
            body = " %s %s" % (t("%-*s" % (key_width, key), "silver"),
                               t(str(value), "white", "bold"))
            fill = max(inner - visible_len(body), 0)
            self.out(" " + t(g.v, color) + body + " " * fill + t(g.v, color))
        self.out(" " + t(g.bl + g.h * inner + g.br, color))

    def bar(self, done: int, total: int, width: int = 22) -> str:
        g, t = self.g, self.t
        total = max(total, 1)
        ratio = min(max(done / total, 0.0), 1.0)
        filled = int(ratio * width)
        return (t(g.bar_full * filled, "cyan") +
                t(g.bar_empty * (width - filled), "grey", "dim") +
                t(" %5.1f%%" % (ratio * 100), "silver"))

    def confirm(self, question: str, default: bool = True) -> bool:
        if not sys.stdin.isatty():
            return default
        hint = "[S/n]" if default else "[s/N]"
        with self.lock:
            self._clear_status()
            try:
                answer = input(" %s %s %s " % (self.t("?", "magenta", "bold"),
                                               question, self.t(hint, "grey"))).strip().lower()
            except (EOFError, KeyboardInterrupt):
                self.out()
                return False
        if not answer:
            return default
        return answer in ("s", "si", "y", "yes", "sí")

    def ask(self, question: str, default: str = "") -> str:
        if not sys.stdin.isatty():
            return default
        hint = self.t("(%s)" % default, "grey") if default else ""
        try:
            answer = input(" %s %s %s " % (self.t("?", "magenta", "bold"),
                                           question, hint)).strip()
        except (EOFError, KeyboardInterrupt):
            self.out()
            return default
        return answer or default


# ==============================================================================
#  SECCION 2 · UTILIDADES (formato, URLs, rutas locales)
# ==============================================================================

def human_size(num: float) -> str:
    """Formatea bytes en unidades legibles."""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(num) < 1024.0 or unit == "TB":
            return "%.0f %s" % (num, unit) if unit == "B" else "%.2f %s" % (num, unit)
        num /= 1024.0
    return "%.2f TB" % num


def human_time(seconds: float) -> str:
    """Formatea una duracion en h/m/s."""
    seconds = max(seconds, 0)
    if seconds < 60:
        return "%.1fs" % seconds
    minutes, secs = divmod(int(seconds), 60)
    if minutes < 60:
        return "%dm %02ds" % (minutes, secs)
    hours, minutes = divmod(minutes, 60)
    return "%dh %02dm %02ds" % (hours, minutes, secs)


def shorten(text: str, width: int = 58) -> str:
    """Recorta una URL por el medio para que entre en una linea."""
    if len(text) <= width:
        return text
    head = width // 2 - 2
    tail = width - head - 3
    return text[:head] + "..." + text[-tail:]


SKIP_SCHEMES = ("data:", "javascript:", "mailto:", "tel:", "sms:", "about:",
                "blob:", "ftp:", "file:", "whatsapp:", "intent:", "#")


def is_http_url(url: str) -> bool:
    try:
        scheme = urlsplit(url).scheme.lower()
    except ValueError:
        return False
    return scheme in ("http", "https")


TRACKING_RE = re.compile(r"(?i)^(utm_[a-z]+|fbclid|gclid|gbraid|wbraid|msclkid|yclid|"
                         r"mc_cid|mc_eid|_ga|_gl|igshid)$")

# Seguir estos enlaces cierra la sesion o cambia datos en el sitio real.
DANGEROUS_RE = re.compile(
    r"(?i)(?:/(?:log[-_]?out|sign[-_]?out|log[-_]?off|cerrar[-_]?sesion|desconectar)"
    r"(?:\.\w+)?(?:/|\?|$)|[?&](?:add[-_]to[-_]cart|remove[-_]item)=|"
    r"[?&](?:action|do|task)=(?:log[-_]?out|delete|remove|unsubscribe)\b)")

KEEP = "\ue000"     # marca un enlace que se queda apuntando a internet a proposito


def normalize_url(url: str) -> str:
    """Forma canonica de una URL: sin fragmento, host en minusculas, sin puerto por defecto."""
    url = (url or "").strip()
    if not url:
        return ""
    url, _ = urldefrag(url)
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    scheme = parts.scheme.lower()
    netloc = parts.netloc
    if "@" in netloc:
        creds, _, hostport = netloc.rpartition("@")
        netloc = creds + "@" + hostport.lower()
    else:
        netloc = netloc.lower()
    if scheme == "http" and netloc.endswith(":80"):
        netloc = netloc[:-3]
    elif scheme == "https" and netloc.endswith(":443"):
        netloc = netloc[:-4]
    path = parts.path or "/"
    # colapsa // y resuelve . y .. sin romper la barra final
    if "//" in path or "/." in path:
        trailing = path.endswith("/")
        path = posixpath.normpath(path)
        if trailing and not path.endswith("/"):
            path += "/"
    query = parts.query
    if query:                                   # parametros de publicidad: misma pagina
        query = "&".join(p for p in query.split("&")
                         if not TRACKING_RE.match(p.split("=")[0]))
    return urlunsplit((scheme, netloc, path, query, ""))


def host_of(url: str) -> str:
    return urlsplit(url).netloc.lower()


def base_domain(host: str) -> str:
    """Dominio 'registrable' aproximado (ej: www.blog.ejemplo.com -> ejemplo.com)."""
    host = host.split(":")[0]
    parts = host.split(".")
    if len(parts) <= 2:
        return host
    # soporta sufijos compuestos frecuentes (com.ar, co.uk, com.br, ...)
    if parts[-2] in ("com", "co", "net", "org", "gov", "edu") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def same_site(url: str, root_host: str) -> bool:
    """El host es el del sitio o un subdominio suyo (para cookies y credenciales)."""
    host = strip_www(host_of(url)).split(":")[0]
    root = strip_www(root_host).split(":")[0]
    return bool(root) and (host == root or host.endswith("." + root))


def strip_www(host: str) -> str:
    """Quita los prefijos 'www.' respetando el resto del host y el puerto."""
    host = host.lower()
    while host.startswith("www."):
        host = host[4:]
    return host


def in_scope(url: str, root_host: str, allow_subdomains: bool) -> bool:
    """Decide si una URL pertenece al sitio que estamos clonando."""
    host = host_of(url)
    if not host:
        return False
    # OJO: host.lstrip("www.") borra letras sueltas (web.com -> eb.com) y dejaba
    # paginas propias fuera del clon. Por eso se compara con strip_www().
    if host == root_host or strip_www(host) == strip_www(root_host):
        return True
    if allow_subdomains:
        return base_domain(host) == base_domain(root_host)
    return False


_BAD_CHARS = re.compile(r'[<>:"|?*\\\x00-\x1f]')
_RESERVED_WIN = {"con", "prn", "aux", "nul", "clock$"} | \
    {"com%d" % i for i in range(1, 10)} | {"lpt%d" % i for i in range(1, 10)}


def sanitize_segment(segment: str, max_len: int = 72) -> str:
    """Convierte un tramo de URL en un nombre de archivo valido en cualquier SO."""
    segment = unquote(segment)
    segment = _BAD_CHARS.sub("_", segment).strip(" .")
    segment = segment.replace("/", "_")
    if not segment:
        return "_"
    if segment.split(".")[0].lower() in _RESERVED_WIN:
        segment = "_" + segment
    if len(segment) > max_len:
        stem, dot, ext = segment.rpartition(".")
        digest = hashlib.sha1(segment.encode("utf-8", "replace")).hexdigest()[:6]
        if dot and len(ext) <= 8:
            keep = max_len - len(ext) - 8
            segment = "%s_%s.%s" % (stem[:keep], digest, ext)
        else:
            segment = "%s_%s" % (segment[:max_len - 7], digest)
    return segment


# Extension canonica segun el Content-Type que devuelve el servidor.
EXT_BY_MIME = {
    "text/html": ".html", "application/xhtml+xml": ".html", "text/css": ".css",
    "text/javascript": ".js", "application/javascript": ".js",
    "application/x-javascript": ".js", "application/json": ".json",
    "application/ld+json": ".json", "application/manifest+json": ".webmanifest",
    "image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif",
    "image/webp": ".webp", "image/avif": ".avif", "image/svg+xml": ".svg",
    "image/bmp": ".bmp", "image/tiff": ".tiff",
    "image/x-icon": ".ico", "image/vnd.microsoft.icon": ".ico",
    "font/woff": ".woff", "font/woff2": ".woff2", "font/ttf": ".ttf",
    "font/otf": ".otf", "application/font-woff": ".woff",
    "application/font-woff2": ".woff2", "application/vnd.ms-fontobject": ".eot",
    "application/pdf": ".pdf", "application/zip": ".zip",
    "video/mp4": ".mp4", "video/webm": ".webm", "video/ogg": ".ogv",
    "audio/mpeg": ".mp3", "audio/ogg": ".ogg", "audio/wav": ".wav",
    "text/plain": ".txt", "text/xml": ".xml", "application/xml": ".xml",
    "application/rss+xml": ".xml", "application/atom+xml": ".xml",
    "text/markdown": ".md", "application/wasm": ".wasm",
}

# Extensiones dinamicas que, si devuelven HTML, se guardan como .html
DYNAMIC_EXT = {".php", ".asp", ".aspx", ".jsp", ".cgi", ".pl", ".do", ".action", ""}

HTML_MIMES = {"text/html", "application/xhtml+xml", "application/xml+html"}

# Marcas de que un cuerpo es HTML aunque el servidor diga otra cosa.
HTML_SNIFF_RE = re.compile(
    rb"(?is)<\s*(?:!doctype\s+html|html[\s>]|head[\s>]|body[\s>]|meta\s+charset)")
CSS_MIMES = {"text/css"}

# Extensiones que nunca son paginas navegables
ASSET_EXT = {
    ".css", ".js", ".mjs", ".json", ".png", ".jpg", ".jpeg", ".gif", ".webp",
    ".avif", ".svg", ".ico", ".bmp", ".tiff", ".woff", ".woff2", ".ttf", ".otf",
    ".eot", ".mp4", ".webm", ".ogv", ".mp3", ".ogg", ".wav", ".pdf", ".zip",
    ".rar", ".7z", ".gz", ".tar", ".exe", ".dmg", ".apk", ".wasm", ".map",
}


class PathMapper:
    """
    Traduce URLs a rutas locales de forma determinista, resolviendo colisiones
    y respetando los limites de longitud de ruta de Windows.
    """

    def __init__(self, root: str, root_host: str, external_dir: str = "_externo") -> None:
        self.root = os.path.abspath(root)
        self.root_host = root_host
        self.external_dir = external_dir
        self._taken: Dict[str, str] = {}          # ruta relativa (lower) -> url
        self._map: Dict[str, str] = {}            # url normalizada -> ruta relativa
        self.lock = threading.RLock()

    # -- consulta -------------------------------------------------------------
    def get(self, url: str) -> Optional[str]:
        return self._map.get(normalize_url(url))

    def as_dict(self) -> Dict[str, str]:
        return dict(self._map)

    def alias(self, url: str, rel: str) -> None:
        """Registra una URL extra (ej: la original antes de un redirect)."""
        with self.lock:
            self._map.setdefault(normalize_url(url), rel)

    # -- asignacion -----------------------------------------------------------
    def assign(self, url: str, content_type: str = "") -> str:
        """Devuelve (y reserva) la ruta relativa local para una URL."""
        key = normalize_url(url)
        with self.lock:
            if key in self._map:
                return self._map[key]
            rel = self._build(key, content_type)
            low = rel.lower()
            if low in self._taken and self._taken[low] != key:
                digest = hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()[:8]
                stem, dot, ext = rel.rpartition(".")
                rel = "%s__%s.%s" % (stem, digest, ext) if dot else "%s__%s" % (rel, digest)
                low = rel.lower()
            self._taken[low] = key
            self._map[key] = rel
            return rel

    def _build(self, url: str, content_type: str) -> str:
        parts = urlsplit(url)
        mime = (content_type or "").split(";")[0].strip().lower()
        segments: List[str] = []

        if host_of(url) != self.root_host:
            segments += [self.external_dir, sanitize_segment(parts.netloc.replace(":", "_"))]

        raw = [s for s in parts.path.split("/") if s not in ("", ".", "..")]
        directory = [sanitize_segment(s) for s in raw[:-1]]
        leaf = sanitize_segment(raw[-1]) if raw else ""

        if not leaf or parts.path.endswith("/"):
            if leaf:
                directory.append(leaf)
            leaf = "index"

        stem, dot, ext = leaf.rpartition(".")
        if not dot:
            stem, ext = leaf, ""
        else:
            ext = "." + ext.lower()

        wanted = EXT_BY_MIME.get(mime, "")
        if mime in HTML_MIMES:
            if ext not in (".html", ".htm"):
                if ext in DYNAMIC_EXT or not ext:
                    ext = ".html"
                else:                              # /descargar.zip que devuelve HTML
                    stem, ext = stem + ext.replace(".", "_"), ".html"
        elif wanted and ext != wanted and (not ext or ext in DYNAMIC_EXT):
            ext = wanted
        elif not ext:
            ext = wanted or ".bin"

        if parts.query:
            digest = hashlib.sha1(parts.query.encode("utf-8", "replace")).hexdigest()[:8]
            stem = "%s__q%s" % (stem, digest)

        rel = "/".join(segments + directory + [(stem or "index") + ext])

        # margen para rutas largas en Windows (limite practico ~260 chars)
        budget = 250 - len(self.root)
        if len(rel) > budget:
            digest = hashlib.sha1(url.encode("utf-8", "replace")).hexdigest()[:10]
            keep = max(budget - len(ext) - 12, 8)
            rel = "%s__%s%s" % (rel[:keep].rstrip("/"), digest, ext)
        return rel

    def absolute(self, rel: str) -> str:
        return os.path.join(self.root, rel.replace("/", os.sep))


def relative_link(from_rel: str, to_rel: str) -> str:
    """Enlace relativo (estilo web) entre dos rutas locales del clon."""
    from_dir = posixpath.dirname(from_rel)
    rel = posixpath.relpath(to_rel, from_dir or ".")
    if not rel.startswith("."):
        rel = "./" + rel
    return quote(rel, safe="/:@$&+,;=!~*'()-._")


# ==============================================================================
#  SECCION 3 · CONFIGURACION
# ==============================================================================

DEFAULT_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 WebCloner/%s" % APP_VERSION)


@dataclass
class Config:
    """Todos los parametros del clonado en un solo objeto."""
    url: str = ""
    output: str = ""
    depth: int = 5
    max_pages: int = 1000
    threads: int = 8
    delay: float = 0.0
    timeout: float = 20.0
    retries: int = 2
    user_agent: str = DEFAULT_UA
    assets: bool = True
    external_assets: bool = True
    subdomains: bool = False
    robots: bool = True
    max_size_mb: float = 300.0
    include: List[str] = field(default_factory=list)
    exclude: List[str] = field(default_factory=list)
    headers: List[str] = field(default_factory=list)
    cookie: str = ""
    stamp: bool = True
    manifest: bool = True
    overwrite: bool = False
    serve_port: int = 0

    # -- render con navegador -------------------------------------------------
    render: bool = False          # abrir cada pagina en Chromium y ejecutar su JS
    render_wait: int = 3500       # ms de espera tras cargar (red + fuentes)
    scroll: bool = True           # recorrer la pagina para disparar animaciones
    scroll_delay: int = 260       # ms entre pasos de scroll
    scroll_steps: int = 60        # tope de pasos por pagina

    freeze: bool = False          # congelar el JS de las paginas renderizadas

    # -- navegacion del clon --------------------------------------------------
    # "file"   (por defecto): enlaces relativos entre archivos, de modo que el
    #          clon se abre a doble clic y se ve completo, sin ningun servidor.
    #          Ademas se inyecta un pequeno arreglo que corrige, ya en el
    #          navegador, cualquier ruta absoluta que deje el JS del sitio.
    # "server": los enlaces conservan la ruta exacta del sitio real y hace
    #          falta el servidor local. Util para webs muy dependientes de su
    #          API (SPA), donde importa que las rutas sean identicas.
    link_mode: str = "file"
    rewrite_origin: bool = True   # cambiar https://dominio por rutas del clon
    hint: bool = True             # arreglo en el navegador para el modo file

    # -- reparacion -----------------------------------------------------------
    guess: bool = False           # sondear rutas tipicas que no estan enlazadas
    guess_limit: int = 400        # tope de sondeos
    bruto: bool = False           # modo bruto: todo lo anterior sin miramientos
    repair: bool = True           # reintentar lo fallido con varios metodos
    repair_rounds: int = 2        # vueltas de reparacion
    wayback: bool = True          # ultimo recurso: copia de archive.org

    # -- control de fidelidad -------------------------------------------------
    check: bool = True            # comparar cada pagina con la real
    check_threshold: float = 0.97  # por debajo de esto, se vuelve a clonar
    check_sample: int = 40        # cuantas paginas comparar (0 = todas)
    check_rounds: int = 2         # reintentos por pagina que no llega al umbral

    # -- completado de enlaces ------------------------------------------------
    deep_assets: bool = True      # buscar recursos dentro del JavaScript
    js_limit: int = 120           # maximo de candidatas por archivo JS
    sitemap: bool = True          # sembrar el rastreo con sitemap.xml
    complete: bool = True         # descargar los enlaces internos que queden sueltos
    complete_extra: int = 1000    # paginas extra permitidas en esa fase
    complete_waves: int = 6       # vueltas de completado
    audit: bool = True            # verificar y recuperar referencias rotas
    offline_strict: bool = True   # ningun enlace interno vuelve al sitio original

    # -- version 5 ------------------------------------------------------------
    render_threads: int = 3       # navegadores en paralelo
    interact: bool = False        # abrir desplegables, pestanas y "ver mas"
    responsive: bool = False      # repetir en tamano movil y tablet
    original_html: bool = False   # guardar el HTML del servidor, no el renderizado
    screenshots: bool = False
    pdf: bool = False
    replay: bool = True           # guardar respuestas fetch/XHR para usarlas sin red
    allow_actions: bool = False   # seguir tambien /logout, add-to-cart...
    max_query_variants: int = 80  # tope de ?combinaciones por ruta (trampas)
    update: bool = False          # volver a clonar pidiendo solo lo que cambio
    resume: bool = False          # seguir un clon interrumpido
    login: bool = False           # iniciar sesion a mano antes de clonar
    storage_state: Optional[dict] = None
    sourcemaps: bool = False      # reconstruir el codigo fuente
    archive_urls: bool = False    # sembrar con lo que archive.org conoce
    from_archive: str = ""        # fecha AAAAMMDD: clonar la copia archivada
    zip: bool = False
    warc: bool = False
    single_file: bool = False
    markdown: bool = False

    # -- derivados ------------------------------------------------------------
    @property
    def max_bytes(self) -> int:
        return int(self.max_size_mb * 1024 * 1024) if self.max_size_mb > 0 else 1 << 62

    def extra_headers(self) -> Dict[str, str]:
        out: Dict[str, str] = {}
        for raw in self.headers:
            name, sep, value = raw.partition(":")
            if sep:
                out[name.strip()] = value.strip()
        if self.cookie:
            out["Cookie"] = self.cookie
        return out

    def compiled(self, patterns: List[str]) -> List[re.Pattern]:
        out = []
        for pattern in patterns:
            try:
                out.append(re.compile(pattern, re.I))
            except re.error:
                pass
        return out


# ==============================================================================
#  SECCION 4 · POLITICA robots.txt
# ==============================================================================

class RobotsPolicy:
    """Cachea y consulta el robots.txt de cada host (thread-safe)."""

    def __init__(self, enabled: bool, user_agent: str, timeout: float, ui: UI) -> None:
        self.enabled = enabled
        self.user_agent = user_agent
        self.timeout = timeout
        self.ui = ui
        self._cache: Dict[str, Optional[robotparser.RobotFileParser]] = {}
        self.lock = threading.RLock()

    def allowed(self, url: str) -> bool:
        if not self.enabled:
            return True
        parts = urlsplit(url)
        origin = "%s://%s" % (parts.scheme, parts.netloc)
        with self.lock:
            if origin not in self._cache:
                self._cache[origin] = self._load(origin)
            parser = self._cache[origin]
        if parser is None:
            return True
        try:
            return parser.can_fetch(self.user_agent, url)
        except Exception:
            return True

    def _load(self, origin: str) -> Optional[robotparser.RobotFileParser]:
        target = origin + "/robots.txt"
        parser = robotparser.RobotFileParser()
        parser.set_url(target)
        try:
            request = urllib.request.Request(target, headers={"User-Agent": self.user_agent})
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = response.read(512 * 1024).decode("utf-8", "replace")
            parser.parse(body.splitlines())
            self.ui.trace("info", "robots.txt cargado", origin)
            return parser
        except Exception:
            self.ui.trace("skip", "sin robots.txt (se permite todo)", origin)
            return None


# ==============================================================================
#  SECCION 5 · DESCARGA HTTP
# ==============================================================================

@dataclass
class Response:
    url: str
    status: int
    content: bytes
    content_type: str
    headers: Dict[str, str] = field(default_factory=dict)
    elapsed: float = 0.0
    truncated: bool = False

    @property
    def mime(self) -> str:
        return self.content_type.split(";")[0].strip().lower()

    @property
    def is_html(self) -> bool:
        """
        Hay servidores mal configurados que mandan las paginas con tipos raros
        (application/x-httpd-php, text/plain, octet-stream...). Si el cuerpo es
        HTML, es una pagina, diga lo que diga la cabecera: de lo contrario esos
        apartados (tipico /contacto.php) se guardarian como archivos opacos.
        """
        mime = self.mime
        if mime in HTML_MIMES:
            return True
        if mime and (mime.startswith(("image/", "video/", "audio/", "font/")) or
                     mime in CSS_MIMES or "javascript" in mime or "json" in mime or
                     mime in ("application/pdf", "application/zip", "application/wasm")):
            return False
        return bool(HTML_SNIFF_RE.search(self.content[:2048]))

    @property
    def is_css(self) -> bool:
        if self.mime in CSS_MIMES:
            return True
        if self.mime in ("", "text/plain", "application/octet-stream"):
            return urlsplit(self.url).path.lower().endswith(".css")
        return False

    def text(self) -> str:
        """Decodifica el cuerpo detectando el charset (cabecera, BOM o <meta>)."""
        charset = ""
        match = re.search(r"charset=([\w\-]+)", self.content_type, re.I)
        if match:
            charset = match.group(1)
        if not charset:
            head = self.content[:4096]
            meta = re.search(rb"""charset=["']?([\w\-]+)""", head, re.I)
            if meta:
                charset = meta.group(1).decode("ascii", "replace")
        for candidate in (charset, "utf-8", "latin-1"):
            if not candidate:
                continue
            try:
                return self.content.decode(candidate)
            except (LookupError, UnicodeDecodeError):
                continue
        return self.content.decode("utf-8", "replace")


class Fetcher:
    """Cliente HTTP con reintentos, backoff, limite de tamano y rate-limit global."""

    def __init__(self, cfg: Config, ui: UI) -> None:
        self.cfg = cfg
        self.ui = ui
        self.headers = {
            "User-Agent": cfg.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,"
                      "image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "es-AR,es;q=0.9,en;q=0.8",
        }
        extra = cfg.extra_headers()
        # Cookie y Authorization solo viajan al propio sitio, nunca a los CDN.
        self.private = {k: v for k, v in extra.items()
                        if k.lower() in ("cookie", "authorization")}
        self.headers.update({k: v for k, v in extra.items() if k not in self.private})
        self.root_host = host_of(normalize_url(cfg.url))
        # Muchas CDN e instalaciones con anti-hotlinking devuelven 403 si la
        # peticion no trae Referer: sin esto se pierden imagenes y fuentes.
        self.referer = ""
        self._rate_lock = threading.Lock()
        self._next_slot = 0.0
        self.bytes_downloaded = 0
        self._bytes_lock = threading.Lock()

        if HAS_REQUESTS:
            self.session = requests.Session()
            adapter = requests.adapters.HTTPAdapter(pool_connections=32, pool_maxsize=64)
            self.session.mount("http://", adapter)
            self.session.mount("https://", adapter)
            self.session.headers.update(self.headers)
        else:
            self.session = None
            self.opener = urllib.request.build_opener(
                urllib.request.HTTPCookieProcessor(),
                urllib.request.HTTPRedirectHandler(),
            )

    # -- rate limit -----------------------------------------------------------
    def _throttle(self) -> None:
        if self.cfg.delay <= 0:
            return
        with self._rate_lock:
            now = time.monotonic()
            slot = max(now, self._next_slot)
            self._next_slot = slot + self.cfg.delay
        wait = slot - time.monotonic()
        if wait > 0:
            time.sleep(wait)

    def _slow_down(self, exc) -> None:
        try:
            wait = float(exc.headers.get("Retry-After"))
        except (AttributeError, TypeError, ValueError):
            wait = 2.0
        self.cfg.delay = min(max(self.cfg.delay * 2, 0.25), 5.0)
        time.sleep(min(max(wait, 0.0), 30.0))

    # -- descarga -------------------------------------------------------------
    def get(self, url: str, extra: Optional[Dict[str, str]] = None) -> Response:
        last_error: Optional[Exception] = None
        for attempt in range(self.cfg.retries + 1):
            if attempt:
                time.sleep(min(0.5 * (2 ** (attempt - 1)), 5.0))
                self.ui.trace("warn", "reintento %d" % attempt, shorten(url))
            self._throttle()
            started = time.monotonic()
            try:
                response = self._fetch(url, extra)
                response.elapsed = time.monotonic() - started
                with self._bytes_lock:
                    self.bytes_downloaded += len(response.content)
                return response
            except urllib.error.HTTPError as exc:       # 4xx: solo se reintentan algunos
                if exc.code == 304:
                    return Response(url=url, status=304, content=b"", content_type="")
                last_error = exc
                if exc.code in (429, 503):              # el servidor pide ir mas despacio
                    self._slow_down(exc)
                if exc.code and 400 <= exc.code < 500 and \
                        exc.code not in (403, 408, 429):
                    raise
            except Exception as exc:
                last_error = exc
        raise last_error if last_error else RuntimeError("fallo desconocido")

    def _headers_for(self, url: str, extra: Optional[Dict[str, str]] = None
                     ) -> Dict[str, str]:
        headers = dict(self.headers)
        if same_site(url, self.root_host):
            headers.update(self.private)
        if self.referer and normalize_url(url) != normalize_url(self.referer):
            headers["Referer"] = self.referer
        for name, value in (extra or {}).items():
            if value == "":                             # "" = quitar la cabecera
                headers.pop(name, None)
            else:
                headers[name] = value
        return headers

    def _fetch(self, url: str, extra: Optional[Dict[str, str]] = None) -> Response:
        stamp = self.cfg.from_archive
        if stamp and not url.startswith("https://web.archive.org/"):
            response = self._download("https://web.archive.org/web/%sid_/%s" % (stamp, url), extra)
            response.url = url
            return response
        return self._download(url, extra)

    def _download(self, url: str, extra: Optional[Dict[str, str]] = None) -> Response:
        limit = self.cfg.max_bytes
        if self.session is not None:                    # camino rapido con requests
            with self.session.get(url, timeout=self.cfg.timeout, stream=True,
                                  headers=self._headers_for(url, extra),
                                  allow_redirects=True) as raw:
                chunks, total, truncated = [], 0, False
                for chunk in raw.iter_content(64 * 1024):
                    chunks.append(chunk)
                    total += len(chunk)
                    if total > limit:
                        truncated = True
                        break
                if raw.status_code >= 400:
                    raise urllib.error.HTTPError(url, raw.status_code, raw.reason,
                                                 raw.headers, None)
                return Response(
                    url=str(raw.url), status=raw.status_code, content=b"".join(chunks),
                    content_type=raw.headers.get("Content-Type", ""),
                    headers={k.lower(): v for k, v in raw.headers.items()},
                    truncated=truncated,
                )

        request = urllib.request.Request(url, headers=self._headers_for(url, extra))
        with self.opener.open(request, timeout=self.cfg.timeout) as raw:
            chunks, total, truncated = [], 0, False
            while True:
                chunk = raw.read(64 * 1024)
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > limit:
                    truncated = True
                    break
            info = raw.info()
            return Response(
                url=raw.geturl(), status=getattr(raw, "status", 200),
                content=b"".join(chunks), content_type=info.get("Content-Type", ""),
                headers={k.lower(): v for k, v in info.items()}, truncated=truncated,
            )

    def close(self) -> None:
        if self.session is not None:
            try:
                self.session.close()
            except Exception:
                pass


# ==============================================================================
#  SECCION 6 · ANALISIS Y REESCRITURA DE HTML / CSS / JS
# ==============================================================================

# tag -> { atributo: tipo }   (tipo: page | asset | guess | ignore)
ATTR_URL_MAP: Dict[str, Dict[str, str]] = {
    "a":       {"href": "page"},
    "area":    {"href": "page"},
    "iframe":  {"src": "page"},
    "frame":   {"src": "page"},
    "link":    {"href": "link"},          # se resuelve segun el atributo rel
    "script":  {"src": "asset"},
    "img":     {"src": "asset", "longdesc": "guess"},
    "source":  {"src": "asset"},
    "video":   {"src": "asset", "poster": "asset"},
    "audio":   {"src": "asset"},
    "track":   {"src": "asset"},
    "embed":   {"src": "asset"},
    "object":  {"data": "asset"},
    "input":   {"src": "asset"},
    "body":    {"background": "asset"},
    "table":   {"background": "asset"},
    "td":      {"background": "asset"},
    "form":    {"action": "page"},        # el destino del formulario tambien se clona
    "use":     {"href": "asset", "xlink:href": "asset"},
    "image":   {"href": "asset", "xlink:href": "asset"},
}

# Atributos que usan las librerias de lazy-load / animaciones al hacer scroll.
# Se intentan descargar, pero si fallan no se reportan como error.
LAZY_ATTRS = {
    "data-src", "data-srcset", "data-original", "data-original-src", "data-lazy",
    "data-lazy-src", "data-lazy-srcset", "data-echo", "data-image", "data-img",
    "data-url", "data-href", "data-bg", "data-background", "data-background-image",
    "data-bg-image", "data-thumb", "data-thumbnail", "data-large_image",
    "data-large-image", "data-full", "data-full-src", "data-hi-res-src",
    "data-normal", "data-retina", "data-poster", "data-video", "data-mp4",
    "data-webm", "data-flickity-lazyload", "data-splide-lazy", "data-swiper-slide-bg",
}

SRCSET_ATTRS = {"srcset", "imagesrcset", "data-srcset", "data-lazy-srcset"}

ASSET_RELS = {"stylesheet", "icon", "shortcut icon", "apple-touch-icon",
              "apple-touch-icon-precomposed", "manifest", "preload", "prefetch",
              "mask-icon", "apple-touch-startup-image", "modulepreload",
              "preconnect-asset", "image_src"}

# <meta> cuyo content apunta a una imagen (Open Graph, Twitter Cards, tiles)
META_ASSET_KEYS = {"og:image", "og:image:url", "og:image:secure_url", "og:audio",
                   "og:video", "twitter:image", "twitter:image:src",
                   "msapplication-tileimage", "thumbnail"}

CSS_URL_RE = re.compile(r"""url\(\s*(?:"(?P<d>(?:\\.|[^"\\\n])*)"|'(?P<s>(?:\\.|[^'\\\n])*)'|"""
                        r"""(?P<n>(?:[^'"()\s]|\([^'"()\s]*\))*))\s*\)""", re.I)
CSS_IMPORT_RE = re.compile(r"""@import\s+(?P<q>['"])(?P<u>[^'"]+)(?P=q)""", re.I)
META_REFRESH_RE = re.compile(r"""(?i)^(\s*\d+\s*;\s*url\s*=\s*)(['"]?)(.+?)\2\s*$""")

# Rutas a recursos escritas dentro de JavaScript (chunks, imagenes, fuentes...)
JS_ASSET_RE = re.compile(
    r"""['"`](?P<u>(?:https?://|//|/|\./|\.\./)?[\w\-./@%+~$]{1,180}"""
    r"""\.(?:css|js|mjs|cjs|json|png|jpe?g|gif|webp|avif|svg|ico|woff2?|ttf|otf|"""
    r"""eot|mp4|webm|ogg|mp3|wasm))(?P<q>\?[\w\-=&%.+]{0,120})?['"`]""", re.I)

CHARSET_META_RE = re.compile(r"""(?i)<meta[^>]*charset\s*=\s*["']?([\w\-]+)""")
HEAD_OPEN_RE = re.compile(r"(?i)<head(?![\w\-])[^>]*>")


def _css_value(match: re.Match) -> str:
    return (match.group("d") or match.group("s") or match.group("n") or "").strip()


def rewrite_css(text: str, resolver) -> str:
    """Reescribe url(...) y @import dentro de una hoja de estilos."""
    def _url(match: re.Match) -> str:
        new = resolver(_css_value(match))
        if new is None:
            return match.group(0)
        return 'url("%s")' % new.replace('"', "%22")

    def _imp(match: re.Match) -> str:
        new = resolver(match.group("u").strip())
        if new is None:
            return match.group(0)
        return '@import "%s"' % new.replace('"', "%22")

    return CSS_IMPORT_RE.sub(_imp, CSS_URL_RE.sub(_url, text))


def collect_css_urls(text: str) -> List[str]:
    """Extrae todas las URLs referenciadas por una hoja de estilos."""
    found = [_css_value(m) for m in CSS_URL_RE.finditer(text)]
    found += [m.group("u").strip() for m in CSS_IMPORT_RE.finditer(text)]
    return [u for u in found if u and not u.lower().startswith(SKIP_SCHEMES)]


def collect_js_urls(text: str, limit: int = 120) -> List[str]:
    """
    Busca rutas a recursos dentro de codigo JavaScript (bundles, chunks, sprites,
    fuentes...). Son candidatas: si alguna no existe, se descarta en silencio.
    """
    found: List[str] = []
    seen: Set[str] = set()
    for match in JS_ASSET_RE.finditer(text):
        candidate = match.group("u")
        if "${" in candidate or "*" in candidate or "<" in candidate:
            continue
        if candidate.lower().startswith(SKIP_SCHEMES):
            continue
        if match.group("q"):
            candidate += match.group("q")
        if candidate in seen:
            continue
        seen.add(candidate)
        found.append(candidate)
        if len(found) >= limit:
            break
    return found


def parse_srcset(value: str) -> List[Tuple[str, str]]:
    """
    Pares (url, descriptor). Las URLs pueden llevar comas dentro (Cloudinary,
    imgix...): solo separa la coma que esta al final de una URL o tras el descriptor.
    """
    items, i, size = [], 0, len(value)
    while i < size:
        while i < size and (value[i].isspace() or value[i] == ","):
            i += 1
        start = i
        while i < size and not value[i].isspace():
            i += 1
        url = value[start:i]
        if not url:
            break
        if url.endswith(","):
            items.append((url.rstrip(","), ""))
            continue
        start, depth = i, 0
        while i < size and (value[i] != "," or depth):
            depth += {"(": 1, ")": -1}.get(value[i], 0)
            i += 1
        items.append((url, value[start:i].strip()))
    return items


def url_variants(url: str):
    """
    Variantes equivalentes de una URL, para encontrar el archivo local aunque el
    enlace este escrito de otra forma (con/sin barra final, con/sin index...).
    """
    yield url
    try:
        parts = urlsplit(url)
    except ValueError:
        return
    bare = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    if parts.query:
        yield bare
    path = parts.path or "/"
    if path.endswith("/"):
        if path != "/":
            yield bare.rstrip("/")
        yield bare + "index.html"
        yield bare + "index.php"
    else:
        yield bare + "/"
        if not posixpath.splitext(path)[1]:
            yield bare + ".html"
            yield bare + "/index.html"


def freeze_scripts(html_text: str) -> str:
    """
    Desactiva los <script> de una pagina ya renderizada. Sirve para sitios que,
    al reabrirse sin su API, se borran a si mismos el contenido. Se pierde el
    JS (animaciones incluidas) pero el HTML final queda intacto.
    """
    return re.sub(r"(?is)<script\b", '<script type="text/plain" data-wc-frozen',
                  html_text)


def force_utf8_meta(html_text: str) -> str:
    """Garantiza que el HTML guardado declare UTF-8 (lo escribimos en UTF-8)."""
    head = html_text[:4096]
    match = CHARSET_META_RE.search(head)
    if match:
        if match.group(1).lower().replace("_", "-") in ("utf-8", "utf8"):
            return html_text
        return html_text[:match.start(1)] + "utf-8" + html_text[match.end(1):]
    opening = HEAD_OPEN_RE.search(head)
    if opening:
        return (html_text[:opening.end()] + '<meta charset="utf-8">' +
                html_text[opening.end():])
    return html_text


def _replace_attr_value(raw: str, name: str, old: str, new: str) -> str:
    """
    Sustituye el valor de un atributo dentro del texto original de la etiqueta,
    preservando comillas, mayusculas y el resto del formato.
    """
    escaped_new = html_mod.escape(new, quote=True)
    variants = [html_mod.escape(old, quote=True), html_mod.escape(old, quote=False), old]
    for candidate in dict.fromkeys(variants):
        pattern = re.compile(r'(?is)(\b%s\s*=\s*)(["\'])%s\2'
                             % (re.escape(name), re.escape(candidate)))
        match = pattern.search(raw)
        if match:
            quote_ch = match.group(2)
            return (raw[:match.start()] + match.group(1) + quote_ch +
                    escaped_new + quote_ch + raw[match.end():])
        bare = re.compile(r'(?is)(\b%s\s*=\s*)%s(?=[\s/>])'
                          % (re.escape(name), re.escape(candidate)))
        match = bare.search(raw)
        if match:
            return (raw[:match.start()] + match.group(1) + '"' +
                    escaped_new + '"' + raw[match.end():])
    return raw


class HtmlTransformer(HTMLParser):
    """
    Recorre un documento HTML, notifica cada URL encontrada y reconstruye el
    documento con las sustituciones que devuelva el callback.

        on_url(url_absoluta, tipo) -> str | None
            str  : reemplazo a escribir en el HTML
            None : dejar el valor original intacto

    Sirve para las dos fases: descubrir enlaces (fase 1) y reescribirlos (fase 3).
    """

    def __init__(self, base_url: str, on_url, drop_base: bool = True,
                 origin_fn=None) -> None:
        super().__init__(convert_charrefs=False)
        self.origin_fn = origin_fn
        self.base_url = base_url
        self.on_url = on_url
        self.drop_base = drop_base
        self.out: List[str] = []
        self.inline_scripts: List[str] = []
        self._in_style = False
        self._in_script = False

    # -- API ------------------------------------------------------------------
    def result(self) -> str:
        return "".join(self.out)

    def _resolve(self, value: str, kind: str) -> Optional[str]:
        value = (value or "").strip()
        if not value or value.lower().startswith(SKIP_SCHEMES) or value.startswith("#"):
            return None
        fragment = ""
        if "#" in value:
            value, _, fragment = value.partition("#")
            fragment = "#" + fragment
            if not value:
                return None
        try:
            absolute = urljoin(self.base_url, value)
        except ValueError:
            return None
        if not is_http_url(absolute):
            return None
        replacement = self.on_url(absolute, kind)
        if replacement is None:
            return None
        return replacement + fragment

    def _css_resolver(self, value: str) -> Optional[str]:
        return self._resolve(value, "asset")

    # -- reconstruccion de etiquetas -----------------------------------------
    def _emit_tag(self, tag: str, attrs, raw: str) -> None:
        tag = tag.lower()
        if tag == "base":
            for name, value in attrs:
                if name.lower() == "href" and value:
                    try:
                        self.base_url = urljoin(self.base_url, value.strip())
                    except ValueError:
                        pass
            if self.drop_base:
                self.out.append("<!-- base original: %s -->"
                                % html_mod.escape(self.base_url, quote=False))
                return

        if self.drop_base and tag == "meta" and any(
                n.lower() == "http-equiv" and (v or "").lower() == "content-security-policy"
                for n, v in attrs):
            return                        # bloquearia los archivos locales del clon
        if self.drop_base and tag in ("link", "script", "img", "video", "audio", "source"):
            # al reescribir cambia el contenido (integrity) y en file:// no hay CORS
            raw = re.sub(r"""(?i)\s(?:integrity|crossorigin)(?![\w\-])(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?""",
                         "", raw)

        mapping = ATTR_URL_MAP.get(tag, {})
        rel_values: Set[str] = set()
        meta_key = ""
        is_refresh = False
        for name, value in attrs:
            lname = name.lower()
            if lname == "rel" and value:
                rel_values.update(piece.strip().lower() for piece in value.split())
            elif tag == "meta" and lname in ("property", "name", "itemprop") and value:
                meta_key = value.strip().lower()
            elif tag == "meta" and lname == "http-equiv" and value:
                is_refresh = value.strip().lower() == "refresh"

        for name, value in attrs:
            if value is None:
                continue
            lname = name.lower()
            new: Optional[str] = None

            if lname == "style":
                rewritten = rewrite_css(value, self._css_resolver)
                new = rewritten if rewritten != value else None
            elif lname in SRCSET_ATTRS:
                new = self._rewrite_srcset(value, "asset" if lname == "srcset" else "guess")
            elif tag == "meta" and lname == "content":
                if is_refresh:
                    new = self._rewrite_refresh(value)
                elif meta_key in META_ASSET_KEYS:
                    new = self._resolve(value, "guess")
            elif lname in mapping:
                kind = mapping[lname]
                if kind == "link":
                    kind = "asset" if (rel_values & ASSET_RELS) else "ignore"
                new = self._resolve(value, kind)
            elif lname in LAZY_ATTRS:
                new = self._resolve(value, "guess")

            if new is not None and new != value:
                raw = _replace_attr_value(raw, name, value, new)
        if self.origin_fn and any(n.lower().startswith(("data-", "on")) for n, _ in attrs):
            raw = self.origin_fn(raw)         # JSON y JS metidos en atributos
        self.out.append(raw)

    def _rewrite_srcset(self, value: str, kind: str = "asset") -> Optional[str]:
        items = parse_srcset(value)
        if not items:
            return None
        changed = False
        rebuilt = []
        for url, descriptor in items:
            new = self._resolve(url, kind)
            if new is not None and new != url:
                changed = True
                url = new
            rebuilt.append((url + " " + descriptor).strip())
        return ", ".join(rebuilt) if changed else None

    def _rewrite_refresh(self, value: str) -> Optional[str]:
        match = META_REFRESH_RE.match(value)
        if not match:
            return None
        new = self._resolve(match.group(3), "page")
        if new is None:
            return None
        return "%s%s" % (match.group(1), new)

    # -- handlers de HTMLParser ----------------------------------------------
    def handle_starttag(self, tag, attrs):
        low = tag.lower()
        if low == "style":
            self._in_style = True
        elif low == "script":
            self._in_script = not any(n.lower() == "src" for n, _ in attrs)
        self._emit_tag(tag, attrs, self.get_starttag_text() or "<%s>" % tag)

    def handle_startendtag(self, tag, attrs):
        self._emit_tag(tag, attrs, self.get_starttag_text() or "<%s/>" % tag)

    def handle_endtag(self, tag):
        low = tag.lower()
        if low == "style":
            self._in_style = False
        elif low == "script":
            self._in_script = False
        self.out.append("</%s>" % tag)

    def handle_data(self, data):
        if self._in_style and data.strip():
            self.out.append(rewrite_css(data, self._css_resolver))
            return
        if self._in_script and data.strip():
            self.inline_scripts.append(data)
            if self.origin_fn:
                data = self.origin_fn(data)
        self.out.append(data)

    def handle_entityref(self, name):
        self.out.append("&%s;" % name)

    def handle_charref(self, name):
        self.out.append("&#%s;" % name)

    def handle_comment(self, data):
        self.out.append("<!--%s-->" % data)

    def handle_decl(self, decl):
        self.out.append("<!%s>" % decl)

    def unknown_decl(self, data):
        self.out.append("<![%s]>" % data)

    def handle_pi(self, data):
        self.out.append("<?%s>" % data)


def harvest_links(html_text: str, base_url: str,
                  deep: bool = True) -> List[Tuple[str, str]]:
    """
    Fase 1: devuelve [(url_absoluta, tipo)] de un documento HTML.
    Con deep=True tambien mira dentro de los <script> embebidos.
    """
    found: List[Tuple[str, str]] = []
    seen: Set[Tuple[str, str]] = set()

    def remember(url: str, kind: str) -> None:
        key = (normalize_url(url), kind)
        if key not in seen:
            seen.add(key)
            found.append((url, kind))
        return None

    parser = HtmlTransformer(base_url, remember, drop_base=False)
    try:
        parser.feed(html_text)
        parser.close()
    except Exception:
        pass

    if deep and parser.inline_scripts:
        for script in parser.inline_scripts:
            for candidate in collect_js_urls(script, limit=60):
                try:
                    remember(urljoin(base_url, candidate), "guess")
                except ValueError:
                    continue
    return found


STAMP_TEMPLATE = ("\n<!-- Clonado con %s v%s el {when} desde {src} "
                  "- copia offline generada automaticamente -->\n" % (APP_NAME, APP_VERSION))
STAMP_MARK = "Clonado con %s v" % APP_NAME

# Senales de que el servidor devolvio una pantalla anti-bots en vez de la pagina.
CHALLENGE_MARKERS = (
    "cf-browser-verification", "cf_chl_opt", "<title>just a moment",
    "checking your browser before", "ddos protection by", "px-captcha",
    "<title>attention required! | cloudflare", "verifying you are human",
)


def looks_like_challenge(text: str) -> bool:
    head = text[:4000].lower()
    return any(marker in head for marker in CHALLENGE_MARKERS)


SITEMAP_LOC_RE = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>", re.I)
ROBOTS_SITEMAP_RE = re.compile(r"(?im)^\s*sitemap:\s*(\S+)\s*$")

# Referencias locales dentro del HTML ya reescrito (para auditar el resultado).
LOCAL_REF_RE = re.compile(
    r"""(?is)(?:src|href)\s*=\s*["'](?!https?:|//|data:|mailto:|tel:|javascript:|#)"""
    r"""([^"'>\s]+)""")


def rewrite_html(html_text: str, base_url: str, resolver, stamp: bool = True,
                 origin_fn=None) -> str:
    """Fase 3: devuelve el HTML con todos los enlaces apuntando al clon local."""
    parser = HtmlTransformer(base_url, resolver, drop_base=True, origin_fn=origin_fn)
    try:
        parser.feed(html_text)
        parser.close()
    except Exception:
        return html_text
    output = parser.result()
    if stamp and STAMP_MARK not in output:     # no duplicar en la 2a pasada
        output += STAMP_TEMPLATE.format(when=datetime.now().strftime("%Y-%m-%d %H:%M"),
                                        src=base_url)
    return output


# Pagina local que reemplaza a cualquier enlace del sitio que no se pudo clonar.
FALLBACK_REL = "_webcloner/no-disponible.html"
FALLBACK_HTML = """<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Pagina no incluida en el clon</title>
<style>
  :root{color-scheme:dark}
  *{box-sizing:border-box}
  body{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px;
       background:#0d1117;color:#e6edf3;
       font:15px/1.6 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
  .card{max-width:560px;width:100%;background:#161b22;border:1px solid #30363d;
        border-radius:14px;padding:32px;box-shadow:0 12px 40px rgba(0,0,0,.45)}
  .ico{font-size:40px;line-height:1}
  h1{margin:14px 0 8px;font-size:20px;letter-spacing:-.2px}
  p{margin:0 0 14px;color:#9da7b3}
  code{display:block;word-break:break-all;background:#0d1117;border:1px solid #30363d;
       border-radius:8px;padding:10px 12px;color:#79c0ff;font-size:13px;margin-bottom:18px}
  .row{display:flex;gap:10px;flex-wrap:wrap}
  a.btn{display:inline-block;padding:10px 16px;border-radius:8px;text-decoration:none;
        font-weight:600;font-size:14px;border:1px solid #30363d;color:#e6edf3}
  a.primary{background:#1f6feb;border-color:#1f6feb;color:#fff}
  small{display:block;margin-top:18px;color:#6e7681}
</style></head>
<body><div class="card">
  <div class="ico">&#128279;</div>
  <h1>Esta pagina no forma parte del clon</h1>
  <p>El enlace que tocaste apunta a una seccion que no se descargo (quedo fuera de
     la profundidad o del limite de paginas configurado).</p>
  <code id="u">-</code>
  <div class="row">
    <a class="btn primary" id="online" href="#" rel="noreferrer">Abrir la original</a>
    <a class="btn" href="#" onclick="history.back();return false">Volver</a>
    <a class="btn" id="home" href="../index.html">Inicio del clon</a>
  </div>
  <small>Para incluirla, volve a clonar con mas profundidad (-d) o mas paginas (-p).</small>
</div>
<script>
  var raw = new URLSearchParams(location.search).get("u") || "";
  if (raw) {
    document.getElementById("u").textContent = raw;
    document.getElementById("online").href = raw;
  } else {
    document.getElementById("online").style.display = "none";
  }
</script></body></html>
"""


# Lanzador autonomo que se copia dentro del clon: sirve la carpeta en las
# mismas rutas que el sitio original y abre el navegador. No necesita nada mas.
LAUNCHER_PY = '''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Abre este clon sirviendolo en las mismas rutas que el sitio original."""
import json
import os
import sys
import threading
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, unquote, urlsplit

BASE = os.path.dirname(os.path.abspath(__file__))
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
RUTAS = {}


def cargar():
    try:
        with open(os.path.join(BASE, "webcloner-report.json"), encoding="utf-8") as f:
            datos = json.load(f)
    except Exception:
        return "index.html"
    for item in datos.get("archivos", []):
        local, url = item.get("local"), item.get("url")
        if not local or not url:
            continue
        partes = urlsplit(url)
        ruta = partes.path or "/"
        if partes.query:
            RUTAS.setdefault(ruta + "?" + partes.query, local)
        RUTAS.setdefault(ruta, local)
        RUTAS.setdefault(ruta.rstrip("/") or "/", local)
        if not ruta.endswith("/"):
            RUTAS.setdefault(ruta + "/", local)
    return datos.get("entrada_local", "index.html")


ENTRADA = cargar()


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=BASE, **k)

    def log_message(self, *a):
        pass

    def _hay(self, rel):
        ruta = unquote(rel).lstrip("/").replace("/", os.sep)
        return os.path.isfile(os.path.join(BASE, ruta))

    def _resolver(self, crudo):
        crudo = crudo.split("#")[0]
        ruta, _, query = crudo.partition("?")
        for clave in (ruta + ("?" + query if query else ""), ruta):
            if clave in RUTAS:
                return "/" + quote(RUTAS[clave])
        if self._hay(ruta):
            return crudo
        limpia = ruta.rstrip("/")
        for cand in (limpia + ".html", limpia + "/index.html", ruta + "index.html"):
            if self._hay(cand):
                return quote(cand)
        return crudo

    def do_GET(self):
        self.path = self._resolver(self.path)
        super().do_GET()

    def do_HEAD(self):
        self.path = self._resolver(self.path)
        super().do_HEAD()


servidor = None
for intento in range(20):
    try:
        servidor = ThreadingHTTPServer(("127.0.0.1", PORT + intento), Handler)
        PORT += intento
        break
    except OSError:
        servidor = None
if servidor is None:
    print("No hay puertos libres.")
    sys.exit(1)

destino = "http://127.0.0.1:" + str(PORT) + "/"
print("")
print("  Clon servido en " + destino)
print("  Entrada: " + ENTRADA)
print("  Cortar con Ctrl + C")
print("")
threading.Timer(0.6, lambda: webbrowser.open(destino + quote(ENTRADA))).start()
try:
    servidor.serve_forever()
except KeyboardInterrupt:
    print("")
    print("  Servidor detenido.")
'''

ENTRY_REDIRECT = """<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">
<meta http-equiv="refresh" content="0; url=__ENTRY__">
<title>Abriendo el clon</title></head>
<body style="font:15px system-ui,sans-serif;padding:40px;background:#0d1117;color:#e6edf3">
Abriendo la portada del clon...
<a style="color:#58a6ff" href="__ENTRY__">__ENTRY__</a>
</body></html>"""

LAUNCHER_BAT = """@echo off
title Clon web - WebCloner
cd /d "%~dp0"
python "abrir_clon.py" %1
if errorlevel 1 pause
"""


# ==============================================================================
#  SECCION 6b · ORIGEN PROPIO Y MEDICION DE FIDELIDAD
# ==============================================================================

def origin_variants(host: str) -> List[str]:
    """
    Todas las formas en que un sitio se nombra a si mismo dentro de su codigo.
    Hay que cubrirlas todas: el JS de WordPress, Elementor, Next, etc. lleva el
    dominio escrito a mano y, si queda, el clon termina saltando al sitio real.
    """
    bare = strip_www(host)
    hosts = {host, bare, "www." + bare}
    out: List[str] = []
    for name in hosts:
        out.append("https://" + name)
        out.append("http://" + name)
        out.append("//" + name)
    return sorted(set(out), key=len, reverse=True)


def origin_pattern(host: str) -> re.Pattern:
    """https://host, //host y su forma escapada, sin tocar host.otrodominio.com."""
    return re.compile(r"(?<![\w\\])(?:https?:)?(?:\\?/){2}(?:www\.)?%s(?![\w.\-:@%%])"
                      % re.escape(strip_www(host)), re.I)


def rewrite_origin_text(text: str, pattern: re.Pattern,
                        prefix: str = "", need_path: bool = False) -> Tuple[str, int]:
    """
    Convierte las URLs absolutas del propio sitio en rutas dentro del clon:

        https://misitio.com/vehiculos   ->   ../vehiculos     (modo file)
        https://misitio.com/vehiculos   ->   /vehiculos       (modo server)

    Con need_path (JavaScript) el dominio suelto se deja: vaciarlo rompe
    cosas como new URL(ruta, "https://misitio.com").
    """
    hits = 0

    def replace(match: re.Match) -> str:
        nonlocal hits
        rest = text[match.end():match.end() + 2]
        if need_path and not (rest.startswith("/") or rest == "\\/"):
            return match.group(0)
        hits += 1
        return prefix.replace("/", "\\/") if "\\" in match.group(0) else prefix

    return pattern.sub(replace, text), hits


def root_prefix(rel: str) -> str:
    """Camino relativo desde un archivo del clon hasta la raiz ('.', '..', ...)."""
    depth = rel.replace("\\", "/").count("/")
    return "." if depth == 0 else "/".join([".."] * depth)


# -- medicion de parecido entre el clon y la pagina real -----------------------
_SCRIPT_STYLE_RE = re.compile(r"(?is)<(script|style)\b[^>]*>.*?</\1\s*>")
_COMMENT_RE = re.compile(r"(?s)<!--.*?-->")
_TAGS_RE = re.compile(r"(?s)<[^>]+>")
_TAGNAME_RE = re.compile(r"<([a-zA-Z][\w:-]*)")
_WS_RE = re.compile(r"\s+")
_HINT_RE = re.compile(r"(?is)<script[^>]*data-wc-(?:hint|replay).*?</script>")

SVG_REF_RE = re.compile(r"""(?i)(\s(?:xlink:)?href\s*=\s*)(["'])([^"'#][^"']*)\2""")
API_CALL_RE = re.compile(r"""(?:\bfetch|\baxios(?:\.get)?|\.getJSON|\$\.get)\(\s*(["'`])([^"'`\s$]+)\1""")
API_PATH_RE = re.compile(r"(?i)/api/|/wp-json/|/data/|\.json(?:\?|$)")
SOURCEMAP_RE = re.compile(r"(?m)[#@]\s*sourceMappingURL=(\S+?)(?:\s*\*/)?\s*$")


def strip_wc_extras(html_text: str) -> str:
    """Saca lo que agrega el clonador, para comparar de igual a igual."""
    html_text = _HINT_RE.sub("", html_text)
    return html_text.replace(STAMP_MARK, "")


def visible_text(html_text: str, limit: int = 15000) -> str:
    """Texto que realmente ve una persona: sin scripts, estilos ni etiquetas."""
    text = _SCRIPT_STYLE_RE.sub(" ", html_text)
    text = _COMMENT_RE.sub(" ", text)
    text = _TAGS_RE.sub(" ", text)
    text = html_mod.unescape(text)
    return _WS_RE.sub(" ", text).strip().lower()[:limit]


def tag_profile(html_text: str, limit: int = 3000) -> List[str]:
    """Esqueleto del documento: la secuencia de etiquetas."""
    return [t.lower() for t in _TAGNAME_RE.findall(html_text)[:limit]]


def page_similarity(local_html: str, live_html: str) -> float:
    """
    Cuanto se parece la pagina clonada a la real, de 0 a 1.
    65% del peso al texto visible y 35% a la estructura de etiquetas: la
    reescritura de enlaces no afecta a ninguno de los dos, asi que un valor
    bajo significa que falta contenido de verdad.
    """
    local_html = strip_wc_extras(local_html)
    text_a, text_b = visible_text(local_html), visible_text(live_html)
    if not text_a and not text_b:
        return 1.0
    text_ratio = difflib.SequenceMatcher(None, text_a, text_b).ratio()
    tags_a, tags_b = tag_profile(local_html), tag_profile(live_html)
    tag_ratio = difflib.SequenceMatcher(None, tags_a, tags_b).ratio() \
        if (tags_a or tags_b) else 0.0
    return round(0.65 * text_ratio + 0.35 * tag_ratio, 4)


# Aviso que se inyecta al final del HTML: solo se ve si abriste el clon a doble
# clic (protocolo file://), que es cuando las rutas absolutas no funcionan.
HINT_SCRIPT = """
<script data-wc-hint>
(function(){
  if (location.protocol !== "file:") return;
  var b = document.createElement("div");
  b.style.cssText = "position:fixed;left:0;right:0;bottom:0;z-index:2147483647;"
    + "background:#1f6feb;color:#fff;padding:12px 16px;font:14px/1.5 system-ui,"
    + "sans-serif;text-align:center;box-shadow:0 -4px 18px rgba(0,0,0,.35)";
  b.innerHTML = "Este clon necesita el servidor local para navegar entre "
    + "paginas. Cerra esto y abri <b>ABRIR-CLON.bat</b> en la carpeta del clon.";
  var x = document.createElement("span");
  x.textContent = "  \\u2715";
  x.style.cssText = "cursor:pointer;font-weight:700;margin-left:10px";
  x.onclick = function(){ b.remove(); };
  b.appendChild(x);
  (document.body || document.documentElement).appendChild(b);
})();
</script>
"""


# Arreglo que se inyecta en modo "file": cuando el clon se abre a doble clic
# (protocolo file://), cualquier ruta que empiece por "/" apuntaria al disco
# entero en vez de a la carpeta del clon, y la web se ve sin estilos ni fotos.
# Esto las corrige en el momento, incluso las que agrega el JS despues.
FILE_FIX_SCRIPT = r"""
<script data-wc-hint>
(function () {
  if (location.protocol !== "file:") return;
  var ROOT = "__ROOT__";
  var ATTRS = ["src", "href", "poster", "action", "data-src", "data-srcset",
               "srcset", "data-bg", "data-background"];
  function fixOne(v) {
    if (!v || v.charAt(0) !== "/" || v.charAt(1) === "/") return v;
    return ROOT + v;
  }
  function fixSet(v) {
    // solo toca las rutas que empiezan por "/": una URL puede llevar comas dentro
    return v.replace(/(^|,\s+|\s[\d.]+[wx],)\s*\/(?!\/)/g, "$1" + ROOT + "/");
  }
  function fixEl(el) {
    if (!el || el.nodeType !== 1 || !el.getAttribute) return;
    for (var i = 0; i < ATTRS.length; i++) {
      var a = ATTRS[i], v = el.getAttribute(a);
      if (!v) continue;
      var nv = (a === "srcset" || a === "data-srcset") ? fixSet(v) : fixOne(v);
      if (nv !== v) el.setAttribute(a, nv);
    }
    var st = el.getAttribute("style");
    if (st && st.indexOf("url(") !== -1) {
      var ns = st.replace(/url\((['"]?)\/(?!\/)/g, "url($1" + ROOT + "/");
      if (ns !== st) el.setAttribute("style", ns);
    }
  }
  function sweep(node) {
    fixEl(node);
    if (!node.querySelectorAll) return;
    var all = node.querySelectorAll("*");
    for (var i = 0; i < all.length; i++) fixEl(all[i]);
  }
  sweep(document.documentElement);
  document.addEventListener("DOMContentLoaded", function () {
    sweep(document.documentElement);
  });
  if (window.MutationObserver) {
    new MutationObserver(function (muts) {
      for (var i = 0; i < muts.length; i++) {
        var m = muts[i];
        if (m.type === "attributes") fixEl(m.target);
        var added = m.addedNodes || [];
        for (var j = 0; j < added.length; j++) sweep(added[j]);
      }
    }).observe(document.documentElement, {
      childList: true, subtree: true, attributes: true, attributeFilter: ATTRS
    });
  }
})();
</script>
"""


def inject_script(html_text: str, script: str) -> str:
    """Mete un script justo antes de cerrar el body (una sola vez)."""
    if "data-wc-hint" in html_text:
        return html_text
    cut = html_text.lower().rfind("</body>")
    if cut == -1:
        return html_text + script
    return html_text[:cut] + script + html_text[cut:]


# ==============================================================================
#  SECCION 8 · ESTADISTICAS Y REGISTRO
# ==============================================================================

@dataclass
class Record:
    """Una entrada del manifiesto: que se pidio y como termino."""
    url: str
    kind: str
    status: int = 0
    size: int = 0
    content_type: str = ""
    local: str = ""
    error: str = ""
    elapsed: float = 0.0
    rendered: bool = False


class Stats:
    """Contadores compartidos entre hilos."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.pages = 0
        self.assets = 0
        self.failed = 0
        self.skipped = 0
        self.misses = 0          # candidatas de JS que no existian (normal)
        self.rendered = 0
        self.bytes = 0
        self.relinked = 0
        self.fallbacks = 0
        self.online = 0
        self.origin_fixed = 0
        self.leftover = 0
        self.started = time.monotonic()

    def add(self, **kwargs) -> None:
        with self.lock:
            for key, value in kwargs.items():
                setattr(self, key, getattr(self, key) + value)

    @property
    def done(self) -> int:
        return self.pages + self.assets + self.failed + self.misses

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.started

    @property
    def speed(self) -> float:
        return self.bytes / max(self.elapsed, 0.001)


# ==============================================================================
#  SECCION 9 · MOTOR DE CLONADO
# ==============================================================================

class Cloner:
    """
    Orquesta el clonado completo en cuatro fases:

      1 RASTREO    descarga paginas y recursos en paralelo. Con --render cada
                   pagina se abre en Chromium, se ejecuta su JavaScript y se
                   hace scroll para disparar animaciones y lazy-load; todo lo
                   que el navegador pide por red queda capturado.
      2 COMPLETADO busca enlaces internos que quedaron colgando (por limite de
                   profundidad o de paginas) y los descarga tambien.
      3 ENLAZADO   reescribe cada HTML/CSS para que apunte al clon local. Lo
                   que igual no exista se manda a una pagina local de aviso, de
                   modo que ningun boton termine en un 404 del sitio original.
      4 CONTROL    verifica que no queden enlaces sueltos al dominio original.
    """

    def __init__(self, cfg: Config, ui: UI) -> None:
        self.cfg = cfg
        self.ui = ui
        self.start_url = normalize_url(cfg.url)
        self.root_host = host_of(self.start_url)
        self.mapper = PathMapper(cfg.output, self.root_host)
        self.fetcher = Fetcher(cfg, ui)
        self.robots = RobotsPolicy(cfg.robots, cfg.user_agent, cfg.timeout, ui)
        self.stats = Stats()
        self.engine: Optional[BrowserEngine] = None

        self.queue: "queue.Queue[Tuple[str, int, str]]" = queue.Queue()
        self.page_queue: "queue.Queue[Tuple[str, int, str]]" = queue.Queue()
        self.seen: Set[str] = set()
        self.deferred: Set[str] = set()          # internas postergadas por limites
        self.seen_lock = threading.Lock()
        self.records: List[Record] = []
        self.rec_lock = threading.Lock()
        self.documents: List[Tuple[str, str, str]] = []      # (rel, url, tipo)
        self.doc_lock = threading.Lock()

        self.include = cfg.compiled(cfg.include)
        self.exclude = cfg.compiled(cfg.exclude)
        self.stop = threading.Event()
        self.finished = threading.Event()
        self.pages_queued = 0
        self.page_limit = cfg.max_pages
        self.entry_local = "index.html"
        self.phase = ""
        self.interrupted = False

        parts = urlsplit(self.start_url)
        self.origin = "%s://%s" % (parts.scheme, parts.netloc)
        self.origin_re = origin_pattern(self.root_host)
        self.recorder = Recorder(lambda u: strip_www(host_of(u)) == strip_www(self.root_host))
        self.doc_seen: Set[str] = set()
        self.rewritten: Set[str] = set()
        self.query_variants: Dict[str, int] = {}
        self.has_modules = False
        self.server_pages: Set[str] = set()      # guardadas con el HTML del servidor
        self.unstable_pages = 0
        self.state: Dict[str, dict] = {}
        self.cache: Dict[str, dict] = self._load_state() if (cfg.update or cfg.resume) else {}
        self.fetcher.referer = self.origin + "/"
        self.fidelity: Dict[str, float] = {}
        self.attempted_failed: Set[str] = set()   # se pidio de verdad y fallo
        self.unreachable: Set[str] = set()        # quedo fuera por limites
        self.audit_missing: Set[str] = set()      # referencias que no estan
        self.rejected: Dict[str, str] = {}        # url interna -> motivo del descarte
        self.soft404: str = ""                    # texto del 404 blando, si lo hay
        self.rescued = 0
        self.broken_refs = 0
        self.recovered_refs = 0
        self.challenge = False

    # ---- navegador ----------------------------------------------------------
    @property
    def rendering(self) -> bool:
        return self.engine is not None and self.engine.ready

    def ensure_engine(self) -> bool:
        """Levanta Chromium si hace falta (y si el modo render esta activo)."""
        if not self.cfg.render:
            return False
        if self.rendering:
            return True
        self.ui.step("Iniciando navegador headless...", "Chromium")
        self.engine = BrowserEngine(self.cfg, self.ui)
        if self.engine.start():
            self.ui.ok("Navegador listo.",
                       "se ejecutara el JS y se hara scroll en cada pagina")
            return True
        self.engine = None
        self.cfg.render = False
        self.ui.warn("Sigo en modo estatico.",
                     "el contenido generado por JavaScript puede faltar")
        return False

    def close_engine(self) -> None:
        if self.engine is not None:
            self.engine.stop()
            self.engine = None

    # ---- originales y estado ------------------------------------------------
    STATE_REL = "_webcloner/estado.json"

    def _original_path(self, rel: str) -> str:
        digest = hashlib.sha1(rel.encode("utf-8", "replace")).hexdigest()[:20]
        return os.path.join(self.cfg.output, "_webcloner", "originales", digest)

    def _register_doc(self, rel: str, url: str, doctype: str, text: str) -> None:
        """
        Guarda el texto sin reescribir. El enlazado parte siempre de esta copia,
        asi puede repetirse sin ir deformando los enlaces.
        """
        path = self._original_path(rel)
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as handle:
                handle.write(text.encode("utf-8", "replace"))
        except OSError:
            return
        with self.doc_lock:
            self.rewritten.discard(rel)
            if rel not in self.doc_seen:
                self.doc_seen.add(rel)
                self.documents.append((rel, url, doctype))

    def _load_state(self) -> Dict[str, dict]:
        try:
            with open(os.path.join(self.cfg.output, self.STATE_REL), encoding="utf-8") as handle:
                return json.load(handle)
        except (OSError, ValueError):
            return {}

    def save_state(self) -> None:
        merged = dict(self.cache)
        merged.update(self.state)
        self._save(self.STATE_REL, json.dumps(merged).encode("utf-8"))

    def _remember_state(self, url: str, rel: str, response: "Response") -> None:
        self.state[url] = {"rel": rel, "type": response.content_type,
                           "etag": response.headers.get("etag", ""),
                           "modified": response.headers.get("last-modified", "")}

    def _fetch_cached(self, url: str) -> "Response":
        """Con --resume reutiliza lo bajado; con --update solo pide lo que cambio."""
        entry = self.cache.get(url)
        body = None
        if entry:
            rel = entry.get("rel", "")
            for path in (self._original_path(rel), self.mapper.absolute(rel)):
                try:
                    with open(path, "rb") as handle:
                        body = handle.read()
                    break
                except OSError:
                    continue
        if body is None:
            return self.fetcher.get(url)
        cached = Response(url=url, status=200, content=body, content_type=entry.get("type", ""),
                          headers={"etag": entry.get("etag", ""),
                                   "last-modified": entry.get("modified", "")})
        if self.cfg.resume:
            return cached
        conditions = {}
        if entry.get("etag"):
            conditions["If-None-Match"] = entry["etag"]
        if entry.get("modified"):
            conditions["If-Modified-Since"] = entry["modified"]
        response = self.fetcher.get(url, extra=conditions or None)
        return cached if response.status == 304 else response

    def _trap(self, url: str, kind: str) -> str:
        """Acciones peligrosas y rutas infinitas (calendarios, filtros, bucles)."""
        parts = urlsplit(url)
        if not self.cfg.allow_actions and url != self.start_url and \
                DANGEROUS_RE.search(parts.path + ("?" + parts.query if parts.query else "")):
            return "accion peligrosa"
        segments = [s for s in parts.path.split("/") if s]
        if len(segments) > 6 and max(segments.count(s) for s in set(segments)) >= 4:
            return "trampa: ruta que se repite"
        if kind == "page" and parts.query:
            key = parts.netloc + parts.path
            self.query_variants[key] = self.query_variants.get(key, 0) + 1
            if self.query_variants[key] > self.cfg.max_query_variants:
                return "trampa: demasiados parametros"
        return ""

    def _discover_api(self, code: str, depth: int) -> None:
        """Llamadas fetch/axios con la direccion escrita: se guardan para usarlas sin red."""
        if not self.cfg.replay:
            return
        for match in API_CALL_RE.finditer(code):
            try:
                url = urljoin(self.origin + "/", match.group(2))
            except ValueError:
                continue
            if API_PATH_RE.search(url) and in_scope(url, self.root_host, self.cfg.subdomains):
                self.enqueue(url, depth, "api")

    def _source_map(self, url: str, code: str) -> None:
        match = SOURCEMAP_RE.search(code[-2000:])
        reference = match.group(1) if match else url.split("?")[0] + ".map"
        try:
            if reference.startswith("data:"):
                import base64
                blob = base64.b64decode(reference.split(",", 1)[1])
            else:
                blob = self.fetcher.get(urljoin(url, reference)).content
        except Exception:
            return
        export.write_sources(self.cfg.output, blob, sanitize_segment)

    # ---- cola ---------------------------------------------------------------
    def _admit(self, url: str, kind: str) -> Tuple[bool, str]:
        """Aplica todos los filtros. Devuelve (admitida, motivo_del_rechazo)."""
        if not is_http_url(url):
            return False, "esquema no soportado"
        if kind in ("asset", "guess", "api") and not self.cfg.assets:
            return False, "assets desactivados"
        inside = in_scope(url, self.root_host, self.cfg.subdomains)
        if kind in ("page", "probe") and not inside:
            return False, "fuera del dominio"
        if kind in ("asset", "guess", "api") and not inside and not self.cfg.external_assets:
            return False, "recurso externo"
        if self.exclude and any(p.search(url) for p in self.exclude):
            return False, "excluida por patron"
        if self.include and kind in ("page", "probe") and                 not any(p.search(url) for p in self.include):
            return False, "no coincide con --include"
        if kind in ("page", "probe") and self.pages_queued >= self.page_limit:
            return False, "limite de paginas"
        if not self.robots.allowed(url):
            return False, "bloqueada por robots.txt"
        trap = self._trap(url, kind)
        if trap:
            return False, trap
        return True, ""

    def enqueue(self, url: str, depth: int, kind: str) -> None:
        if self.stop.is_set() or kind == "ignore":
            return
        key = normalize_url(url)
        if not key:
            return
        with self.seen_lock:
            if key in self.seen:
                return
            ok, reason = self._admit(key, kind)
            if not ok:
                if reason == "limite de paginas":
                    self.deferred.add(key)       # se reintenta en la fase 2
                else:
                    self.seen.add(key)
                    self.stats.add(skipped=1)
                    if reason != "fuera del dominio" and len(self.rejected) < 20000:
                        self.rejected[key] = reason     # para la fase de rescate
                    self.ui.trace("skip", reason, shorten(key))
                return
            self.seen.add(key)
            self.deferred.discard(key)
            self.rejected.pop(key, None)
            if kind in ("page", "probe"):
                self.pages_queued += 1
        if kind in ("page", "probe") and self.rendering:
            self.page_queue.put((key, depth, kind))
        else:
            self.queue.put((key, depth, kind))

    # ---- guardado -----------------------------------------------------------
    def _save(self, rel: str, data: bytes) -> bool:
        path = self.mapper.absolute(rel)
        directory = os.path.dirname(path)
        try:
            if directory:
                os.makedirs(directory, exist_ok=True)
            with open(path, "wb") as handle:
                handle.write(data)
            return True
        except OSError as exc:
            self.ui.trace("error", "no se pudo escribir %s" % rel, str(exc)[:60])
            return False

    def _remember(self, **kwargs) -> None:
        with self.rec_lock:
            self.records.append(Record(**kwargs))

    # ---- tratamiento de un HTML --------------------------------------------
    def _handle_html(self, rel: str, final_url: str, text: str, depth: int) -> None:
        """Registra el documento y encola todo lo que referencia."""
        self._register_doc(rel, final_url, "html", force_utf8_meta(text))
        if re.search(r"""(?i)<script\b[^>]*type\s*=\s*["']?module""", text):
            self.has_modules = True
        if self.cfg.replay:
            for inline in re.findall(r"(?is)<script\b(?![^>]*\ssrc=)[^>]*>(.*?)</script>", text):
                self._discover_api(inline, depth)
        if final_url == self.start_url or normalize_url(final_url) == self.start_url:
            self.entry_local = rel

        if not self.challenge and looks_like_challenge(text):
            self.challenge = True
            self.ui.warn("El sitio respondio con una pantalla anti-bots.",
                         "el contenido clonado puede no ser el real")
            self.ui.info("Proba con:", "--render  (navegador real) o --cookie "
                                       "\"<tus cookies del navegador>\"")

        for link, kind in harvest_links(text, final_url, deep=self.cfg.deep_assets):
            if kind == "page":
                if depth < self.cfg.depth:
                    self.enqueue(link, depth + 1, "page")
                else:
                    key = normalize_url(link)
                    if key and key not in self.seen and \
                            in_scope(key, self.root_host, self.cfg.subdomains):
                        self.deferred.add(key)
            elif kind in ("asset", "guess"):
                self.enqueue(link, depth, kind)

    def _handle_text_asset(self, rel: str, url: str, text: str, mime: str,
                           depth: int) -> None:
        """CSS, SVG y JS: registra para reescritura y encola lo que referencian."""
        path = urlsplit(url).path.lower()
        references: List[Tuple[str, str]] = []
        if mime in CSS_MIMES or path.endswith(".css"):
            self._register_doc(rel, url, "css", text)
            references = [(r, "asset") for r in collect_css_urls(text)]
        elif mime == "image/svg+xml":
            self._register_doc(rel, url, "svg", text)
            references = [(m.group(3), "asset") for m in SVG_REF_RE.finditer(text)]
            references += [(r, "asset") for r in collect_css_urls(text)]
        elif "javascript" in mime or mime.endswith("/js") or "json" in mime \
                or path.endswith((".js", ".mjs")):
            # El JS lleva el dominio escrito a mano: hay que registrarlo para
            # que la fase de origen lo convierta en rutas del clon.
            self._register_doc(rel, url, "text", text)
            if self.cfg.deep_assets:
                for reference in collect_js_urls(text, limit=self.cfg.js_limit):
                    references.append((reference, "guess"))
                    if "json" not in mime and not reference.startswith((".", "/", "http")):
                        # en el navegador se resuelve contra la pagina, no contra el JS
                        references.append((self.origin + "/" + reference, "guess"))
            if "json" not in mime:
                self._discover_api(text, depth)
                if self.cfg.sourcemaps:
                    self._source_map(url, text)
        for reference, kind in references:
            if reference.startswith("#"):
                continue
            try:
                self.enqueue(urljoin(url, reference.split("#")[0]), depth, kind)
            except ValueError:
                continue

    # ---- descarga estatica --------------------------------------------------
    def _process(self, url: str, depth: int, kind: str) -> None:
        try:
            response = self._fetch_cached(url)
        except Exception as exc:
            message = getattr(exc, "reason", None) or str(exc) or exc.__class__.__name__
            code = getattr(exc, "code", 0) or 0
            if kind in ("guess", "probe", "api"):     # candidata o sondeo: sin ruido
                self.stats.add(misses=1)
                self.ui.trace("skip", "candidata inexistente", shorten(url, 50))
                return
            self.attempted_failed.add(normalize_url(url))
            self.stats.add(failed=1)
            self._remember(url=url, kind=kind, status=code, error=str(message)[:180])
            self.ui.trace("error", shorten(url), str(message)[:60])
            return

        final_url = normalize_url(response.url) or url
        is_page = response.is_html and kind in ("page", "probe")

        if response.truncated:             # un archivo a medias no sirve: queda online
            self.rejected[url] = "demasiado grande"
            self.stats.add(skipped=1)
            self.ui.warn("archivo mas grande que --max-size, no se guarda", shorten(final_url, 40))
            return

        # Un sondeo que devuelve la misma pagina de "no encontrado" que cualquier
        # ruta inventada no es un hallazgo: se descarta para no llenar el clon.
        if kind == "probe" and is_page and self.soft404:
            if page_similarity(response.text(), self.soft404) > 0.92:
                self.stats.add(misses=1)
                self.ui.trace("skip", "sondeo = 404 blando", shorten(url, 46))
                return

        # Si es una pagina, se guarda como .html aunque la URL sea .php: asi se
        # abre bien a doble clic y el servidor la sirve con el tipo correcto.
        rel = self.mapper.assign(final_url,
                                 "text/html" if is_page else response.content_type)
        if final_url != url:
            self.mapper.alias(url, rel)

        data = response.content
        if is_page:
            data = force_utf8_meta(response.text()).encode("utf-8", "replace")
        self._save(rel, data)

        if is_page:
            self.server_pages.add(rel)
        self._remember_state(url, rel, response)
        if self.cfg.replay and not is_page and "json" in response.mime \
                and (kind == "api" or API_PATH_RE.search(final_url)) \
                and in_scope(url, self.root_host, self.cfg.subdomains):
            self.recorder.add("GET", url, b"", response.status, response.content_type,
                              response.content)

        self.stats.add(bytes=len(data))
        self.stats.add(pages=1) if is_page else self.stats.add(assets=1)
        self._remember(url=final_url, kind="page" if is_page else "asset",
                       status=response.status, size=len(data),
                       content_type=response.mime, local=rel, elapsed=response.elapsed)

        self.ui.trace("ok", "%s %s %s %s" % (
            self.ui.t("%-4s" % ("HTML" if is_page else
                                response.mime.split("/")[-1][:4].upper()), "magenta"),
            self.ui.t("%9s" % human_size(len(data)), "grey"), self.ui.g.arrow, rel))

        if is_page:
            self._handle_html(rel, final_url, response.text(), depth)
        elif self._is_text_asset(response.mime, final_url):
            self._handle_text_asset(rel, final_url, response.text(), response.mime, depth)

    @staticmethod
    def _is_text_asset(mime: str, url: str) -> bool:
        return (mime in CSS_MIMES or mime == "image/svg+xml" or "javascript" in mime
                or "json" in mime
                or urlsplit(url).path.lower().endswith((".css", ".js", ".mjs", ".json", ".svg")))

    # ---- descarga renderizada ----------------------------------------------
    def _process_rendered(self, url: str, depth: int, kind: str) -> None:
        assert self.engine is not None
        if self.cfg.resume and url in self.cache:
            self._process(url, depth, kind)
            return
        result = self.engine.render(url)
        if not result.ok or not result.html:
            if self.stop.is_set():                    # interrumpido: no seguir bajando
                return
            self.ui.trace("warn", "render fallido, voy en modo estatico",
                          shorten(url, 44))
            self._process(url, depth, kind)
            return

        final_url = normalize_url(result.final_url) or url
        rel = self.mapper.assign(final_url, "text/html")
        if final_url != url:
            self.mapper.alias(url, rel)

        keep_original = bool(self.cfg.original_html and result.original)
        freeze = self.cfg.freeze
        if result.unstable:
            self.unstable_pages += 1
            modules = re.search(r"""(?i)<script\b[^>]*type\s*=\s*["']?module""", result.original)
            if modules and self.cfg.link_mode == "file":
                freeze = True               # los modulos no arrancan con doble clic
            else:
                keep_original = True        # que su propio JS la construya una sola vez
        if keep_original:
            self.server_pages.add(rel)
        html_text = force_utf8_meta(result.original if keep_original else result.html)
        if freeze:
            html_text = freeze_scripts(html_text)
        data = html_text.encode("utf-8", "replace")
        self._save(rel, data)
        self.stats.add(pages=1, rendered=1, bytes=len(data))
        self._remember(url=final_url, kind="page", status=200, size=len(data),
                       content_type="text/html", local=rel, rendered=True)
        if result.error:
            self.ui.trace("warn", "render con avisos", result.error[:60])

        stem = rel.rsplit(".", 1)[0]
        if result.screenshot:
            self._save("_webcloner/capturas/%s.png" % stem, result.screenshot)
        if result.pdf:
            self._save("_webcloner/pdf/%s.pdf" % stem, result.pdf)
        if self.cfg.replay:
            for method, api_url, sent, status, ctype, body in result.api:
                self.recorder.add(method, api_url, sent, status, ctype, body)

        captured = 0
        for res_url, body, ctype in result.resources:
            if self._store_resource(res_url, body, ctype, depth):
                captured += 1
        self.ui.trace("ok", "%s %s %s %s" % (
            self.ui.t("PAGE", "magenta"),
            self.ui.t("%9s" % human_size(len(data)), "grey"), self.ui.g.arrow, rel),
            "+%d recursos capturados" % captured)

        self._handle_html(rel, final_url, html_text, depth)
        for partial in result.partial:        # video/audio visto a trozos: bajarlo entero
            self.enqueue(partial, depth, "asset")

    def _store_resource(self, url: str, body: bytes, ctype: str, depth: int) -> bool:
        """Guarda un recurso que ya trajo el navegador (sin volver a pedirlo)."""
        key = normalize_url(url)
        if not key:
            return False
        with self.seen_lock:
            if key in self.seen:
                return False
            ok, reason = self._admit(key, "asset")
            if not ok:
                self.seen.add(key)
                self.stats.add(skipped=1)
                return False
            self.seen.add(key)

        if len(body) > self.cfg.max_bytes:
            return False
        rel = self.mapper.assign(key, ctype)
        if not self._save(rel, body):
            return False
        self.stats.add(assets=1, bytes=len(body))
        mime = (ctype or "").split(";")[0].strip().lower()
        self._remember(url=key, kind="asset", status=200, size=len(body),
                       content_type=mime, local=rel, rendered=True)

        self.state[key] = {"rel": rel, "type": ctype, "etag": "", "modified": ""}
        if self._is_text_asset(mime, key):
            self._handle_text_asset(rel, key, body.decode("utf-8", "replace"), mime, depth)
        return True

    # ---- hilos --------------------------------------------------------------
    def _worker(self) -> None:
        while not self.stop.is_set():
            try:
                url, depth, kind = self.queue.get(timeout=0.25)
            except queue.Empty:
                if self.finished.is_set():
                    return
                continue
            try:
                if not self.stop.is_set():
                    self._process(url, depth, kind)
            except Exception as exc:
                self.stats.add(failed=1)
                self.ui.trace("error", "error interno", "%s: %s" % (type(exc).__name__, exc))
            finally:
                self.queue.task_done()

    def _render_worker(self) -> None:
        """Toma paginas de la cola y se las pide a los navegadores."""
        while not self.stop.is_set():
            try:
                url, depth, kind = self.page_queue.get(timeout=0.25)
            except queue.Empty:
                if self.finished.is_set():
                    return
                continue
            try:
                if not self.stop.is_set():
                    self._process_rendered(url, depth, kind)
            except Exception as exc:
                self.stats.add(failed=1)
                self.ui.trace("error", "error de render",
                              "%s: %s" % (type(exc).__name__, str(exc)[:60]))
            finally:
                self.page_queue.task_done()

    @staticmethod
    def _pending(q: "queue.Queue") -> int:
        return getattr(q, "unfinished_tasks", q.qsize())

    def _joiner(self) -> None:
        while not self.stop.is_set():
            self.page_queue.join()
            self.queue.join()
            if self._pending(self.page_queue) == 0 and self._pending(self.queue) == 0:
                break
        self.finished.set()

    def _render_status(self) -> None:
        stats, ui = self.stats, self.ui
        pending = self.queue.qsize() + self.page_queue.qsize()
        total = max(stats.done + pending, 1)
        line = " %s %s  %s %s  %s %s  %s %s  %s  %s" % (
            ui.t(ui.g.work, "cyan", "bold"),
            ui.bar(stats.done, total, 16),
            ui.t("pag", "grey"), ui.t(str(stats.pages), "white", "bold"),
            ui.t("rec", "grey"), ui.t(str(stats.assets), "white", "bold"),
            ui.t("cola", "grey"), ui.t(str(pending), "yellow", "bold"),
            ui.t(human_size(stats.bytes), "green"),
            ui.t("%s/s" % human_size(stats.speed), "grey"))
        if stats.failed:
            line += "  " + ui.t("%s %d" % (ui.g.fail, stats.failed), "red")
        ui.status(line)

    def _drain(self) -> None:
        """Arranca los hilos y espera a que las dos colas queden vacias."""
        if self.queue.empty() and self.page_queue.empty():
            return
        if not self.rendering:          # sin navegador, nadie vaciaria page_queue
            try:
                while True:
                    item = self.page_queue.get_nowait()
                    self.queue.put(item)
                    self.page_queue.task_done()
            except queue.Empty:
                pass
        self.finished.clear()
        workers = [threading.Thread(target=self._worker, daemon=True,
                                    name="wc-%02d" % i)
                   for i in range(max(1, self.cfg.threads))]
        if self.rendering:
            workers += [threading.Thread(target=self._render_worker, daemon=True,
                                         name="wc-render-%d" % i)
                        for i in range(self.engine.size)]
        for worker in workers:
            worker.start()
        threading.Thread(target=self._joiner, daemon=True).start()

        try:
            while not self.finished.is_set():
                self._render_status()
                time.sleep(0.12)
        except KeyboardInterrupt:
            self.interrupted = True
            self.stop.set()
            self.ui.clear()
            self.ui.warn("Interrumpido: guardo lo que ya se descargo...")
            for q in (self.page_queue, self.queue):
                try:
                    while True:
                        q.get_nowait()
                        q.task_done()
                except queue.Empty:
                    pass
            self.finished.set()
        for worker in workers:
            worker.join(timeout=3.0)
        self.ui.clear()

    # ---- FASE 1 -------------------------------------------------------------
    def crawl(self) -> None:
        self.ui.rule("FASE 1  %s  RASTREO Y DESCARGA" % self.ui.g.dot, "cyan")
        self.ensure_engine()
        self.enqueue(self.start_url, 0, "page")
        if self.cfg.resume:
            for url, entry in self.cache.items():
                if "html" in entry.get("type", ""):
                    self.enqueue(url, 0, "page")
        self.discover()
        if self.queue.empty() and self.page_queue.empty():
            self.ui.error("La URL inicial fue rechazada por los filtros o por robots.txt.")
            return
        self._drain()
        self.ui.ok("Descarga terminada",
                   "%d paginas (%d renderizadas) %s %d recursos %s %s" % (
                       self.stats.pages, self.stats.rendered, self.ui.g.dot,
                       self.stats.assets, self.ui.g.dot, human_size(self.stats.bytes)))

    # ---- FASE 2 -------------------------------------------------------------
    def _dangling(self) -> List[str]:
        """Enlaces internos referenciados que todavia no tienen archivo local."""
        pending: List[str] = []
        checked: Set[str] = set()

        def consider(raw: str) -> None:
            key = normalize_url(raw)
            if not key or key in checked:
                return
            checked.add(key)
            if key in self.seen or self.mapper.get(key):
                return
            if not in_scope(key, self.root_host, self.cfg.subdomains):
                return
            if self.exclude and any(p.search(key) for p in self.exclude):
                return
            if self._lookup(key):
                return
            pending.append(key)

        for raw in list(self.deferred):
            consider(raw)

        with self.doc_lock:
            docs = [d for d in self.documents if d[2] == "html"]
        for rel, url, _ in docs:
            try:
                with open(self.mapper.absolute(rel), "rb") as handle:
                    blob = handle.read()
            except OSError:
                continue
            try:
                text = blob.decode("utf-8")
            except UnicodeDecodeError:
                text = blob.decode("latin-1")
            for link, kind in harvest_links(text, url, deep=False):
                if kind == "page":
                    consider(link)
        return pending

    def complete(self) -> None:
        """
        Descarga todo enlace interno que haya quedado colgando, vuelta tras
        vuelta, hasta que no quede ninguno o se agote el presupuesto. Es lo que
        evita que despues aparezcan avisos de 'pagina no incluida'.
        """
        if not self.cfg.complete or self.stop.is_set():
            return
        self.ui.rule("FASE 2  %s  COMPLETADO DE ENLACES" % self.ui.g.dot, "blue")
        self.page_limit = self.cfg.max_pages + self.cfg.complete_extra
        total_new = 0
        for wave in range(1, self.cfg.complete_waves + 1):
            pending = self._dangling()
            if not pending:
                break
            room = max(self.page_limit - self.pages_queued, 0)
            if room <= 0:
                self.ui.warn("Presupuesto de paginas agotado",
                             "%d enlaces quedaran apuntando al sitio real" % len(pending))
                break
            batch = pending[:room]
            self.ui.info("Vuelta %d: %d enlaces internos sin descargar"
                         % (wave, len(pending)), "bajando %d" % len(batch))
            self.ensure_engine()
            for url in batch:
                self.enqueue(url, self.cfg.depth, "page")
            self._drain()
            total_new += len(batch)
            if self.stop.is_set():
                break

        remaining = [] if self.stop.is_set() else self._dangling()
        self.unreachable.update(remaining)
        if total_new:
            self.ui.ok("Completado", "%d paginas extra incorporadas al clon" % total_new)
        if remaining:
            self.ui.warn("%d enlaces internos quedaron fuera" % len(remaining),
                         "subi el limite con -p / -d para incluirlos")
        elif not total_new:
            self.ui.ok("Sin enlaces colgando", "todo lo referenciado ya estaba descargado")

    # ---- FASE 3 -------------------------------------------------------------
    def _lookup(self, url: str) -> Optional[str]:
        """Busca el archivo local de una URL probando variantes equivalentes."""
        for variant in url_variants(url):
            target = self.mapper.get(variant)
            if target:
                return target
        return None

    def _resolver_for(self, current_rel: str):
        """
        Politica de enlaces, en este orden:
          1. el archivo esta en el clon     -> enlace local (el caso normal)
          2. se pidio y el sitio dio error  -> pagina de aviso, porque tambien
             esta roto en el original y no quiero mandarte a un 404 real
          3. cualquier otro caso            -> queda apuntando al sitio, que
             al menos funciona si hay internet
        """
        strict = self.cfg.offline_strict
        server_mode = self.cfg.link_mode == "server"
        root = strip_www(self.root_host)

        def online(url: str) -> str:
            return url.replace("//", KEEP, 1) if self.cfg.rewrite_origin else url

        def resolve(url: str, kind: str = "asset") -> Optional[str]:
            if "/_webcloner/" in url:             # no reescribir mis propias paginas
                return None
            target = self._lookup(url)

            if server_mode:
                # El clon se sirve en las MISMAS rutas que el original, asi que
                # el enlace correcto es el que ya estaba escrito: no se toca.
                # Las URLs absolutas del propio dominio las pasa a ruta local la
                # fase de origen, que ademas alcanza al JS y a los JSON inline.
                if strip_www(host_of(url)) == root:
                    if target:
                        self.stats.add(relinked=1)
                    elif kind == "page":
                        self.stats.add(online=1)
                    return None
                if target:                        # CDN o subdominio ya bajado
                    self.stats.add(relinked=1)
                    return "/" + quote(target)
                return None if kind == "guess" else online(url)

            if target:
                self.stats.add(relinked=1)
                return relative_link(current_rel, target)
            if kind == "guess":
                return None                       # atributo raro: lo dejo como estaba
            if kind == "ignore":
                return online(url)                # formularios, canonical, ...
            if kind == "page" and strict and \
                    normalize_url(url) in self.attempted_failed:
                self.stats.add(fallbacks=1)       # roto en el sitio original
                return "%s?u=%s" % (relative_link(current_rel, FALLBACK_REL),
                                    quote(url, safe=""))
            if kind == "page" and in_scope(url, self.root_host, self.cfg.subdomains):
                self.stats.add(online=1)          # no entro en el presupuesto
            return online(url)
        return resolve

    def _write_fallback(self) -> None:
        self._save(FALLBACK_REL, FALLBACK_HTML.encode("utf-8"))

    def _write_launcher(self) -> None:
        """Deja el clon listo para abrirse solo, sin depender del clonador."""
        self._save("abrir_clon.py", LAUNCHER_PY.encode("utf-8"))
        self._save("ABRIR-CLON.bat", LAUNCHER_BAT.replace("\n", "\r\n").encode("utf-8"))
        # Si la portada no quedo como index.html (por ejemplo era index.php o
        # /es/), se deja un index.html en la raiz que lleva hasta ella, para que
        # el doble clic siempre caiga en la pagina correcta.
        if self.entry_local != "index.html" and \
                not os.path.isfile(self.mapper.absolute("index.html")):
            destino = quote(self.entry_local)
            self._save("index.html", (ENTRY_REDIRECT
                                      .replace("__ENTRY__", destino)
                                      .encode("utf-8")))

    def relink(self) -> None:
        with self.doc_lock:
            docs = list(self.documents)
        if not docs:
            return
        self.ui.rule("FASE 3  %s  REESCRITURA DE ENLACES" % self.ui.g.dot, "magenta")
        if self.cfg.offline_strict:
            self._write_fallback()
        self.recorder.write(self.cfg.output)
        # los contadores se recalculan: esta fase puede correr mas de una vez
        self.stats.relinked = self.stats.fallbacks = self.stats.online = 0
        total = len(docs)
        rewritten = 0
        origin_hits = 0
        for index, (rel, url, doctype) in enumerate(docs, 1):
            path = self.mapper.absolute(rel)
            try:
                with open(self._original_path(rel), "rb") as handle:
                    text = handle.read().decode("utf-8", "replace")
            except OSError:
                continue

            resolver = self._resolver_for(rel)
            # En modo file, cada documento necesita su propio camino a la raiz.
            # El JS se deja con rutas absolutas: ahi entra el arreglo inyectado,
            # porque un script puede ejecutarse desde paginas a distinta altura.
            prefix = ""
            if self.cfg.link_mode == "file" and doctype != "text":
                prefix = root_prefix(rel)
            hits = 0

            def origin_fn(chunk: str, need_path: bool = True) -> str:
                nonlocal hits
                if not self.cfg.rewrite_origin:
                    return chunk
                chunk, count = rewrite_origin_text(chunk, self.origin_re, prefix, need_path)
                hits += count
                return chunk

            def link(value: str) -> Optional[str]:
                return self._css_link(resolver, url, value)

            if doctype == "html":
                new_text = rewrite_html(text, url, resolver, stamp=self.cfg.stamp,
                                        origin_fn=origin_fn)
            elif doctype == "css":
                new_text = origin_fn(rewrite_css(text, link), False)
            elif doctype == "svg":
                new_text = SVG_REF_RE.sub(
                    lambda m: m.group(1) + m.group(2) + (link(m.group(3)) or m.group(3)) + m.group(2),
                    rewrite_css(text, link))
            else:
                new_text = origin_fn(text)        # js/json: solo se corrige el origen
            origin_hits += hits
            new_text = new_text.replace(KEEP, "//")

            if doctype == "html":
                if self.cfg.hint:
                    new_text = inject_script(
                        new_text,
                        FILE_FIX_SCRIPT.replace("__ROOT__", root_prefix(rel))
                        if self.cfg.link_mode == "file" else HINT_SCRIPT)
                if len(self.recorder):
                    new_text = self._inject_replay(new_text, rel, url)

            if new_text != text or rel in self.rewritten:
                try:
                    with open(path, "wb") as handle:
                        handle.write(new_text.encode("utf-8", "replace"))
                    self.rewritten.add(rel)
                    rewritten += 1
                except OSError:
                    pass
            if index % 4 == 0 or index == total:
                self.ui.status(" %s %s  %s %s" % (
                    self.ui.t(self.ui.g.work, "magenta", "bold"),
                    self.ui.bar(index, total, 16),
                    self.ui.t("%d/%d" % (index, total), "silver"),
                    self.ui.t(shorten(rel, 34), "grey")))
        self.ui.clear()
        detail = "%d documentos %s %d referencias locales" % (
            rewritten, self.ui.g.dot, self.stats.relinked)
        if origin_hits:
            detail += " %s %d URLs del dominio pasadas a ruta local" % (
                self.ui.g.dot, origin_hits)
        if self.stats.fallbacks:
            detail += " %s %d a pagina de aviso" % (self.ui.g.dot, self.stats.fallbacks)
        self.stats.origin_fixed = origin_hits
        self.ui.ok("Enlaces resueltos", detail)

    def _inject_replay(self, text: str, rel: str, url: str) -> str:
        """El script de la API tiene que cargar antes que cualquier otro."""
        src = "/" + REPLAY_REL if self.cfg.link_mode == "server" else \
            "%s/%s" % (root_prefix(rel), REPLAY_REL)
        tag = '<script data-wc-replay src="%s" data-page="%s"></script>' % (
            src, html_mod.escape(url, quote=True))
        head = HEAD_OPEN_RE.search(text) or re.search(r"(?i)<html\b[^>]*>", text)
        cut = head.end() if head else 0
        return text[:cut] + tag + text[cut:]

    @staticmethod
    def _css_link(resolver, base_url: str, value: str) -> Optional[str]:
        value = (value or "").strip()
        if not value or value.lower().startswith(SKIP_SCHEMES):
            return None
        try:
            absolute = urljoin(base_url, value)
        except ValueError:
            return None
        if not is_http_url(absolute):
            return None
        return resolver(absolute, "asset")

    # ---- FASE 4 -------------------------------------------------------------
    def audit(self) -> None:
        """
        Abre cada HTML ya reescrito y comprueba que TODO lo que referencia
        exista de verdad en el disco. Lo que falte se vuelve a pedir al sitio
        (una imagen que dio 403, un css que se descubrio tarde) y, si aparece,
        se reenlaza. Esta es la fase que evita el clon con imagenes rotas.
        """
        if not self.cfg.audit or self.stop.is_set():
            return
        with self.doc_lock:
            docs = [d for d in self.documents if d[2] == "html"]
        if not docs:
            return
        self.ui.rule("FASE 4  %s  CONTROL DE INTEGRIDAD" % self.ui.g.dot, "yellow")

        missing: Dict[str, str] = {}
        checked = 0
        for rel, url, _ in docs:
            try:
                with open(self.mapper.absolute(rel), "rb") as handle:
                    text = handle.read().decode("utf-8", "replace")
            except OSError:
                continue
            base_dir = posixpath.dirname(rel)
            for ref in set(LOCAL_REF_RE.findall(text)):
                bare = ref.strip().split("#")[0]
                clean = unquote(bare).strip()
                if not clean or clean.startswith(("{", "<", "%", "$")):
                    continue
                checked += 1
                # 1) la resuelve el clon a partir de su URL original?
                #    (es lo que hace el servidor: ruta + query -> archivo local)
                try:
                    candidate = normalize_url(urljoin(url, bare))
                except ValueError:
                    continue
                if candidate and self._lookup(candidate):
                    continue
                # 2) existe el archivo tal cual, tal como lo pediria el navegador?
                path_only = clean.split("?")[0]
                if path_only.startswith("/"):
                    target = path_only.lstrip("/")
                else:
                    target = posixpath.normpath(posixpath.join(base_dir, path_only))
                if not target.startswith("..") and \
                        os.path.isfile(self.mapper.absolute(target)):
                    continue
                self.broken_refs += 1
                if candidate and is_http_url(candidate):
                    missing.setdefault(candidate, rel)
                    self.audit_missing.add(candidate)

        if not missing:
            self.ui.ok("Integridad OK",
                       "%d referencias revisadas, ninguna rota" % checked)
            self.verify()
            return

        self.ui.info("%d referencias apuntan a archivos que faltan" % self.broken_refs,
                     "intento recuperarlas del sitio")
        before = self.stats.assets
        for candidate in list(missing)[:800]:
            with self.seen_lock:
                self.seen.discard(candidate)
            self.enqueue(candidate, self.cfg.depth, "asset")
        self._drain()
        self.recovered_refs = self.stats.assets - before

        if self.recovered_refs > 0:
            self.ui.ok("Recuperados %d archivos" % self.recovered_refs,
                       "vuelvo a enlazar para que apunten al clon")
            self.relink()
        else:
            self.ui.warn("No se pudo recuperar ninguno",
                         "%d referencias siguen rotas" % self.broken_refs)
        self.verify()

    def verify(self) -> None:
        """Cuenta enlaces de navegacion que todavia apuntan al sitio original."""
        with self.doc_lock:
            docs = [d for d in self.documents if d[2] == "html"]
        if not docs:
            return
        pattern = re.compile(
            r"""(?i)(?:href|action)\s*=\s*["']https?://(?:www\.)?%s"""
            % re.escape(self.root_host.replace("www.", "")), )
        leftover = 0
        for rel, _, _ in docs:
            try:
                with open(self.mapper.absolute(rel), "rb") as handle:
                    text = handle.read().decode("utf-8", "replace")
            except OSError:
                continue
            leftover += len(pattern.findall(text))
        self.stats.leftover = leftover
        if leftover:
            self.ui.warn("Quedan %d enlaces al dominio original" % leftover,
                         "son formularios o canonical, no navegacion")
        else:
            self.ui.ok("Verificacion OK",
                       "ningun boton del clon sale al sitio original")

    # ---- FASE 1b · DESCUBRIMIENTO POR OTRAS VIAS ---------------------------
    SITEMAP_NAMES = ("/sitemap.xml", "/sitemap_index.xml", "/sitemap-index.xml",
                     "/wp-sitemap.xml", "/sitemap/sitemap-index.xml",
                     "/page-sitemap.xml", "/sitemap1.xml", "/sitemap.xml.gz")

    # Nombres de pagina que usa casi cualquier sitio en espanol o ingles.
    COMMON_PATHS = (
        "contacto", "contactanos", "contactenos", "contact", "contact-us",
        "nosotros", "quienes-somos", "sobre-nosotros", "about", "about-us",
        "empresa", "historia", "equipo", "staff", "clientes", "testimonios",
        "servicios", "services", "productos", "products", "catalogo", "catalog",
        "vehiculos", "autos", "coches", "stock", "usados", "seminuevos", "nuevos",
        "modelos", "marcas", "planes", "financiacion", "creditos", "cotizar",
        "cotizacion", "tasacion", "vender", "comprar", "venta", "promociones",
        "ofertas", "postventa", "service", "taller", "repuestos", "accesorios",
        "garantia", "turnos", "test-drive", "blog", "noticias", "novedades",
        "news", "prensa", "faq", "preguntas-frecuentes", "ayuda", "soporte",
        "terminos", "terminos-y-condiciones", "privacidad",
        "politica-de-privacidad", "aviso-legal", "legales", "cookies",
        "ubicacion", "ubicaciones", "sucursales", "showroom", "donde-estamos",
        "galeria", "fotos", "videos", "trabaja-con-nosotros", "empleo",
        "inicio", "home", "index", "principal", "sitemap",
    )
    GUESS_EXTS = ("", "/", ".php", ".html", ".htm", ".asp", ".aspx")

    def _discover_robots_paths(self) -> List[str]:
        """
        Las rutas que el robots.txt nombra existen de verdad: sirven de pista
        aunque esten prohibidas (si respetamos robots, se informan al final).
        """
        try:
            robots = self.fetcher.get(self.origin + "/robots.txt")
        except Exception:
            return []
        out: List[str] = []
        for line in robots.text().splitlines()[:400]:
            match = re.match(r"(?i)\s*(?:dis)?allow\s*:\s*(\S+)", line)
            if not match:
                continue
            path = match.group(1)
            if any(ch in path for ch in "*$?") or path in ("/", ""):
                continue
            try:
                out.append(urljoin(self.origin + "/", path))
            except ValueError:
                continue
        return out

    def discover(self) -> int:
        """Arma la lista de paginas sin depender de los enlaces del HTML."""
        if not self.cfg.sitemap:
            return 0
        encontradas: List[str] = []
        visitados: Set[str] = set()
        pendientes = [self.origin + name for name in self.SITEMAP_NAMES]
        try:
            robots = self.fetcher.get(self.origin + "/robots.txt")
            pendientes += ROBOTS_SITEMAP_RE.findall(robots.text())
        except Exception:
            pass

        while pendientes and len(encontradas) < self.cfg.max_pages and len(visitados) < 30:
            key = normalize_url(pendientes.pop(0))
            if not key or key in visitados:
                continue
            visitados.add(key)
            try:
                response = self.fetcher.get(key)
            except Exception:
                continue
            body = sources.decompress(response.content)
            if not body.lstrip().startswith("<"):
                continue
            for loc in SITEMAP_LOC_RE.findall(body):
                loc = html_mod.unescape(loc.strip())
                if loc.lower().endswith((".xml", ".xml.gz")):
                    pendientes.append(loc)
                elif in_scope(loc, self.root_host, self.cfg.subdomains):
                    encontradas.append(loc)
        if encontradas:
            self.ui.ok("Sitemap leido", "%d paginas declaradas por el sitio"
                       % len(encontradas))

        def get(url: str):
            try:
                return self.fetcher.get(url)
            except Exception:
                return None

        extras = [("RSS/Atom", sources.feeds), ("sitemap.txt / llms.txt", sources.text_lists),
                  ("API de WordPress", sources.wordpress), ("catalogo Shopify", sources.shopify),
                  ("rutas de Next.js", sources.nextjs)]
        if self.cfg.archive_urls or self.cfg.from_archive:
            extras.append(("archive.org", lambda g, origin: sources.archived(g, self.root_host)))
        for label, finder in extras:
            if self.stop.is_set():
                break
            self.ui.status(" buscando paginas: %s" % label)
            nuevas = [u for u in finder(get, self.origin)
                      if in_scope(u, self.root_host, self.cfg.subdomains)]
            self.ui.clear()
            if nuevas:
                self.ui.ok(label, "%d paginas listadas" % len(nuevas))
                encontradas += nuevas

        pistas = [u for u in self._discover_robots_paths()
                  if in_scope(u, self.root_host, self.cfg.subdomains)]
        if pistas:
            self.ui.info("robots.txt menciona %d rutas" % len(pistas),
                         "se usan como pista")
            encontradas += pistas

        for url in encontradas[:self.cfg.max_pages]:
            self.enqueue(url, 0, "page")
        return len(encontradas)

    def _soft404_baseline(self) -> str:
        """Muchos sitios responden 200 a cualquier ruta. Hay que saberlo antes."""
        marca = hashlib.sha1(self.origin.encode("utf-8")).hexdigest()[:10]
        try:
            response = self.fetcher.get("%s/wc-%s-no-existe" % (self.origin, marca))
        except Exception:
            return ""                       # 404 de verdad: ideal
        return response.text() if response.is_html else ""

    def guess_paths(self) -> None:
        """
        Sondea rutas tipicas que quiza no esten enlazadas en ningun lado.
        Asi aparecen paginas como /contacto.php que no cuelgan del menu.
        """
        if not self.cfg.guess or self.stop.is_set():
            return
        self.ui.rule("FASE 1b  %s  SONDEO DE RUTAS" % self.ui.g.dot, "blue")
        self.soft404 = self._soft404_baseline()
        if self.soft404:
            self.ui.info("El sitio responde 200 a rutas inventadas",
                         "activo el filtro de 404 blando")

        palabras: List[str] = list(self.COMMON_PATHS)
        vistos = set(palabras)
        for url in list(self.mapper.as_dict())[:600]:      # vocabulario del sitio
            for segmento in urlsplit(url).path.split("/"):
                limpio = posixpath.splitext(segmento)[0].lower()
                if limpio and limpio not in vistos and len(limpio) < 40:
                    vistos.add(limpio)
                    palabras.append(limpio)

        candidatos: List[str] = []
        for palabra in palabras:
            for ext in self.GUESS_EXTS:
                candidatos.append("%s/%s%s" % (self.origin, palabra, ext))
                if len(candidatos) >= self.cfg.guess_limit:
                    break
            if len(candidatos) >= self.cfg.guess_limit:
                break

        probados = 0
        for url in candidatos:
            key = normalize_url(url)
            if key in self.seen or self._lookup(key):
                continue
            self.enqueue(url, self.cfg.depth, "probe")
            probados += 1
        if not probados:
            self.ui.ok("Sin rutas nuevas que sondear")
            return
        antes = self.stats.pages
        self._drain()
        nuevas = self.stats.pages - antes
        if nuevas:
            self.ui.ok("Sondeo: %d paginas nuevas encontradas" % nuevas,
                       "%d rutas probadas" % probados)
        else:
            self.ui.info("Sondeo sin hallazgos", "%d rutas probadas" % probados)

    # ---- FASE 7 · RESCATE ---------------------------------------------------
    def rescue(self) -> None:
        """
        Ultimo repaso: TODA url interna que se conozca y no este en el clon se
        vuelve a intentar con la escalera completa de metodos, sin importar por
        que se habia descartado.
        """
        if self.stop.is_set():
            return
        bloqueadas = 0
        pendientes: Dict[str, str] = {}

        for url, reason in list(self.rejected.items()):
            if self._lookup(url) or not in_scope(url, self.root_host, self.cfg.subdomains):
                continue
            if reason == "bloqueada por robots.txt" and self.cfg.robots and not self.cfg.bruto:
                bloqueadas += 1
                continue
            if reason in ("accion peligrosa", "demasiado grande") or reason.startswith("trampa"):
                continue
            if reason in ("excluida por patron", "no coincide con --include") \
                    and not self.cfg.bruto:
                continue                         # lo pediste vos, se respeta
            pendientes[url] = reason
        room = max(self.page_limit - self.pages_queued, 0)
        leftover = sorted(self.unreachable) if self.cfg.bruto else sorted(self.unreachable)[:room]
        for url in leftover + list(self.attempted_failed):
            if not self._lookup(url) and \
                    in_scope(url, self.root_host, self.cfg.subdomains):
                pendientes.setdefault(url, "no se pudo antes")

        pendientes = {u: r for u, r in pendientes.items()
                      if posixpath.splitext(urlsplit(u).path)[1].lower() not in ASSET_EXT}
        if not pendientes:
            if bloqueadas:
                self.ui.warn("%d paginas internas bloqueadas por robots.txt" % bloqueadas,
                             "usa --no-robots o -B para incluirlas")
            else:
                self.ui.ok("Rescate innecesario",
                           "no queda ninguna pagina interna sin clonar")
            return

        self.ui.rule("FASE 7  %s  RESCATE DE PAGINAS SUELTAS" % self.ui.g.dot, "orange")
        self.ui.info("%d paginas internas conocidas que no estan en el clon"
                     % len(pendientes), "las intento una por una")
        self.ensure_engine()
        logrados: Dict[str, str] = {}
        for index, (url, reason) in enumerate(sorted(pendientes.items()), 1):
            if self.stop.is_set():
                break
            self.ui.status(" %s %s  %s %s" % (
                self.ui.t(self.ui.g.work, "orange", "bold"),
                self.ui.bar(index, len(pendientes), 16),
                self.ui.t("%d/%d" % (index, len(pendientes)), "silver"),
                self.ui.t(shorten(url, 34), "grey")))
            with self.seen_lock:
                self.seen.discard(normalize_url(url))
            metodo = self._try_repair(url, "page")
            if metodo:
                logrados[url] = metodo
                self.rejected.pop(url, None)
                self.ui.trace("ok", "rescatada (%s)" % metodo, shorten(url, 42))
        self.ui.clear()
        self.rescued = len(logrados)

        if logrados:
            formas: Dict[str, int] = {}
            for metodo in logrados.values():
                formas[metodo] = formas.get(metodo, 0) + 1
            detalle = ", ".join("%s %s%d" % (k, self.ui.g.dot, v)
                                for k, v in sorted(formas.items(), key=lambda kv: -kv[1]))
            self.ui.ok("Rescatadas %d de %d" % (len(logrados), len(pendientes)), detalle)
            self._drain()
            self.relink()
        else:
            self.ui.warn("Ninguna de las %d se pudo rescatar" % len(pendientes),
                         "probablemente ya no existan en el sitio")
        if bloqueadas:
            self.ui.warn("%d paginas mas bloqueadas por robots.txt" % bloqueadas,
                         "usa --no-robots o -B para incluirlas")

    # ---- FASE 6 · REPARACION ------------------------------------------------
    def _repair_variants(self, url: str) -> List[Tuple[str, str, Dict[str, str]]]:
        """
        Distintas maneras de pedir lo mismo. Un servidor puede rechazar una
        forma y aceptar otra: sin la query, con barra final, por http en vez de
        https, con o sin www, o haciendose pasar por otro navegador.
        """
        try:
            parts = urlsplit(url)
        except ValueError:
            return [("directo", url, {})]
        scheme, netloc, path = parts.scheme, parts.netloc, parts.path or "/"
        out: List[Tuple[str, str, Dict[str, str]]] = [("directo", url, {})]

        if parts.query:
            out.append(("sin parametros", urlunsplit((scheme, netloc, path, "", "")), {}))
        if path.endswith("/") and path != "/":
            out.append(("sin barra final",
                        urlunsplit((scheme, netloc, path.rstrip("/"), parts.query, "")), {}))
        else:
            out.append(("con barra final",
                        urlunsplit((scheme, netloc, path + "/", parts.query, "")), {}))
            if not posixpath.splitext(path)[1]:
                out.append(("como .html",
                            urlunsplit((scheme, netloc, path + ".html", "", "")), {}))
        out.append(("index del directorio",
                    urlunsplit((scheme, netloc, posixpath.join(path, "index.html"),
                                "", "")), {}))
        other = "http" if scheme == "https" else "https"
        out.append(("por %s" % other, urlunsplit((other, netloc, path, parts.query, "")), {}))
        swapped = strip_www(netloc) if netloc.lower().startswith("www.") else "www." + netloc
        out.append(("con/sin www",
                    urlunsplit((scheme, swapped, path, parts.query, "")), {}))
        out.append(("sin referer", url, {"Referer": ""}))
        out.append(("como Googlebot", url, {
            "User-Agent": "Mozilla/5.0 (compatible; Googlebot/2.1; "
                          "+http://www.google.com/bot.html)"}))
        out.append(("como movil", url, {
            "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                          "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
                          "Mobile/15E148 Safari/604.1"}))
        return out

    def _store_repaired(self, original: str, response: "Response") -> None:
        """Guarda lo recuperado en la ruta que le corresponde a la URL original."""
        key = normalize_url(original)
        is_html = response.is_html
        rel = self.mapper.assign(key, "text/html" if is_html
                                 else response.content_type)
        data = response.content
        if is_html:
            data = force_utf8_meta(response.text()).encode("utf-8", "replace")
        if not self._save(rel, data):
            return
        with self.rec_lock:                       # el fallo deja de serlo
            self.records = [r for r in self.records
                            if not (r.error and normalize_url(r.url) == key)]
        self.stats.failed = max(0, self.stats.failed - 1)
        self.stats.add(bytes=len(data))
        self.stats.add(pages=1) if is_html else self.stats.add(assets=1)
        self._remember(url=key, kind="page" if is_html else "asset",
                       status=response.status, size=len(data),
                       content_type=response.mime, local=rel)
        self.attempted_failed.discard(key)
        self.audit_missing.discard(key)
        if is_html:
            self._handle_html(rel, key, response.text(), self.cfg.depth)
        elif self._is_text_asset(response.mime, key):
            self._handle_text_asset(rel, key, response.text(), response.mime,
                                    self.cfg.depth)

    def _try_repair(self, url: str, kind: str) -> str:
        """Prueba metodo tras metodo. Devuelve el que funciono, o cadena vacia."""
        for label, variant, extra in self._repair_variants(url):
            if self.stop.is_set():
                return ""
            try:
                response = self.fetcher.get(variant, extra=extra)
            except Exception:
                continue
            if not response.content or response.truncated:
                continue
            if response.is_html and looks_like_challenge(response.text()):
                continue
            self._store_repaired(url, response)
            return label

        if kind == "page" and self.rendering:                 # con navegador real
            result = self.engine.render(url)
            if result.ok and result.html and not looks_like_challenge(result.html):
                rel = self.mapper.assign(normalize_url(url), "text/html")
                data = force_utf8_meta(result.html).encode("utf-8", "replace")
                if self._save(rel, data):
                    with self.rec_lock:
                        self.records = [r for r in self.records
                                        if not (r.error and
                                                normalize_url(r.url) == normalize_url(url))]
                    self.stats.failed = max(0, self.stats.failed - 1)
                    self.stats.add(pages=1, rendered=1, bytes=len(data))
                    self._remember(url=normalize_url(url), kind="page", status=200,
                                   size=len(data), content_type="text/html",
                                   local=rel, rendered=True)
                    self.attempted_failed.discard(normalize_url(url))
                    for res_url, body, ctype in result.resources:
                        self._store_resource(res_url, body, ctype, self.cfg.depth)
                    self._handle_html(rel, url, result.html, self.cfg.depth)
                    return "navegador"

        if self.cfg.wayback:                                  # ultimo recurso
            snapshot = "https://web.archive.org/web/2id_/" + url
            try:
                response = self.fetcher.get(snapshot, extra={"Referer": ""})
            except Exception:
                return ""
            if response.content and not (response.is_html and
                                         looks_like_challenge(response.text())):
                self._store_repaired(url, response)
                return "archive.org"
        return ""

    def repair(self) -> None:
        """
        Repasa todo lo que fallo y lo intenta por todas las vias disponibles
        hasta dar con una que funcione.
        """
        if not self.cfg.repair or self.stop.is_set():
            return
        seen: Set[str] = set()
        targets: List[Tuple[str, str]] = []
        for record in list(self.records):
            key = normalize_url(record.url)
            if record.error and key not in seen:
                seen.add(key)
                targets.append((record.url, record.kind or "page"))
        for url in sorted(self.audit_missing):
            key = normalize_url(url)
            if key not in seen and not self._lookup(key):   # la auditoria ya pudo salvarlo
                seen.add(key)
                targets.append((url, "asset"))
        if not targets:
            return

        self.ui.rule("FASE 6  %s  REPARACION DE FALLOS" % self.ui.g.dot, "orange")
        self.ui.info("%d elementos fallidos" % len(targets),
                     "pruebo hasta %d metodos distintos con cada uno"
                     % (len(self._repair_variants(targets[0][0])) + 2))
        self.ensure_engine()
        fixed: Dict[str, str] = {}
        for index, (url, kind) in enumerate(targets, 1):
            if self.stop.is_set():
                break
            self.ui.status(" %s %s  %s %s" % (
                self.ui.t(self.ui.g.work, "orange", "bold"),
                self.ui.bar(index, len(targets), 16),
                self.ui.t("%d/%d" % (index, len(targets)), "silver"),
                self.ui.t(shorten(url, 34), "grey")))
            method = self._try_repair(url, kind)
            if method:
                fixed[url] = method
                self.ui.trace("ok", "recuperado (%s)" % method, shorten(url, 44))
        self.ui.clear()

        if fixed:
            formas: Dict[str, int] = {}
            for method in fixed.values():
                formas[method] = formas.get(method, 0) + 1
            detalle = ", ".join("%s %s%d" % (k, self.ui.g.dot, v)
                                for k, v in sorted(formas.items(), key=lambda kv: -kv[1]))
            self.ui.ok("Recuperados %d de %d" % (len(fixed), len(targets)), detalle)
            self._drain()                      # lo nuevo puede traer mas cosas
            self.relink()
        else:
            self.ui.warn("No se pudo recuperar nada de lo fallido",
                         "%d elementos siguen sin estar" % len(targets))

    # ---- FASE 5 -------------------------------------------------------------
    def _read_local(self, rel: str) -> Optional[str]:
        try:
            with open(self.mapper.absolute(rel), "rb") as handle:
                return handle.read().decode("utf-8", "replace")
        except OSError:
            return None

    def _fetch_live(self, url: str, rel: str = "") -> Optional[str]:
        """Trae la pagina real otra vez, renderizada si la copia lo es."""
        if self.rendering and rel not in self.server_pages:
            result = self.engine.render(url, light=True)
            if result.ok and result.html:
                return result.html
        try:
            response = self.fetcher.get(url)
        except Exception:
            return None
        return response.text() if response.is_html else None

    def check_fidelity(self) -> None:
        """
        Compara cada pagina del clon con la pagina real y calcula cuanto se
        parecen (texto visible + estructura). Las que no llegan al umbral se
        vuelven a clonar y se miden de nuevo. Es el control final de calidad.
        """
        if not self.cfg.check or self.stop.is_set():
            return
        with self.doc_lock:
            docs = [d for d in self.documents
                    if d[2] == "html" and not d[0].startswith("_webcloner/")]
        if not docs:
            return
        self.ui.rule("FASE 5  %s  CONTROL DE FIDELIDAD" % self.ui.g.dot, "green")

        sample = docs
        limit = self.cfg.check_sample
        if limit and len(docs) > limit:              # muestra repartida
            step = len(docs) / float(limit)
            sample = [docs[int(i * step)] for i in range(limit)]
        threshold = self.cfg.check_threshold
        self.ensure_engine()
        self.ui.info("Comparando %d de %d paginas con el sitio real"
                     % (len(sample), len(docs)),
                     "umbral: %.0f%%" % (threshold * 100))

        pending = list(sample)
        for attempt in range(self.cfg.check_rounds + 1):
            if not pending or self.stop.is_set():
                break
            if attempt:
                self.ui.warn("%d paginas no llegan al umbral" % len(pending),
                             "las vuelvo a clonar (intento %d)" % attempt)
                for rel, url, _ in pending:
                    with self.seen_lock:
                        self.seen.discard(normalize_url(url))
                    self.enqueue(url, self.cfg.depth, "page")
                self._drain()
                self.relink()

            low: List[Tuple[str, str, str]] = []
            for index, (rel, url, doctype) in enumerate(pending, 1):
                self.ui.status(" %s %s  %s %s" % (
                    self.ui.t(self.ui.g.work, "green", "bold"),
                    self.ui.bar(index, len(pending), 16),
                    self.ui.t("%d/%d" % (index, len(pending)), "silver"),
                    self.ui.t(shorten(rel, 32), "grey")))
                live = self._fetch_live(url, rel)
                local = self._read_local(rel)
                if live is None or local is None:
                    continue
                score = page_similarity(local, live)
                self.fidelity[rel] = score
                if score < threshold:
                    low.append((rel, url, doctype))
            self.ui.clear()
            if len(low) == len(pending) and attempt:   # no mejora: no insistir
                pending = low
                break
            pending = low

        if not self.fidelity:
            self.ui.warn("No se pudo comparar ninguna pagina",
                         "el sitio no respondio a la segunda pasada")
            return
        values = list(self.fidelity.values())
        average = sum(values) / len(values)
        below = [rel for rel, score in self.fidelity.items() if score < threshold]
        if below:
            self.ui.warn("Fidelidad media %.1f%%" % (average * 100),
                         "%d de %d paginas por debajo del %.0f%%"
                         % (len(below), len(values), threshold * 100))
        else:
            self.ui.ok("Fidelidad media %.1f%%" % (average * 100),
                       "las %d paginas comparadas superan el umbral" % len(values))

    @property
    def fidelity_avg(self) -> float:
        return (sum(self.fidelity.values()) / len(self.fidelity)) if self.fidelity else 0.0

    # ---- ejecucion completa -------------------------------------------------
    def run(self) -> None:
        try:
            self.crawl()
            self.guess_paths()
            self.complete()
            self.relink()
            if self.cfg.audit:
                self.audit()                  # incluye la verificacion final
            else:
                self.verify()
            self.repair()
            self.rescue()
            self.check_fidelity()
            self._write_launcher()
        finally:
            self.save_state()
            self.close_engine()

    def refresh(self) -> None:
        """Reintento desde el menu: completa lo que falte y vuelve a enlazar."""
        self.stop.clear()
        self.finished.clear()
        self.interrupted = False
        retry = [r for r in self.records if r.error]
        if retry:
            self.ui.info("Reintentando %d descargas fallidas..." % len(retry))
            self.ensure_engine()
            with self.rec_lock:
                self.records = [r for r in self.records if not r.error]
            self.stats.failed = 0
            for record in retry:
                with self.seen_lock:
                    self.seen.discard(normalize_url(record.url))
                self.enqueue(record.url, self.cfg.depth, record.kind or "page")
            self.ensure_engine()
            self._drain()
        try:
            self.guess_paths()
            self.complete()
            self.relink()
            if self.cfg.audit:
                self.audit()
            else:
                self.verify()
            self.repair()
            self.rescue()
            self.check_fidelity()
            self._write_launcher()
        finally:
            self.save_state()
            self.close_engine()


# ==============================================================================
#  SECCION 10 · REPORTE FINAL
# ==============================================================================

MANIFEST_NAME = "webcloner-report.json"


def write_manifest(cloner: Cloner) -> str:
    """Guarda el manifiesto JSON con todo lo descargado."""
    cfg = cloner.cfg
    path = os.path.join(cfg.output, MANIFEST_NAME)
    payload = {
        "herramienta": "%s v%s" % (APP_NAME, APP_VERSION),
        "fecha": datetime.now().isoformat(timespec="seconds"),
        "origen": cfg.url,
        "host": cloner.root_host,
        "entrada_local": cloner.entry_local,
        "configuracion": {
            "render": cfg.render, "scroll": cfg.scroll, "profundidad": cfg.depth,
            "max_paginas": cfg.max_pages, "hilos": cfg.threads, "delay": cfg.delay,
            "timeout": cfg.timeout, "assets": cfg.assets,
            "assets_externos": cfg.external_assets, "subdominios": cfg.subdomains,
            "robots": cfg.robots, "completado": cfg.complete,
            "offline_estricto": cfg.offline_strict,
            "include": cfg.include, "exclude": cfg.exclude,
        },
        "resumen": {
            "paginas": cloner.stats.pages, "renderizadas": cloner.stats.rendered,
            "recursos": cloner.stats.assets, "fallidos": cloner.stats.failed,
            "omitidos": cloner.stats.skipped, "candidatas_fallidas": cloner.stats.misses,
            "enlaces_locales": cloner.stats.relinked,
            "enlaces_a_aviso": cloner.stats.fallbacks,
            "enlaces_online": cloner.stats.online,
            "enlaces_al_original": cloner.stats.leftover,
            "referencias_rotas": cloner.broken_refs,
            "referencias_recuperadas": cloner.recovered_refs,
            "urls_dominio_corregidas": cloner.stats.origin_fixed,
            "fidelidad_media": round(cloner.fidelity_avg, 4),
            "fidelidad_por_pagina": {k: v for k, v in
                                     sorted(cloner.fidelity.items(),
                                            key=lambda kv: kv[1])},
            "bytes": cloner.stats.bytes, "segundos": round(cloner.stats.elapsed, 2),
        },
        "archivos": [
            {"url": r.url, "local": r.local, "tipo": r.content_type,
             "estado": r.status, "bytes": r.size, "render": r.rendered,
             "error": r.error}
            for r in sorted(cloner.records, key=lambda r: r.local)
        ],
    }
    try:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        return path
    except OSError:
        return ""


def run_exports(cfg: Config, ui: UI, root: str) -> None:
    """Genera las salidas pedidas leyendo el manifiesto de un clon ya hecho."""
    if not (cfg.zip or cfg.warc or cfg.single_file or cfg.markdown):
        return
    try:
        with open(os.path.join(root, MANIFEST_NAME), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        ui.error("No hay un clon que exportar en", root)
        return
    records = [Record(url=e.get("url", ""), kind="", status=e.get("estado", 0),
                      content_type=e.get("tipo", ""), local=e.get("local", ""),
                      error=e.get("error", "")) for e in data.get("archivos", [])]
    pages = [r for r in records if r.local.endswith((".html", ".htm")) and not r.error]
    ui.rule("EXPORTACION", "blue")
    if cfg.zip:
        ui.ok("ZIP", export.make_zip(root))
    if cfg.warc:
        ui.ok("WARC", export.make_warc(root, records))
    if cfg.markdown:
        texts = []
        for record in pages:
            try:
                with open(os.path.join(root, record.local), encoding="utf-8",
                          errors="replace") as handle:
                    texts.append((record.local, handle.read(), record.url))
            except OSError:
                continue
        ui.ok("Markdown", export.make_markdown(root, texts))
    if cfg.single_file:
        folder = ""
        for record in pages:
            try:
                folder = os.path.dirname(export.single_file(root, record.local))
            except OSError:
                continue
        if folder:
            ui.ok("Un solo archivo por pagina", folder)


def final_report(cloner: Cloner, manifest_path: str) -> None:
    ui, cfg, stats = cloner.ui, cloner.cfg, cloner.stats
    g = ui.g
    ui.out()
    ui.rule("RESUMEN", "green")

    by_type: Dict[str, int] = {}
    for record in cloner.records:
        if record.error:
            continue
        by_type[record.content_type.split("/")[0] or "otro"] = \
            by_type.get(record.content_type.split("/")[0] or "otro", 0) + 1
    top = "  ".join("%s %s%d" % (k, g.dot, v)
                    for k, v in sorted(by_type.items(), key=lambda kv: -kv[1])[:6])

    rows = [
        ("Origen", shorten(cfg.url, 58)),
        ("Carpeta", shorten(os.path.abspath(cfg.output), 58)),
        ("Modo", "navegador (JS + scroll)" if stats.rendered else "estatico"),
        ("-", ""),
        ("Paginas HTML", "%d  (%d renderizadas)" % (stats.pages, stats.rendered)),
        ("Recursos", stats.assets),
        ("Fallidos", stats.failed),
        ("Omitidos", "%d  (+%d candidatas JS)" % (stats.skipped, stats.misses)),
        ("Por tipo", top or "-"),
        ("-", ""),
        ("Referencias locales", stats.relinked),
        ("URLs del dominio", "%d corregidas en HTML/JS" % stats.origin_fixed),
        ("A pagina de aviso", "%d  (rotos tambien en el original)" % stats.fallbacks),
        ("Referencias rotas", "%d  (recuperadas: %d)" % (cloner.broken_refs,
                                                         cloner.recovered_refs)),
        ("-", ""),
        ("Fidelidad media", "%.1f%%  (%d paginas comparadas)"
         % (cloner.fidelity_avg * 100, len(cloner.fidelity))
         if cloner.fidelity else "sin medir"),
        ("Bajo el umbral", "%d" % sum(1 for v in cloner.fidelity.values()
                                      if v < cfg.check_threshold)),
        ("-", ""),
        ("API sin red", "%d respuestas guardadas" % len(cloner.recorder)),
        ("Paginas ajustadas", "%d  (su JS duplicaba o borraba contenido)" % cloner.unstable_pages),
        ("Descargado", human_size(stats.bytes)),
        ("Duracion", human_time(stats.elapsed)),
        ("Velocidad", "%s/s" % human_size(stats.speed)),
    ]
    if manifest_path:
        rows.append(("Manifiesto", MANIFEST_NAME))
    title = "CLONADO INTERRUMPIDO" if cloner.interrupted else "CLONADO COMPLETADO"
    ui.panel(title, rows, "yellow" if cloner.interrupted else "green")
    if cloner.has_modules and cfg.link_mode == "file":
        ui.warn("El sitio usa modulos de JavaScript (no funcionan con doble clic).",
                "abrilo con ABRIR-CLON.bat")

    errors = [r for r in cloner.records if r.error][:8]
    if errors:
        ui.out()
        ui.panel("FALLOS (%d)" % stats.failed,
                 [(str(r.status or "---"), "%s  %s" % (shorten(r.url, 42), r.error[:26]))
                  for r in errors], "red", key_width=5)
        if stats.failed > len(errors):
            ui.out(ui.t("   ... y %d fallo(s) mas en el manifiesto JSON"
                        % (stats.failed - len(errors)), "grey"))
    ui.out()


# ==============================================================================
#  SECCION 11 · SERVIDOR LOCAL INTELIGENTE
# ==============================================================================

NOT_FOUND_HTML = """<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">
<title>No esta en el clon</title><style>
body{margin:0;height:100vh;display:grid;place-items:center;background:#0d1117;color:#e6edf3;
     font:15px/1.6 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;text-align:center}
div{max-width:520px;padding:32px}code{color:#79c0ff;word-break:break-all}
a{color:#58a6ff}</style></head><body><div>
<h1 style="font-size:20px">Esa ruta no forma parte del clon</h1>
<p><code>%(path)s</code></p>
<p>Volve a clonar con mas profundidad (<code>-d</code>) o mas paginas (<code>-p</code>)
para incluirla.</p><p><a href="/">Ir al inicio del clon</a></p>
</div></body></html>"""


def build_routes(directory: str) -> Dict[str, str]:
    """
    Arma la tabla ruta-del-sitio-original -> archivo local leyendo el manifiesto.
    Permite que el clon responda a las mismas URLs que el sitio real, incluso a
    las que arma el JavaScript en tiempo de ejecucion.
    """
    routes: Dict[str, str] = {}
    manifest = os.path.join(directory, MANIFEST_NAME)
    try:
        with open(manifest, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except Exception:
        return routes
    for entry in data.get("archivos", []):
        local = entry.get("local") or ""
        url = entry.get("url") or ""
        if not local or not url:
            continue
        try:
            parts = urlsplit(url)
        except ValueError:
            continue
        path = parts.path or "/"
        if parts.query:
            routes.setdefault(path + "?" + parts.query, local)
        routes.setdefault(path, local)
        if path.endswith("/"):
            routes.setdefault(path.rstrip("/") or "/", local)
        else:
            routes.setdefault(path + "/", local)
    return routes


def make_handler(directory: str, ui: UI):
    from http.server import SimpleHTTPRequestHandler

    routes = build_routes(directory)

    class CloneHandler(SimpleHTTPRequestHandler):
        """Resuelve las URLs del sitio original contra los archivos del clon."""

        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=directory, **kwargs)

        # -- resolucion -------------------------------------------------------
        def _exists(self, rel: str) -> bool:
            candidate = os.path.join(directory, unquote(rel).lstrip("/").replace("/", os.sep))
            return os.path.isfile(candidate)

        def _resolve(self, raw: str) -> str:
            raw = raw.split("#")[0]
            path, _, query = raw.partition("?")
            for key in (path + ("?" + query if query else ""), path):
                target = routes.get(key)
                if target:
                    return "/" + quote(target)
            if self._exists(path) or path.endswith("/") and self._exists(path + "index.html"):
                return raw
            clean = path.rstrip("/")
            for candidate in (clean + ".html", clean + "/index.html",
                              clean + "/index.htm", path + "index.html"):
                if self._exists(candidate):
                    return quote(candidate)
            return raw

        def do_GET(self):                                   # noqa: N802
            self.path = self._resolve(self.path)
            super().do_GET()

        def do_HEAD(self):                                  # noqa: N802
            self.path = self._resolve(self.path)
            super().do_HEAD()

        # -- presentacion -----------------------------------------------------
        def send_error(self, code, message=None, explain=None):
            if code == 404:
                body = (NOT_FOUND_HTML % {"path": html_mod.escape(self.path)}).encode("utf-8")
                self.send_response(404)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except Exception:
                    pass
                return
            super().send_error(code, message, explain)

        def log_message(self, fmt, *args):                  # noqa: A003
            ui.trace("info", "%s %s" % (self.command, self.path))

    return CloneHandler


class LocalServer:
    """Servidor de previsualizacion que puede vivir en segundo plano."""

    def __init__(self, directory: str, port: int, ui: UI) -> None:
        self.directory = os.path.abspath(directory)
        self.port = port
        self.ui = ui
        self.httpd = None
        self.thread: Optional[threading.Thread] = None

    @property
    def url(self) -> str:
        return "http://127.0.0.1:%d/" % self.port

    @property
    def running(self) -> bool:
        return self.httpd is not None

    def start(self, background: bool = True) -> bool:
        from http.server import ThreadingHTTPServer
        if self.running:
            return True
        if not os.path.isdir(self.directory):
            self.ui.error("La carpeta no existe", self.directory)
            return False
        handler = make_handler(self.directory, self.ui)
        for attempt in range(12):                 # busca un puerto libre
            try:
                self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port + attempt), handler)
                self.port += attempt
                break
            except OSError:
                continue
        if self.httpd is None:
            self.ui.error("No se pudo abrir ningun puerto", "probe %d..%d"
                          % (self.port, self.port + 11))
            return False
        if background:
            self.thread = threading.Thread(target=self.httpd.serve_forever,
                                           daemon=True, name="wc-http")
            self.thread.start()
        return True

    def stop(self) -> None:
        if self.httpd is not None:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass
        self.httpd = None
        self.thread = None


def serve_clone(directory: str, port: int, ui: UI) -> None:
    """Modo --serve: sirve el clon y se queda esperando (Ctrl+C para salir)."""
    server = LocalServer(directory, port, ui)
    if not server.start(background=True):
        return
    ui.panel("SERVIDOR DE PREVISUALIZACION", [
        ("Carpeta", shorten(server.directory, 56)),
        ("URL", server.url),
        ("Rutas", "%d rutas del sitio original mapeadas"
         % len(build_routes(server.directory))),
        ("Detener", "Ctrl + C"),
    ], "blue")
    ui.out()
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        ui.out()
        ui.info("Servidor detenido.")
    finally:
        server.stop()


# ==============================================================================
#  SECCION 12 · MENU POSTERIOR AL CLONADO
# ==============================================================================

def open_in_browser(target: str, ui: UI) -> None:
    import webbrowser
    try:
        webbrowser.open(target)
        ui.ok("Abriendo en el navegador...", shorten(target, 52))
    except Exception as exc:
        ui.warn("No pude abrir el navegador", str(exc)[:60])


def open_folder(path: str, ui: UI) -> None:
    try:
        if os.name == "nt":
            os.startfile(path)                                  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            os.system('open "%s"' % path)
        else:
            os.system('xdg-open "%s"' % path)
        ui.ok("Carpeta abierta", shorten(path, 52))
    except Exception as exc:
        ui.warn("No pude abrir la carpeta", str(exc)[:60])


def show_details(ui: UI, cloner: Cloner) -> None:
    """Lista lo descargado y lo que fallo."""
    records = sorted(cloner.records, key=lambda r: -r.size)
    ok_records = [r for r in records if not r.error]
    ui.out()
    ui.panel("ARCHIVOS MAS PESADOS", [
        (human_size(r.size), "%s%s" % (shorten(r.local or r.url, 52),
                                       "  [render]" if r.rendered else ""))
        for r in ok_records[:12]] or [("-", "no hay archivos")],
        "cyan", key_width=10)
    failures = [r for r in records if r.error]
    if failures:
        ui.out()
        ui.panel("FALLOS (%d)" % len(failures),
                 [(str(r.status or "---"), "%s  %s" % (shorten(r.url, 42), r.error[:26]))
                  for r in failures[:14]], "red", key_width=5)
    ui.out()
    ui.info("Total: %d archivos" % len(ok_records),
            "%s en %s" % (human_size(cloner.stats.bytes), human_time(cloner.stats.elapsed)))
    ui.out()


MENU_OPTIONS = [
    ("1", "Abrir el clon en el navegador", "doble clic, sin servidor"),
    ("2", "Ver archivos y fallos", "detalle de lo descargado"),
    ("3", "Reparar todo lo que fallo", "reintenta cada fallo por 12 vias distintas"),
    ("4", "Abrir la carpeta del clon", "explorador de archivos"),
    ("5", "Clonar otra web", "empieza de nuevo con otra URL"),
    ("6", "Abrir con servidor local", "para webs que dependen de su API"),
    ("7", "Exportar", "ZIP, WARC, un solo archivo, Markdown"),
    ("0", "Salir", ""),
]


def post_menu(ui: UI, cfg: Config, cloner: Cloner) -> Tuple[str, str]:
    """
    Menu que se muestra al terminar. Devuelve ('exit', '') o ('again', url).
    """
    server: Optional[LocalServer] = None
    entry = cloner.entry_local
    try:
        while True:
            ui.rule("QUE QUERES HACER AHORA", "magenta")
            rows = [("[%s] %s" % (key, label), hint) for key, label, hint in MENU_OPTIONS]
            if server and server.running:
                rows.insert(0, ("-", ""))
                rows.insert(0, ("Servidor activo", server.url))
            ui.panel("MENU", rows, "magenta", key_width=42)
            ui.out()
            choice = ui.ask("Opcion:", "0").strip()

            if choice == "1":
                if cfg.link_mode == "file":          # no hace falta servidor
                    destino = os.path.join(os.path.abspath(cfg.output),
                                           entry.replace("/", os.sep))
                    open_in_browser("file:///" + destino.replace(os.sep, "/"), ui)
                    ui.info("Se abre directo como archivo.",
                            "si preferis servidor, elegi la opcion 6")
                    ui.out()
                    continue
                if server is None or not server.running:
                    server = LocalServer(cfg.output, cfg.serve_port or 8000, ui)
                    if not server.start(background=True):
                        server = None
                        continue
                    ui.ok("Servidor levantado", server.url)
                    ui.info("Responde las mismas rutas que el sitio original.",
                            "%d rutas mapeadas" % len(build_routes(cfg.output)))
                open_in_browser(server.url + quote(entry), ui)
                ui.out()

            elif choice == "2":
                show_details(ui, cloner)

            elif choice == "3":
                ui.out()
                cloner.refresh()
                write_manifest(cloner)
                final_report(cloner, os.path.join(cfg.output, MANIFEST_NAME))
                if server and server.running:      # recarga la tabla de rutas
                    ui.info("Reinicio el servidor para tomar las rutas nuevas.")
                    port = server.port
                    server.stop()
                    server = LocalServer(cfg.output, port, ui)
                    server.start(background=True)

            elif choice == "4":
                open_folder(os.path.abspath(cfg.output), ui)
                ui.out()

            elif choice == "6":
                if server is None or not server.running:
                    server = LocalServer(cfg.output, cfg.serve_port or 8000, ui)
                    if not server.start(background=True):
                        server = None
                        continue
                    ui.ok("Servidor levantado", server.url)
                open_in_browser(server.url + quote(entry), ui)
                ui.out()

            elif choice == "7":
                kind = ui.ask("Formato (zip, warc, uno, md, todo):", "zip").strip().lower()
                cfg.zip, cfg.warc = kind in ("zip", "todo"), kind in ("warc", "todo")
                cfg.single_file = kind in ("uno", "todo")
                cfg.markdown = kind in ("md", "todo")
                run_exports(cfg, ui, os.path.abspath(cfg.output))
                ui.out()

            elif choice == "5":
                nueva = ui.ask("URL de la nueva web:", "").strip()
                if nueva:
                    return "again", nueva
                ui.warn("No ingresaste ninguna URL.")

            elif choice in ("0", "q", "salir", "exit"):
                return "exit", ""

            else:
                ui.warn("Opcion no valida.", "elegi un numero del menu")
    except (KeyboardInterrupt, EOFError):
        ui.out()
        return "exit", ""
    finally:
        if server is not None:
            server.stop()


# ==============================================================================
#  SECCION 13 · INTERFAZ DE LINEA DE COMANDOS
# ==============================================================================

EPILOG = """
ejemplos:
  %(prog)s https://ejemplo.com
  %(prog)s https://ejemplo.com -o mi_clon -d 4 -p 500 -t 12
  %(prog)s https://ejemplo.com --render            (ejecuta el JS: animaciones, SPA)
  %(prog)s https://ejemplo.com --no-render         (modo rapido, solo HTML servido)
  %(prog)s https://ejemplo.com --delay 0.5 --no-robots --subdomains
  %(prog)s https://ejemplo.com --exclude "/wp-admin" --exclude "\\.pdf$"
  %(prog)s --serve 8000 -o mi_clon                 (previsualizar un clon ya hecho)
  %(prog)s https://ejemplo.com -A --zip            (todo, y ademas comprimido)
  %(prog)s https://mi-sitio.com --login            (paginas detras de tu usuario)
  %(prog)s https://ejemplo.com -o mi_clon --update (solo lo que cambio)

Sin argumentos entra en modo asistente interactivo.
Para el render con navegador:  """ + PLAYWRIGHT_INSTALL + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="webcloner",
        description="%s v%s - %s" % (APP_NAME, APP_VERSION, APP_TAG),
        epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)

    parser.add_argument("url", nargs="?", help="URL del sitio a clonar")
    parser.add_argument("-o", "--output", default="", metavar="DIR",
                        help="carpeta de destino (por defecto: clon_<dominio>)")

    render = parser.add_argument_group("render con navegador (fidelidad 1:1)")
    render.add_argument("-r", "--render", action="store_true",
                        help="forzar render con Chromium (JS, scroll, lazy-load)")
    render.add_argument("--no-render", action="store_true",
                        help="forzar modo estatico rapido")
    render.add_argument("--render-wait", type=int, default=3500, metavar="MS",
                        help="espera maxima por pagina tras cargar (def: 3500)")
    render.add_argument("--no-scroll", action="store_true",
                        help="no hacer scroll (mas rapido, pierde animaciones)")
    render.add_argument("--scroll-delay", type=int, default=260, metavar="MS",
                        help="pausa entre pasos de scroll (def: 260)")
    render.add_argument("--scroll-steps", type=int, default=60, metavar="N",
                        help="maximo de pasos de scroll por pagina (def: 60)")
    render.add_argument("--freeze", action="store_true",
                        help="congelar el JS de la pagina renderizada (para sitios "
                             "que se vacian solos al abrirlos sin su API)")

    crawl = parser.add_argument_group("rastreo")
    crawl.add_argument("-d", "--depth", type=int, default=5, metavar="N",
                       help="profundidad maxima de navegacion (def: 5)")
    crawl.add_argument("-p", "--max-pages", type=int, default=1000, metavar="N",
                       help="maximo de paginas HTML (def: 1000)")
    crawl.add_argument("-B", "--bruto", action="store_true",
                       help="modo bruto: ignora robots.txt y filtros, sondea rutas "
                            "y no para hasta bajar todo lo que exista")
    crawl.add_argument("--guess", action="store_true",
                       help="sondear rutas tipicas que no esten enlazadas")
    crawl.add_argument("--guess-limit", type=int, default=400, metavar="N",
                       help="tope de rutas a sondear (def: 400)")
    crawl.add_argument("-D", "--deep", action="store_true",
                       help="sin limite de profundidad: sigue bajando hasta el final")
    crawl.add_argument("-A", "--full", action="store_true",
                       help="clon total: profundidad ilimitada, 20000 paginas, "
                            "render, reparacion y 12 vueltas de completado")
    crawl.add_argument("--no-sitemap", action="store_true",
                       help="no sembrar el rastreo con sitemap.xml")
    crawl.add_argument("-t", "--threads", type=int, default=8, metavar="N",
                       help="descargas simultaneas (def: 8)")
    crawl.add_argument("--delay", type=float, default=0.0, metavar="SEG",
                       help="pausa global entre peticiones (def: 0)")
    crawl.add_argument("--timeout", type=float, default=20.0, metavar="SEG",
                       help="timeout por peticion (def: 20)")
    crawl.add_argument("--retries", type=int, default=2, metavar="N",
                       help="reintentos ante error (def: 2)")
    crawl.add_argument("--subdomains", action="store_true",
                       help="seguir tambien los subdominios del sitio")
    crawl.add_argument("--include", action="append", default=[], metavar="REGEX",
                       help="solo paginas cuya URL coincida (repetible)")
    crawl.add_argument("--exclude", action="append", default=[], metavar="REGEX",
                       help="descartar URLs que coincidan (repetible)")

    new = parser.add_argument_group("captura avanzada")
    new.add_argument("--interact", action="store_true",
                     help="abrir desplegables y pestanas y pulsar 'ver mas'")
    new.add_argument("--responsive", action="store_true",
                     help="repetir cada pagina en tamano movil y tablet")
    new.add_argument("--render-threads", type=int, default=3, metavar="N",
                     help="navegadores en paralelo (def: 3)")
    new.add_argument("--original-html", action="store_true",
                     help="guardar el HTML del servidor en vez del renderizado")
    new.add_argument("--screenshots", action="store_true", help="captura PNG de cada pagina")
    new.add_argument("--pdf", action="store_true", help="PDF de cada pagina")
    new.add_argument("--no-replay", action="store_true",
                     help="no guardar las respuestas fetch/XHR para usarlas sin red")
    new.add_argument("--sourcemaps", action="store_true",
                     help="reconstruir el codigo fuente desde los source maps")
    new.add_argument("--login", action="store_true",
                     help="abrir un navegador para iniciar sesion antes de clonar")
    new.add_argument("--update", action="store_true",
                     help="actualizar un clon: solo se baja lo que cambio")
    new.add_argument("--resume", action="store_true",
                     help="continuar un clon interrumpido")
    new.add_argument("--archive-urls", action="store_true",
                     help="buscar tambien las paginas que archive.org conoce")
    new.add_argument("--from-archive", default="", metavar="AAAAMMDD",
                     help="clonar la copia de archive.org (para sitios caidos)")
    new.add_argument("--allow-actions", action="store_true",
                     help="seguir enlaces de cerrar sesion, carrito, borrar...")
    new.add_argument("--max-query-variants", type=int, default=80, metavar="N",
                     help="tope de ?combinaciones por ruta (def: 80)")

    exp = parser.add_argument_group("exportar (tambien sobre un clon ya hecho, con -o)")
    exp.add_argument("--zip", action="store_true", help="comprimir el clon")
    exp.add_argument("--warc", action="store_true", help="formato de archivado WARC")
    exp.add_argument("--single-file", action="store_true",
                     help="cada pagina en un unico HTML autonomo")
    exp.add_argument("--markdown", action="store_true", help="texto de cada pagina en .md")

    content = parser.add_argument_group("contenido y enlaces")
    content.add_argument("--no-assets", action="store_true",
                         help="descargar solo el HTML, sin css/js/imagenes")
    content.add_argument("--no-external-assets", action="store_true",
                         help="ignorar recursos alojados en otros dominios")
    content.add_argument("--no-deep-assets", action="store_true",
                         help="no buscar recursos dentro del JavaScript")
    content.add_argument("--no-complete", action="store_true",
                         help="no descargar los enlaces internos que queden colgando")
    content.add_argument("--complete-extra", type=int, default=1000, metavar="N",
                         help="paginas extra permitidas al completar (def: 1000)")
    content.add_argument("--complete-waves", type=int, default=6, metavar="N",
                         help="vueltas de completado (def: 6)")
    content.add_argument("--no-audit", action="store_true",
                         help="no verificar ni recuperar las referencias rotas")
    content.add_argument("--keep-original-links", action="store_true",
                         help="dejar los enlaces no clonados apuntando al sitio real")
    content.add_argument("--max-size", type=float, default=300.0, metavar="MB",
                         help="tamano maximo por archivo, 0 = sin limite (def: 300)")
    content.add_argument("--no-robots", action="store_true",
                         help="ignorar robots.txt (usalo bajo tu responsabilidad)")

    nav = parser.add_argument_group("navegacion del clon")
    nav.add_argument("--links", choices=("file", "server"), default="file",
                     help="file (def): enlaces entre archivos, el clon se abre a "
                          "doble clic y se ve completo sin servidor. "
                          "server: conserva las rutas exactas del sitio real, "
                          "necesita el servidor local (mejor para SPA con API)")
    nav.add_argument("--keep-origin", action="store_true",
                     help="no convertir las URLs absolutas del dominio en rutas locales")
    nav.add_argument("--no-hint", action="store_true",
                     help="no inyectar el aviso de 'abri con el servidor'")

    fix = parser.add_argument_group("reparacion de fallos")
    fix.add_argument("--no-repair", action="store_true",
                     help="no reintentar lo fallido con metodos alternativos")
    fix.add_argument("--repair-rounds", type=int, default=2, metavar="N",
                     help="vueltas de reparacion (def: 2)")
    fix.add_argument("--no-wayback", action="store_true",
                     help="no usar la copia de archive.org como ultimo recurso")

    check = parser.add_argument_group("control de fidelidad")
    check.add_argument("--no-check", action="store_true",
                       help="no comparar el clon con el sitio real")
    check.add_argument("--similarity", type=float, default=0.97, metavar="0-1",
                       help="parecido minimo exigido por pagina (def: 0.97)")
    check.add_argument("--check-sample", type=int, default=40, metavar="N",
                       help="paginas a comparar, 0 = todas (def: 40)")
    check.add_argument("--check-rounds", type=int, default=2, metavar="N",
                       help="reintentos de clonado por pagina floja (def: 2)")

    net = parser.add_argument_group("red")
    net.add_argument("--user-agent", default=DEFAULT_UA, metavar="UA",
                     help="User-Agent a enviar")
    net.add_argument("-H", "--header", action="append", default=[], metavar="'K: V'",
                     help="cabecera HTTP extra (repetible)")
    net.add_argument("--cookie", default="", metavar="STR",
                     help="cabecera Cookie completa")

    out = parser.add_argument_group("salida")
    out.add_argument("--serve", type=int, nargs="?", const=8000, default=0, metavar="PUERTO",
                     help="puerto del servidor local de previsualizacion")
    out.add_argument("--no-menu", action="store_true",
                     help="terminar sin mostrar el menu final")
    out.add_argument("--no-manifest", action="store_true", help="no generar el JSON")
    out.add_argument("--no-stamp", action="store_true", help="no firmar los HTML clonados")
    out.add_argument("-f", "--force", action="store_true",
                     help="sobrescribir la carpeta destino sin preguntar")
    out.add_argument("-y", "--yes", action="store_true", help="no pedir confirmacion")
    out.add_argument("-v", "--verbose", action="store_true", help="log detallado")
    out.add_argument("-q", "--quiet", action="store_true", help="salida minima")
    out.add_argument("--no-color", action="store_true", help="desactivar colores")
    out.add_argument("--ascii", action="store_true", help="forzar simbolos ASCII")
    out.add_argument("-V", "--version", action="version",
                     version="%s %s" % (APP_NAME, APP_VERSION))
    return parser


def default_output_dir(url: str) -> str:
    host = host_of(url) or "sitio"
    return "clon_" + re.sub(r"[^a-z0-9.\-]+", "_", host.replace(":", "_"))


def normalize_input_url(url: str) -> str:
    url = url.strip().strip('"').strip("'")
    if not url:
        return ""
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://", url):
        url = "https://" + url
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    if not parts.netloc:
        return ""
    if not parts.path:
        url += "/"
    return url


def wizard(ui: UI, cfg: Config) -> bool:
    """Modo asistente cuando se ejecuta sin argumentos."""
    ui.rule("ASISTENTE INTERACTIVO", "magenta")
    ui.out()
    url = ui.ask("URL del sitio a clonar:", "").strip()
    if not url:
        ui.error("No ingresaste ninguna URL.")
        return False
    cfg.url = url
    cfg.output = ui.ask("Carpeta de destino:", default_output_dir(normalize_input_url(url)))
    try:
        cfg.depth = int(ui.ask("Profundidad de navegacion:", str(cfg.depth)))
        cfg.max_pages = int(ui.ask("Maximo de paginas:", str(cfg.max_pages)))
    except ValueError:
        ui.warn("Valor invalido: uso los valores por defecto.")
    if BrowserEngine.available():
        cfg.render = ui.confirm("Usar navegador para ejecutar el JS y el scroll?", True)
    else:
        ui.info("Render con navegador no disponible.", PLAYWRIGHT_INSTALL)
        cfg.render = False
    cfg.robots = ui.confirm("Respetar robots.txt?", True)
    if ui.confirm("Modo total (sin limite de profundidad, clics, movil, codigo fuente)?", False):
        cfg.depth, cfg.max_pages = 10 ** 6, max(cfg.max_pages, 20000)
        cfg.complete_extra, cfg.complete_waves = 20000, 12
        cfg.interact = cfg.responsive = cfg.sourcemaps = True
    ui.out()
    return True


def is_clone_dir(path: str) -> bool:
    return (os.path.isfile(os.path.join(path, MANIFEST_NAME))
            or os.path.isfile(os.path.join(path, "_webcloner", "estado.json")))


def prepare_output(cfg: Config, ui: UI, force: bool) -> bool:
    """Crea (o vacia) la carpeta destino. Solo se vacia un clon anterior."""
    path = os.path.abspath(cfg.output)
    if os.path.isdir(path) and os.listdir(path) and not (cfg.update or cfg.resume):
        ui.warn("La carpeta destino ya existe y tiene contenido", shorten(path, 52))
        if not is_clone_dir(path):
            if not force and ui.confirm("No es un clon: mezclar sin borrar nada?", False):
                cfg.output = path
                return True
            ui.error("No borro una carpeta que no es un clon.", "elegi otra con -o")
            return False
        if not force and not ui.confirm("Vaciarla y continuar?", False):
            if ui.confirm("Mezclar el clon nuevo con lo que ya hay?", True):
                cfg.output = path
                return True
            ui.info("Operacion cancelada.")
            return False
        try:
            for name in os.listdir(path):
                target = os.path.join(path, name)
                shutil.rmtree(target) if os.path.isdir(target) else os.remove(target)
        except OSError as exc:
            ui.error("No se pudo vaciar la carpeta", str(exc))
            return False
    try:
        os.makedirs(os.path.join(path, "_webcloner"), exist_ok=True)
        marker = os.path.join(path, "_webcloner", "estado.json")
        if not os.path.isfile(marker) and len(os.listdir(path)) == 1:
            with open(marker, "w", encoding="utf-8") as handle:
                handle.write("{}")             # marca la carpeta como clon
    except OSError as exc:
        ui.error("No se pudo crear la carpeta destino", str(exc))
        return False
    cfg.output = path
    return True


def show_plan(ui: UI, cfg: Config) -> None:
    g = ui.g
    if cfg.render:
        motor = "Chromium headless  %s  JS + scroll" % g.dot
    elif BrowserEngine.available():
        motor = "estatico (--render para ejecutar el JS)"
    else:
        motor = "estatico (Playwright no instalado)"
    ui.panel("PLAN DE CLONADO", [
        ("URL origen", shorten(cfg.url, 56)),
        ("Destino", shorten(os.path.abspath(cfg.output), 56)),
        ("Motor", motor),
        ("-", ""),
        ("Profundidad", "sin limite" if cfg.depth >= 10 ** 6
         else "%d niveles" % cfg.depth),
        ("Limite paginas", "%d  (+%d al completar)" % (cfg.max_pages, cfg.complete_extra)),
        ("Hilos", cfg.threads),
        ("Pausa", "%.2fs" % cfg.delay if cfg.delay else "sin pausa"),
        ("Timeout", "%.0fs  %s  %d reintentos" % (cfg.timeout, g.dot, cfg.retries)),
        ("-", ""),
        ("Recursos", "si" if cfg.assets else "solo HTML"),
        ("Buscar en el JS", "si" if cfg.deep_assets else "no"),
        ("CDN externos", "si" if cfg.external_assets else "no"),
        ("Subdominios", "si" if cfg.subdomains else "no"),
        ("Navegacion", "archivos locales: se abre a doble clic"
         if cfg.link_mode == "file" else "rutas del sitio real + servidor local"),
        ("Interaccion", "desplegables, pestanas y 'ver mas'" if cfg.interact else "solo scroll"),
        ("Movil y tablet", "si" if cfg.responsive else "no"),
        ("API sin red", "si" if cfg.replay else "no"),
        ("Reparacion", "hasta 12 metodos por fallo%s" % (" + archive.org"
                                                         if cfg.wayback else "")
         if cfg.repair else "no"),
        ("Dominio en el JS", "convertido a rutas locales" if cfg.rewrite_origin
         else "se deja como esta"),
        ("Control fidelidad", "%.0f%% minimo  %s  %d paginas"
         % (cfg.check_threshold * 100, g.dot, cfg.check_sample or 0)
         if cfg.check else "no"),
        ("Sitemap.xml", "si" if cfg.sitemap else "no"),
        ("Completar enlaces", "%d vueltas" % cfg.complete_waves if cfg.complete else "no"),
        ("Control integridad", "si" if cfg.audit else "no"),
        ("Enlaces rotos", "pagina local de aviso" if cfg.offline_strict
         else "quedan al sitio original"),
        ("robots.txt", "respetado" if cfg.robots else "IGNORADO"),
        ("Tamano max.", "%.0f MB por archivo" % cfg.max_size_mb),
    ], "cyan")


# ==============================================================================
#  SECCION 14 · PUNTO DE ENTRADA
# ==============================================================================

def build_config(args) -> Config:
    if args.no_render:
        render = False
    elif args.render or args.full:
        render = True
    else:
        render = BrowserEngine.available()          # auto: si esta, se usa
    if args.bruto:                                  # sin miramientos
        args.full = True
        args.no_robots = True
        args.guess = True
        args.retries = max(args.retries, 4)
        args.guess_limit = max(args.guess_limit, 800)
    if args.from_archive:                           # el sitio vivo no se toca
        render = False
    if args.full:                                   # preset "clonalo todo"
        args.interact = args.responsive = args.sourcemaps = True
        args.deep = True
        args.max_pages = max(args.max_pages, 20000)
        args.complete_extra = max(args.complete_extra, 20000)
        args.complete_waves = max(args.complete_waves, 12)
        args.check_sample = max(args.check_sample, 120)
    profundidad = 10 ** 6 if args.deep else args.depth
    return Config(
        url=args.url or "", output=args.output, depth=profundidad,
        max_pages=args.max_pages, threads=args.threads, delay=args.delay,
        timeout=args.timeout, retries=args.retries, user_agent=args.user_agent,
        assets=not args.no_assets, external_assets=not args.no_external_assets,
        deep_assets=not args.no_deep_assets, subdomains=args.subdomains,
        robots=not args.no_robots, max_size_mb=args.max_size,
        include=args.include, exclude=args.exclude, headers=args.header,
        cookie=args.cookie, stamp=not args.no_stamp, manifest=not args.no_manifest,
        serve_port=args.serve or 0, render=render, render_wait=args.render_wait,
        scroll=not args.no_scroll, scroll_delay=args.scroll_delay,
        scroll_steps=args.scroll_steps, freeze=args.freeze,
        sitemap=not args.no_sitemap, complete=not args.no_complete,
        complete_extra=args.complete_extra, complete_waves=args.complete_waves,
        audit=not args.no_audit, offline_strict=not args.keep_original_links,
        link_mode=args.links, rewrite_origin=not args.keep_origin,
        hint=not args.no_hint, check=not args.no_check,
        check_threshold=max(0.0, min(args.similarity, 1.0)),
        check_sample=max(0, args.check_sample),
        check_rounds=max(0, args.check_rounds),
        repair=not args.no_repair, repair_rounds=max(0, args.repair_rounds),
        wayback=not args.no_wayback, guess=args.guess or args.bruto,
        guess_limit=max(0, args.guess_limit), bruto=args.bruto,
        render_threads=max(1, min(args.render_threads, 8)), interact=args.interact,
        responsive=args.responsive, original_html=args.original_html,
        screenshots=args.screenshots, pdf=args.pdf, replay=not args.no_replay,
        allow_actions=args.allow_actions, max_query_variants=max(1, args.max_query_variants),
        update=args.update, resume=args.resume, login=args.login,
        sourcemaps=args.sourcemaps, archive_urls=args.archive_urls,
        from_archive=re.sub(r"\D", "", args.from_archive), zip=args.zip, warc=args.warc,
        single_file=args.single_file, markdown=args.markdown,
    )


def clone_once(cfg: Config, ui: UI, args) -> Optional[Cloner]:
    """Prepara, confirma y ejecuta un clonado. Devuelve el Cloner o None."""
    cfg.url = normalize_input_url(cfg.url)
    if not cfg.url:
        ui.error("La URL no es valida.", "Ejemplo: https://ejemplo.com")
        return None
    if not cfg.output:
        cfg.output = default_output_dir(cfg.url)
    cfg.threads = max(1, min(cfg.threads, 32))
    cfg.depth = max(0, cfg.depth)
    cfg.max_pages = max(1, cfg.max_pages)

    if not cfg.robots:
        ui.warn("robots.txt desactivado.",
                "asegurate de tener permiso para clonar este sitio")
    if cfg.render and not BrowserEngine.available():
        ui.warn("Pediste --render pero Playwright no esta instalado.",
                PLAYWRIGHT_INSTALL)
        cfg.render = False

    show_plan(ui, cfg)
    ui.out()
    if not args.yes and not ui.confirm("Iniciar el clonado?", True):
        ui.info("Cancelado.")
        return None
    if not prepare_output(cfg, ui, args.force):
        return None
    ui.out()

    if cfg.login:
        if not BrowserEngine.available():
            ui.error("--login necesita Playwright.", PLAYWRIGHT_INSTALL)
            return None
        cfg.storage_state = interactive_login(cfg.url, cfg.user_agent)
        jar = [c for c in (cfg.storage_state or {}).get("cookies", [])
               if same_site("http://" + c.get("domain", "").lstrip("."), host_of(cfg.url))
               or same_site(cfg.url, c.get("domain", "").lstrip("."))]
        if jar:
            cfg.cookie = "; ".join("%s=%s" % (c["name"], c["value"]) for c in jar)
        ui.ok("Sesion capturada", "%d cookies (no se guardan en disco)" % len(jar))

    cloner = Cloner(cfg, ui)
    try:
        cloner.run()
    except KeyboardInterrupt:
        ui.clear()
        cloner.interrupted = True
        ui.warn("Clonado interrumpido.")
    except Exception as exc:
        ui.clear()
        ui.error("Error inesperado: %s" % exc, type(exc).__name__)
        if args.verbose:
            import traceback
            ui.out(traceback.format_exc())
    return cloner


def ensure_dependencies(ui: UI) -> None:
    """Si faltan playwright o requests, pregunta y los instala con pip."""
    global requests, HAS_REQUESTS
    missing = []
    if not BrowserEngine.available():
        missing.append("playwright")
    if not HAS_REQUESTS:
        missing.append("requests")
    if not missing:
        return

    names = " y ".join(missing)
    ui.warn("Falta instalar %s." % names, "sin esto el clon sale menos fiel")
    if not ui.confirm("Instalar ahora?", True):
        ui.info("Se sigue sin instalar.")
        return

    pip = [sys.executable, "-m", "pip"]
    try:
        if importlib.util.find_spec("pip") is None:
            subprocess.call([sys.executable, "-m", "ensurepip", "--upgrade"])
        failed = subprocess.call(pip + ["install"] + missing) != 0
    except (OSError, KeyboardInterrupt):
        failed = True
    if failed:
        ui.error("No se pudo instalar %s." % names,
                 "a mano: %s install %s" % (" ".join(pip), " ".join(missing)))
        return

    # pip pudo instalar en la carpeta del usuario, que quiza no existia al arrancar
    if site.ENABLE_USER_SITE:
        site.addsitedir(site.getusersitepackages())
    importlib.invalidate_caches()
    if not HAS_REQUESTS:
        try:
            import requests as module  # type: ignore
            requests, HAS_REQUESTS = module, True
        except Exception:  # pragma: no cover
            pass
    ui.ok("Instalado", names)


def main(argv: Optional[List[str]] = None) -> int:
    _enable_windows_vt()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    args = build_parser().parse_args(argv)
    color = not args.no_color and (os.environ.get("NO_COLOR") is None)
    ui = UI(color=color, quiet=args.quiet, verbose=args.verbose,
            fancy=(not args.ascii) and _unicode_ok())
    ui.banner()

    if sys.stdin.isatty() and not args.yes:         # nunca instala sin preguntar
        ensure_dependencies(ui)

    if args.serve and not args.url:                 # modo solo servidor
        serve_clone(args.output or ".", args.serve, ui)
        return 0

    cfg = build_config(args)
    if args.output and not args.url and (cfg.zip or cfg.warc or cfg.single_file
                                         or cfg.markdown):      # solo exportar
        run_exports(cfg, ui, os.path.abspath(args.output))
        return 0
    interactive = sys.stdin.isatty() and not args.no_menu

    if not cfg.url:
        if not interactive:
            ui.error("Falta la URL.", "Usa: webcloner https://ejemplo.com  (o --help)")
            return 2
        if not wizard(ui, cfg):
            return 2

    last: Optional[Cloner] = None
    while True:
        cloner = clone_once(cfg, ui, args)
        if cloner is None:
            return 1 if last is None else 0
        last = cloner
        manifest_path = write_manifest(cloner) if cfg.manifest else ""
        final_report(cloner, manifest_path)
        run_exports(cfg, ui, cfg.output)

        if cfg.serve_port and not interactive:
            serve_clone(cfg.output, cfg.serve_port, ui)
        if not interactive:
            break

        action, nueva = post_menu(ui, cfg, cloner)
        if action != "again":
            break
        cfg.url = nueva
        cfg.output = ""                             # carpeta nueva para el sitio nuevo
        ui.out()

    ui.out(" " + ui.t("Listo. Gracias por usar %s." % APP_NAME, "silver"))
    ui.out()
    return 0 if (last and (last.stats.pages or last.stats.assets)) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n Interrumpido.")
        sys.exit(130)
