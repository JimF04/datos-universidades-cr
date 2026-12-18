"""
Calendario institucional de cada universidad: matricula, lecciones, examenes, tramites, becas, feriados...
Deja salida/data/calendario/<u>.json con todos los eventos, en un formato comun:

    { "u": "UNA", "generado": "...", "fuentes": [{"anio": 2027, "url": "...", "nota": "Sujeto a cambios"}],
      "eventos": [{ "id", "titulo", "desde", "hasta", "anio", "periodo", "grupo", "seccion",
                    "categoria", "ambito", "url" }] }

  desde / hasta   AAAA-MM-DD (iguales si es un solo dia)
  anio            ano del calendario al que pertenece (el TEC publica uno por ano)
  periodo         'I Semestre 2027', 'II Ciclo', 'Verano 2027-2028'... (vacio si no aplica)
  grupo           como lo agrupa la universidad: modalidad del TEC ('Semestre y Verano'), agrupacion de la UNA
  seccion         subgrupo dentro del grupo (tabla del TEC, tipo de evento de la UNA)
  categoria       categoria comun para filtrar las tres universidades igual (ver CATEGORIAS)
  ambito          'estudiantes' | 'funcionarios' | 'todos' (la UNA lo indica; el TEC es todo para estudiantes)

Fuentes:
  UNA  API JSON de calendario.una.ac.cr (la misma que usa su pagina)
  TEC  paginas www.tec.ac.cr/calendario-institucional-academico-<ano> y las de cada modalidad (tablas HTML)

Proteccion (no se revisan datos "sospechosos": lo que publica la universidad es lo final):
  - en la pagina sale solo lo que la universidad publica hoy: un ano o una fecha que quita, sale tambien
    de la pagina;
  - pero nada se pierde: el archivo (datos/calendario/archivo/<u>.json) guarda para siempre la ultima
    version de cada fecha que se haya visto, aunque la universidad ya no la muestre;
  - si el scraper falla o no trae nada (pagina caida o cambio de formato, no una decision de la
    universidad), se sigue publicando lo anterior;
  - lo publicado queda en datos/calendario/<u>.json para el despliegue y la proxima corrida.
El anterior se toma del almacen y, si esta vacio, de lo publicado en el sitio.

Ids: no dependen de las fechas (universidad, ano, grupo, seccion, periodo y titulo sin tildes; ident_evento), para
que una correccion manual siga encontrando su fila aunque la universidad la mueva. La misma actividad dos veces
en la misma tabla y periodo se numera por fecha ('#2'). La UNA usa su propio id.

Correcciones manuales (scraper/correcciones/calendario/<u>-<ano>.json, las baja el editor #editor/calendario):
se aplican encima de lo leido en cada corrida (aplicar_correcciones). El archivo guarda lo que publica la
universidad, sin correcciones; lo publicado lleva 'corregido' en cada fecha tocada y 'quitados' (para el editor).
Ver scraper/correcciones/README.md.

UCR: ver calendario_ucr.py (vigia diario de los posts de la ViVE, copias de los PDF y lector con validacion).
Un ano cuyo PDF no pasa la validacion no publica fechas: la pagina muestra el PDF y su ultima modificacion.

Uso:
    python calendario.py una
    python calendario.py tec
    python calendario.py ucr
"""

import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
from datetime import date, datetime
from pathlib import Path

import requests
from bs4 import BeautifulSoup

from reporte import anotar

RAIZ = Path(__file__).resolve().parent.parent
SALIDA = Path(os.environ.get("SALIDA_DIR") or RAIZ / "salida") / "data" / "calendario"
# la rama datos bajada (en GitHub Actions); DATOS_DIR la cambia para probar a mano con una copia
ALMACEN = Path(os.environ.get("DATOS_DIR") or RAIZ / "datos") / "calendario"
# correcciones manuales (las genera el editor del calendario): una por universidad y ano
CORRECCIONES = Path(__file__).resolve().parent / "correcciones" / "calendario"
SITIO = os.environ.get("SITIO_URL", "").rstrip("/")  # opcional: respaldo si el almacen esta vacio
EDITOR = SITIO + "/#editor/calendario"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; datos-universidades-cr)"}

# ---------------------------------------------------------------- categorias comunes

# (categoria, palabras clave). Gana la primera que aparezca en el titulo, la seccion o el grupo.
CATEGORIAS = [
    ("feriados", ["feriado", "asueto", "vacaciones", "receso", "semana santa", "efemeride", "cierre institucional"]),
    ("graduaciones", ["graduacion", "juramentacion"]),
    ("becas", ["beca", "beneficio", "socioeconomic", "residencia", "obas"]),
    ("matricula", ["matricula", "citas", "cita de", "guia de horario", "guias de horario", "padron", "cursos posibles",
                   "inclusion", "apelacion", "cupos"]),
    ("admision", ["admision", "primer ingreso", "solicitudes de ingreso", "ingreso a", "ingresos", "reingreso",
                  "empadronamiento", "examen de admision", "prueba de aptitud"]),
    ("examenes", ["examen", "evaluacion", "evaluaciones", "acta", "calificacion", "nota", "suficiencia", "promedio",
                  "reposicion", "ampliacion"]),
    ("tramites", ["retiro", "reconocimiento", "convalidacion", "cambio de carrera", "cambio de plan", "traslado",
                  "equiparacion", "solicitud", "tramite", "plan de estudio", "prorroga", "levantamiento", "requisito",
                  "pago de creditos"]),
    ("lecciones", ["periodo lectivo", "lecciones", "inicio de clases", "fin de clases", "ciclo lectivo", "semana"]),
]


