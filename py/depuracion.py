"""Cotejo de los contratos grandes con su proceso y depuración de cifras erróneas.
Reemplaza a barrido.ps1, clasificar.ps1, depurar.ps1, actualizar/excluidos_orden.ps1 y entregable.ps1.
"""
import io
import json
import math
import os
from concurrent.futures import ThreadPoolExecutor

import comun
from comun import (API, DictCI, dbl, entero, escribir_csv_ps, fmt_f, leer_csv, log, pedir_con_reintentos, ruta,
                   sin_tildes_todo, soql_json, url_soql)
import csv

UMBRAL = 10_000_000_000          # 10.000 millones
TOPE_VIEJO = 10_000_000_000_000.0


# ---------------------------------------------------------------- 1. barrido
def barrido():
    d = ruta()
    fin = os.environ['SECOP_FIN']
    sel = ('id_contrato,proceso_de_compra,referencia_del_contrato,nombre_entidad,nit_entidad,fecha_de_firma,tipo_de_contrato,'
           'modalidad_de_contratacion,valor_del_contrato,valor_pagado,estado_contrato,proveedor_adjudicado,descripcion_del_proceso,urlproceso')
    todos, cab, off = [], None, 0
    while True:
        u = url_soql('jbjy-vk9h', {'select': sel, 'where': f"valor_del_contrato > {UMBRAL} AND fecha_de_firma >= '2016-01-01' AND fecha_de_firma < '{fin}'",
                                   'order': ':id', 'limit': '2000', 'offset': str(off)}, 'csv')
        b = pedir_con_reintentos(u, intentos=6, espera=5, tiempo=180)
        r = list(csv.reader(io.StringIO(b.decode('utf-8-sig'))))
        if cab is None and r:
            cab = r[0]
        filas = r[1:]
        if not filas:
            break
        todos += [dict(zip(r[0], x)) for x in filas]
        off += 2000
        log(f'contratos: {len(todos)}')
        if len(filas) < 2000:
            break
    escribir_csv_ps(d / 'barrido_contratos.csv', cab or sel.split(','), todos)
    log(f'TOTAL CONTRATOS: {len(todos)}')

    ids = list(dict.fromkeys(x['proceso_de_compra'] for x in todos if x['proceso_de_compra'] != ''))
    log(f'PORTAFOLIOS UNICOS: {len(ids)}')
    selp = ['id_del_proceso', 'id_del_portafolio', 'referencia_del_proceso', 'precio_base', 'valor_total_adjudicacion',
            'estado_del_procedimiento', 'nombre_del_proveedor', 'duracion', 'unidad_de_duracion']
    # Los procesos se guardan por portafolio durante el día: la segunda corrida solo pide los que faltan.
    memoria = (comun.CACHE / 'procesos.json') if comun.CACHE else None
    por_id = json.loads(memoria.read_text(encoding='utf-8')) if memoria and memoria.exists() else {}
    faltan = [x for x in ids if x not in por_id]
    lotes = [faltan[i:i + 50] for i in range(0, len(faltan), 50)]

    def pide(lote):
        inl = ','.join("'" + x.replace("'", "''") + "'" for x in lote)
        try:
            return lote, soql_json('p6dx-8zbt', {'select': ','.join(selp), 'where': f'id_del_portafolio in({inl})', 'limit': '5000'},
                                   intentos=3, espera=4, tiempo=180, cache=False)
        except RuntimeError:
            log(f'ERR procesos: lote de {len(lote)} portafolios')
            return lote, None
    hechos = 0
    with ThreadPoolExecutor(4) as ex:
        for lote, j in ex.map(pide, lotes):
            hechos += 1
            if j is None:
                continue
            for x in lote:
                por_id[x] = []
            for fila in j:
                por_id.setdefault(fila.get('id_del_portafolio', ''), []).append(fila)
            if hechos % 20 == 0:
                log(f'procesos: {hechos * 50} / {len(faltan)}')
    if memoria:
        memoria.write_text(json.dumps(por_id, ensure_ascii=False), encoding='utf-8')
    pro = [f for x in ids for f in por_id.get(x, [])]
    escribir_csv_ps(d / 'barrido_procesos.csv', selp, [{k: str(x.get(k, '')) for k in selp} for x in pro])
    log(f'TOTAL FILAS PROCESO: {len(pro)} ({len(ids) - len(faltan)} portafolios ya consultados hoy, {len(faltan)} nuevos)')


