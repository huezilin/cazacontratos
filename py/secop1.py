"""SECOP I: reemplaza 2024 en adelante con el dataset oficial f789-7hwg (antes s1_reemplazar.ps1)
y consolida el orden por NIT (antes actualizar/consolidar_ent.ps1)."""
import shutil

from comun import DictCI, clave_cultura, escribir_csv_curl, leer_filas, log, ruta

CORTE = '2024-01'
NOMBRES = ['s1_mes', 's1_mes_tipo', 's1_anio_tipo', 's1_ent_anio', 's1_depto_anio']


def leer(f):
    return leer_filas(f, recorta=True)[1]


def s1_reemplazar():
    d = ruta()
    bk = d / 's1_respaldo_integrado'
    if not bk.exists():   # respaldo una sola vez: nunca se pisa el original
        bk.mkdir()
        for n in NOMBRES:
            shutil.copyfile(d / f'{n}.csv', bk / f'{n}.csv')
    old = {n: leer(bk / f'{n}.csv') for n in NOMBRES}

    # nombre de entidad: se conserva el que ya tenía cada NIT en el integrado
    cnt = DictCI()
    for r in old['s1_ent_anio']:
        k = f'{r[0]}|{r[1]}'
        cnt[k] = cnt.get(k, 0) + int(r[4])
    nom_por_nit = DictCI()
    for k in sorted(cnt.claves(), key=lambda k: -cnt[k]):
        p = k.split('|', 1)
        if p[0] not in nom_por_nit:
            nom_por_nit[p[0]] = p[1]
    es_sin_nit = lambda n: not any(c.isdigit() for c in n)

    mes, mes_tipo, anio_tipo, ent, dep = DictCI(), DictCI(), DictCI(), DictCI(), DictCI()
    for f in sorted((d / 's1tot').glob('*.csv'), key=lambda p: clave_cultura(p.name)):
        if f.stem >= CORTE:
            linea = f.read_text(encoding='utf-8-sig').splitlines()[1]
            mes[f.stem] = int(linea.replace('"', '').split(',')[0])
    for f in sorted((d / 's1agg').glob('ag_*.csv'), key=lambda p: clave_cultura(p.name)):
        m = f.stem[3:]
        if m < CORTE:
            continue
        y = m[:4]
        for r in leer(f):
            tipo_, nit, nom, dp, n = r[0], r[1], r[2], r[3], int(r[4])
            for h, k in ((mes_tipo, f'{m}|{tipo_}'), (anio_tipo, f'{y}|{tipo_}'), (dep, f'{y}|{dp}')):
                h[k] = h.get(k, 0) + n
            if not es_sin_nit(nit) and nit in nom_por_nit:
                nom = nom_por_nit[nit]
            k = f'{nit}\t{nom}\t{dp}\t{y}'
            ent[k] = ent.get(k, 0) + n

    ordena = lambda h: sorted(h.claves(), key=clave_cultura)
    f1 = [r for r in old['s1_mes'] if r[0][:7] < CORTE] + [[f'{k}-01T00:00:00.000', mes[k]] for k in ordena(mes)]
    escribir_csv_curl(d / 's1_mes.csv', ['m', 'n'], f1)
    f2 = [r for r in old['s1_mes_tipo'] if r[0][:7] < CORTE] + \
         [[f"{k.split('|', 1)[0]}-01T00:00:00.000", k.split('|', 1)[1], mes_tipo[k]] for k in ordena(mes_tipo)]
    escribir_csv_curl(d / 's1_mes_tipo.csv', ['m', 'tipo_de_contrato', 'n'], f2)
    f3 = [r for r in old['s1_anio_tipo'] if r[0][:4] < CORTE[:4]] + \
         [[f"{k.split('|', 1)[0]}-01-01T00:00:00.000", k.split('|', 1)[1], anio_tipo[k]] for k in ordena(anio_tipo)]
    escribir_csv_curl(d / 's1_anio_tipo.csv', ['a', 'tipo_de_contrato', 'n'], f3)
    # mismo umbral que la consulta original del integrado: más de 300 contratos por entidad y año
    f4 = [r for r in old['s1_ent_anio'] if r[3][:4] < CORTE[:4]] + \
         [(lambda p: [p[0], p[1], p[2], f'{p[3]}-01-01T00:00:00.000', ent[k]])(k.split('\t')) for k in ent.claves() if ent[k] > 300]
    escribir_csv_curl(d / 's1_ent_anio.csv', ['nit_de_la_entidad', 'nombre_de_la_entidad', 'departamento_entidad', 'a', 'n'], f4)
    f5 = [r for r in old['s1_depto_anio'] if r[1][:4] < CORTE[:4]] + \
         [[k.split('|', 1)[1], f"{k.split('|', 1)[0]}-01-01T00:00:00.000", dep[k]] for k in ordena(dep)]
    escribir_csv_curl(d / 's1_depto_anio.csv', ['departamento_entidad', 'a', 'n'], f5)

    # control: los cinco archivos deben dar el mismo total por año (la columna de entidades queda
    # fuera por su umbral de >300 contratos, que es de diseño). Si los desgloses no cuadran con el
    # total mensual, los datos de SECOP I vinieron inconsistentes y no se construye nada.
    log('anio   mes     mes_tipo  anio_tipo  entidad   depto')
    descuadres = []
    for y in range(2016, int(max(mes.claves() or ['2026'])[:4]) + 1):
        y = str(y)
        a = sum(int(r[1]) for r in f1 if str(r[0]).startswith(y))
        b = sum(int(r[2]) for r in f2 if str(r[0]).startswith(y))
        c = sum(int(r[2]) for r in f3 if str(r[0]).startswith(y))
        e = sum(int(r[4]) for r in f4 if str(r[3]).startswith(y))
        g = sum(int(r[2]) for r in f5 if str(r[1]).startswith(y))
        log(f'{y}  {a:>9,} {b:>9,} {c:>9,} {e:>9,} {g:>9,}')
        # Los años del Integrado (antes de 2024) vienen del respaldo congelado y allí las tablas anuales
        # (anio_tipo, depto) cuentan cada contrato una vez al año, así que dan un poco menos que la suma de los
        # meses (2016: 1.050.329 por meses y 1.048.367 por año). Ese par se compara por separado; desde 2024,
        # que se arma con las descargas de hoy, los cuatro deben dar lo mismo.
        if (a != b or c != g) if y < CORTE[:4] else len({a, b, c, g}) > 1:
            descuadres.append(f'{y} (mes {a:,} / mes_tipo {b:,} / anio_tipo {c:,} / depto {g:,})')
    if descuadres:
        raise RuntimeError('SECOP1_FALLO: los desgloses no cuadran con el total mensual en ' +
                           '; '.join(descuadres))


def consolidar_ent():
    o = ruta('orden')
    fs = sorted((o / 'ent').glob('*.csv'), key=lambda p: clave_cultura(p.name))
    for pre, salida, col in (('i', 's1i_ent.csv', 'nombre_de_la_entidad'), ('f', 's1f_ent.csv', 'nombre_entidad')):
        acc = {}
        for f in fs:
            if not f.name.startswith(pre + '_'):
                continue
            for r in leer(f):
                k = (r[0], r[1])
                acc[k] = acc.get(k, 0) + int(r[2])
        with open(o / salida, 'w', encoding='utf-8', newline='') as h:
            q = lambda v: '"' + str(v).replace('"', '""') + '"'
            h.write(f'"nit_de_la_entidad","{col}","ord","n"\n')
            for (nit, orr), n in acc.items():
                h.write(','.join((q(nit), q(''), q(orr), q(n))) + '\n')
        log(f'{salida}: {len(acc)} pares NIT-orden')


if __name__ == '__main__':
    s1_reemplazar()
    consolidar_ent()