def sin_tildes(texto):
    return "".join(c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn").lower()


def categoria(*textos):
    t = sin_tildes(" ".join(x for x in textos if x))
    for cat, claves in CATEGORIAS:
        if any(k in t for k in claves):
            return cat
    return "otros"


def limpiar(texto):
    return re.sub(r"\s+", " ", (texto or "").replace(" ", " ")).strip()


def oracion(texto):
    """'RETIRO DE MATERIAS' -> 'Retiro de materias' (solo si viene todo en mayusculas)"""
    texto = limpiar(texto)
    if texto and texto == texto.upper() and re.search(r"[A-ZÁÉÍÓÚÑ]{3}", texto):
        romanos = r"\b(I{1,3}|IV|V|VI{0,3}|IX|X)\b"
        bajo = texto.lower()
        bajo = re.sub(romanos.lower(), lambda m: m.group(0).upper(), bajo)
        return bajo[:1].upper() + bajo[1:]
    return texto


def ident(u, *partes):
    return hashlib.sha1("|".join([u, *[str(p) for p in partes]]).encode("utf-8")).hexdigest()[:12]


def ident_evento(u, anio, grupo, seccion, periodo, titulo):
    """Id estable de una fecha: sin las fechas, para que una correccion manual siga encontrando su fila aunque la
    universidad la mueva. El titulo va sin tildes, en minusculas y con espacios simples."""
    return ident(u, anio, grupo, seccion, periodo, re.sub(r"\s+", " ", sin_tildes(titulo)).strip())


def con_ids(eventos):
    """La misma fila repetida (mismo id y mismas fechas, en dos tablas iguales) queda una vez; la misma actividad
    dos veces en la misma tabla y periodo, con otras fechas, se numera por fecha: la primera conserva el id, las
    demas llevan '#2', '#3'..."""
    unicos = {}
    for e in eventos:
        unicos.setdefault((e["id"], e["desde"], e["hasta"]), e)
    vistos = {}
    for e in sorted(unicos.values(), key=lambda e: (e["desde"], e["hasta"])):
        n = vistos[e["id"]] = vistos.get(e["id"], 0) + 1
        if n > 1:
            e["id"] = f"{e['id']}#{n}"
    return list(unicos.values())


def huella_evento(e):
    """Lo que se leyo de una fecha, legible: si cambia, la universidad la modifico despues de corregirla a mano"""
    return f"{e.get('titulo', '')}|{e.get('desde', '')}|{e.get('hasta', '')}|{e.get('periodo', '')}"


PALABRAS_PERIODO = ["semestre", "bimestre", "trimestre", "cuatrimestre", "verano", "periodo", "período", "ciclo", "anual"]


def periodo_limpio(texto):
    """'I semestre 2027 · (16 semanas lectivas)' -> 'I Semestre 2027'; 'Período 2(*)' -> 'Período 2'"""
    t = re.sub(r"\([^)]*semanas?[^)]*\)", "", texto or "", flags=re.I).replace("(*)", "").replace("*", "")
    partes = [oracion(p) for p in t.split("·") if limpiar(p)]  # 'I CICLO Y ANUAL' -> 'I ciclo y anual' -> 'I Ciclo y Anual'
    t = " · ".join(partes)
    t = re.sub(r"\bIll\b", "III", re.sub(r"\bIl\b", "II", t))  # la UNA a veces escribe 'Il Ciclo' (con ele)
    for p in PALABRAS_PERIODO:
        t = re.sub(rf"\b{p}\b", p.capitalize(), t, flags=re.I)
    return t


def evento(u, titulo, desde, hasta, anio, url, periodo="", grupo="", seccion="", ambito="estudiantes", cat=None):
    if hasta < desde:
        desde, hasta = hasta, desde  # alguna fila trae el fin antes del inicio
    periodo = periodo_limpio(periodo)
    # la categoria sale del titulo; si no dice nada, de la tabla y despues del grupo
    cat = cat or next((c for c in (categoria(titulo), categoria(seccion), categoria(grupo)) if c != "otros"), "otros")
    ev = {
        "id": ident_evento(u, anio, grupo, seccion, periodo, titulo),
        "titulo": titulo, "desde": desde, "hasta": hasta, "anio": anio, "periodo": periodo,
        "grupo": grupo, "seccion": seccion, "categoria": cat, "ambito": ambito, "url": url,
    }
    # los campos vacios no se guardan (el archivo pesa menos); 'estudiantes' es el ambito por defecto
    return {k: v for k, v in ev.items() if v not in ("", None) and not (k == "ambito" and v == "estudiantes")}


# ---------------------------------------------------------------- UNA

URL_UNA = "https://calendario.una.ac.cr/api/getEventosCalendario"
PAGINA_UNA = "https://calendario.una.ac.cr/"
AMBITO_UNA = {"ESTUDIANTIL": "estudiantes", "FUNCIONARIO": "funcionarios", "AMBOS": "todos"}


def periodo_una(texto):
    """'Matrícula de Estudiantes Regulares (I Ciclo y Anual)' -> 'I Ciclo y Anual'"""
    m = re.search(r"\(([^()]*\b(?:ciclo|anual|verano|trimestre|cuatrimestre|semestre)\b[^()]*)\)", texto, re.I)
    if m:
        return limpiar(m.group(1))
    # sin parentesis: 'Matrícula de Estudiantes Regulares I Trimestre', '... Ciclo Verano'
    m = re.search(r"\b(?:(?:I{1,3}|IV)\s+(?:ciclo|trimestre|cuatrimestre|semestre)|ciclo\s+(?:verano|anual))\b", texto, re.I)
    return limpiar(m.group(0)) if m else ""


def scraper_una():
    r = requests.get(URL_UNA, headers=HEADERS, timeout=60)
    r.raise_for_status()
    datos = r.json()
    lista = datos if isinstance(datos, list) else datos.get("eventos", [])
    eventos = []
    for e in lista:
        desde, hasta = (e.get("fecha_desde") or "")[:10], (e.get("fecha_hasta") or e.get("fecha_desde") or "")[:10]
        titulo = limpiar(e.get("descripcion"))
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", desde) or not titulo:
            continue
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", hasta):
            hasta = desde
        grupo, seccion = oracion(e.get("agrupacion")), oracion(e.get("tipo_evento"))
        ev = evento("UNA", titulo, desde, hasta, int(desde[:4]), PAGINA_UNA, periodo_una(titulo), grupo, seccion,
                    AMBITO_UNA.get((e.get("ambito") or "").upper(), "todos"))
        ev["id"] = ident("UNA", e.get("id_evento") or ev["id"])  # la UNA da un id propio y estable
        eventos.append(ev)
    anios = sorted({e["anio"] for e in eventos})
    fuentes = [{"anio": a, "url": PAGINA_UNA, "nota": ""} for a in anios]
    return eventos, fuentes


# ---------------------------------------------------------------- TEC

BASE_TEC = "https://www.tec.ac.cr"
MESES = {m: i + 1 for i, m in enumerate(["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
                                          "setiembre", "octubre", "noviembre", "diciembre"])}
MESES["septiembre"] = 9


def fechas(texto):
    """Todas las fechas de una celda: '19-04-27', '30/11/26', '5/10/2026', 'lunes, 22 de marzo de 2027'"""
    t = sin_tildes(texto)
    salida = []
    for d, m, a in re.findall(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})\b", t):
        a = int(a) + (2000 if len(a) == 2 else 0)
        try:
            salida.append(date(a, int(m), int(d)))
        except ValueError:
            pass
    # 'del 30 de noviembre al 4 de diciembre de 2026' y 'del 02 al 06 de noviembre de 2026': el primer dia
    # toma el mes (y el ano) del segundo
    patron_rango = r"\b(\d{1,2})(?:\s+de\s+([a-z]+))?\s+al\s+(\d{1,2})\s+de\s+([a-z]+)\s+(?:de|del)\s+(\d{4})"
    for d1, m1, d2, m2, a in re.findall(patron_rango, t):
        if m2 in MESES and (not m1 or m1 in MESES):
            try:
                fin = date(int(a), MESES[m2], int(d2))
                ini = date(int(a), MESES[m1 or m2], int(d1))
                salida += [ini if ini <= fin else ini.replace(year=int(a) - 1), fin]
            except ValueError:
                pass
    t = re.sub(patron_rango, " ", t)
    for d, mes, a in re.findall(r"\b(\d{1,2})\s+(?:de\s+)?([a-z]+)\s+(?:de|del)\s+(\d{4})", t):
        if mes in MESES:
            try:
                salida.append(date(int(a), MESES[mes], int(d)))
            except ValueError:
                pass
    return sorted(set(salida))


