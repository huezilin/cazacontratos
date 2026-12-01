"""Actualización diaria de Cazacontratos. Hace lo mismo que se hacía a mano:

  1. Dos descargas completas del mismo día: una con corte al 30 de septiembre de 2026 y otra hasta hoy.
     La segunda reutiliza las consultas idénticas de la primera (meses y años cerrados, procesos).
  2. Mientras tanto, en paralelo, las descargas del buscador (no dependen de las anteriores).
  3. Suma lo nuevo a la base aprobada al 30 de septiembre, sin arrastrar la caída de datos abiertos.
  4. Arma el índice del buscador y la carpeta sitio/.
  5. Con --publicar-en, revisa los controles contra lo que ya está publicado en esa carpeta y, si pasan,
     la reemplaza de una sola vez (para los servidores del periódico).

Si cualquier paso falla, se detiene con error y no se publica nada: el sitio sigue con la versión anterior.

Uso:
  python py/correr.py                                  actualización completa (deja sitio/)
  python py/correr.py --publicar-en /srv/cazacontratos/sitio
  python py/correr.py --sin-buscador                   sin rehacer el buscador (más rápido, para probar)
  python py/correr.py --solo-tablero                   para editar: rehace el tablero sin descargar nada
Salida: 0 si todo salió bien; 1 si falló un paso; 2 si los controles no dejaron publicar.
"""
import argparse
import datetime as dt
import os
import shutil
import sys
import threading
import time
import traceback

import comun
from comun import log, ruta
import actualizar
import buscador
import publicar
import sumar
import tablero

CORTE_SEP = '2026-10-01'   # primer día después de la base aprobada al 30 de septiembre de 2026


def paso(nombre, fn):
    t = time.time()
    print(f'::group::{nombre}', flush=True)
    try:
        fn()
    finally:
        print('::endgroup::', flush=True)
    log(f'{nombre}: {(time.time() - t) / 60:.0f} min')


# Última descarga de cada corte que pasó todos los controles: es la línea base de la corrida siguiente.
# Solo se reemplaza al final, cuando todo pasó, para que una descarga mala nunca se vuelva la referencia.
ACEPTADA = {'sep': 'aceptado_corte_sep.json', 'completo': 'aceptado_completo.json'}


class Retenido(RuntimeError):
    """Los controles dijeron «no se publica»: se detiene todo y el sitio sigue con la versión anterior."""


def exige(veredicto, cual):
    if not veredicto or not veredicto.get('publicar'):
        alertas = (veredicto or {}).get('alertas') or ['sin veredicto de los controles']
        raise Retenido(f'NO SE PUBLICA ({cual}): ' + ' | '.join(alertas))


def cortes_cuadran(sep, completo):
    """Las dos descargas del mismo día tienen que coincidir en todo lo firmado hasta el 30 de septiembre de 2026:
    la suma de lo nuevo es «completa − corte», y si una de las dos llegó a medias (datos.gov.co recargando
    la base), esa resta sale mal sin que nada más lo note."""
    def por_anio(D):
        o = {}
        for r in D['hm']:
            mes = str(D['meses'][int(r[0])])
            if mes < CORTE_SEP[:7]:
                k = f"{'SECOP II' if int(r[1]) == 1 else 'SECOP I'} {mes[:4]}"
                o[k] = o.get(k, 0) + int(r[4])
        return o
    S, C = por_anio(comun.leer_json(sep)), por_anio(comun.leer_json(completo))
    alertas = []
    for k in sorted(set(S) | set(C)):
        s, c = S.get(k, 0), C.get(k, 0)
        if max(s, c) >= 1000 and abs(c - s) > 0.005 * max(s, c):
            alertas.append(f'{k}: la descarga con corte dice {comun.fmt_es(s)} y la completa {comun.fmt_es(c)}.')
    ts, tc = sum(S.values()), sum(C.values())
    if ts and abs(tc - ts) > 0.001 * ts:
        alertas.append(f'Hasta el 30 de septiembre, las dos descargas no cuadran ({comun.fmt_es(ts)} contra {comun.fmt_es(tc)}).')
    if alertas and not comun.forzado():
        raise Retenido('NO SE PUBLICA (las dos descargas del día no coinciden hasta el 30 de septiembre): ' + ' | '.join(alertas))
    log('CORTES_CUADRAN' + (' (alertas aceptadas con SECOP_FORZAR)' if alertas else ''))


def dos_cortes():
    d, a = ruta(), ruta('actualizar')
    exige(actualizar.actualizar(fin=CORTE_SEP, base=a / ACEPTADA['sep']), 'descarga con corte al 30 de septiembre')
    shutil.copyfile(d / 'datos.json', a / 'datos_hoy_corte_sep.json')
    log('CORTE_SEP_OK')
    exige(actualizar.actualizar(base=a / ACEPTADA['completo']), 'descarga completa')
    shutil.copyfile(d / 'datos.json', a / 'datos_hoy_completo.json')
    log('COMPLETO_OK')
    cortes_cuadran(a / 'datos_hoy_corte_sep.json', a / 'datos_hoy_completo.json')


