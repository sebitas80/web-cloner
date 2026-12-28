// La carta se pide a la "API" y se dibuja con JavaScript.
var caja = document.querySelector('[data-lista]');

function pintar(lista) {
  caja.innerHTML = lista.map(function (p) {
    return '<article class="tarjeta"><img src="img/' + p.tipo + '.svg" alt="">' +
      '<h3>' + p.nombre + '</h3><p>' + p.detalle + '</p><b>' + p.precio + ' €</b></article>';
  }).join('');
}

if (caja) {
  fetch('api/carta.json').then(function (r) { return r.json(); }).then(function (datos) {
    pintar(caja.dataset.lista === 'favoritos' ? datos.slice(0, 3) : datos);
    document.querySelectorAll('[data-filtro]').forEach(function (boton) {
      boton.onclick = function () {
        document.querySelector('.filtros .on').classList.remove('on');
        boton.classList.add('on');
        var f = boton.dataset.filtro;
        pintar(datos.filter(function (p) { return f === 'todo' || p.tipo === f; }));
      };
    });
  });
}