def cuadricula(tabla):
    """La tabla como cuadricula: cada celda ocupa las posiciones de su colspan y rowspan.
    Devuelve filas de (texto, id de la celda de origen)."""
    filas = []
    ocupadas = {}  # (fila, col) -> (texto, id)
    for r, tr in enumerate(tabla.find_all("tr")):
        fila = []
        c = 0
        for celda in tr.find_all(["td", "th"]):
            while (r, c) in ocupadas:
                fila.append(ocupadas.pop((r, c)))
                c += 1
            texto = limpiar(celda.get_text(" "))
            cs = int(celda.get("colspan") or 1)
            rs = int(celda.get("rowspan") or 1)
            for dc in range(cs):
                fila.append((texto, id(celda)))
                for dr in range(1, rs):
                    ocupadas[(r + dr, c + dc)] = (texto, id(celda))
            c += cs
        while (r, c) in ocupadas:
            fila.append(ocupadas.pop((r, c)))
            c += 1
        filas.append(fila)
    return filas


GENERICOS = {"actividad", "actividades", "periodo", "periodos", "fechas", "fecha", "inicio", "fin", "final"}
TITULOS = {"actividad", "actividades", "bloque", "efemerides", "evento", "eventos"}


def tabla_tec(tabla, anio, url, grupo):
    filas = cuadricula(tabla)
    if not filas:
        return []
    cap = tabla.find("caption")
    titulo_tabla = limpiar(cap.get_text(" ")) if cap else ""
    # fila de Inicio/Fin: ahi termina la cabecera; sin ella, la cabecera llega hasta antes de la primera fecha
    rol = lambda t: re.sub(r"^fechas?\s+", "", sin_tildes(t).strip(" :"))  # 'FECHAS INICIO' -> 'inicio'
    fin_cab = next((i for i, f in enumerate(filas) if any(rol(t) in ("inicio", "fin", "final", "celebracion") for t, _ in f)), None)
    if fin_cab is None:
        primera = next((i for i, f in enumerate(filas) if any(fechas(t) for t, _ in f[1:])), len(filas))
        fin_cab = max(0, primera - 1)
    cab = filas[: fin_cab + 1]
    ancho = max(len(f) for f in filas)
    # una tabla sin caption a veces trae su titulo en una primera fila de ancho completo ('VACACIONES AÑO 2027')
    if not titulo_tabla and len({o for _, o in cab[0]}) == 1:
        titulo_tabla = cab[0][0][0]
        cab = cab[1:]
    # columna del titulo: la que se llama Actividad (en Ferias la primera es la dependencia); si no, la primera
    tc = next((c for c in range(ancho) if any(c < len(f) and rol(f[c][0]) in TITULOS for f in cab)), 0)
    columnas = []  # (indice, etiqueta del periodo, rol)
    for c in range(ancho):
        if c == tc:
            continue
        textos, vistos = [], set()
        for f in cab:
            if c < len(f) and f[c][1] not in vistos and (tc >= len(f) or f[c][1] != f[tc][1]):
                vistos.add(f[c][1])
                textos.append(f[c][0])
        if not textos:
            continue
        r = rol(textos[-1])
        etiqueta = " · ".join(oracion(t) for t in textos if rol(t) not in GENERICOS and rol(t) not in ("oficial", "celebracion"))
        columnas.append((c, etiqueta, r))
    # el TEC repite la misma fecha en 'oficial' y 'celebracion' (asuetos): se usa la celebracion
    if any(r == "celebracion" for _, _, r in columnas):
        columnas = [x for x in columnas if x[2] != "oficial"]
    # columnas agrupadas por periodo: (inicio, fin) o una sola columna
    grupos = {}
    for c, etiqueta, r in columnas:
        grupos.setdefault(etiqueta, []).append((c, r))

    eventos = []
    seccion = ""
    for f in filas[fin_cab + 1:]:
        if not f:
            continue
        if tc >= len(f):
            continue
        actividad = f[tc][0]
        datos = [(t, o) for i, (t, o) in enumerate(f) if i != tc and o != f[tc][1]]
        if not any(fechas(t) for t, _ in datos):
            if actividad and len(actividad) < 90:
                seccion = oracion(actividad)  # fila de seccion: 'EXÁMENES POR SUFICIENCIA'
            continue
        nombre = oracion(actividad)
        if actividad == actividad.upper() and re.search(r"[A-ZÁÉÍÓÚÑ]{4}", actividad):
            seccion = ""  # 'RETIRO DE MATERIAS' con fechas: es su propia seccion, no sigue la anterior
        titulo = f"{seccion}: {nombre}" if seccion and sin_tildes(seccion) not in sin_tildes(nombre) else nombre
        for etiqueta, cols in grupos.items():
            celdas = {r: f[c] for c, r in cols if c < len(f)}
            if not celdas:
                continue
            vistas = []
            for celda in dict.fromkeys(celdas.values()):  # una celda con colspan 2 cuenta una vez
                vistas += fechas(celda[0])
            if not vistas:
                continue
            ini = fechas(celdas["inicio"][0]) if "inicio" in celdas else []
            fin = fechas(celdas["fin"][0]) if "fin" in celdas and celdas.get("fin") != celdas.get("inicio") else []
            desde = (ini or vistas)[0] if ini else min(vistas)
            hasta = (fin or vistas)[-1] if fin else max(vistas)
            periodo = etiqueta
            seccion_ev = titulo_tabla.split(":")[0].strip() if titulo_tabla else ""
            cat = "feriados" if "vacacion" in sin_tildes(titulo_tabla) or "asueto" in sin_tildes(titulo_tabla) else None
            eventos.append(evento("TEC", titulo, desde.isoformat(), hasta.isoformat(), anio, url, periodo, grupo,
                                  oracion(seccion_ev), "estudiantes", cat))
    return eventos