# ---------------------------------------------------------------- 2. clasificar
TIPOS_VEHICULO = ['NEGOCIO FIDUCIARIO', 'FIDUCIA', 'COMODATO']
FRASES_VEHICULO = ['PATRIMONIO AUTONOMO', 'FONDO EN ADMINISTRACION', 'FONDOS EN ADMINISTRACION', 'ENCARGO FIDUCIARIO',
                   'FIDUCIA MERCANTIL', 'GERENCIA INTEGRAL', 'ADMINISTRACION DELEGADA', 'AUNAR ESFUERZOS',
                   'ADMINISTRACION E INVERSION', 'MANDATO SIN REPRESENTACION', 'COMODATO', 'RECAUDO',
                   'CONSTITUIR UN FONDO', 'FONDO DE ADMINISTRACION', 'ADMINISTRAR Y PAGAR', 'COMISIONISTA DE BOLSA',
                   'BOLSA MERCANTIL', 'TRANSFERIR RECURSOS', 'FIDEICOMI']
MARCAS_EMPRESA = ['UNION TEMPORAL', 'UNIoN TEMPORAL', 'U.T.', 'U T ', 'CONSORCIO', 'S.A.S', 'SAS', 'S A S', 'S.A.', 'LTDA',
                  'LIMITADA', 'E.S.P', 'ESP', 'E.S.E', 'ESE', '& ', 'Y CIA', 'SOCIEDAD', 'FUNDACION', 'CORPORACION',
                  'ASOCIACION', 'COOPERATIVA', 'UNIVERSIDAD', 'INSTITUTO', 'EMPRESA', 'BANCO', 'FIDUCIARIA', 'S.A ',
                  'SUMINISTROS', 'GRUPO', 'CIA', 'INC', 'LLC', 'SUCURSAL', 'UT ']
UMB_ERROR, UMB_REVISAR = 100.0, 10.0
UMB_ABSURDO = 1_000_000_000_000       # sin proceso verificable, 1 billón es imposible
UMB_PERSONA = 30_000_000_000          # 30.000 millones a una persona natural no es creíble
TECHO = 10_000_000_000_000            # 2 % del presupuesto nacional de un año en un solo contrato


def es_potencia_de_diez(r):
    if r < 900:
        return False
    e = round(math.log10(r))
    if e < 3:
        return False
    pot = 10.0 ** e
    return abs(r - pot) / pot < 0.02


def digitos_repetidos(pub, ref):
    a = ''.join(c for c in pub if c.isdigit())
    b = fmt_f(float(ref), 0)
    if len(b) < 5 or len(a) <= len(b):
        return False
    n = min(4, len(b))
    return a[:n] == b[:n]


