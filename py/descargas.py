"""Descargas agregadas de datos.gov.co (antes actualizar/01_secop2.sh, s2_depto_tipo.sh, 02_secop1.sh y 03_agosto.sh).

Todo se baja a una carpeta temporal y solo se copia sobre los datos vigentes si TODAS las consultas
terminaron bien. Los archivos quedan byte a byte como los entrega datos.gov.co.
Requiere SECOP_FIN: primer día del mes siguiente al corte (AAAA-MM-DD).
"""
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor

from comun import cache_guarda, cache_lee, lineas, log, pedir, ruta, url_soql

J, R, F = 'jbjy-vk9h', 'rpmr-utcd', 'f789-7hwg'
# consultas simultáneas a datos.gov.co; con SOCRATA_APP_TOKEN se puede subir (SECOP_HILOS)
HILOS = int(os.environ.get('SECOP_HILOS', '4'))


def _baja(dataset, params, destino, intentos=4, espera=30, tiempo=1500, minimo_lineas=2):
    """Escribe destino solo si la respuesta trae al menos minimo_lineas líneas. Devuelve True o False."""
    u = url_soql(dataset, params, 'csv')
    b = cache_lee(u)            # la misma consulta ya se hizo hoy (en la corrida con corte al 30 de septiembre)
    if b is not None:
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(b)
        return True
    for t in range(1, intentos + 1):
        try:
            b = pedir(u, tiempo)
            if lineas(b) >= minimo_lineas:
                destino.parent.mkdir(parents=True, exist_ok=True)
                destino.write_bytes(b)
                cache_guarda(u, b)
                return True
        except Exception as e:   # noqa: BLE001 — cualquier falla de red se reintenta
            log(f'  reintento {t} {destino.name}: {e}')
        if t < intentos:
            time.sleep(espera * t)
    return False


def _paralelo(tareas):
    with ThreadPoolExecutor(HILOS) as ex:
        return list(ex.map(lambda f: f(), tareas))


def _anios(fin):
    y1 = int(fin[:4]) - (1 if fin[5:7] == '01' else 0)
    return list(range(2016, y1 + 1))


def _mes_sig(ym):
    y, m = int(ym[:4]), int(ym[5:7])
    return f'{y + 1}-01-01' if m == 12 else f'{y}-{m + 1:02d}-01'