def pagina(url):
    r = requests.get(url, headers=HEADERS, timeout=60)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return BeautifulSoup(r.text, "html.parser")


def scraper_tec():
    hoy = date.today()
    eventos, fuentes = [], []
    for anio in range(hoy.year - 1, hoy.year + 2):
        url = f"{BASE_TEC}/calendario-institucional-academico-{anio}"
        s = pagina(url)
        if s is None:
            continue
        cuerpo = max(s.select(".field--name-body"), key=lambda b: len(b.find_all("a")), default=s)
        nota = "Sujeto a cambios" if "sujeto a cambios" in sin_tildes(s.get_text(" ")) else ""
        enlaces = [(limpiar(a.get_text(" ")), a.get("href", "")) for a in cuerpo.find_all("a")]
        enlaces = [(t, h if h.startswith("http") else BASE_TEC + h) for t, h in enlaces if t and h and "tec.ac.cr" in (h if h.startswith("http") else BASE_TEC)]
        if not enlaces:
            continue
        fuentes.append({"anio": anio, "url": url, "nota": nota})
        print(f"TEC {anio}: {len(enlaces)} paginas")
        for nombre, href in dict.fromkeys(enlaces):
            sp = pagina(href)
            if sp is None:
                print(f"  {nombre}: no existe ({href})")
                continue
            # el contenido es el bloque con mas tablas (el primero a veces es el pie de pagina)
            cuerpo_p = max(sp.select(".field--name-body"), key=lambda b: len(b.find_all("table")), default=sp)
            if not cuerpo_p.find("table"):
                cuerpo_p = sp
            antes = len(eventos)
            for t in cuerpo_p.find_all("table"):
                try:
                    eventos += tabla_tec(t, anio, href, nombre)
                except Exception as ex:  # una tabla rara no tumba la pagina
                    print(f"  {nombre}: tabla no leida ({ex})")
            print(f"  {nombre}: {len(eventos) - antes} eventos")
    # la misma actividad puede salir en dos tablas iguales: se deja una
    return con_ids(eventos), fuentes