def clasificar():
    d = ruta()
    c = leer_csv(d / 'barrido_contratos.csv')
    p = leer_csv(d / 'barrido_procesos.csv')
    pn = DictCI()
    if (d / 'personas.csv').exists():
        for x in leer_csv(d / 'personas.csv'):
            pn[x['id_contrato']] = x['proveedor_adjudicado']
    log(f'contratos barridos : {len(c)}  |  filas de proceso: {len(p)}  |  a persona natural: {len(pn)}')
    port = DictCI()
    for x in p:
        k = x['id_del_portafolio']
        if k not in port:
            port[k] = {'mx': 0.0, 'sa': 0.0, 'sb': 0.0}
        a, b = dbl(x['valor_total_adjudicacion']), dbl(x['precio_base'])
        o = port[k]
        if a > o['mx']:
            o['mx'] = a
        if b > o['mx']:
            o['mx'] = b
        o['sa'] += a
        o['sb'] += b
    marcas = [sin_tildes_todo(m) for m in MARCAS_EMPRESA]
    sal = []
    n_err = n_rev = n_inv = n_sin = n_dem = 0
    for x in c:
        v = dbl(x['valor_del_contrato'])
        k = x['proceso_de_compra']
        ref = 0.0
        if k and k in port:
            o = port[k]
            ref = o['mx']
            if o['sa'] > ref:
                ref = o['sa']
            if o['sb'] > ref:
                ref = o['sb']
        # piso: hay procesos publicados con precio base de 1, 2 o 3 pesos
        if ref < 1_000_000:
            ref = 0.0
        ra = v / ref if ref > 0 else -1.0
        txt = sin_tildes_todo(x['descripcion_del_proceso'] + ' ' + x['tipo_de_contrato'])
        vehiculo = sin_tildes_todo(x['tipo_de_contrato']) in TIPOS_VEHICULO
        if not vehiculo:
            vehiculo = any(f in txt for f in FRASES_VEHICULO)
        persona = False
        if x['id_contrato'] in pn and v >= UMB_PERSONA:
            nm = sin_tildes_todo(x['proveedor_adjudicado'] + ' ')
            persona = not any(mk in nm for mk in marcas)
        cls = 'ok'
        if ref > 0:
            if ra >= UMB_ERROR:
                cls = 'error'
            elif ra >= UMB_REVISAR:
                cls = 'revisar'
        else:
            n_sin += 1
            if v >= UMB_ABSURDO:
                cls = 'error'
        huella = ref > 0 and es_potencia_de_diez(ra) and digitos_repetidos(x['valor_del_contrato'], ref)
        if cls == 'error' and vehiculo and ref > 0 and not huella:
            cls = 'revisar'
            n_dem += 1
        if v >= TECHO:
            cls = 'error'       # el techo manda sobre cualquier excepción
        if cls == 'ok' and persona:
            cls = 'inverosimil'
        if cls == 'error':
            n_err += 1
        elif cls == 'revisar':
            n_rev += 1
        elif cls == 'inverosimil':
            n_inv += 1
        if cls != 'ok':
            desc = x['descripcion_del_proceso']
            if len(desc) > 200:
                desc = desc[:197] + '...'
            sal.append({'clase': cls, 'id_contrato': x['id_contrato'], 'mes': x['fecha_de_firma'][:7],
                        'entidad': x['nombre_entidad'], 'tipo': x['tipo_de_contrato'],
                        # la cifra literal: 767.747.876.936.238.525.636 no cabe en un double
                        'valor_publicado': x['valor_del_contrato'].split('.')[0],
                        'valor_proceso': fmt_f(ref, 0) if ref > 0 else '',
                        'factor': fmt_f(ra, 1) if ra > 0 else '',
                        'contratista': x['proveedor_adjudicado'], 'objeto': desc.replace('\r', ' ').replace('\n', ' '),
                        'url': x['urlproceso']})
    sal.sort(key=lambda r: -float(r['valor_publicado']))
    escribir_csv_ps(d / 'errores.csv', ['clase', 'id_contrato', 'mes', 'entidad', 'tipo', 'valor_publicado', 'valor_proceso',
                                         'factor', 'contratista', 'objeto', 'url'], sal)
    log('')
    log(f'sin registro de proceso            : {n_sin}')
    log(f'degradados por mecanismo fiduciario: {n_dem}')
    log(f'ERROR       (>=100x o imposible)   : {n_err}')
    log(f'INVEROSIMIL (persona natural)      : {n_inv}')
    log(f'REVISAR     (10-100x o vehiculo)   : {n_rev}')