# ---------------------------------------------------------------- SECOP II
def secop2():
    d, fin = ruta(), os.environ['SECOP_FIN']
    T = d / 'actualizar' / 'tmp_s2'
    shutil.rmtree(T, ignore_errors=True)
    (T / 'orden').mkdir(parents=True)
    W = f"fecha_de_firma >= '2016-01-01' AND fecha_de_firma < '{fin}'"
    WC = f'{W} AND valor_del_contrato <= 10000000000000'
    PS = "starts_with(tipo_de_contrato,'Prestaci')"

    def q(salida, select, where, group, having, order, limit):
        def f():
            ok = _baja(J, {'select': select, 'where': where, 'group': group, 'having': having, 'order': order, 'limit': limit}, T / salida)
            log(f'ok {salida} {lineas((T / salida).read_bytes()) - 1}' if ok else f'FALLO {salida}')
            return ok
        return f

    tareas = [
        q('anio_orden_tipo.csv', 'date_trunc_y(fecha_de_firma) as a, orden, tipo_de_contrato, count(1) as n, sum(valor_del_contrato) as v', WC, 'date_trunc_y(fecha_de_firma), orden, tipo_de_contrato', '', 'a', '5000'),
        q('mes_orden.csv', 'date_trunc_ym(fecha_de_firma) as m, orden, count(1) as n', W, 'date_trunc_ym(fecha_de_firma), orden', '', 'm', '5000'),
        q('mes_tipo.csv', 'date_trunc_ym(fecha_de_firma) as mes, tipo_de_contrato, count(1) as n', W, 'date_trunc_ym(fecha_de_firma), tipo_de_contrato', '', 'mes', '6000'),
        q('entidad_anio.csv', 'nombre_entidad, orden, departamento, date_trunc_y(fecha_de_firma) as a, count(1) as n, sum(valor_del_contrato) as v', WC, 'nombre_entidad, orden, departamento, date_trunc_y(fecha_de_firma)', 'count(1) > 500', 'n DESC', '20000'),
        q('depto_anio.csv', 'departamento, date_trunc_y(fecha_de_firma) as a, count(1) as n, sum(valor_del_contrato) as v', WC, 'departamento, date_trunc_y(fecha_de_firma)', '', 'a', '5000'),
        q('nit_anio.csv', 'nit_entidad, date_trunc_y(fecha_de_firma) as a, count(1) as n, sum(valor_del_contrato) as v', WC, 'nit_entidad, date_trunc_y(fecha_de_firma)', 'count(1) > 300', 'n DESC', '20000'),
        q('nit_meta.csv', 'nit_entidad, orden, departamento, count(1) as n', W, 'nit_entidad, orden, departamento', 'count(1) > 200', 'n DESC', '20000'),
        q('nit_nombre_full.csv', 'nit_entidad, nombre_entidad, orden, departamento, count(1) as n', W, 'nit_entidad, nombre_entidad, orden, departamento', 'count(1) > 100', 'n DESC', '30000'),
        q('val_mes.csv', 'date_trunc_ym(fecha_de_firma) as m, count(1) as n, sum(valor_del_contrato) as s, avg(valor_del_contrato) as a, max(valor_del_contrato) as mx', WC, 'date_trunc_ym(fecha_de_firma)', '', 'm', '300'),
        q('contratistas.csv', 'proveedor_adjudicado, documento_proveedor, count(1) as n, sum(valor_del_contrato) as v', WC, 'proveedor_adjudicado, documento_proveedor', 'count(1) > 150', 'n DESC', '3000'),
        q('ps_nit_anio.csv', 'nit_entidad, date_trunc_y(fecha_de_firma) as a, count(1) as n', f'{W} AND {PS}', 'nit_entidad, date_trunc_y(fecha_de_firma)', 'count(1) > 200', 'n DESC', '20000'),
        q('ps_depto_anio.csv', 'departamento, date_trunc_y(fecha_de_firma) as a, count(1) as n', f'{W} AND {PS}', 'departamento, date_trunc_y(fecha_de_firma)', '', 'a', '3000'),
        q('ps_duracion.csv', 'duraci_n_del_contrato, count(1) as n', f'{W} AND {PS}', 'duraci_n_del_contrato', '', 'n DESC', '40'),
        q('gasto_mes_tipo.csv', 'date_trunc_ym(fecha_de_firma) as m, tipo_de_contrato, count(1) as n, sum(valor_del_contrato) as v', WC, 'date_trunc_ym(fecha_de_firma), tipo_de_contrato', '', 'm', '6000'),
        q('personas.csv', 'id_contrato, proveedor_adjudicado, tipodocproveedor, valor_del_contrato',
          f"{W} AND valor_del_contrato >= 30000000000 AND (starts_with(tipodocproveedor,'C') OR starts_with(tipodocproveedor,'Tarjeta') OR starts_with(tipodocproveedor,'Registro'))",
          '', '', 'valor_del_contrato DESC', '5000'),
    ]
    for y in _anios(fin):
        e, f = f'{y}-01-01', f'{y + 1}-01-01'
        if f > fin:
            f = fin
        wy = f"fecha_de_firma >= '{e}' AND fecha_de_firma < '{f}'"
        tareas.append(q(f'orden/s2_mot_{y}.csv', 'date_trunc_ym(fecha_de_firma) as m, orden, tipo_de_contrato, count(1) as n, '
                        'sum(case(valor_del_contrato < 10000000000000, valor_del_contrato, true, 0)) as v', wy,
                        'm, orden, tipo_de_contrato', '', 'm, orden, tipo_de_contrato', '50000'))
        tareas.append(q(f'orden/s2_dep_{y}.csv', 'departamento, orden, count(1) as n', wy, 'departamento, orden', '', 'departamento, orden', '50000'))
    _paralelo(tareas)
    depto_tipo(T / 'orden', fin)

    # el contrato más caro de cada mes: se busca por el máximo que ya trae val_mes
    if (T / 'val_mes.csv').exists() and (T / 'val_mes.csv').stat().st_size:
        pares = []
        for l in (T / 'val_mes.csv').read_text(encoding='utf-8').splitlines()[1:]:
            c = l.replace('"', '').split(',')
            pares.append((c[0][:7], c[4]))
        partes, ok = [], True
        sel = 'date_trunc_ym(fecha_de_firma) as m, nombre_entidad, proveedor_adjudicado, tipo_de_contrato, valor_del_contrato, descripcion_del_proceso, urlproceso'
        for i in range(0, len(pares), 25):
            conds = [f"(fecha_de_firma >= '{ym}-01' AND fecha_de_firma < '{_mes_sig(ym)}' AND valor_del_contrato = {mx})" for ym, mx in pares[i:i + 25]]
            dest = T / '_mx.csv'
            if _baja(J, {'select': sel, 'where': f"{W} AND ({' OR '.join(conds)})", 'order': 'valor_del_contrato DESC', 'limit': '600'},
                     dest, intentos=1, tiempo=900, minimo_lineas=1):
                b = dest.read_bytes()
                partes.append(b if not partes else b.split(b'\n', 1)[1] if b'\n' in b else b'')
            else:
                ok = False
        cuerpo = b''.join(partes)
        if ok and lineas(cuerpo) >= 2:
            (T / 'max_mes.csv').write_bytes(cuerpo)
            log(f'ok max_mes.csv {lineas(cuerpo) - 1}')
        else:
            log('FALLO max_mes.csv')

    esperados = ['anio_orden_tipo', 'mes_orden', 'mes_tipo', 'entidad_anio', 'depto_anio', 'nit_anio', 'nit_meta', 'nit_nombre_full',
                 'val_mes', 'contratistas', 'ps_nit_anio', 'ps_depto_anio', 'ps_duracion', 'gasto_mes_tipo', 'personas', 'max_mes']
    falta = [f'{n}.csv' for n in esperados if not ((T / f'{n}.csv').exists() and (T / f'{n}.csv').stat().st_size)]
    falta += [f'orden/{p}_{y}.csv' for y in _anios(fin) for p in ('s2_mot', 's2_dep', 's2_dt')
              if not ((T / 'orden' / f'{p}_{y}.csv').exists() and (T / 'orden' / f'{p}_{y}.csv').stat().st_size)]
    for f in falta:
        log(f'FALTA {f}')
    if falta:
        raise RuntimeError('SECOP2_FALLO: no se toca ningún dato vigente')
    for n in esperados:
        shutil.copyfile(T / f'{n}.csv', d / f'{n}.csv')
    (d / 'orden').mkdir(exist_ok=True)
    for f in (T / 'orden').glob('*.csv'):
        shutil.copyfile(f, d / 'orden' / f.name)
    log('SECOP2_OK')