# ---------------------------------------------------------------- correcciones manuales

CAMPOS_CORREGIBLES = ("titulo", "desde", "hasta", "periodo", "categoria", "seccion")


def correcciones_de(u):
    """{ano: correccion} de scraper/correcciones/calendario/<u>-<ano>.json"""
    salida = {}
    for ruta in sorted(CORRECCIONES.glob(f"{u.lower()}-*.json")):
        m = re.fullmatch(rf"{u.lower()}-(\d{{4}})\.json", ruta.name)
        if m:
            salida[int(m[1])] = json.loads(ruta.read_text(encoding="utf-8"))
    return salida


def aplicar_correcciones(u, eventos, fuentes, correcciones=None):
    """Aplica las correcciones manuales encima de lo leido (en cada corrida: lo manual gana). Devuelve
    (eventos, quitados, avisos, resumen). Marca las fuentes corregidas (fuente['correccion']) y, si la correccion
    reemplaza un ano de la UCR que no se pudo leer, lo da por leido a mano.
      - conflicto: la fila (o el PDF) cambio en la universidad desde que se corrigio: se aplica igual y se avisa;
      - huerfana: la fila corregida o quitada ya no existe: no se aplica y se avisa;
      - un ano que la universidad ya no publica no muestra sus correcciones (el archivo queda)."""
    correcciones = correcciones_de(u) if correcciones is None else correcciones
    por_anio = {f["anio"]: f for f in fuentes}
    quitados, avisos, resumen = [], [], []
    for anio, c in sorted(correcciones.items()):
        f = por_anio.get(anio)
        if not f:
            continue
        marca = {"fecha": c.get("fecha", ""), "motivo": c.get("motivo", "")}
        aviso = lambda tipo, texto: avisos.append({"anio": anio, "tipo": tipo, "texto": texto})
        if f.get("pdf") and c.get("base") and c["base"] != f["pdf"]:
            aviso("conflicto", f"el PDF del calendario cambio desde la correccion ({c['base']} -> {f['pdf']})")
        resto = [e for e in eventos if e["anio"] != anio]
        leidos = [e for e in eventos if e["anio"] == anio]
        cambiadas = quitadas = 0
        if c.get("reemplazar"):
            leidos = []  # el ano entero sale de 'agregar' (puente mientras el lector no entiende un formato nuevo)
        else:
            por_id = {e["id"]: e for e in leidos}
            quitar = c.get("quitar") or {}
            if isinstance(quitar, list):
                quitar = {i: {} for i in quitar}
            for id_, cambio in (c.get("cambiar") or {}).items():
                e = por_id.get(id_)
                if e is None:
                    aviso("huerfana", f"la fecha corregida {id_} ya no esta" + (f" ({cambio['base']})" if cambio.get("base") else ""))
                    continue
                if id_ in quitar:
                    continue
                if cambio.get("base") and cambio["base"] != huella_evento(e):
                    aviso("conflicto", f"la universidad cambio una fecha corregida: {cambio['base']} -> {huella_evento(e)}")
                antes = {k: e.get(k, "") for k in CAMPOS_CORREGIBLES if k in cambio}
                for k in CAMPOS_CORREGIBLES:
                    if k in cambio:
                        if cambio[k] in ("", None):
                            e.pop(k, None)
                        else:
                            e[k] = cambio[k]
                if e["hasta"] < e["desde"]:
                    e["desde"], e["hasta"] = e["hasta"], e["desde"]
                e["corregido"] = {**marca, "antes": antes}
                cambiadas += 1
            for id_, q in quitar.items():
                e = por_id.pop(id_, None)
                if e is None:
                    aviso("huerfana", f"la fecha quitada {id_} ya no esta" + (f" ({q['base']})" if (q or {}).get("base") else ""))
                    continue
                if (q or {}).get("base") and q["base"] != huella_evento(e):
                    aviso("conflicto", f"la universidad cambio una fecha quitada a mano: {q['base']} -> {huella_evento(e)}")
                quitados.append({**e, "corregido": marca})
                quitadas += 1
            leidos = list(por_id.values())
        agregadas = []
        for a in c.get("agregar") or []:
            if not a.get("titulo") or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", a.get("desde", "")):
                aviso("huerfana", f"fecha agregada sin titulo o sin fecha valida: {a}")
                continue
            ev = evento(u, a["titulo"], a["desde"], a.get("hasta") or a["desde"], anio, a.get("url") or f.get("url", ""),
                        a.get("periodo", ""), a.get("grupo", ""), a.get("seccion", ""), a.get("ambito", "estudiantes"),
                        a.get("categoria") or None)
            ev["id"] = "m-" + ev["id"]  # las agregadas a mano no chocan con las leidas
            ev["corregido"] = {**marca, "agregada": True}
            agregadas.append(ev)
        agregadas = con_ids(agregadas)
        eventos = resto + leidos + agregadas
        f["correccion"] = {**marca, **({"reemplazar": True} if c.get("reemplazar") else {})}
        if c.get("reemplazar") and "leido" in f:
            # UCR: el ano se publica con las fechas escritas a mano (la tarjeta del PDF queda plegada)
            f["leido"] = True
            f["manual"] = True
        resumen.append({"anio": anio, "cambiadas": cambiadas, "quitadas": quitadas, "agregadas": len(agregadas),
                        "reemplazar": bool(c.get("reemplazar"))})
    return eventos, quitados, avisos, resumen