# ---------------------------------------------------------------- 3. depurar
def depurar():
    d = ruta()
    err = leer_csv(d / 'errores.csv')
    malos = DictCI()
    for x in err:
        if x['clase'] in ('error', 'inverosimil'):
            malos[x['id_contrato']] = float(x['valor_publicado'])
    log(f'contratos marcados como error: {len(malos)}')
    bar = leer_csv(d / 'barrido_contratos.csv')

    # val_mes
    vm = leer_csv(d / 'val_mes.csv')
    resta_n, resta_s = DictCI(), DictCI()
    for x in bar:
        if x['id_contrato'] not in malos:
            continue
        v = dbl(x['valor_del_contrato'])
        if v > TOPE_VIEJO:
            continue
        m = x['fecha_de_firma'][:7]
        resta_n[m] = resta_n.get(m, 0) + 1
        resta_s[m] = resta_s.get(m, 0.0) + v
    max_limpio, max_fila = DictCI(), DictCI()
    for x in bar:
        if x['id_contrato'] in malos:
            continue
        v = dbl(x['valor_del_contrato'])
        if v > TOPE_VIEJO:
            continue
        m = x['fecha_de_firma'][:7]
        if m not in max_limpio or v > max_limpio[m]:
            max_limpio[m] = v
            max_fila[m] = x
    out_vm = []
    for r in vm:
        m = r['m'][:7]
        n, s, mx = float(r['n']), dbl(r['s']), dbl(r['mx'])
        if m in resta_n:
            n -= resta_n[m]
            s -= resta_s[m]
        if m in max_limpio:
            mx = max_limpio[m]
        a = s / n if n > 0 else 0
        out_vm.append({'m': r['m'], 'n': entero(n), 's': fmt_f(s, 0), 'a': fmt_f(a, 4), 'mx': fmt_f(mx, 0)})
    escribir_csv_ps(d / 'val_mes_limpio.csv', ['m', 'n', 's', 'a', 'mx'], out_vm)
    log(f'val_mes depurado: {len(out_vm)} meses')

    # gasto_mes_tipo
    gm = leer_csv(d / 'gasto_mes_tipo.csv')
    resta_gn, resta_gv = DictCI(), DictCI()
    for x in bar:
        if x['id_contrato'] not in malos:
            continue
        v = dbl(x['valor_del_contrato'])
        if v > TOPE_VIEJO:
            continue
        k = x['fecha_de_firma'][:7] + '|' + x['tipo_de_contrato']
        resta_gn[k] = resta_gn.get(k, 0) + 1
        resta_gv[k] = resta_gv.get(k, 0.0) + v
    out_gm = []
    for r in gm:
        k = r['m'][:7] + '|' + r['tipo_de_contrato']
        n, v = float(r['n']), dbl(r['v'])
        if k in resta_gn:
            n -= resta_gn[k]
            v -= resta_gv[k]
            resta_gn.pop(k)
        if n <= 0:
            continue
        out_gm.append({'m': r['m'], 'tipo_de_contrato': r['tipo_de_contrato'], 'n': entero(n), 'v': fmt_f(v, 0)})
    escribir_csv_ps(d / 'gasto_mes_tipo_limpio.csv', ['m', 'tipo_de_contrato', 'n', 'v'], out_gm)
    log(f'gasto depurado: {len(out_gm)} filas | combinaciones sin casar: {len(resta_gn)}')

    # max_mes
    mm = leer_csv(d / 'max_mes.csv')
    viejo = DictCI()
    for r in sorted(mm, key=lambda r: -dbl(r['valor_del_contrato'])):
        m = r['m'][:7]
        if m not in viejo:
            viejo[m] = r
    campos = ['m', 'nombre_entidad', 'proveedor_adjudicado', 'tipo_de_contrato', 'valor_del_contrato', 'descripcion_del_proceso', 'urlproceso']
    out_mm, reemplazados = [], 0
    for m in sorted(viejo.claves()):
        if m in max_fila:
            x = max_fila[m]
            if abs(dbl(x['valor_del_contrato']) - dbl(viejo[m]['valor_del_contrato'])) > 1:
                reemplazados += 1
            fila = dict(x)
            fila['m'] = x['fecha_de_firma']
        else:
            fila = viejo[m]
        out_mm.append({k: fila[k] for k in campos})
    escribir_csv_ps(d / 'max_mes_limpio.csv', campos, out_mm)
    log(f'max_mes depurado: {len(out_mm)} meses | maximos que cambian: {reemplazados}')
    antes = sum(dbl(r['v']) for r in gm)
    desp = sum(dbl(r['v']) for r in out_gm)
    log('')
    log(f'gasto total antes  : {round(antes / 1e12, 1)} billones')
    log(f'gasto total despues: {round(desp / 1e12, 1)} billones')
    log(f'diferencia         : {round((antes - desp) / 1e12, 1)} billones ({round(100 * (antes - desp) / antes, 2)}%)')