def depto_tipo(salida, fin):
    """SECOP II: contratos por departamento x orden x tipo, un archivo por año (orden/s2_dt_AAAA.csv)."""
    ok = True
    for y in _anios(fin):
        e, f = f'{y}-01-01', f'{y + 1}-01-01'
        if f > fin:
            f = fin
        dest = salida / f's2_dt_{y}.csv'
        if _baja(J, {'select': 'departamento, orden, tipo_de_contrato, count(1) as n', 'where': f"fecha_de_firma >= '{e}' AND fecha_de_firma < '{f}'",
                     'group': 'departamento, orden, tipo_de_contrato', 'order': 'departamento, orden, tipo_de_contrato', 'limit': '50000'},
                 dest, espera=20, tiempo=900):
            log(f'ok s2_dt_{y}.csv {lineas(dest.read_bytes()) - 1}')
        else:
            log(f'FALLO s2_dt_{y}.csv')
            ok = False
    if ok:
        log('DT_OK')
    return ok


# ---------------------------------------------------------------- SECOP I (desde 2024, dataset oficial f789-7hwg)
ORDF = ("case(upper(nombre_entidad) like '%AUT%NOMA REGIONAL%' OR (upper(nombre_entidad) like '%CORPORACI%' AND "
        "upper(nombre_entidad) like '%DESARROLLO SOSTENIBLE%'), 'CAR', true, nivel_entidad)")
