# WebCloner

Clonador de sitios web en Python: descarga un sitio completo (HTML, CSS, JS, imágenes, fuentes, media) y reescribe los enlaces para que la copia funcione offline.

- Render real con Chromium (JavaScript, scroll, lazy-load) si Playwright está instalado.
- Rastreo multihilo, sitemap, completado de enlaces y reparación de descargas fallidas.
- Control de fidelidad contra el sitio real.
- Servidor local con las mismas rutas que el original.

## Uso

```
python webcloner.py https://ejemplo.com
python webcloner.py --help
```

Sin argumentos abre un asistente interactivo.

Opcionales (recomendados):

```
pip install requests playwright
python -m playwright install chromium
```

## Uso responsable

Clona únicamente sitios propios o con autorización explícita. Respeta los términos de servicio, el copyright y las leyes aplicables.

## Licencia

[MIT](LICENSE)