# ---------------------------------------------------------------- 4. excluidos por orden
def excluidos_orden():
    d = ruta()
    ids = sorted({x['id_contrato'] for x in leer_csv(d / 'errores.csv') if x['clase'] != 'revisar'})
    campos = ['id_contrato', 'orden', 'tipo_de_contrato', 'valor_del_contrato', 'fecha_de_firma', 'departamento']
    out = []
    for i in range(0, len(ids), 40):
        # el valor viene del dataset de SECOP (id_contrato): se escapa la comilla simple como en la línea 55
        w = 'id_contrato in (' + ','.join("'" + x.replace("'", "''") + "'" for x in ids[i:i + 40]) + ')'
        out += soql_json('jbjy-vk9h', {'select': ', '.join(campos), 'where': w, 'limit': '1000'}, intentos=4, espera=15, tiempo=300)
    escribir_csv_ps(d / 'excluidos_orden.csv', campos, [{k: str(x.get(k, '')) for k in campos} for x in out])
    con = len({x['id_contrato'] for x in out})
    log(f'descartados: {len(ids)} | con orden: {con}')
    if con != len(ids):
        log('AVISO: hay descartados que ya no aparecen en SECOP II (borrados o corregidos por la entidad)')


# ---------------------------------------------------------------- 5. entregable
NOM = {'error': 'Error confirmado', 'inverosimil': 'Cifra inverosimil', 'revisar': 'Por revisar'}
POR = {'error': 'El contrato vale 100 veces o mas que su proceso en el SECOP, o supera el techo de 10 billones. Excluido de todos los totales.',
       'inverosimil': 'Persona natural con mas de 30.000 millones. El proceso repite la misma cifra, asi que el cotejo no decide. Excluido de los totales.',
       'revisar': 'Diferencia de 10 a 100 veces, o contrato fiduciario/mandato donde la diferencia puede ser legitima. SI cuenta en los totales.'}


def entregable():
    d = ruta()
    (d / 'salida').mkdir(exist_ok=True)
    e = leer_csv(d / 'errores.csv')
    campos = ['Clasificacion', 'Por que', 'Mes de firma', 'Entidad', 'Contratista', 'Tipo de contrato', 'Valor publicado',
              'Valor segun el proceso', 'Factor', 'Objeto', 'ID del contrato', 'URL del proceso']
    filas = [dict(zip(campos, [NOM[x['clase']], POR[x['clase']], x['mes'], x['entidad'], x['contratista'], x['tipo'],
                               x['valor_publicado'], x['valor_proceso'], x['factor'], x['objeto'], x['id_contrato'], x['url']]))
             for x in sorted(e, key=lambda x: -float(x['valor_publicado']))]
    escribir_csv_ps(d / 'salida' / 'cifras_descartadas.csv', campos, filas)
    log(f"escrito: {d / 'salida' / 'cifras_descartadas.csv'}  ({len(filas)} filas)")


if __name__ == '__main__':
    clasificar()
    depurar()
