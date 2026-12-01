"""Carpeta del sitio (antes nube/armar_sitio.ps1) y controles antes de publicar (antes nube/verificar.ps1).

sitio/
  index.html        el tablero con los datos adentro y su política de seguridad de contenido (CSP)
  buscador/*.json   índice y archivos del buscador
  datos.json        los datos del tablero, para que la corrida de mañana compare contra ellos
  base/*.json       las dos descargas del día (con corte al 30 de septiembre y completa): son la línea base
                    con la que se compara la descarga de mañana
  estado.json       fecha, hora y alertas de la actualización
  .nojekyll         para que GitHub Pages no procese el sitio

Uso: python py/publicar.py sitio
     python py/publicar.py verificar [--sitio carpeta] [--anterior carpeta]
     python py/publicar.py instalar --destino /srv/cazacontratos/sitio [--forzar]
"""
import argparse
import base64
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

from comun import a_json, escribir_texto, fmt_es, forzado, leer_json, leer_texto, log, primera_publicacion, ruta

ETIQUETA_DATOS = '<script id="datos" type="application/json">'
BASES = {'corte_sep.json': 'datos_hoy_corte_sep.json', 'completo.json': 'datos_hoy_completo.json'}

# ---------------------------------------------------------------- política de seguridad de contenido
# Segunda barrera si algún día se cuela otro texto con código: el navegador solo ejecuta los scripts de la
# página cuya huella (sha256) está en la lista, y solo se conecta con el propio sitio y con datos.gov.co.
# Va como <meta> porque GitHub Pages no deja poner cabeceras; en nginx se repite como cabecera junto con
# frame-ancestors (quién puede incrustar el tablero), que en <meta> no funciona (despliegue/nginx-cazacontratos.conf).
RX_SCRIPT = re.compile(r'<script(\s[^>]*)?>(.*?)</script>', re.S | re.I)
FUENTES = {
    'style-src': "'unsafe-inline' https://fonts.googleapis.com https://use.typekit.net https://p.typekit.net",
    'font-src': 'https://fonts.gstatic.com https://use.typekit.net',
    'img-src': "'self' data: https://p.typekit.net",
    'connect-src': "'self' https://www.datos.gov.co",
}


def huellas_scripts(h):
    """sha256 de cada script ejecutable (los de datos, type=application/json, no se ejecutan)."""
    out = []
    for m in RX_SCRIPT.finditer(h):
        attrs = (m.group(1) or '').lower()
        if 'application/json' in attrs:
            continue
        # el navegador calcula la huella sobre el texto ya normalizado (saltos de línea \r\n pasan a \n)
        texto = m.group(2).replace('\r\n', '\n').replace('\r', '\n')
        out.append("'sha256-" + base64.b64encode(hashlib.sha256(texto.encode('utf-8')).digest()).decode() + "'")
    return out


def politica(h):
    partes = ["default-src 'none'", 'script-src ' + ' '.join(huellas_scripts(h))]
    partes += [f'{k} {v}' for k, v in FUENTES.items()]
    partes += ["base-uri 'none'", "form-action 'none'", "object-src 'none'", "frame-src 'none'"]
    return '; '.join(partes)


def con_csp(h):
    """Pone la política al principio de la página, antes de cualquier script."""
    h = re.sub(r'<meta http-equiv="Content-Security-Policy"[^>]*>\n?', '', h)
    meta = f'<meta http-equiv="Content-Security-Policy" content="{politica(h)}">\n'
    i = h.find('<meta charset="utf-8">')
    if i < 0:
        return '<meta charset="utf-8">\n' + meta + h
    i += len('<meta charset="utf-8">\n')
    return h[:i] + meta + h[i:]


def csp_ok(h):
    m = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]+)">', h)
    if not m:
        return 'index.html no tiene la política de seguridad de contenido (CSP).'
    faltan = [x for x in huellas_scripts(h) if x not in m.group(1)]
    if faltan:
        return f'La política de seguridad de index.html no cubre {len(faltan)} script(s) de la página: el tablero no funcionaría.'
    if h.find('Content-Security-Policy') > h.find('<script'):
        return 'La política de seguridad de index.html está después de los scripts.'
    return None


def datos_embebidos_ok(h):
    """Los datos pegados en la página deben quedar enteros dentro de su <script> y leerse como JSON.
    Si un texto del SECOP cerrara la etiqueta antes de tiempo, lo que quedó adentro ya no es JSON válido."""
    i = h.find(ETIQUETA_DATOS)
    if i < 0:
        return 'index.html no tiene la etiqueta de datos <script id="datos">.'
    j = h.find('</script>', i)
    bloque = h[i + len(ETIQUETA_DATOS):j]
    if '<' in bloque:
        return 'Los datos pegados en index.html tienen «<» sin escapar: un texto del SECOP podría inyectar código en la página.'
    try:
        json.loads(bloque)
    except ValueError as e:
        return f'Los datos pegados en index.html no se leen como JSON (¿se cerró la etiqueta antes de tiempo?): {e}'
    return None


