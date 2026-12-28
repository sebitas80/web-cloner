"""
Motor de render. La API sincrona de Playwright solo se puede usar desde el hilo
que la creo, asi que cada navegador vive en su propio hilo y recibe trabajos por
una cola: render() se puede llamar desde cualquier hilo, y hay varios a la vez.
"""
from __future__ import annotations

import queue
import threading
from concurrent.futures import Future, TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from typing import List, Optional, Tuple
from urllib.parse import urldefrag, urlsplit

PLAYWRIGHT_INSTALL = "pip install playwright   (usa tu Edge o Chrome instalado)"


@dataclass
class RenderResult:
    """Resultado de renderizar una pagina en el navegador."""
    html: str = ""
    original: str = ""                 # HTML tal como lo mando el servidor
    final_url: str = ""
    resources: List[Tuple[str, bytes, str]] = field(default_factory=list)
    api: List[Tuple[str, str, bytes, int, str, bytes]] = field(default_factory=list)
    partial: List[str] = field(default_factory=list)      # respuestas 206: bajar enteras
    screenshot: bytes = b""
    pdf: bytes = b""
    error: str = ""
    ok: bool = False
    unstable: bool = False             # al volver a ejecutar su JS cambia (duplica o borra)


MEASURE_JS = """() => [document.body ? document.body.innerText.replace(/\\s+/g, '').length : 0,
                     document.body ? document.body.getElementsByTagName('*').length : 0]"""

SCROLL_JS = """
async (cfg) => {
  const sleep = (ms) => new Promise(r => setTimeout(r, ms));
  document.querySelectorAll('img[loading="lazy"],iframe[loading="lazy"]')
          .forEach(el => el.loading = 'eager');
  const height = () => Math.max(
      document.body ? document.body.scrollHeight : 0,
      document.documentElement ? document.documentElement.scrollHeight : 0);
  const step = Math.max(window.innerHeight * 0.75, 320);
  let y = 0, guard = 0;
  while (y < height() && guard < cfg.maxSteps) {
    window.scrollTo(0, y);
    window.dispatchEvent(new Event('scroll'));
    await sleep(cfg.delay);
    y += step;
    guard++;
  }
  window.scrollTo(0, height());
  await sleep(cfg.delay * 2);
  window.scrollTo(0, 0);
  window.dispatchEvent(new Event('scroll'));
  await sleep(220);
}
"""

FORCE_ASSETS_JS = """
() => {
  const pick = (el, names) => {
    for (const n of names) { const v = el.getAttribute(n); if (v) return v; }
    return null;
  };
  document.querySelectorAll('img,source,video,iframe').forEach(el => {
    const v = pick(el, ['data-src','data-original','data-lazy-src','data-lazy']);
    if (v && !el.getAttribute('src')) el.setAttribute('src', v);
    const s = pick(el, ['data-srcset','data-lazy-srcset']);
    if (s && !el.getAttribute('srcset')) el.setAttribute('srcset', s);
  });
}
"""

# Abre desplegables, recorre pestanas y pulsa "ver mas". Nunca toca formularios,
# enlaces que navegan ni botones que suenen a accion (comprar, borrar, salir...).
INTERACT_JS = r"""
async () => {
  const sleep = (ms) => new Promise(r => setTimeout(r, ms));
  const danger = /(delete|remove|log ?out|sign ?out|salir|cerrar sesi|eliminar|borrar|comprar|buy|pay|pagar|cart|carrito|agregar|a[nñ]adir|enviar|send|submit|subscri|suscri)/i;
  const safe = (el) => {
    if (el.closest('form')) return false;
    const href = el.tagName === 'A' ? el.getAttribute('href') : null;
    if (href && !/^(#|javascript:)/i.test(href)) return false;
    return !danger.test((el.innerText || '') + ' ' + (el.getAttribute('aria-label') || ''));
  };
  const click = async (el, ms) => { try { el.click(); } catch (e) {} await sleep(ms); };

  const closed = [...document.querySelectorAll('details:not([open])')];
  closed.forEach(d => d.open = true);
  await sleep(200);
  closed.forEach(d => d.open = false);

  for (const el of [...document.querySelectorAll('[aria-expanded="false"]')].filter(safe).slice(0, 25)) {
    await click(el, 150);
    if (el.getAttribute('aria-expanded') === 'true') await click(el, 80);
  }
  const tabs = [...document.querySelectorAll('[role="tab"]')].filter(safe).slice(0, 30);
  const selected = tabs.filter(t => t.getAttribute('aria-selected') === 'true');
  for (const t of tabs) await click(t, 150);
  for (const t of selected) await click(t, 80);

  const more = /^\s*(load more|show more|view more|see more|ver m[aá]s|cargar m[aá]s|mostrar m[aá]s)\b/i;
  for (let i = 0; i < 10; i++) {
    const btn = [...document.querySelectorAll('button,[role="button"],a:not([href]),a[href="#"]')]
      .find(el => el.offsetParent !== null && more.test(el.innerText || '') && safe(el));
    if (!btn) break;
    await click(btn, 700);
  }
}
"""