def con_correcciones(u, eventos, fuentes):
    """aplicar_correcciones + el aviso para Telegram. Devuelve (eventos, quitados)."""
    eventos, quitados, avisos, resumen = aplicar_correcciones(u, eventos, fuentes)
    for a in avisos:
        print(f"{u} {a['anio']}: correccion manual: {a['tipo']}: {a['texto']}")
    if resumen or avisos:
        anotar(tipo="calendario-correcciones", u=u, resumen=resumen, avisos=avisos,
               editor=f"{EDITOR}/{u.lower()}")
    return eventos, quitados


# ---------------------------------------------------------------- proteccion y salida

def anterior(u):
    ruta = ALMACEN / f"{u.lower()}.json"
    if ruta.exists():
        return json.loads(ruta.read_text(encoding="utf-8"))
    if not SITIO:
        return None
    try:
        r = requests.get(f"{SITIO}/data/calendario/{u.lower()}.json", headers=HEADERS, timeout=30)
        if r.ok:
            return r.json()
    except requests.RequestException:
        pass
    return None


def archivar(u, eventos, fuentes):
    """Suma lo visto hoy al archivo permanente: la ultima version de cada fecha (por id) y de cada fuente
    (por ano). Nunca se borra nada; 'visto' dice la ultima vez que la universidad lo publico."""
    if not ALMACEN.parent.exists():
        return 0
    ruta = ALMACEN / "archivo" / f"{u.lower()}.json"
    archivo = json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else {"u": u, "ids": 2, "fuentes": [], "eventos": []}
    if archivo.get("ids") != 2:
        migrar_archivo(u, archivo)
    hoy = date.today().isoformat()
    por_id = {e["id"]: e for e in archivo["eventos"]}
    for e in eventos:
        por_id[e["id"]] = {**e, "visto": hoy}
    por_anio = {f["anio"]: f for f in archivo["fuentes"]}
    for f in fuentes:
        por_anio[f["anio"]] = {**f, "visto": hoy}
    archivo["eventos"] = sorted(por_id.values(), key=lambda e: (e["desde"], e["hasta"], e["titulo"]))
    archivo["fuentes"] = sorted(por_anio.values(), key=lambda f: f["anio"])
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(archivo, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return len(archivo["eventos"])


def migrar_archivo(u, archivo):
    """El archivo de antes usaba ids con la fecha de inicio: se pasan a los ids estables (ident_evento). Varias
    versiones de la misma fila (la universidad la movio) quedan en la ultima vista; la misma actividad dos veces
    en la misma tabla y periodo, vista el mismo dia, se numera como en con_ids."""
    if u != "UNA":  # la UNA usa su propio id (id_evento), que ya era estable
        por_dia = {}
        for e in archivo["eventos"]:
            e["id"] = ident_evento(u, e["anio"], e.get("grupo", ""), e.get("seccion", ""), e.get("periodo", ""), e["titulo"])
            por_dia.setdefault(e.get("visto", ""), []).append(e)
        eventos = {}
        for visto in sorted(por_dia):
            for e in con_ids(por_dia[visto]):
                eventos[e["id"]] = e  # lo visto despues reemplaza lo de antes
        archivo["eventos"] = list(eventos.values())
    archivo["ids"] = 2


def leido_de(u, datos):
    """Las fechas tal como las leyo el scraper en un calendario ya publicado: sin las agregadas a mano, con los
    valores de antes de cada correccion, con las quitadas y con los ids estables (lo publicado antes de los ids
    estables usaba otros)"""
    eventos = []
    for e in (datos or {}).get("eventos", []) + (datos or {}).get("quitados", []):
        c = e.get("corregido")
        if c and c.get("agregada"):
            continue
        e = {k: v for k, v in e.items() if k != "corregido"}
        for k, v in ((c or {}).get("antes") or {}).items():
            if v in ("", None):
                e.pop(k, None)
            else:
                e[k] = v
        if u != "UNA":
            e["id"] = ident_evento(u, e["anio"], e.get("grupo", ""), e.get("seccion", ""), e.get("periodo", ""), e["titulo"])
        eventos.append(e)
    return eventos if u == "UNA" else con_ids(eventos)


def archivo_de(u):
    ruta = ALMACEN / "archivo" / f"{u.lower()}.json"
    return json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else None


def publicar(u, base, eventos, quitados, **extra):
    """Escribe el calendario: eventos en orden de fecha y, si hay, las fechas quitadas a mano (para el editor:
    se pueden volver a poner)"""
    eventos.sort(key=lambda e: (e["desde"], e["hasta"], e["titulo"]))
    datos = {**{k: v for k, v in base.items() if k != "quitados"}, **extra, "eventos": eventos}
    if quitados:
        datos["quitados"] = quitados
    escribir(u, datos)
    return datos


def escribir(u, datos):
    # si nada cambio salvo la hora de lectura, se conserva la anterior: asi el archivo no cambia solo cada dia
    previo = ALMACEN / f"{u.lower()}.json"
    if previo.exists():
        try:
            antes = json.loads(previo.read_text(encoding="utf-8"))
            if {k: v for k, v in antes.items() if k != "generado"} == {k: v for k, v in datos.items() if k != "generado"}:
                datos = {**datos, "generado": antes.get("generado", datos.get("generado"))}
        except (ValueError, OSError):
            pass
    texto = json.dumps(datos, ensure_ascii=False, separators=(",", ":"))
    SALIDA.mkdir(parents=True, exist_ok=True)
    (SALIDA / f"{u.lower()}.json").write_text(texto, encoding="utf-8")
    if ALMACEN.parent.exists():  # la rama datos esta bajada (en GitHub Actions)
        ALMACEN.mkdir(parents=True, exist_ok=True)
        (ALMACEN / f"{u.lower()}.json").write_text(texto, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("universidad", choices=["una", "tec", "ucr"])
    args = ap.parse_args()
    u = args.universidad.upper()
    if u == "UCR":
        return main_ucr()
    viejo = anterior(u)
    try:
        eventos, fuentes = {"UNA": scraper_una, "TEC": scraper_tec}[u]()
        error = "" if eventos else "no se encontraron eventos"
    except Exception as ex:
        eventos, fuentes, error = [], [], str(ex)

    fuentes_viejas = [{k: v for k, v in f.items() if k != "correccion"} for f in (viejo or {}).get("fuentes", [])]
    if viejo and viejo.get("eventos"):
        archivar(u, leido_de(u, viejo), fuentes_viejas)  # lo de antes, por si el archivo es nuevo
        if error:
            # fallo o vino vacio: se publica lo anterior (lo leido la ultima vez, con las correcciones de hoy)
            eventos, quitados = con_correcciones(u, leido_de(u, viejo), fuentes_viejas)
            publicar(u, viejo, eventos, quitados, fuentes=fuentes_viejas)
            print(f"{u}: {error}. Se publica el calendario anterior ({len(eventos)} eventos).")
            anotar(tipo="calendario", u=u, error=f"{error}; se publica el anterior")
            return 0
    if error and not (viejo and viejo.get("eventos")):
        print(f"{u}: {error} y no hay calendario anterior.", file=sys.stderr)
        anotar(tipo="calendario", u=u, error=f"{error}; no hay anterior")
        return 1

    # anos que la universidad dejo de publicar: salen de la pagina, pero quedan en el archivo
    retirados = sorted({e["anio"] for e in (viejo or {}).get("eventos", [])} - {e["anio"] for e in eventos})
    archivados = archivar(u, eventos, fuentes)  # lo que publica la universidad, sin correcciones
    eventos, quitados = con_correcciones(u, eventos, fuentes)
    datos = publicar(u, {"u": u, "generado": datetime.now().isoformat(timespec="seconds"),
                         "fuentes": sorted(fuentes, key=lambda f: f["anio"])}, eventos, quitados)
    print(f"{u}: {len(eventos)} eventos, anos {[f['anio'] for f in datos['fuentes']]}"
          + (f" (ya no los publica: {retirados}; quedan en el archivo)" if retirados else "")
          + (f"; archivo: {archivados} eventos" if archivados else ""))
    anotar(tipo="calendario", u=u, eventos=len(eventos), retirados=retirados)
    return 0


def main_ucr():
    import shutil

    import calendario_ucr as ucr

    viejo = anterior("UCR")
    try:
        estado, novedades = ucr.vigia(ALMACEN)
    except Exception as ex:  # el sitio de la ViVE caido: queda lo anterior
        anotar(tipo="calendario", u="UCR", error=f"no se pudo revisar el sitio de la ViVE ({ex}); se publica lo anterior")
        if viejo:
            escribir("UCR", viejo)
            return 0
        return 1
    anios, especiales = ucr.documentos(estado)
    carpeta = ALMACEN / "ucr-pdf"
    eventos, fuentes, lectura = [], [], []
    leidas = {}  # ano -> filas que pasaron la validacion (para comparar el ano siguiente)
    archivo = (archivo_de("UCR") or {}).get("eventos", [])
    for a in anios:
        f = {"anio": a["anio"], "url": a["url"], "nota": "", "resolucion": a["resolucion"], "pdf": a["pdf"] or "",
             "pdfOficial": a["pdfOficial"] or "", "modificaciones": a["modificaciones"], "leido": False}
        motivos, sospechosas = ["no hay copia del PDF"], []
        if a["pdf"]:
            # el ano anterior: el leido en esta corrida o, si no, el del archivo
            previas = leidas.get(a["anio"] - 1) or [e for e in archivo if e["anio"] == a["anio"] - 1]
            try:
                filas = ucr.leer_pdf(carpeta / a["pdf"], a["anio"])
                ok, motivos = ucr.validar(filas, a["anio"], previas, a["anio"] - 1)
            except Exception as ex:
                ok, filas, motivos = False, [], [f"no se pudo leer el PDF ({ex})"]
            if ok:
                f["leido"] = True
                leidas[a["anio"]] = filas
                # pasa, pero alguna fecha se movio distinto que el resto de su periodo: puede ser un error del PDF
                # o una fila mal leida; se avisa para revisarla (y corregirla a mano si hace falta)
                if previas:
                    sospechosas = ucr.comparar_anterior(filas, a["anio"], previas, a["anio"] - 1)[2]
                for fila in filas:
                    if not fila["titulo"]:
                        continue  # sin titulo no se sabe que es (la validacion admite muy pocas)
                    eventos.append(evento("UCR", ucr.titulo_ucr(fila["titulo"]), fila["desde"], fila["hasta"], a["anio"], a["url"],
                                          fila["periodo"], ucr.titulo_ucr(fila.get("tabla") or "Calendario Estudiantil Universitario"),
                                          ucr.titulo_ucr(fila["seccion"])))
        if not f["leido"]:
            f["motivo"] = "; ".join(motivos)  # la pagina muestra el PDF
        lectura.append({"anio": a["anio"], "leido": f["leido"], "motivo": f.get("motivo", ""), "modificaciones": len(a["modificaciones"]),
                        "sospechosas": sospechosas})
        fuentes.append(f)
    if not fuentes and viejo and viejo.get("fuentes"):
        escribir("UCR", viejo)
        anotar(tipo="calendario", u="UCR", error="no se encontro ningun calendario en el sitio; se publica lo anterior")
        return 0
    # copias de los PDF que se muestran, junto a los datos (en GitHub Actions las copia el despliegue)
    destino = SALIDA / "ucr"
    for f in fuentes + especiales:
        for nombre in [f.get("pdf")] + [m.get("copia") for m in f.get("modificaciones", [])]:
            if nombre and (carpeta / nombre).exists():
                destino.mkdir(parents=True, exist_ok=True)
                shutil.copy2(carpeta / nombre, destino / nombre)
    eventos = con_ids(eventos)  # la misma fila repetida en dos tablas: una vez
    archivar("UCR", eventos, fuentes)  # lo que publica la universidad, sin correcciones
    eventos, quitados = con_correcciones("UCR", eventos, fuentes)
    publicar("UCR", {"u": "UCR", "generado": datetime.now().isoformat(timespec="seconds"), "fuentes": fuentes,
                     "especiales": especiales}, eventos, quitados)
    por_anio = {f["anio"]: f for f in fuentes}
    # una fecha sospechosa que ya se corrigio (o quito) a mano no se vuelve a avisar
    corregidas = {(e["titulo"], e.get("periodo", ""), (e["corregido"].get("antes") or {}).get("desde", e["desde"]))
                  for e in eventos + quitados if e.get("corregido") and not e["corregido"].get("agregada")}
    for x in lectura:
        x["sospechosas"] = [f"{p}: {ucr.titulo_ucr(t)[:90]} ({d}; en {x['anio'] - 1}: {dp})"
                            for p, t, d, dp in x["sospechosas"] if (ucr.titulo_ucr(t), p, d) not in corregidas]
        # despues de las correcciones: un ano que no paso la validacion puede publicarse con fechas manuales
        x["leido"], x["manual"] = por_anio[x["anio"]]["leido"], por_anio[x["anio"]].get("manual", False)
        x["fechas"] = sum(1 for e in eventos if e["anio"] == x["anio"])
        print(f"UCR {x['anio']}: " + ((f"{x['fechas']} fechas escritas a mano" if x["manual"] else f"{x['fechas']} fechas leidas")
                                      if x["leido"] else f"se muestra el PDF ({x['motivo']})")
              + f"; {x['modificaciones']} modificaciones")
        for sosp in x["sospechosas"]:
            print(f"  revisar: {sosp}")
    for n in novedades:
        print(f"  novedad: {n['tipo']} · {n['titulo']} · {', '.join(n['pdfs'])}")
    anotar(tipo="calendario-ucr", u="UCR", novedades=novedades, lectura=lectura)
    return 0


if __name__ == "__main__":
    sys.exit(main())