ORDI = ("case(upper(nombre_de_la_entidad) like '%AUT%NOMA REGIONAL%' OR (upper(nombre_de_la_entidad) like '%CORPORACI%' AND "
        "upper(nombre_de_la_entidad) like '%DESARROLLO SOSTENIBLE%'), 'CAR', true, nivel_entidad)")


def secop1():
    d, fin = ruta(), os.environ['SECOP_FIN']
    T = d / 'actualizar' / 'tmp_s1'
    shutil.rmtree(T, ignore_errors=True)
    for c in ('s1tot', 's1agg', 'orden/ent'):
        (T / c).mkdir(parents=True)

    def uno(clase, ym):
        def f():
            W = f"fecha_de_firma_del_contrato >= '{ym}-01' AND fecha_de_firma_del_contrato < '{_mes_sig(ym)}'"
            sel, grp, out = {
                'tot': ('count(distinct uid) as n, count(1) as filas', '', T / 's1tot' / f'{ym}.csv'),
                'agg': ('tipo_de_contrato, nit_de_la_entidad, nombre_entidad, departamento_entidad, count(distinct uid) as n',
                        'tipo_de_contrato, nit_de_la_entidad, nombre_entidad, departamento_entidad', T / 's1agg' / f'ag_{ym}.csv'),
                'ord': (f'{ORDF} as ord, tipo_de_contrato, departamento_entidad, count(distinct uid) as n',
                        'ord, tipo_de_contrato, departamento_entidad', T / 'orden' / f's1f_{ym}.csv'),
                'ent': (f'nit_de_la_entidad, {ORDF} as ord, count(1) as n', 'nit_de_la_entidad, ord', T / 'orden' / 'ent' / f'f_{ym}.csv'),
            }[clase]
            partes, o = [], 0
            while True:
                pg = out.with_suffix('.pg')
                params = {'select': sel, 'where': W}
                if grp:
                    params.update({'group': grp, 'order': grp, 'limit': '50000', 'offset': str(o)})
                if not _baja(F, params, pg, espera=20, tiempo=900, minimo_lineas=1):
                    log(f'FALLO {clase} {ym}')
                    return False
                b = pg.read_bytes()
                pg.unlink()
                n = lineas(b) - 1
                partes.append(b if o == 0 else (b.split(b'\n', 1)[1] if b'\n' in b else b''))
                if not grp or n < 50000:
                    break
                o += 50000
            out.write_bytes(b''.join(partes))
            return True
        return f

    meses, y, m = [], 2024, 1
    while f'{y}-{m:02d}-01' < fin:
        meses.append(f'{y}-{m:02d}')
        m += 1
        if m > 12:
            m, y = 1, y + 1
    _paralelo([uno(c, ym) for ym in meses for c in ('tot', 'agg', 'ord', 'ent')])
    falta = []
    for ym in meses:
        for f in (f's1tot/{ym}.csv', f's1agg/ag_{ym}.csv', f'orden/s1f_{ym}.csv', f'orden/ent/f_{ym}.csv'):
            p = T / f
            if not (p.exists() and p.stat().st_size):
                falta.append(f)
                log(f'FALTA {f}')
    if falta:
        raise RuntimeError('SECOP1_FALLO: no se toca ningún dato vigente')
    # control: la suma de los grupos debe dar el total del mes. Si no cuadra, la descarga vino
    # incompleta (una recarga a medias de datos.gov.co): no se copia nada a los datos vigentes.
    import csv as _csv
    descuadres = []
    for ym in meses:
        tot = (T / 's1tot' / f'{ym}.csv').read_text(encoding='utf-8').strip().splitlines()[-1].replace('"', '').split(',')[0]
        with open(T / 's1agg' / f'ag_{ym}.csv', encoding='utf-8', newline='') as h:
            filas = list(_csv.reader(h))[1:]
        suma = sum(int(r[4]) for r in filas if len(r) > 4 and r[4])
        if str(suma) != tot:
            log(f'AVISO {ym}: grupos {suma} vs total {tot}')
            descuadres.append(f'{ym} (grupos {suma} vs total {tot})')
    if descuadres:
        raise RuntimeError('SECOP1_FALLO: los grupos no cuadran con el total del mes en ' +
                           ', '.join(descuadres) + ': no se toca ningún dato vigente')
    for c in ('s1tot', 's1agg', 'orden/ent'):
        (d / c).mkdir(parents=True, exist_ok=True)
    for f in (T / 's1tot').glob('*.csv'):
        shutil.copyfile(f, d / 's1tot' / f.name)
    for f in (T / 's1agg').glob('*.csv'):
        shutil.copyfile(f, d / 's1agg' / f.name)
    for f in (T / 'orden').glob('s1f_*.csv'):
        shutil.copyfile(f, d / 'orden' / f.name)
    for f in (T / 'orden' / 'ent').glob('*.csv'):
        shutil.copyfile(f, d / 'orden' / 'ent' / f.name)
    log(f'SECOP1_OK {len(meses)} meses')