def armar_sitio():
    d = ruta()
    s = d / 'sitio'
    shutil.rmtree(s, ignore_errors=True)
    (s / 'buscador').mkdir(parents=True)
    escribir_texto(s / 'index.html', con_csp(leer_texto(d / 'contratos_dashboard.html')))
    shutil.copyfile(d / 'datos_publicar.json', s / 'datos.json')
    for f in (d / 'buscador' / 'pub' / 'buscador').glob('*.json'):
        shutil.copyfile(f, s / 'buscador' / f.name)
    # las dos descargas de hoy: si el sitio se publica, son la línea base de la corrida de mañana
    (s / 'base').mkdir()
    for nombre, origen in BASES.items():
        if (d / 'actualizar' / origen).exists():
            shutil.copyfile(d / 'actualizar' / origen, s / 'base' / nombre)
    (s / '.nojekyll').write_text('')
    n = len(list((s / 'buscador').glob('*.json')))
    mb = sum(f.stat().st_size for f in s.rglob('*') if f.is_file()) / 2**20
    log(f'sitio: index.html + {n} archivos del buscador · {fmt_es(mb, 1)} MB')


def cifras(D):
    o = {'s2': 0, 's1': 0, 'v': 0.0, 'meses': len(D['meses']), 'asof': str(D['asof']), 'ys': {}}
    for r in D['hm']:
        if int(r[1]) == 1:
            o['s2'] += int(r[4])
        else:
            o['s1'] += int(r[4])
        k = f"{int(r[1])}|{str(D['meses'][int(r[0])])[:4]}"
        o['ys'][k] = o['ys'].get(k, 0) + int(r[4])
    for r in D['hg']:
        o['v'] += float(r[4])
    return o


