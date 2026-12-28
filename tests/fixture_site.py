"""Sitio local con los casos dificiles que un clonador tiene que resolver."""
import base64
import gzip
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhWpN1QAAAABJRU5ErkJggg==")
VIDEO = bytes(range(256)) * 4096                       # 1 MB, admite Range
CSS = ('body{background:rgb(1, 2, 3)}\n'
       '@font-face{font-family:x;src:url("/fonts/a(1).woff2")}\n'
       '.hero{background-image:url(/img/bg.png)}\n'
       '@font-face{font-family:y;src:url("/falta/y.eot")}\n')

HEAD = ('<!DOCTYPE html><html><head><meta charset="utf-8"><title>%s</title>'
        '<link rel="stylesheet" href="/css/main.css" integrity="sha256-%s" crossorigin="anonymous">')
SRI = base64.b64encode(hashlib.sha256(CSS.encode()).digest()).decode()


def page(title, body, head=""):
    return (HEAD % (title, SRI)) + head + "</head><body>" + body + "</body></html>"


INDEX = page("Inicio", """
<h1 class="hero">Portada</h1>
<a id="about" href="/about">Nosotros</a>
<a id="post" href="/blog/post">Articulo</a>
<a id="deep" href="/nivel/1">Niveles</a>
<a id="otro" href="http://otro.invalid/?ref=//__HOST__.evil.invalid/x">Otro dominio</a>
<a href="/logout">Salir</a>
<a href="/lista">Lista</a>
<a href="/captcha">Formulario</a>
<img id="set" src="/img/w_1,h_1/a.png" srcset="/img/w_1,h_1/a.png 1x, /img/w_2,h_2/a.png 2x">
<img id="lazy" data-src="/img/lazy.png" loading="lazy">
<img id="svg" src="/img/icon.svg">
<video id="v" src="/media/clip.mp4" preload="auto" muted></video>
<div id="js"></div><div id="api"></div><div id="post-api"></div>
<div class="inyectado">estilo inyectado</div>
<script src="/js/app.js"></script>
""", '<link rel="manifest" href="/site.webmanifest">')

APP_JS = """
document.querySelectorAll('img[data-src]').forEach(i => { i.src = i.getAttribute('data-src'); });
document.getElementById('js').textContent = 'contenido generado por JavaScript';
var s = document.createElement('style'); document.head.appendChild(s);
s.sheet.insertRule('.inyectado{color:rgb(9, 8, 7)}');
fetch('/api/items?page=1').then(r => r.json()).then(d => {
  document.getElementById('api').textContent = d.items.join(',');
}).catch(e => { document.getElementById('api').textContent = 'ERROR'; });
fetch('/api/graphql', {method: 'POST', headers: {'Content-Type': 'application/json'},
  body: JSON.stringify({query: '{saludo}'})}).then(r => r.json()).then(d => {
  document.getElementById('post-api').textContent = d.data.saludo;
}).catch(e => { document.getElementById('post-api').textContent = 'ERROR'; });
"""


class Site:
    def __init__(self):
        self.hits = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.port = self.server.server_address[1]
        self.host = "127.0.0.1:%d" % self.port
        self.url = "http://%s/" % self.host
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def _handler(site):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def send(self, body, ctype="text/html; charset=utf-8", status=200, extra=()):
                if isinstance(body, str):
                    body = body.replace("__HOST__", site.host).encode()
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                for k, v in extra:
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                site.hits.append("POST " + self.path)
                if self.path == "/api/graphql":
                    return self.send(json.dumps({"data": {"saludo": "hola por POST"}}),
                                     "application/json")
                self.send("no", status=404)

            def do_GET(self):
                site.hits.append(self.path)
                parts = urlsplit(self.path)
                path = parts.path
                if path == "/":
                    return self.send(INDEX)
                if path == "/about":
                    return self.send(page("Nosotros", '<h1>Sobre nosotros</h1>'
                                          '<a href="/">Inicio</a> <a href="/blog/post">Post</a>'))
                if path == "/blog/post":
                    return self.send(page("Post", '<h1>Articulo</h1><a href="../about">Volver</a>'
                                          '<img src="/img/bg.png">'))
                if path.startswith("/nivel/"):
                    n = int(path.rsplit("/", 1)[1])
                    return self.send(page("Nivel %d" % n, '<h1>Nivel %d</h1>'
                                          '<a id="sig" href="/nivel/%d">Siguiente</a>' % (n, n + 1)))
                if path == "/lista":
                    return self.send(page("Lista", '<h1>Lista</h1><div id="l"></div><script>'
                        "for (var i = 0; i < 3; i++) { var p = document.createElement('p');"
                        "p.className = 'q'; p.textContent = 'elemento ' + i;"
                        "document.getElementById('l').appendChild(p); }</script>"))
                if path == "/captcha":
                    return self.send(page("Contacto", "<h1>Contacto</h1><p>Escribinos</p>",
                                          '<script src="/js/g-recaptcha.js"></script>'))
                if path == "/solo-sitemap":
                    return self.send(page("Huerfana", "<h1>Solo en el sitemap</h1>"))
                if path == "/logout":
                    return self.send("sesion cerrada")
                if path == "/css/main.css":
                    return self.send(CSS, "text/css")
                if path == "/js/app.js":
                    return self.send(APP_JS, "application/javascript")
                if path == "/js/g-recaptcha.js":
                    return self.send("", "application/javascript")
                if path == "/api/items":
                    page_n = parse_qs(parts.query).get("page", ["0"])[0]
                    return self.send(json.dumps({"items": ["uno", "dos", "p" + page_n]}),
                                     "application/json")
                if path == "/site.webmanifest":
                    return self.send(json.dumps({"icons": [{"src": "/img/pwa.png"}]}),
                                     "application/manifest+json")
                if path == "/img/icon.svg":
                    return self.send('<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4">'
                                     '<image href="/img/in-svg.png" width="4" height="4"/></svg>',
                                     "image/svg+xml")
                if path == "/sitemap.xml.gz":
                    xml = ("<urlset><url><loc>%ssolo-sitemap</loc></url></urlset>" % site.url)
                    return self.send(gzip.compress(xml.encode()), "application/gzip")
                if path == "/robots.txt":
                    return self.send("User-agent: *\nAllow: /\nSitemap: %ssitemap.xml.gz\n"
                                     % site.url, "text/plain")
                if path.startswith("/img/"):
                    return self.send(PNG, "image/png")
                if path.startswith("/fonts/"):
                    return self.send(b"wOF2font", "font/woff2")
                if path == "/media/clip.mp4":
                    rng = self.headers.get("Range")
                    if rng:
                        start = int(rng.split("=")[1].split("-")[0] or 0)
                        chunk = VIDEO[start:start + 65536]
                        return self.send(chunk, "video/mp4", 206, [
                            ("Accept-Ranges", "bytes"), ("Content-Range", "bytes %d-%d/%d"
                             % (start, start + len(chunk) - 1, len(VIDEO)))])
                    return self.send(VIDEO, "video/mp4")
                self.send("<h1>404</h1>", status=404)
        return H


if __name__ == "__main__":
    s = Site()
    print(s.url)
    threading.Event().wait()