# Los estilos que el JS mete con insertRule() o adoptedStyleSheets no salen en el
# HTML guardado: se escriben en etiquetas <style> para que no se pierdan.
CSSOM_JS = """
() => {
  const text = (sheet) => [...sheet.cssRules].map(r => r.cssText).join('\\n');
  for (const s of document.querySelectorAll('style')) {
    try {
      if (!s.textContent.trim() && s.sheet && s.sheet.cssRules.length) s.textContent = text(s.sheet);
    } catch (e) {}
  }
  const adopted = [...(document.adoptedStyleSheets || [])];
  if (adopted.length) {
    const st = document.createElement('style');
    st.setAttribute('data-wc-cssom', '');
    st.textContent = adopted.map(text).join('\\n');
    (document.head || document.documentElement).appendChild(st);
  }
}
"""

# Web components: el contenido del shadow DOM se guarda como <template shadowrootmode>.
SHADOW_JS = """
() => {
  const roots = [];
  const walk = (n) => n.querySelectorAll('*').forEach(el => {
    if (el.shadowRoot) { roots.push(el.shadowRoot); walk(el.shadowRoot); }
  });
  walk(document);
  const html = document.documentElement;
  if (!roots.length || !html.getHTML) return null;
  const attrs = [...html.attributes].map(a => ' ' + a.name + '="' +
      a.value.replace(/&/g, '&amp;').replace(/"/g, '&quot;') + '"').join('');
  return '<!DOCTYPE html><html' + attrs + '>' + html.getHTML({shadowRoots: roots}) + '</html>';
}
"""

# Con el JS congelado un <canvas> queda en blanco: se cambia por su imagen.
CANVAS_JS = """
() => document.querySelectorAll('canvas').forEach(c => {
  try {
    const img = document.createElement('img');
    img.src = c.toDataURL('image/png');
    for (const a of c.attributes) if (a.name !== 'src') img.setAttribute(a.name, a.value);
    img.setAttribute('width', c.width); img.setAttribute('height', c.height);
    c.replaceWith(img);
  } catch (e) {}
})
"""


def launch(playwright, headless: bool = True):
    """Chromium de Playwright si esta descargado; si no, el Edge o Chrome del sistema."""
    args = ["--disable-dev-shm-usage", "--mute-audio"]
    last: Optional[Exception] = None
    for channel in (None, "msedge", "chrome"):
        try:
            options = {"headless": headless, "args": args}
            if channel:
                options["channel"] = channel
            return playwright.chromium.launch(**options)
        except Exception as exc:
            last = exc
    raise last  # type: ignore[misc]


def interactive_login(url: str, user_agent: str) -> Optional[dict]:
    """
    Abre una ventana visible para que la persona inicie sesion ella misma.
    Devuelve las cookies y el almacenamiento de esa sesion (solo en memoria).
    """
    box: dict = {}

    def run() -> None:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = launch(p, headless=False)
            context = browser.new_context(user_agent=user_agent)
            context.new_page().goto(url, wait_until="domcontentloaded", timeout=60000)
            input("\n  Inicia sesion en la ventana del navegador y despues pulsa ENTER aqui... ")
            box["state"] = context.storage_state()
            browser.close()

    worker = threading.Thread(target=run, name="wc-login")
    worker.start()
    worker.join()
    return box.get("state")