def verificar(sitio=None, anterior=None):
    d = ruta()
    sitio = ruta(sitio) if sitio else d / 'sitio'
    anterior = ruta(anterior) if anterior else d / 'anterior'
    F = lambda x: fmt_es(float(x))
    B = lambda x: 'COP ' + fmt_es(float(x) / 1e12, 1) + ' billones'
    P = lambda x: fmt_es(float(x) * 100, 1) + ' %'
    alertas, notas = [], []

    # ---- 1. que lo nuevo esté completo
    html = sitio / 'index.html'
    if not html.exists():
        alertas.append('No se generó index.html.')
    else:
        h = html.read_text(encoding='utf-8-sig')
        if len(h) < 1_000_000:
            alertas.append(f'index.html pesa muy poco ({round(len(h) / 1024)} KB): faltan los datos.')
        if '/*__DATOS__*/' in h:
            alertas.append('index.html quedó sin datos (la marca __DATOS__ sigue ahí).')
        if 'Cazacontratos' not in h:
            alertas.append('index.html no parece ser el tablero (no dice Cazacontratos).')
        for problema in (datos_embebidos_ok(h), csp_ok(h)):
            if problema:
                alertas.append(problema)
    NUE = None
    try:
        DN = leer_json(sitio / 'datos.json')
        for k in ('meses', 'hm', 'hg', 'ia', 'inst', 'asof'):
            if k not in DN:
                alertas.append(f'A datos.json le falta «{k}».')
        NUE = cifras(DN)
    except Exception as e:   # noqa: BLE001
        alertas.append(f'datos.json no se puede leer: {e}')
    IN = None
    try:
        IN = leer_json(sitio / 'buscador' / 'indice.json')
        for k, esperado in IN['por_archivo'].items():
            f = sitio / 'buscador' / f'c_{k}.json'
            if not f.exists():
                alertas.append(f'Falta el archivo del buscador c_{k}.json.')
                continue
            n = len(leer_json(f))
            if n != int(esperado):
                alertas.append(f'c_{k}.json tiene {n} contratos y el índice dice {esperado}.')
        for i in range(1, int(IN.get('prov_partes', 0)) + 1):
            if not (sitio / 'buscador' / f'prov_{i}.json').exists():
                alertas.append(f'Falta el archivo de contratistas prov_{i}.json.')
    except Exception as e:   # noqa: BLE001
        alertas.append(f'El índice del buscador no se puede leer: {e}')
    hoy = dt.date.today().isoformat()
    if NUE and NUE['asof'] != hoy:
        alertas.append(f"La fecha de los datos es {NUE['asof']} y hoy es {hoy}.")

    # ---- 2. comparación con lo publicado
    if NUE and (anterior / 'datos.json').exists():
        ANT = cifras(leer_json(anterior / 'datos.json'))
        tn, ta = NUE['s2'] + NUE['s1'], ANT['s2'] + ANT['s1']
        notas.append(f"Contratos: {F(tn)} (publicado: {F(ta)}, {'+' if tn >= ta else ''}{F(tn - ta)}) · SECOP II {F(NUE['s2'])} · SECOP I {F(NUE['s1'])}")
        notas.append(f"Valor cotejado de SECOP II: {B(NUE['v'])} (publicado: {B(ANT['v'])})")
        notas.append(f"Meses: {NUE['meses']} (publicado: {ANT['meses']}) · datos al {NUE['asof']} (publicado: {ANT['asof']})")
        if tn < 0.995 * ta:
            alertas.append(f'El total de contratos bajó más de 0,5 % ({F(ta)} -> {F(tn)}).')
        if tn > 1.05 * ta:
            alertas.append(f'El total de contratos subió más de 5 % en una sola actualización ({F(ta)} -> {F(tn)}).')
        if NUE['v'] < 0.98 * ANT['v'] or NUE['v'] > 1.05 * ANT['v']:
            alertas.append(f"El valor total se movió fuera de -2 %/+5 % ({B(ANT['v'])} -> {B(NUE['v'])}).")
        if NUE['meses'] < ANT['meses']:
            alertas.append(f"Hay menos meses que en lo publicado ({ANT['meses']} -> {NUE['meses']}).")
        if NUE['asof'] < ANT['asof']:
            alertas.append(f"La fecha de los datos retrocedió ({ANT['asof']} -> {NUE['asof']}).")
        # hasta 2025 las cifras están congeladas: si bajan, algo se rompió. Desde 2026 se acepta hasta 1 % de baja.
        SIS = {'1': 'SECOP II', '2': 'SECOP I'}
        for k in sorted(ANT['ys']):
            va, vn = ANT['ys'][k], NUE['ys'].get(k, 0)
            p = k.split('|')
            tope = 0.999 if int(p[1]) <= 2025 else 0.99
            if va >= 1000 and vn < tope * va:
                alertas.append(f'{SIS[p[0]]} {p[1]} bajó {P(1 - vn / va)} ({F(va)} -> {F(vn)}).')
    elif NUE:
        # Falla cerrado: sin la versión publicada no se puede saber si las cifras se movieron (el sitio pudo estar
        # caído o la descarga de la versión anterior pudo fallar). Solo la primera publicación se autoriza a mano.
        if primera_publicacion():
            notas.append('Primera publicación autorizada (SECOP_PRIMERA): no hay versión publicada con qué comparar; '
                         'solo se revisó que todo esté completo.')
        else:
            alertas.append(f'No se encontró la versión publicada para comparar ({anterior / "datos.json"}). Sin esa '
                           'comparación no se publica. Si de verdad es la primera publicación, autorizarla con SECOP_PRIMERA=true.')
    ind_ant = anterior / 'indice.json' if (anterior / 'indice.json').exists() else anterior / 'buscador' / 'indice.json'
    if IN and ind_ant.exists():
        IA = leer_json(ind_ant)
        notas.append(f"Buscador: {F(IN['total'])} contratos (publicado: {F(IA['total'])})")
        if float(IN['total']) < 0.97 * float(IA['total']):
            alertas.append(f"El buscador perdió más de 3 % de los contratos ({F(IA['total'])} -> {F(IN['total'])}).")
        if float(IN['total']) > 1.10 * float(IA['total']):
            alertas.append(f"El buscador ganó más de 10 % de los contratos en una sola actualización ({F(IA['total'])} -> {F(IN['total'])}).")
    elif IN and not primera_publicacion():
        alertas.append(f'No se encontró el índice del buscador publicado para comparar ({ind_ant}). Sin esa comparación no se publica.')

    # ---- 3. resultado
    forzar = forzado()
    ok = not alertas or forzar
    L = [f'## Cazacontratos · verificación del {hoy}', ''] + [f'- {x}' for x in notas]
    if alertas:
        L += ['', '**Alertas aceptadas a mano (se publica con «forzar»):**' if forzar else '**No se publica. Revisar primero:**']
        L += [f'- {x}' for x in alertas]
    else:
        L += ['', 'Todos los controles pasaron. Se publica.']
    texto = '\n'.join(L) + '\n'
    escribir_texto(d / 'salida' / 'verificacion.md', texto)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as h:
            h.write(texto)
    if sitio.exists():
        # 'comparado' distingue «se publicó contrastado con lo publicado» de «se publicó sin comparación»
        # (primera publicación o línea base ausente), y 'forzado' refleja la configuración real de la corrida,
        # no solo la presencia de alertas: una publicación hecha con SECOP_FORZAR debe quedar anotada como tal.
        escribir_texto(sitio / 'estado.json', a_json({'fecha': hoy, 'hora': f'{dt.datetime.now():%H:%M}', 'publicado': ok,
                                                      'alertas': alertas, 'forzado': forzar,
                                                      'comparado': bool(NUE and (anterior / 'datos.json').exists())}))
    for l in L:
        log(l)
    return ok


