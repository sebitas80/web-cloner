"""
Reproduccion de API: guarda las respuestas de fetch/XHR vistas al clonar y deja
en el clon un script que las devuelve sin red (funciona tambien con doble clic).
Del cuerpo de cada peticion solo se guarda una huella, nunca el texto.
"""
from __future__ import annotations

import base64
import json
import os
import threading
from urllib.parse import urlsplit

REPLAY_REL = "_webcloner/replay.js"
MAX_BODY = 4 * 1024 * 1024
MAX_TOTAL = 60 * 1024 * 1024


def fingerprint(data: bytes) -> str:
    """FNV-1a de 32 bits (la misma cuenta que hace el script del navegador)."""
    if not data:
        return ""
    value = 0x811C9DC5
    for byte in data:
        value = ((value ^ byte) * 0x01000193) & 0xFFFFFFFF
    return "%08x" % value


class Recorder:
    def __init__(self, is_local) -> None:
        self.is_local = is_local            # url -> bool: es del sitio clonado?
        self.entries: dict = {}
        self.total = 0
        self.lock = threading.Lock()

    def add(self, method: str, url: str, request_body: bytes, status: int,
            content_type: str, body: bytes) -> None:
        if len(body) > MAX_BODY:
            return
        parts = urlsplit(url)
        key_url = url.split("#")[0]
        if self.is_local(url):
            key_url = (parts.path or "/") + ("?" + parts.query if parts.query else "")
        key = (method.upper(), key_url, fingerprint(request_body))
        with self.lock:
            if key in self.entries or self.total + len(body) > MAX_TOTAL:
                return
            self.total += len(body)
            self.entries[key] = (status, content_type, body)

    def __len__(self) -> int:
        return len(self.entries)

    def script(self) -> bytes:
        rows = [[m, u, h, status, ctype, base64.b64encode(body).decode("ascii")]
                for (m, u, h), (status, ctype, body) in self.entries.items()]
        data = json.dumps(rows).replace("</", "<\\/")
        return (_SHIM.replace("__DATA__", data)).encode("utf-8")

    def write(self, root: str) -> None:
        if not self.entries:
            return
        path = os.path.join(root, *REPLAY_REL.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(self.script())


_SHIM = r"""(function () {
  var rows = __DATA__;
  var tag = document.currentScript;
  var page = (tag && tag.getAttribute("data-page")) || location.href;
  var root = tag ? new URL("..", tag.src).href : "";
  var origin = new URL(page).origin;
  var volatile = /^(_|t|ts|cb|v|timestamp|nocache|rnd|random)$/i;
  var table = {}, loose = {}, byPath = {};

  function strip(u) {
    var i = u.indexOf("?");
    if (i < 0) return u;
    var kept = u.slice(i + 1).split("&").filter(function (p) {
      return !volatile.test(p.split("=")[0]);
    });
    return u.slice(0, i) + (kept.length ? "?" + kept.join("&") : "");
  }
  rows.forEach(function (r) {
    table[r[0] + " " + r[1] + " " + r[2]] = r;
    (loose[r[0] + " " + strip(r[1])] = loose[r[0] + " " + strip(r[1])] || []).push(r);
    if (r[0] === "GET") byPath[r[1].split("?")[0]] = r;
  });

  function keyUrl(input) {
    var href;
    try { href = new URL(input, page).href; } catch (e) { return String(input); }
    href = href.split("#")[0];
    if (root && href.indexOf(root) === 0) return "/" + href.slice(root.length);
    if (href.indexOf("file:") === 0) return href.replace(/^file:\/\/(\/[A-Za-z]:)?/, "");
    var u = new URL(href);
    if (u.origin === origin || u.host === location.host) return u.pathname + u.search;
    return href;
  }
  function bytes(body) {
    if (body == null) return new Uint8Array(0);
    if (typeof body === "string" || body instanceof URLSearchParams)
      return new TextEncoder().encode(String(body));
    if (body instanceof ArrayBuffer) return new Uint8Array(body);
    if (ArrayBuffer.isView(body)) return new Uint8Array(body.buffer, body.byteOffset, body.byteLength);
    return new Uint8Array(0);
  }
  function hash(data) {
    if (!data.length) return "";
    var h = 0x811c9dc5;
    for (var i = 0; i < data.length; i++) h = Math.imul(h ^ data[i], 16777619) >>> 0;
    return ("0000000" + h.toString(16)).slice(-8);
  }
  function find(method, input, body) {
    var url = keyUrl(input), h = hash(bytes(body));
    var hit = table[method + " " + url + " " + h];
    if (hit) return hit;
    var near = loose[method + " " + strip(url)];
    if (near && (method === "GET" || near.length === 1)) return near[0];
    return method === "GET" ? byPath[url.split("?")[0]] : undefined;
  }
  function decode(row) {
    var raw = atob(row[5]), out = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
    return out;
  }

  var realFetch = window.fetch;
  if (realFetch) window.fetch = function (input, init) {
    var req = typeof Request !== "undefined" && input instanceof Request ? input : null;
    var method = ((init && init.method) || (req && req.method) || "GET").toUpperCase();
    var row = find(method, req ? req.url : input, init && init.body);
    if (!row) return realFetch.apply(this, arguments);
    return Promise.resolve(new Response(decode(row),
      {status: row[3], headers: {"Content-Type": row[4] || "application/octet-stream"}}));
  };

  var proto = window.XMLHttpRequest && XMLHttpRequest.prototype;
  if (!proto) return;
  var realOpen = proto.open, realSend = proto.send;
  proto.open = function (method, url) {
    this.__wc = [String(method).toUpperCase(), url];
    return realOpen.apply(this, arguments);
  };
  proto.send = function (body) {
    var xhr = this, row = xhr.__wc && find(xhr.__wc[0], xhr.__wc[1], body);
    if (!row) return realSend.apply(this, arguments);
    setTimeout(function () {
      var data = decode(row), text = new TextDecoder().decode(data), value = text;
      try {
        if (xhr.responseType === "json") value = JSON.parse(text);
        else if (xhr.responseType === "arraybuffer") value = data.buffer;
        else if (xhr.responseType === "blob") value = new Blob([data], {type: row[4]});
      } catch (e) { value = null; }
      var fields = {readyState: 4, status: row[3], statusText: "OK", response: value,
                    responseText: text, responseURL: String(xhr.__wc[1])};
      Object.keys(fields).forEach(function (k) {
        Object.defineProperty(xhr, k, {configurable: true, get: function () { return fields[k]; }});
      });
      xhr.getResponseHeader = function (n) {
        return String(n).toLowerCase() === "content-type" ? row[4] : null;
      };
      xhr.getAllResponseHeaders = function () { return "content-type: " + row[4] + "\r\n"; };
      ["readystatechange", "load", "loadend"].forEach(function (n) {
        xhr.dispatchEvent(new Event(n));
      });
    }, 0);
  };
})();
"""