class BrowserEngine:
    """Grupo de navegadores headless, uno por hilo."""

    def __init__(self, cfg, ui) -> None:
        self.cfg = cfg
        self.ui = ui
        self.ready = False
        self.size = max(1, getattr(cfg, "render_threads", 3))
        self._jobs: "queue.Queue" = queue.Queue()
        self._threads: List[threading.Thread] = []
        self._error = ""

    @staticmethod
    def available() -> bool:
        try:
            import playwright.sync_api  # noqa: F401
            return True
        except Exception:
            return False

    # -- ciclo de vida --------------------------------------------------------
    def start(self) -> bool:
        if not self.available():
            self.ui.warn("Playwright no esta instalado.", PLAYWRIGHT_INSTALL)
            return False
        started: List[threading.Event] = []
        for index in range(self.size):
            event = threading.Event()
            thread = threading.Thread(target=self._serve, args=(event,), daemon=True,
                                      name="wc-browser-%d" % index)
            thread.start()
            self._threads.append(thread)
            started.append(event)
        for event in started:
            event.wait(90)
        self.ready = any(t.is_alive() for t in self._threads) and not self._error
        if not self.ready:
            self.ui.warn("No se pudo abrir el navegador.", self._error[:120])
            self.ui.info("Instalalo con:", "python -m playwright install chromium")
            self.stop()
        return self.ready

    def _serve(self, started: threading.Event) -> None:
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                browser = launch(p)
                headers = self.cfg.extra_headers()
                private = {k.lower(): headers.pop(k) for k in list(headers)
                           if k.lower() in ("cookie", "authorization")}
                options = dict(viewport={"width": 1680, "height": 1050}, locale="es-AR",
                               user_agent=self.cfg.user_agent,
                               ignore_https_errors=True, service_workers="block",
                               extra_http_headers=headers or None)
                if self.cfg.storage_state:
                    options["storage_state"] = self.cfg.storage_state
                context = browser.new_context(**options)
                context.set_default_timeout(self.cfg.timeout * 1000)
                if private and not self.cfg.storage_state:
                    self._add_credentials(context, private)
                started.set()
                while True:
                    job = self._jobs.get()
                    if job is None:
                        break
                    url, light, future = job
                    try:
                        future.set_result(self._render(context, url, light))
                    except BaseException as exc:            # nunca dejar colgado al que espera
                        future.set_result(RenderResult(error=str(exc)[:160]))
                browser.close()
        except Exception as exc:
            self._error = (str(exc).strip().splitlines() or [type(exc).__name__])[0]
        finally:
            started.set()

    def _add_credentials(self, context, private: dict) -> None:
        """Cookie y Authorization solo para el propio sitio, nunca para terceros."""
        site = urlsplit(self.cfg.url)
        pairs = [p.strip().partition("=") for p in private.get("cookie", "").split(";")]
        cookies = [{"name": n, "value": v, "url": "%s://%s/" % (site.scheme, site.netloc)}
                   for n, sep, v in pairs if sep and n]
        if cookies:
            context.add_cookies(cookies)
        if "authorization" in private:
            context.route(
                lambda url: urlsplit(url).netloc == site.netloc,
                lambda route: route.continue_(headers=dict(
                    route.request.headers, authorization=private["authorization"])))

    def stop(self) -> None:
        self.ready = False
        for _ in self._threads:
            self._jobs.put(None)
        for thread in self._threads:
            thread.join(timeout=15)
        self._threads = []

    # -- render ---------------------------------------------------------------
    def render(self, url: str, light: bool = False) -> RenderResult:
        """light: solo el HTML (para comparar), sin capturas, PDF ni otros tamanos."""
        if not self.ready:
            return RenderResult(error="navegador no disponible")
        future: Future = Future()
        self._jobs.put((url, light, future))
        while True:
            try:
                return future.result(timeout=1.0)
            except FutureTimeout:
                if not self.ready or not any(t.is_alive() for t in self._threads):
                    return RenderResult(error="navegador cerrado")

    def _render(self, context, url: str, light: bool = False) -> RenderResult:
        cfg = self.cfg
        result = RenderResult()
        page = context.new_page()
        responses: List = []

        def step(fn) -> None:
            try:
                fn()
            except Exception:
                pass

        try:
            page.on("response", responses.append)
            page.on("dialog", lambda d: d.dismiss())
            page.on("popup", lambda p: p.close())
            status = 0
            try:
                response = page.goto(url, wait_until="domcontentloaded",
                                     timeout=int(cfg.timeout * 1000))
                status = response.status if response else 0
            except Exception as exc:                        # se rescata lo que haya cargado
                result.error = str(exc).strip().splitlines()[0][:160]
            self._settle(page)
            step(lambda: page.evaluate(FORCE_ASSETS_JS))
            if cfg.scroll:
                step(lambda: page.evaluate(SCROLL_JS, {"delay": cfg.scroll_delay,
                                                       "maxSteps": cfg.scroll_steps}))
                self._settle(page)
            if cfg.interact:
                before = page.url
                step(lambda: page.evaluate(INTERACT_JS))
                if page.url.split("#")[0] != before.split("#")[0]:
                    step(lambda: page.go_back())
                self._settle(page)
            if cfg.responsive and not light:                # imagenes de movil y tablet
                for width, height in ((390, 844), (820, 1180)):
                    step(lambda: page.set_viewport_size({"width": width, "height": height}))
                    step(lambda: page.evaluate(SCROLL_JS, {"delay": 60, "maxSteps": 30}))
                    self._settle(page, short=True)
                step(lambda: page.set_viewport_size({"width": 1680, "height": 1050}))
                self._settle(page, short=True)
            if cfg.screenshots and not light:
                step(lambda: setattr(result, "screenshot", page.screenshot(full_page=True)))
            if cfg.pdf and not light:
                step(lambda: setattr(result, "pdf", page.pdf(print_background=True)))
            step(lambda: page.evaluate(CSSOM_JS))
            if cfg.freeze:
                step(lambda: page.evaluate(CANVAS_JS))
            step(lambda: setattr(result, "html", page.evaluate(SHADOW_JS) or ""))
            if not result.html:
                result.html = page.content()
            result.final_url = page.url or url
            result.ok = (bool(result.html) and status < 400      # un 404 no es una pagina
                         and not result.final_url.startswith("chrome-error:"))
            if status >= 400:
                result.error = "HTTP %d" % status
            self._collect(responses, result)
            if (result.ok and not light and not cfg.freeze and not cfg.original_html
                    and result.original and "<script" in result.html):
                before = page.evaluate(MEASURE_JS)
                result.unstable = self._changes_on_reload(context, result, before)
        except Exception as exc:
            result.error = str(exc).strip().splitlines()[0][:160] if str(exc) else type(exc).__name__
        finally:
            step(page.close)
        return result

    def _changes_on_reload(self, context, result: RenderResult, before) -> bool:
        """
        Abre el HTML que se va a guardar como si fuera la pagina: si su JS vuelve
        a anadir el contenido (o lo borra), el clon no se veria igual.
        """
        page = context.new_page()
        try:
            page.on("dialog", lambda d: d.dismiss())
            page.route(lambda u: u == result.final_url,
                       lambda route: route.fulfill(status=200, body=result.html,
                                                   content_type="text/html; charset=utf-8"))
            page.goto(result.final_url, wait_until="domcontentloaded",
                      timeout=int(self.cfg.timeout * 1000))
            self._settle(page, short=True)
            text, nodes = page.evaluate(MEASURE_JS)
            return (text > before[0] * 1.1 + 20 or text < before[0] * 0.7
                    or nodes > before[1] * 1.15 + 5)
        except Exception:
            return False
        finally:
            try:
                page.close()
            except Exception:
                pass

    def _settle(self, page, short: bool = False) -> None:
        """Espera a que la red y las fuentes se calmen."""
        wait = min(self.cfg.render_wait, 1500) if short else self.cfg.render_wait
        try:
            page.wait_for_load_state("networkidle", timeout=wait)
            pause = 150
        except Exception:
            pause = min(wait, 1200)
        for fn in (lambda: page.evaluate("() => document.fonts ? document.fonts.ready.then(() => 1) : 1"),
                   lambda: page.wait_for_timeout(pause)):
            try:
                fn()
            except Exception:
                pass

    def _collect(self, responses: List, result: RenderResult) -> None:
        """Lee lo que pidio el navegador: recursos, llamadas a la API y trozos 206."""
        seen = set()
        main = urldefrag(result.final_url)[0]
        for response in responses:
            try:
                url = response.url
                request = response.request
                kind = request.resource_type
                method = request.method
                if not url.startswith(("http://", "https://")):
                    continue
                if kind in ("websocket", "eventsource", "ping", "preflight"):
                    continue
                if kind == "document":                      # las paginas las trata el rastreador
                    if urldefrag(url)[0] == main and method == "GET" and response.status < 400:
                        result.original = response.body().decode("utf-8", "replace")
                    continue
                if response.status == 206:
                    result.partial.append(url)
                    continue
                if response.status >= 300 or response.status == 204:
                    continue
                ctype = response.header_value("content-type") or ""
                if kind in ("xhr", "fetch"):
                    body = response.body()
                    result.api.append((method, url, request.post_data_buffer or b"",
                                       response.status, ctype, body))
                    if method != "GET":
                        continue
                if method != "GET" or url in seen:
                    continue
                seen.add(url)
                body = response.body()
                if body:
                    result.resources.append((url, body, ctype))
            except Exception:
                continue
