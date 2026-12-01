"""Piezas compartidas de la actualización de Cazacontratos (versión en Python).

Reemplaza a los scripts de PowerShell y Bash. Solo usa la biblioteca estándar de Python,
así que corre igual en Linux (GitHub Actions) y en Windows.

La carpeta de trabajo es SECOP_DIR; si no está definida, es la raíz del repositorio
(la carpeta que contiene a py/).
"""
import csv
import datetime as dt
import gzip
import hashlib
import http.client
import io
import shutil
import json
import math
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zlib
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

csv.field_size_limit(min(sys.maxsize, 2**31 - 1))

RAIZ = Path(os.environ.get('SECOP_DIR') or Path(__file__).resolve().parent.parent)
API = 'https://www.datos.gov.co/resource/'
AGENTE = 'cazacontratos/1.0'


def ruta(*partes):
    return RAIZ.joinpath(*partes)


def hoy():
    """Fecha de hoy en Colombia (el flujo pone TZ=America/Bogota)."""
    return dt.date.today()


# ---------------------------------------------------------------- consultas a datos.gov.co

def url_soql(dataset, params, formato='json'):
    q = urllib.parse.urlencode({'$' + k: v for k, v in params.items() if v not in (None, '')})
    return f'{API}{dataset}.{formato}?{q}'


def pedir(url, tiempo=1500):
    """Una consulta. Pide la respuesta comprimida (gzip): datos.gov.co la manda mucho más liviana.
    Si existe SOCRATA_APP_TOKEN (una clave gratuita de datos.gov.co), la envía para que no limiten las consultas."""
    h = {'User-Agent': AGENTE, 'Accept-Encoding': 'gzip'}
    if os.environ.get('SOCRATA_APP_TOKEN'):
        h['X-App-Token'] = os.environ['SOCRATA_APP_TOKEN']
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=tiempo) as r:
        b = r.read()
        return gzip.decompress(b) if r.headers.get('Content-Encoding') == 'gzip' else b


# ---- memoria del día: la corrida con corte al 30 de septiembre y la completa repiten muchas consultas
# idénticas (meses de SECOP I, años cerrados, procesos de los contratos grandes). La segunda reutiliza
# la respuesta de la primera. Solo se guardan respuestas que pasaron la validación, y solo las del mismo día.
CACHE = None


def activar_cache(carpeta):
    """Usa carpeta/AAAA-MM-DD para las respuestas de hoy y borra las de otros días."""
    global CACHE
    base = Path(carpeta)
    hoy_ = dt.date.today().isoformat()
    if base.exists():
        for d in base.iterdir():
            if d.is_dir() and d.name != hoy_:
                shutil.rmtree(d, ignore_errors=True)
    CACHE = base / hoy_
    CACHE.mkdir(parents=True, exist_ok=True)


def _cache_archivo(url):
    return CACHE / hashlib.sha1(url.encode()).hexdigest() if CACHE else None


def cache_lee(url):
    f = _cache_archivo(url)
    return f.read_bytes() if f and f.exists() else None


def cache_guarda(url, b):
    f = _cache_archivo(url)
    if f:
        tmp = f.with_suffix('.tmp')
        tmp.write_bytes(b)
        tmp.replace(f)


def pedir_con_reintentos(url, intentos=5, espera=30, tiempo=1500, valida=None, aviso=None, cache=True):
    """Baja una URL; reintenta con espera creciente. valida(bytes) -> bool decide si la respuesta sirve."""
    if cache:
        b = cache_lee(url)
        if b is not None:
            return b
    ultimo = None
    for t in range(1, intentos + 1):
        try:
            b = pedir(url, tiempo)
            if valida is None or valida(b):
                if cache:
                    cache_guarda(url, b)
                return b
            ultimo = 'respuesta vacía o incompleta'
        # IncompleteRead (http.client.HTTPException): datos.gov.co corta a veces la respuesta a la mitad;
        # no es OSError, así que antes se escapaba sin reintentar (fallas del 27 y 28 de noviembre en GitHub)
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError, EOFError, zlib.error) as e:
            ultimo = str(e)
        if t < intentos:
            (aviso or log)(f'  reintento {t}: {ultimo}')
            time.sleep(espera * t)
    raise RuntimeError(f'falló la consulta tras {intentos} intentos: {ultimo}')


