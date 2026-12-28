# WebCloner

Clonador de sitios web en Python: descarga un sitio completo (HTML, CSS, JS, imágenes, fuentes, media) y reescribe los enlaces para que la copia funcione offline.

## Qué hace

**Captura**
- Render real en navegador (JavaScript, scroll, lazy-load), varios en paralelo.
- `--interact`: abre desplegables y pestañas y pulsa "ver más". `--responsive`: repite en móvil y tablet.
- Guarda las respuestas `fetch`/XHR (incluido POST) y las reproduce sin red.
- Estilos creados por JavaScript, shadow DOM, canvas (con `--freeze`), vídeo completo.
- `--login`: inicias sesión tú en una ventana y clona lo que ve tu usuario.

**Descubrimiento de páginas**
- Enlaces, sitemap (también `.gz`), robots.txt, RSS/Atom, `llms.txt`, API de WordPress, Shopify, Next.js.
- `--guess` (rutas típicas) y `--archive-urls` (lo que archive.org conoce).

**Robustez**
- Reintentos, respeto de `Retry-After`, reparación por varias vías, archive.org como último recurso.
- `--resume` continúa un clon interrumpido y `--update` solo baja lo que cambió.
- No sigue enlaces de cerrar sesión, carrito o borrado, y evita bucles de URLs.
- `--from-archive AAAAMMDD`: recupera un sitio caído desde archive.org.

**Salidas**
- Carpeta navegable con doble clic o con servidor local.
- `--zip`, `--warc`, `--single-file`, `--markdown`, `--screenshots`, `--pdf`, `--sourcemaps`.

## Instalación

Funciona solo con Python. Para el render con navegador (muy recomendado) usa `playwright` y `requests`: si faltan, al abrirlo te pregunta y los instala. También a mano:

```
pip install playwright requests
```

Usa el Edge o Chrome que ya tengas. Si no hay ninguno: `python -m playwright install chromium`.

## Uso

```
python webcloner.py https://ejemplo.com
python webcloner.py https://ejemplo.com -A --zip            # todo lo posible
python webcloner.py https://mi-sitio.com --login            # detrás de tu usuario
python webcloner.py https://ejemplo.com -o clon --update    # actualizar
python webcloner.py -o clon --single-file --markdown        # exportar un clon hecho
python webcloner.py --help
```

Sin argumentos abre un asistente interactivo.

`-A` no pone límite de profundidad y llega hasta 20000 páginas: en sitios enormes, usa `-d` y `-p` sin `-A`.

## Límites

- No salta CAPTCHAs ni protecciones anti-bots.
- Lo que solo existe en el servidor (búsquedas, pagos, envíos) no funciona offline.
- Un clon hecho con `--login` puede contener datos personales: no lo compartas.

## Pruebas

```
python tests/test_clone.py
```

Levanta un sitio local con los casos difíciles, lo clona y abre el resultado sin red.

## Uso responsable

Clona únicamente sitios propios o con autorización explícita. Respeta los términos de servicio, el copyright y las leyes aplicables.

## Licencia

[MIT](LICENSE)