# ---------------------------------------------------------------- 1 al 6 de agosto de los años de cambio de gobierno
def agosto():
    """El presidente se posesiona el 7 de agosto: esos seis días son del gobierno saliente.
    orden/ago6_s2_AAAA.csv (SECOP II) y orden/ago6_s1_AAAA.csv (SECOP I: integrado antes de 2024, oficial desde 2024)."""
    d, fin = ruta(), os.environ['SECOP_FIN']
    T = d / 'actualizar' / 'tmp_ago'
    shutil.rmtree(T, ignore_errors=True)
    T.mkdir(parents=True)

    def baja(ds, sel, where, grp, dest):
        ok = _baja(ds, {'select': sel, 'where': where, 'group': grp, 'order': grp, 'limit': '50000'}, dest, espera=20, tiempo=900, minimo_lineas=1)
        if not ok:
            log(f'FALLO {dest.name}')
        return ok

    falta, anios = False, []
    for y in range(2018, 2101, 4):
        if not f'{y}-08-07' < fin:
            break
        anios.append(y)
        W2 = f"fecha_de_firma >= '{y}-08-01' AND fecha_de_firma < '{y}-08-07'"
        W1 = f"fecha_de_firma_del_contrato >= '{y}-08-01' AND fecha_de_firma_del_contrato < '{y}-08-07'"
        falta |= not baja(J, 'orden, tipo_de_contrato, count(1) as n', W2, 'orden, tipo_de_contrato', T / f'ago6_s2_{y}.csv')
        if y < 2024:
            falta |= not baja(R, f'{ORDI} as ord, tipo_de_contrato, count(distinct numero_del_contrato) as n', f"origen='SECOPI' AND {W1}",
                              'ord, tipo_de_contrato', T / f'ago6_s1_{y}.csv')
        else:
            falta |= not baja(F, f'{ORDF} as ord, tipo_de_contrato, count(distinct uid) as n', W1, 'ord, tipo_de_contrato', T / f'ago6_s1_{y}.csv')
    if falta:
        raise RuntimeError('AGOSTO_FALLO: no se copia nada')
    for f in T.glob('ago6_*.csv'):
        shutil.copyfile(f, d / 'orden' / f.name)
    log(f"AGOSTO_OK años: {' '.join(str(a) for a in anios)}")


if __name__ == '__main__':
    import sys
    {'secop2': secop2, 'secop1': secop1, 'agosto': agosto}[sys.argv[1]]()