def soql_json(dataset, params, **kw):
    return json.loads(pedir_con_reintentos(url_soql(dataset, params, 'json'), **kw))


def lineas(b):
    return b.count(b'\n')


# ---------------------------------------------------------------- CSV

def leer_csv(f):
    """Lista de diccionarios (como Import-Csv). Acepta archivos con o sin BOM."""
    with open(f, encoding='utf-8-sig', newline='') as h:
        return [{k: _celda_cruda(v) for k, v in x.items()} for x in csv.DictReader(h)]


def leer_filas(f, recorta=False):
    """(cabecera, filas) con las filas como listas. recorta=True imita a TextFieldParser de .NET,
    que quita los espacios de los bordes de cada campo."""
    with open(f, encoding='utf-8-sig', newline='') as h:
        r = csv.reader(h)
        cab = next(r, [])
        if recorta:
            return [c.strip() for c in cab], [[_celda_cruda(c).strip() for c in x] for x in r]
        return cab, [[_celda_cruda(c) for c in x] for x in r]


# ---- inyección de fórmulas en hojas de cálculo (CSV): un valor de terceros que empiece por
# «=», «+», «@» o un «-» que no sea un número se ejecutaría como fórmula al abrir el archivo en
# Excel/LibreOffice. Se neutraliza anteponiendo «'» al escribir y se revierte al leer, de modo que
# el intercambio interno del pipeline no se corrompe. Los negativos numéricos quedan intactos.
_FORMULA = ('=', '+', '@')
_NUMERO = re.compile(r'^-?[0-9]+([.,][0-9]+)?$')


def _neutra_celda(v):
    s = str(v)
    return "'" + s if s.startswith(_FORMULA) or (s.startswith('-') and not _NUMERO.match(s)) else s


def _celda_cruda(v):
    s = str(v)
    if s.startswith("'") and len(s) > 1 and (s[1] in _FORMULA or (s[1] == '-' and not _NUMERO.match(s[1:]))):
        return s[1:]
    return s


def escribir_csv_ps(f, campos, filas):
    """Como Export-Csv de PowerShell: todo entre comillas, CRLF, UTF-8 con BOM."""
    with open(f, 'w', encoding='utf-8-sig', newline='') as h:
        w = csv.writer(h, quoting=csv.QUOTE_ALL, lineterminator='\r\n')
        w.writerow(campos)
        for x in filas:
            w.writerow([_neutra_celda(x.get(c, '') if isinstance(x, dict) else x[i]) for i, c in enumerate(campos)])


def escribir_csv_curl(f, cab, filas):
    """Como lo entrega datos.gov.co: todo entre comillas, LF, UTF-8 sin BOM."""
    def q(v):
        return '"' + _neutra_celda(v).replace('"', '""') + '"'
    with open(f, 'w', encoding='utf-8', newline='') as h:
        h.write(','.join(q(c) for c in cab) + '\n')
        for r in filas:
            h.write(','.join(q(v) for v in r) + '\n')


# ---------------------------------------------------------------- JSON

def leer_json(f):
    with open(f, encoding='utf-8-sig') as h:
        return json.load(h)


def num_json(x):
    """Enteros como enteros (un double entero se publica sin decimales, como hacía PowerShell)."""
    if isinstance(x, float) and x.is_integer() and abs(x) < 9e15:
        return int(x)
    return x


