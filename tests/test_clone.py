"""
Clona el sitio de prueba y comprueba el resultado, incluso abriendolo en un
navegador SIN red.  Uso:  python tests/test_clone.py [ruta/a/webcloner.py]
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import unquote, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fixture_site as fixture  # noqa: E402

TOOL = os.path.abspath(sys.argv[1] if len(sys.argv) > 1
                       else os.path.join(HERE, "..", "webcloner.py"))
results = []


def check(name, ok):
    results.append((name, bool(ok)))
    print("  %s  %s" % ("OK  " if ok else "FALLA", name), flush=True)


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def clone(site, out, *extra):
    return subprocess.run(
        [sys.executable, TOOL, site.url, "-o", out, "-y", "-f", "--no-menu",
         "--no-wayback", "--ascii", "--no-color", "-d", "3"] + list(extra),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=600, stdin=subprocess.DEVNULL)


def broken_refs(root):
    """Referencias locales de HTML/CSS que no existen en disco."""
    broken = []
    for base, _, files in os.walk(root):
        if "_webcloner" in base:
            continue
        for name in files:
            if not name.endswith((".html", ".css")):
                continue
            text = read(os.path.join(base, name))
            text = re.sub(r"(?is)<script\b[^>]*>.*?</script>|<!--.*?-->", "", text)
            refs = re.findall(r"""(?:src|href|data-src)="([^"]+)\"""", text)
            refs += re.findall(r"""url\("([^"]+)"\)""", text)
            for ref in refs:
                if re.match(r"^(https?:|//|data:|#|mailto:)", ref):
                    continue
                target = unquote(ref.split("#")[0].split("?")[0])
                if not target:
                    continue
                start = root if target.startswith("/") else base
                if not os.path.exists(os.path.join(start, target.lstrip("/"))):
                    broken.append("%s -> %s" % (name, ref))
    return broken


def offline(out, render):
    """Abre el clon por file:// sin red y mira que se ve de verdad."""
    try:
        from playwright.sync_api import sync_playwright
        sys.path.insert(0, os.path.join(HERE, ".."))
        from wclib.browser import launch
    except ImportError:
        print("  (sin playwright: se salta la prueba en navegador)")
        return
    with sync_playwright() as p:
        browser = launch(p)
        page = browser.new_page()
        page.route(re.compile(r"^https?://"), lambda route: route.abort())
        page.goto("file:///" + os.path.join(out, "index.html").replace(os.sep, "/"))
        page.wait_for_timeout(1500)
        css = page.evaluate("getComputedStyle(document.body).backgroundColor")
        check("offline: la hoja de estilos se aplica", css == "rgb(1, 2, 3)")
        check("offline: imagenes visibles", page.evaluate(
            "['set','lazy','svg'].every(i => document.getElementById(i).naturalWidth > 0)"))
        check("offline: contenido generado por JS", "generado por JavaScript"
              in page.inner_text("body"))
        check("offline: datos de la API (GET)", page.inner_text("#api") == "uno,dos,p1")
        if render:          # sin navegador no hay forma de ver las llamadas POST
            check("offline: datos de la API (POST)",
                  page.inner_text("#post-api") == "hola por POST")
        page.click("#about")
        page.wait_for_timeout(500)
        check("offline: la navegacion entre paginas funciona",
              "Sobre nosotros" in page.inner_text("body"))
        page.goto("file:///" + os.path.join(out, "lista.html").replace(os.sep, "/"))
        page.wait_for_timeout(500)
        check("offline: el contenido creado por JS no se duplica",
              page.locator("p.q").count() == 3)
        browser.close()


