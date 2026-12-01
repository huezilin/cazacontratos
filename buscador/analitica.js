(function(){
"use strict";
// ============ MEDICIÓN DE USO ============
// 1) Para la web de El Espectador: cada clic, cambio de filtro o búsqueda se empuja a window.dataLayer
//    como {event: 'cazacontratos', accion, seccion, control, valor, ...}. Si la página tiene Google Tag Manager,
//    lo recoge solo; si tiene gtag (GA4 sin Tag Manager), también se envía como evento «cazacontratos_<accion>».
//    Sin analítica conectada, esto no hace nada.
// 2) Para la prueba interna en Claude: si el artefacto tiene la base de datos activada, se cuenta cuántas veces
//    usa cada persona cada control (un documento por persona en «clics/<id>») y los editores ven el resumen al final.
// Nunca se guarda el texto que la gente escribe en los buscadores: solo si era un nombre, un número o vacío.

window.dataLayer = window.dataLayer || [];
var CONTEO = null;   // se activa si hay base de datos (prueba interna)

function limpio(s){ return String(s||'').replace(/\s+/g,' ').trim().slice(0,80); }
function seccionDe(el){
  if (el.closest('header.top')) return 'Encabezado';
  if (el.closest('.filters') && !el.closest('section')) return 'Filtros generales';
  if (el.closest('.creditos')) return 'Créditos';
  if (el.closest('.notes')) return 'Sobre los datos';
  var s = el.closest('section'); var h = s && s.querySelector('h2');
  return h ? limpio(h.childNodes[0] ? h.childNodes[0].textContent : h.textContent) : 'Otra';
}
function etiquetaDe(el){
  if (el.dataset && el.dataset.evento) return el.dataset.evento;
  if (el.tagName === 'SELECT' || el.tagName === 'INPUT'){
    var lab = el.id && document.querySelector('label[for="'+el.id+'"]');
    return limpio(lab ? lab.textContent : (el.getAttribute('aria-label') || el.id || 'campo'));
  }
  if (el.closest('.pager')) return 'Paginación';
  // Nunca se envía un dato del SECOP: los nombres de contratistas y entidades que abren el buscador, y lo que
  // está dentro de las tablas y fichas, se miden con una etiqueta fija (los nombres irían a Google si la página
  // donde se incruste tiene analítica). Solo se conservan los textos fijos de la página.
  if (el.classList && el.classList.contains('abus')) return 'Nombre que abre el buscador';
  if (el.closest('tbody, #bT, .dficha, #depFicha')){
    var t = limpio(el.textContent);
    return /^(Ver en SECOP|Cerrar ficha)$/.test(t) ? t : 'Elemento de una tabla';
  }
  return limpio(el.textContent) || el.id || el.tagName.toLowerCase();
}

function medir(accion, datos){
  var ev = Object.assign({event:'cazacontratos', accion:accion}, datos||{});
  try { window.dataLayer.push(ev); } catch(e){}
  try { if (typeof window.gtag === 'function') window.gtag('event', 'cazacontratos_'+accion, datos||{}); } catch(e){}
  if (CONTEO) CONTEO.sumar(ev);
}
window.medir = medir;

// búsquedas del buscador de contratos (lo llama panel.js con los resultados)
window.medirBusqueda = function(q, info){
  var t = String(q||'').trim();
  var tipo = !t ? 'vacía' : (/^[\d.\s-]+$/.test(t) ? 'número' : 'texto');
  if (info.atajos) tipo = 'atajo: ' + info.atajos;   // «cédula», «contrato», «entidad»…: se mide la palabra clave, no lo escrito
  medir('buscar', Object.assign({seccion:'Buscar un contrato', control:'Buscar', valor:tipo, tipo_busqueda:tipo,
    con_resultados: info.resultados > 0 ? 'sí' : 'no'}, info));
};

// clics en botones, enlaces y desplegables de la metodología
document.addEventListener('click', function(e){
  var el = e.target.closest('button, a, summary');
  if (!el || el.closest('#usoInterno')) return;
  if (el.type === 'submit') return;            // la búsqueda se mide aparte, con sus resultados
  var accion = el.tagName === 'A' ? 'enlace' : (el.tagName === 'SUMMARY' ? 'desplegable' : 'boton');
  var valor = '';
  if (accion === 'desplegable') valor = el.parentElement.open ? 'cerrar' : 'abrir';
  if (el.closest('.pager')) valor = limpio(el.textContent);
  medir(accion, {seccion:seccionDe(el), control:etiquetaDe(el), valor:valor});
}, true);

// cambios de filtros (listas desplegables) y búsquedas en las tablas (sin guardar el texto)
document.addEventListener('change', function(e){
  var el = e.target;
  if (el.closest('#usoInterno')) return;
  if (el.tagName === 'SELECT'){
    var op = el.options[el.selectedIndex];
    medir('filtro', {seccion:seccionDe(el), control:etiquetaDe(el), valor:limpio(op ? op.text : el.value)});
  } else if (el.tagName === 'INPUT' && el.type === 'search' && el.id !== 'bQ'){
    var t = el.value.trim();
    medir('buscar_tabla', {seccion:seccionDe(el), control:'Buscador de la tabla', valor: !t ? 'vacía' : (/^[\d.\s-]+$/.test(t) ? 'número' : 'texto')});
  }
}, true);

// hasta dónde baja la gente: cada sección cuenta una vez por visita
if ('IntersectionObserver' in window){
  var vistas = {};
  var io = new IntersectionObserver(function(ents){
    ents.forEach(function(en){
      if (!en.isIntersecting) return;
      var s = seccionDe(en.target);
      if (vistas[s]) return; vistas[s] = 1; io.unobserve(en.target);
      medir('ver_seccion', {seccion:s, control:'Sección vista', valor:''});
    });
  }, {threshold:0, rootMargin:'-45% 0px -45% 0px'});   // cuenta cuando la sección pasa por la mitad de la pantalla
  document.querySelectorAll('section.panel, .creditos, .notes').forEach(function(s){ io.observe(s); });
}

// ============ PRUEBA INTERNA EN CLAUDE: conteo en la base de datos del artefacto ============
function clave(ev){
  // una clave legible por control; la paginación y las secciones vistas se agrupan
  var c = ev.seccion + ' › ' + ev.control;
  if (ev.accion === 'filtro') c += ' (cambio de filtro)';
  if (ev.accion === 'desplegable') c += ' (' + (ev.valor || 'abrir') + ')';
  if (ev.accion === 'buscar') c += ' (' + ev.tipo_busqueda + (ev.con_resultados === 'no' ? ', sin resultados' : '') + ')';
  if (ev.accion === 'buscar_tabla') c += ' (' + ev.valor + ')';
  return c.slice(0,140);
}

var C = window.claude;
if (C && typeof C.use === 'function'){
  Promise.all([C.use('db'), C.use('user')]).then(function(r){
    var db = r[0], user = r[1];
    if (!db || !user) return;
    return user.id().then(function(uid){
      if (!uid) return;
      var ref = db.doc('clics/' + uid);
      var estado = {conteos:{}, eventos:0, primera:null}, sucio = false, escribiendo = null, puede = true;
      var pendientes = [];
      CONTEO = { sumar: function(ev){ pendientes.push(clave(ev)); } };
      ref.get().then(function(s){
        if (s.exists){ var d = s.data(); estado = {conteos:Object.assign({}, d.conteos||{}), eventos:d.eventos||0, primera:d.primera||null}; }
      }).catch(function(){}).then(function(){
        CONTEO.sumar = function(ev){ var k = clave(ev); estado.conteos[k] = (estado.conteos[k]||0) + 1; estado.eventos++; sucio = true; };
        pendientes.forEach(function(k){ estado.conteos[k] = (estado.conteos[k]||0) + 1; estado.eventos++; sucio = true; });
        pendientes = [];
      });
      function guardar(){
        if (!sucio || escribiendo || !puede) return;
        sucio = false;
        var ahora = new Date().toISOString();
        if (!estado.primera) estado.primera = ahora;
        escribiendo = ref.set({conteos:estado.conteos, eventos:estado.eventos, primera:estado.primera, ultima:ahora})
          .catch(function(err){ if (err && (err.code === 'invalid_argument' || err.code === 'revoked' || err.code === 'quota_exceeded')) puede = false; else sucio = true; })
          .then(function(){ escribiendo = null; });
      }
      setInterval(guardar, 20000);
      document.addEventListener('visibilitychange', function(){ if (document.visibilityState === 'hidden') guardar(); });
      // el resumen solo lo ven el dueño y los editores
      if (user.canEdit()) panelInterno(db);
    });
  }).catch(function(){});
}

function panelInterno(db){
  var box = document.getElementById('usoInterno'); if (!box) return;
  box.hidden = false;
  var cuerpo = box.querySelector('.ui-cuerpo'), nota = box.querySelector('.ui-nota');
  function cargar(){
    nota.textContent = 'Cargando…';
    var t = setTimeout(function(){ nota.textContent = 'No se pudo leer el conteo todavía. Intenta en un momento.'; }, 10000);
    db.collection('clics').get().then(function(snap){
      clearTimeout(t);
      var tot = {}, pers = {}, personas = 0, eventos = 0;
      snap.docs.forEach(function(d){
        var b = d.data() || {}, cs = b.conteos || {}; personas++; eventos += b.eventos || 0;
        Object.keys(cs).forEach(function(k){ tot[k] = (tot[k]||0) + cs[k]; pers[k] = (pers[k]||0) + 1; });
      });
      var filas = Object.keys(tot).filter(function(k){ return k.indexOf('Sección vista') < 0; })
        .sort(function(a,b){ return tot[b]-tot[a]; });
      var secc = Object.keys(tot).filter(function(k){ return k.indexOf('Sección vista') >= 0; })
        .sort(function(a,b){ return tot[b]-tot[a]; });
      cuerpo.innerHTML = '';
      nota.textContent = personas ? (personas + (personas === 1 ? ' persona' : ' personas') + ' · ' + eventos + ' acciones registradas en la prueba interna.') : 'Todavía no hay clics registrados.';
      function tabla(titulo, lista, nombre){
        if (!lista.length) return;
        var h = document.createElement('h3'); h.className = 'h3'; h.textContent = titulo; cuerpo.appendChild(h);
        var tb = document.createElement('table'), th = document.createElement('thead'), tr = document.createElement('tr');
        [nombre, 'Veces', 'Personas'].forEach(function(x, i){ var c = document.createElement('th'); c.textContent = x; if (i) c.className = 'num'; tr.appendChild(c); });
        th.appendChild(tr); tb.appendChild(th);
        var bd = document.createElement('tbody');
        lista.slice(0, 40).forEach(function(k){
          var r = document.createElement('tr'), a = document.createElement('td'), b = document.createElement('td'), c = document.createElement('td');
          a.textContent = k.replace(' › Sección vista', ''); b.textContent = tot[k]; b.className = 'num'; c.textContent = pers[k]; c.className = 'num';
          r.appendChild(a); r.appendChild(b); r.appendChild(c); bd.appendChild(r);
        });
        tb.appendChild(bd);
        var w = document.createElement('div'); w.className = 'tscroll'; w.appendChild(tb); cuerpo.appendChild(w);
      }
      tabla('Botones y filtros más usados', filas, 'Control');
      tabla('Hasta dónde llega la gente', secc, 'Sección');
    }).catch(function(){ clearTimeout(t); nota.textContent = 'No se pudo leer el conteo.'; });
  }
  box.querySelector('.ui-recargar').addEventListener('click', cargar);
  box.addEventListener('toggle', function(){ if (box.open) cargar(); });
}
})();