CONSERVAR = 5   # versiones que se guardan para poder devolverse


def carpeta_versiones(destino):
    """Las versiones viven al lado del sitio, en una carpeta oculta que el servidor web no publica
    (nginx sirve solo <destino>, y la configuración de despliegue/ niega cualquier ruta que empiece por punto).
    Se puede cambiar con SECOP_VERSIONES."""
    return Path(os.environ.get('SECOP_VERSIONES') or destino.parent / f'.{destino.name}-versiones')


def apuntar(destino, version):
    """Cambia el sitio publicado de una sola vez: destino es un enlace simbólico y se reemplaza con os.replace,
    que es atómico. Nunca hay un momento sin sitio ni una versión a medio copiar. El enlace es relativo,
    así que funciona igual dentro y fuera de un contenedor."""
    tmp = destino.with_name(f'.{destino.name}.enlace-nuevo')
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    os.symlink(os.path.relpath(version, destino.parent), tmp, target_is_directory=True)
    os.replace(tmp, destino)


def instalar(destino, forzar=False):
    """Para los servidores del periódico: revisa sitio/ contra lo publicado en destino y, si pasa, lo publica
    de una sola vez. destino (por ejemplo /srv/cazacontratos/sitio) es un enlace a la versión vigente; las
    últimas versiones quedan guardadas y `python py/publicar.py volver --destino ...` regresa a la anterior."""
    d = ruta()
    destino = Path(os.path.abspath(destino))   # sin resolver el enlace: lo que se reemplaza es el enlace mismo
    if forzar:
        os.environ['SECOP_FORZAR'] = 'true'
    if not verificar(d / 'sitio', destino):
        log(f'No se instaló en {destino}: los controles no pasaron (ver salida/verificacion.md).')
        return False
    versiones = carpeta_versiones(destino)
    versiones.mkdir(parents=True, exist_ok=True)
    nombre = time.strftime('%Y%m%d-%H%M%S')
    copiando, nueva = versiones / f'{nombre}.copiando', versiones / nombre
    shutil.rmtree(copiando, ignore_errors=True)
    shutil.copytree(d / 'sitio', copiando)
    copiando.rename(nueva)
    if destino.exists() and not destino.is_symlink():
        # instalación con el esquema anterior (una carpeta normal): se guarda como versión, una sola vez
        destino.rename(versiones / f'{nombre}-previa')
    apuntar(destino, nueva)
    # se borran las más viejas; nunca la vigente
    vigente = nueva.resolve()
    todas = sorted(p for p in versiones.iterdir() if p.is_dir() and not p.name.endswith('.copiando'))
    for p in todas[:-CONSERVAR]:
        if p.resolve() != vigente:
            shutil.rmtree(p, ignore_errors=True)
    log(f'Sitio instalado en {destino} -> {nueva} (se guardan las últimas {CONSERVAR} versiones en {versiones})')
    return True


def volver(destino):
    """Regresa el sitio a la versión anterior a la vigente."""
    destino = Path(os.path.abspath(destino))
    versiones = carpeta_versiones(destino)
    todas = sorted(p for p in versiones.iterdir() if p.is_dir() and not p.name.endswith('.copiando'))
    vigente = destino.resolve()
    previas = [p for p in todas if p.resolve() != vigente and p.name < vigente.name]
    if not previas:
        log('No hay una versión anterior guardada.')
        return False
    apuntar(destino, previas[-1])
    log(f'Sitio de vuelta a {previas[-1].name}')
    return True


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('accion', choices=['sitio', 'verificar', 'instalar', 'volver'])
    p.add_argument('--destino', help='instalar/volver: enlace del sitio en el servidor web (p. ej. /srv/cazacontratos/sitio)')
    p.add_argument('--forzar', action='store_true', help='instalar aunque los controles avisen')
    p.add_argument('--sitio')
    p.add_argument('--anterior')
    x = p.parse_args()
    if x.accion == 'sitio':
        armar_sitio()
    elif x.accion in ('instalar', 'volver'):
        if not x.destino:
            p.error(f'{x.accion} necesita --destino')
        ok = instalar(x.destino, x.forzar) if x.accion == 'instalar' else volver(x.destino)
        sys.exit(0 if ok else 2)
    elif not verificar(x.sitio, x.anterior):
        sys.exit(1)