def a_json(obj):
    def limpia(o):
        if isinstance(o, float):
            return num_json(o)
        if isinstance(o, dict):
            return {k: limpia(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [limpia(v) for v in o]
        return o
    return json.dumps(limpia(obj), ensure_ascii=False, separators=(',', ':'))


# Los datos van dentro de <script id="datos" type="application/json"> en la página. Vienen del SECOP, donde
# cualquiera registra nombres y descripciones: un «</script>» en un nombre cerraría la etiqueta y lo que siga
# se ejecutaría como HTML en el origen del sitio. En JSON, «<», «>» y «&» solo pueden ir dentro de cadenas, así
# que escribirlos como <, > y & no cambia lo que lee JSON.parse. U+2028 y U+2029 también se
# escapan (son saltos de línea para algunos lectores de JavaScript).
_EN_SCRIPT = {'<': '\\u003c', '>': '\\u003e', '&': '\\u0026', ' ': '\\u2028', ' ': '\\u2029'}


# Controles que fallan cerrados: si falta con qué comparar, no se publica, salvo que alguien lo autorice
# a propósito. SECOP_PRIMERA=true es solo para la primera publicación (no hay versión anterior);
# SECOP_FORZAR=true publica aunque haya alertas, después de revisarlas.
def primera_publicacion():
    return os.environ.get('SECOP_PRIMERA') == 'true'


def forzado():
    return os.environ.get('SECOP_FORZAR') == 'true'


def json_en_script(txt):
    """Texto JSON listo para pegar dentro de una etiqueta <script> sin que pueda cerrarla."""
    return ''.join(_EN_SCRIPT.get(c, c) for c in txt)


def insertar_datos(html, txt):
    """Pone los datos en la única marca /*__DATOS__*/ de la página, escapados para ir dentro de <script>."""
    if html.count('/*__DATOS__*/') != 1:
        raise RuntimeError('la página debe tener una sola marca /*__DATOS__*/')
    seguro = json_en_script(txt)
    if '</' in seguro.lower() or '<!--' in seguro:
        raise RuntimeError('los datos todavía pueden cerrar la etiqueta <script>')
    return html.replace('/*__DATOS__*/', seguro)


def escribir_texto(f, t, bom=False):
    Path(f).parent.mkdir(parents=True, exist_ok=True)
    with open(f, 'w', encoding='utf-8-sig' if bom else 'utf-8', newline='') as h:
        h.write(t)


def leer_texto(f):
    with open(f, encoding='utf-8-sig', newline='') as h:
        return h.read()


# ---------------------------------------------------------------- números (mismas reglas que .NET)

def dbl(s):
    """[double]::TryParse con InvariantCulture: 0 si no se puede."""
    try:
        return float(s) if s not in (None, '') else 0.0
    except ValueError:
        return 0.0


def entero(x):
    """[long]/[int] de PowerShell sobre un double: redondeo bancario (a par)."""
    if isinstance(x, str):
        x = float(x) if x.strip() else 0.0
    return int(round(x))


def fmt_f(x, dec=0):
    """double.ToString('F<dec>') de .NET Framework: 15 cifras significativas y redondeo hacia afuera."""
    if x == 0:
        return f'{0:.{dec}f}'
    d = Decimal(format(x, '.14e'))
    return str(d.quantize(Decimal(1).scaleb(-dec), rounding=ROUND_HALF_UP))


def fmt_es(x, dec=0):
    """ToString('N<dec>', es-CO): miles con punto y decimales con coma."""
    s = f'{abs(x):,.{dec}f}'.replace(',', '§').replace('.', ',').replace('§', '.')
    return ('-' if x < 0 and float(s.replace('.', '').replace(',', '.')) != 0 else '') + s


# ---------------------------------------------------------------- textos

def sin_tildes_todo(s):
    """Quita todas las marcas diacríticas (como SinTildes de clasificar.ps1) y pasa a mayúsculas."""
    d = unicodedata.normalize('NFD', s)
    return ''.join(c for c in d if unicodedata.category(c) != 'Mn').upper()


def clave_cultura(s):
    """Orden alfabético en español, sin distinguir mayúsculas ni tildes (como Sort-Object en es-CO)."""
    s = str(s)
    base = unicodedata.normalize('NFD', s.casefold().replace('ñ', 'n￿'))
    base = ''.join(c for c in base if unicodedata.category(c) != 'Mn')
    return (base, s.casefold(), s)


class DictCI(dict):
    """Diccionario que no distingue mayúsculas en las claves de texto, como los @{} de PowerShell.
    Conserva la primera forma escrita de cada clave."""

    @staticmethod
    def _k(k):
        return k.casefold() if isinstance(k, str) else k

    def __init__(self, *a, **kw):
        super().__init__()
        self._orig = {}
        for k, v in dict(*a, **kw).items():
            self[k] = v

    def __setitem__(self, k, v):
        kk = self._k(k)
        self._orig.setdefault(kk, k)
        super().__setitem__(kk, v)

    def __getitem__(self, k):
        return super().__getitem__(self._k(k))

    def __contains__(self, k):
        return super().__contains__(self._k(k))

    def get(self, k, d=None):
        return super().get(self._k(k), d)

    def pop(self, k, *d):
        self._orig.pop(self._k(k), None)
        return super().pop(self._k(k), *d)

    def claves(self):
        return [self._orig[k] for k in super().keys()]


# ---------------------------------------------------------------- Normalizar.cs

_COLA = re.compile(r'[\s\*\+/\.\-_,;:]+$')
_CABEZA = re.compile(r'^[\s\*\+/\.\-_,;:]+')
_OFICIAL = re.compile(r'[\s\-]*\(?\s*OFICIAL\s*\)?$', re.I)
_ESP = re.compile(r'\s+')
_NOALFA = re.compile(r'[^A-Z0-9ÑÜ ]')


def sin_tildes(s):
    """Normalizar.SinTildes. Su comentario dice que deja la eñe, pero compara la ñ después de
    descomponerla (n + U+0303), así que en la práctica también la quita: «Nariño» queda «NARINO».
    Se reproduce tal cual para que las llaves sean las mismas de siempre."""
    d = unicodedata.normalize('NFD', s)
    return unicodedata.normalize('NFC', ''.join(c for c in d if unicodedata.category(c) != 'Mn'))


def limpio(s):
    if s is None:
        return ''
    t = s.strip()
    if t.startswith('(') and t.endswith(')') and t.find('(', 1) < 0:
        t = t[1:-1].strip()
    t = _OFICIAL.sub('', t)
    while True:
        ant = t
        t = _COLA.sub('', t)
        t = _CABEZA.sub('', t)
        if t == ant:
            break
    t = _ESP.sub(' ', t).strip()
    return t if t else s.strip()


def clave(s):
    t = sin_tildes(limpio(s or '')).upper()
    t = _NOALFA.sub(' ', t)
    return _ESP.sub(' ', t).strip()


def solo_digitos(s):
    return ''.join(c for c in (s or '') if '0' <= c <= '9')


def nit_canonico(nit, nits9):
    t = solo_digitos(nit)
    if not t:
        return ''
    if len(t) == 10 and t[:9] in nits9:
        return t[:9]
    return t


# ---------------------------------------------------------------- vocabularios unificados

MAPTIPO = DictCI({
    'Prestación de Servicios': 'Prestación de servicios', 'Suministro': 'Suministros',
    'Otro Tipo de Contrato': 'Otro', 'Crédito': 'Operaciones de Crédito Público',
    'Acuerdo Marco': 'Acuerdo Marco de Precios', 'Agregación de Demanda': 'Acuerdo Marco de Precios',
    'Fiducia': 'Negocio fiduciario', 'NO DEFINIDO': 'No Definido',
    'Arrendamiento de inmuebles': 'Arrendamiento', 'Arrendamiento de muebles': 'Arrendamiento',
    'No Especificado': 'No Definido',
})
MAPDEP = DictCI({
    'Bogotá D.C.': 'Distrito Capital de Bogotá', 'NO DEFINIDO': 'No Definido',
    'Norte De Santander': 'Norte de Santander',
    'San Andrés, Providencia y Santa Catalina': 'San Andrés',
    'San Andrés Providencia y Santa Catalina': 'San Andrés',
    'Colombia': 'No Definido',
})


def tipo(t):
    return MAPTIPO[t] if t in MAPTIPO else t


def dep(d):
    return MAPDEP[d] if d in MAPDEP else d


# ---------------------------------------------------------------- registro

def log(t):
    print(t, flush=True)