def extras(site, out):
    """Exportaciones, reanudar/actualizar y cookies."""
    run = subprocess.run([sys.executable, TOOL, "-o", out, "--zip", "--warc", "--markdown",
                          "--single-file", "--ascii"], capture_output=True, text=True,
                         encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
    exported = os.path.join(out, "_webcloner", "exportado")
    for name in ("clon.zip", "clon.warc.gz", "markdown/index.md", "un-archivo/index.html"):
        check("exporta " + name, os.path.isfile(os.path.join(exported, *name.split("/"))))
    single = read(os.path.join(exported, "un-archivo", "index.html"))
    check("el archivo unico lleva el CSS y las imagenes dentro",
          "rgb(1, 2, 3)" in single and "data:image/png;base64," in single)
    before = read(os.path.join(out, "about.html"))
    run = clone(site, out, "--no-render", "--update")
    check("--update conserva el clon", run.returncode == 0 and before
          and "Sobre nosotros" in read(os.path.join(out, "about.html"))
          and not broken_refs(out))
    del site.hits[:]
    run = clone(site, out, "--no-render", "--resume", "--no-check")
    check("--resume no vuelve a bajar las imagenes",
          run.returncode == 0 and not any(h.startswith("/img/") for h in site.hits))


def main():
    work = tempfile.mkdtemp(prefix="wc-test-")
    try:
        for mode, extra in (("estatico", ["--no-render"]), ("render", ["--render"])):
            print("\n== modo %s ==" % mode)
            site = fixture.Site()
            out = os.path.join(work, mode)
            run = clone(site, out, *extra)
            index = read(os.path.join(out, "index.html"))
            check("termina sin errores", run.returncode == 0 and "Traceback" not in run.stdout
                  and "Error inesperado" not in run.stdout)
            if mode == "render":
                check("el navegador renderiza de verdad",
                      re.search(r"\(([1-9]\d*) renderizadas\)", run.stdout))
                video = os.path.join(out, "media", "clip.mp4")
                check("video completo (no el trozo 206)", os.path.isfile(video)
                      and os.path.getsize(video) == len(fixture.VIDEO))
                check("CSS inyectado por JS queda en el HTML",
                      re.search(r"<style[^>]*>[^<]*\.inyectado", index))
            check("sin referencias locales rotas", not broken_refs(out))
            for item in broken_refs(out)[:6]:
                print("        " + item)
            check("sin integrity/crossorigin que bloqueen file://",
                  index and "integrity=" not in index and "crossorigin" not in index)
            check("srcset con comas intacto y descargado", all(
                os.path.isfile(os.path.join(out, "img", d, "a.png"))
                for d in ("w_1,h_1", "w_2,h_2")))
            check("recurso dentro de un SVG", os.path.isfile(os.path.join(out, "img", "in-svg.png")))
            check("icono del webmanifest", os.path.isfile(os.path.join(out, "img", "pwa.png")))
            check("fuente con parentesis en el nombre",
                  os.path.isfile(os.path.join(out, "fonts", "a(1).woff2")))
            check("sitemap .gz leido", os.path.isfile(os.path.join(out, "solo-sitemap.html")))
            check("no visita /logout", "/logout" not in site.hits)
            check("un recurso con error 404 no se guarda",
                  not os.path.exists(os.path.join(out, "falta")))
            check("dominio parecido no se corrompe", site.host + ".evil.invalid/x" in index)
            sig = [read(os.path.join(out, "nivel", "%d.html" % n)) for n in (1, 2, 3)]
            last = next((t for t in reversed(sig) if t), "")
            link = re.search(r'id="sig" href="([^"]+)"', last)
            check("enlace no clonado sigue siendo valido", link and (
                link.group(1).startswith("http") or os.path.isfile(os.path.join(
                    out, "nivel", unquote(urlsplit(link.group(1)).path)))))
            offline(out, mode == "render")
            if mode == "estatico":
                extras(site, out)
            site.close()
        print("\n== seguridad ==")
        site = fixture.Site()
        precious = os.path.join(work, "documentos")
        os.makedirs(precious)
        with open(os.path.join(precious, "importante.txt"), "w") as f:
            f.write("no borrar")
        clone(site, precious, "--no-render")
        check("-f no vacia una carpeta que no es un clon",
              os.path.isfile(os.path.join(precious, "importante.txt")))
        site.close()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    passed = sum(ok for _, ok in results)
    print("\n%d de %d comprobaciones OK" % (passed, len(results)))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