def aceptar_descargas():
    """Todo pasó: las descargas de hoy y el sitio armado quedan como referencia para la próxima corrida.
    En GitHub Actions, anterior/ se vuelve a bajar del sitio publicado al empezar; en un computador o servidor
    sin --publicar-en, anterior/ guarda la última versión que pasó los controles."""
    d, a = ruta(), ruta('actualizar')
    shutil.copyfile(a / 'datos_hoy_corte_sep.json', a / ACEPTADA['sep'])
    shutil.copyfile(a / 'datos_hoy_completo.json', a / ACEPTADA['completo'])
    (d / 'anterior').mkdir(exist_ok=True)
    shutil.copyfile(d / 'sitio' / 'datos.json', d / 'anterior' / 'datos.json')
    if (d / 'sitio' / 'buscador' / 'indice.json').exists():
        shutil.copyfile(d / 'sitio' / 'buscador' / 'indice.json', d / 'anterior' / 'indice.json')
    log('Descargas y sitio de hoy aceptados como referencia para la próxima corrida')


class EnParalelo(threading.Thread):
    """Corre una función en otro hilo y guarda su error para revisarlo después."""

    def __init__(self, fn):
        super().__init__(daemon=True)
        self.fn, self.error = fn, None

    def run(self):
        try:
            self.fn()
        except BaseException as e:   # noqa: BLE001
            self.error = e
            traceback.print_exc()

    def espera(self):
        self.join()
        if self.error:
            raise RuntimeError(f'falló la descarga del buscador: {self.error}') from self.error


def main(sin_buscador=False, publicar_en=None):
    t0 = time.time()
    d = ruta()
    log(f'Carpeta: {d} · Fecha: {dt.datetime.now():%Y-%m-%d %H:%M} · Python {sys.version.split()[0]}')
    (d / 'salida').mkdir(exist_ok=True)
    (d / 'buscador' / 'pub' / 'buscador').mkdir(parents=True, exist_ok=True)
    comun.activar_cache(d / 'actualizar' / 'cache')
    # dashboard.html va primero: cada corrida lo necesita para ensamblar el tablero (en una copia nueva no existe)
    paso('Plantilla del tablero con buscador', tablero.insertar_buscador)
    bajadas = None
    if not sin_buscador:
        bajadas = EnParalelo(lambda: buscador.bajar_todo(hilos=3))
        bajadas.start()
    paso('Descargas con dos cortes', dos_cortes)
    paso('Suma de lo nuevo a la base aprobada', sumar.sumar)
    if bajadas:
        paso('Índice del buscador', lambda: (bajadas.espera(), buscador.armar()))
    paso('Carpeta del sitio', publicar.armar_sitio)
    if publicar_en:
        if not publicar.instalar(publicar_en):
            return 2
        aceptar_descargas()
    else:
        # sin servidor propio (GitHub Actions publica en otro paso): los mismos controles corren aquí y otra vez
        # en el flujo antes de publicar; si no pasan, la corrida termina con error y no se acepta nada
        if not publicar.verificar(d / 'sitio', d / 'anterior'):
            return 2
        if os.environ.get('GITHUB_ACTIONS') != 'true':
            # Corrida local sin --publicar-en: la versión de hoy pasa a ser la referencia de la próxima.
            # En GitHub Actions NO se promueve nada: anterior/ es la línea base bajada del sitio publicado y el
            # segundo gate del workflow debe comparar contra ella; si se sobrescribiera aquí, ese control
            # compararía el sitio de hoy consigo mismo y nunca dispararía (además, la próxima corrida vuelve a
            # bajar la línea base del sitio publicado).
            aceptar_descargas()
    log(f'TODO_OK en {(time.time() - t0) / 60:.0f} min')
    return 0


def solo_tablero():
    """Para editar: rehace el tablero con los datos que ya están (sin descargar nada).
    Sirve después de cambiar la plantilla, el panel del buscador, los estilos o los textos."""
    tablero.insertar_buscador()
    sumar.sumar()
    log('Tablero rehecho: contratos_dashboard.html')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description='Actualización diaria de Cazacontratos')
    p.add_argument('--sin-buscador', action='store_true', help='no rehace el buscador (usa el que ya está en buscador/pub)')
    p.add_argument('--solo-tablero', action='store_true', help='rehace el tablero sin descargar (para editar)')
    p.add_argument('--publicar-en', metavar='CARPETA', help='carpeta del servidor web donde se instala el sitio si pasan los controles')
    x = p.parse_args()
    if x.solo_tablero:
        solo_tablero()
        sys.exit(0)
    try:
        sys.exit(main(x.sin_buscador, x.publicar_en))
    except Retenido as e:
        log(str(e))
        sys.exit(2)
    except Exception as e:   # noqa: BLE001
        log(f'ERROR: {e}')
        sys.exit(1)
