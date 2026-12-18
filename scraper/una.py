"""
Scraper de la oferta de cursos de la UNA (Ellucian Banner 9, Student Registration SSB):
https://studentssb.una.ac.cr/StudentRegistrationSsb/ssb/registration

La busqueda de clases es publica y devuelve JSON:
    GET  classSearch/getTerms?searchTerm=&offset=1&max=100   -> periodos
    POST term/search?mode=search  (term=<codigo>)             -> fija el periodo en la sesion
    GET  searchResults/searchResults?txt_term=<codigo>&pageOffset=N&pageMaxSize=500
                                                              -> secciones con horario, aula, campus
Cada seccion es un grupo. El campus va por reunion (meetingTime), no por archivo.

Requisitos y correquisitos (una consulta por curso, no por seccion, con el NRC de una seccion):
    POST searchResults/getSectionPrerequisites  (term, courseReferenceNumber)  -> tabla HTML
    POST searchResults/getCorequisites          (term, courseReferenceNumber)  -> tabla HTML
    GET  classSearch/get_subject?term=<codigo>                                 -> codigos de materia
La tabla de requisitos trae Y/O, parentesis, materia (por nombre, a veces con el codigo al final:
'Biologia -BIF') y numero de curso; se exporta como texto: '(BIJ403 o BIF405) y BIJ401L'.
Algunos cursos piden ademas un bloque del plan y creditos aprobados.

Los requisitos casi no cambian, asi que se guardan en un cache (scraper/cache/una_requisitos.json,
con la fecha de la ultima consulta por curso). Cada corrida consulta solo:
  - los cursos que no estan en el cache (nuevos en la oferta), y
  - un lote de los mas viejos (mas de VIGENCIA_DIAS sin revisar, hasta LOTE por corrida).
Si un curso revisado vino distinto, se actualiza solo ese curso y se reporta. Con la corrida
semanal de GitHub Actions, todo el catalogo se revisa mas o menos una vez al mes.
En noviembre de 2026 ningun curso tenia correquisitos en Banner (1279 cursos del Ciclo II 2026);
los laboratorios ('MVB509L') tienen su teoria como requisito, no como correquisito.

Uso:
    python una.py                       # scrapea los periodos del ano actual en adelante y exporta
    python una.py --crudo una.json      # ademas guarda el JSON crudo
    python una.py --desde una.json      # exporta desde un JSON crudo, sin scrapear
    python una.py --sin-requisitos      # usa solo el cache de requisitos, sin consultar Banner
    python una.py --refrescar-requisitos  # vuelve a consultar los requisitos de todos los cursos

Salida (por defecto en ../salida/data/una):
    index.json                          # lista de periodos disponibles
    <codigo de periodo>.json            # cursos de un periodo, todos los campus
"""

import os
import argparse
import html
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import requests

BASE = "https://studentssb.una.ac.cr/StudentRegistrationSsb/ssb/"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; datos-universidades-cr)"}
SALIDA = Path(os.environ.get("SALIDA_DIR") or Path(__file__).resolve().parent.parent / "salida") / "data" / "una"
REINTENTOS = 3
PAUSA = 0.5  # segundos entre consultas
POR_PAGINA = 500
HILOS = 4  # consultas de requisitos en paralelo
CACHE = Path(__file__).resolve().parent / "cache" / "una_requisitos.json"
VIGENCIA_DIAS = 28  # un curso se vuelve a revisar despues de este tiempo
LOTE = 400  # maximo de cursos vencidos que se revisan por corrida (el resto espera a la siguiente)

DIAS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


# ---------------------------------------------------------------- scraping

def pedir(sesion, metodo, ruta, **kw):
    for intento in range(REINTENTOS):
        try:
            resp = sesion.request(metodo, BASE + ruta, timeout=120, **kw)
            resp.raise_for_status()
            time.sleep(PAUSA)
            return resp
        except requests.RequestException:
            if intento == REINTENTOS - 1:
                raise
            time.sleep(2 * (intento + 1))


def periodos():
    s = requests.Session()
    s.headers.update(HEADERS)
    return pedir(s, "get", "classSearch/getTerms", params={"searchTerm": "", "offset": 1, "max": 100}).json()


def secciones(termino):
    """Todas las secciones de un periodo. Usa una sesion nueva: Banner guarda el periodo en ella."""
    s = requests.Session()
    s.headers.update(HEADERS)
    unico = f"consulta{int(time.time() * 1000)}"
    pedir(s, "post", "term/search", params={"mode": "search"},
          data={"term": termino, "studyPath": "", "studyPathText": "", "startDatepicker": "",
                "endDatepicker": "", "uniqueSessionId": unico})
    todas, total, offset = [], None, 0
    while total is None or offset < total:
        d = pedir(s, "get", "searchResults/searchResults", params={
            "txt_term": termino, "startDatepicker": "", "endDatepicker": "", "uniqueSessionId": unico,
            "pageOffset": offset, "pageMaxSize": POR_PAGINA,
            "sortColumn": "subjectDescription", "sortDirection": "asc"}).json()
        total = d.get("totalCount") or 0
        todas += d.get("data") or []
        offset += POR_PAGINA
        if not d.get("data"):
            break
    return todas


def materias(termino):
    """Codigos de materia de un periodo: [{'code': 'BIF', 'description': 'Biolog&iacute;a -BIF'}, ...]"""
    s = requests.Session()
    s.headers.update(HEADERS)
    return pedir(s, "get", "classSearch/get_subject",
                 params={"searchTerm": "", "term": termino, "offset": 1, "max": 2000}).json()


_hilo = threading.local()


def _sesion():
    if not hasattr(_hilo, "s"):
        _hilo.s = requests.Session()
        _hilo.s.headers.update(HEADERS)
    return _hilo.s


def requisitos_de(termino, nrc):
    """HTML crudo de requisitos y correquisitos de un curso (son del catalogo: iguales en cada seccion)."""
    datos = {"term": termino, "courseReferenceNumber": nrc}
    pre = pedir(_sesion(), "post", "searchResults/getSectionPrerequisites", data=datos).text
    co = pedir(_sesion(), "post", "searchResults/getCorequisites", data=datos).text
    compacto = lambda h: re.sub(r"\s+", " ", h).strip()  # sin espacios de sobra: pesa menos y compara mejor
    return {"pre": compacto(pre), "co": compacto(co)}


def leer_cache(ruta):
    try:
        with open(ruta, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def guardar_cache(ruta, cache):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(dict(sorted(cache.items())), f, ensure_ascii=False, separators=(",", ":"))


def requisitos(terminos, errores, ruta_cache=CACHE, consultar=True, refrescar=False):
    """Requisitos de los cursos ofrecidos, desde el cache. Consulta en Banner solo los cursos nuevos
    y un lote de los vencidos (todos con refrescar); un curso que cambio se actualiza solo a el.
    La consulta va con el periodo mas reciente en que se ofrece el curso."""
    ultimo = {}
    for t in sorted(terminos, key=lambda t: t["codigo"]):
        for sec in t["secciones"]:
            ultimo[sec["subjectCourse"]] = (t["codigo"], sec["courseReferenceNumber"])

    cache = leer_cache(ruta_cache)
    hoy = datetime.now().date()
    edad = lambda sigla: (hoy - datetime.fromisoformat(cache[sigla]["consultado"]).date()).days
    nuevos = [sg for sg in ultimo if sg not in cache]
    vencidos = sorted((sg for sg in ultimo if sg in cache and (refrescar or edad(sg) >= VIGENCIA_DIAS)),
                      key=lambda sg: cache[sg]["consultado"])
    if not refrescar:
        vencidos = vencidos[:LOTE]
    pendientes = (nuevos + vencidos) if consultar else []

    def uno(sigla):
        termino, nrc = ultimo[sigla]
        try:
            return sigla, requisitos_de(termino, nrc)
        except Exception as ex:
            errores.append({"ruta": [termino, sigla, "requisitos"], "error": str(ex)})
            return sigla, None  # se queda con lo del cache, si hay

    cambiaron = []
    with ThreadPoolExecutor(HILOS) as ex:
        for sigla, r in ex.map(uno, pendientes):
            if not r:
                continue
            anterior = cache.get(sigla)
            if anterior and (anterior["pre"], anterior["co"]) != (r["pre"], r["co"]):
                cambiaron.append(sigla)
            cache[sigla] = {**r, "consultado": hoy.isoformat()}
    if pendientes:
        guardar_cache(ruta_cache, cache)

    al_dia = sum(1 for sg in ultimo if sg in cache and edad(sg) < VIGENCIA_DIAS)
    print(f"  requisitos: {len(ultimo)} cursos, {len(nuevos) if consultar else 0} nuevos consultados, "
          f"{len(vencidos) if consultar else 0} revisados, {len(cambiaron)} cambiaron, "
          f"{al_dia} al dia en el cache")
    if cambiaron:
        print("  cambiaron: " + ", ".join(sorted(cambiaron)))
    return {sg: {"pre": cache[sg]["pre"], "co": cache[sg]["co"]} for sg in ultimo if sg in cache}


def scrape(desde_ano, consultar_requisitos=True, refrescar=False, ruta_cache=CACHE):
    errores, terminos, codigos = [], [], {}
    for t in periodos():
        if int(t["code"][:4]) < desde_ano:
            continue
        try:
            datos = secciones(t["code"])
            for m in materias(t["code"]):  # una consulta por periodo, para traducir nombres de materia
                codigos[m["code"]] = m["description"]
        except Exception as ex:
            errores.append({"ruta": [t["code"]], "error": str(ex)})
            datos = []
        terminos.append({"codigo": t["code"], "nombre": t["description"], "secciones": datos})
    reqs = requisitos(terminos, errores, ruta_cache, consultar_requisitos, refrescar)
    return {"generado": datetime.now().isoformat(timespec="seconds"), "terminos": terminos,
            "materias": codigos, "requisitos": reqs, "errores": errores}


# ---------------------------------------------------------- esquema comun

def texto(v):
    return html.unescape(v or "").strip()


def a_minutos(hhmm):
    return int(hhmm[:2]) * 60 + int(hhmm[2:]) if hhmm and len(hhmm) == 4 else None


def profesor(faculty):
    """'ROJAS GARCIA, GRETHEL' -> 'GRETHEL ROJAS GARCIA' (el titular primero)."""
    ordenados = sorted(faculty or [], key=lambda f: not f.get("primaryIndicator"))
    nombres = []
    for f in ordenados:
        n = texto(f.get("displayName"))
        apellidos, _, nombre = n.partition(",")
        nombres.append(f"{nombre.strip()} {apellidos.strip()}".strip().upper())
    return " / ".join(dict.fromkeys(nombres))


def modalidad(sec):
    """El metodo de instruccion viene recortado a 30 caracteres; se normaliza al estilo de las otras U."""
    m = texto(sec.get("instructionalMethodDescription")).upper()
    if not m:
        return "PRESENCIAL"
    remoto = any(x in m for x in ("VIRTUAL", "DISTANCIA", "REMOTA"))
    if "SEMIPRES" in m or ("PRESENCIAL" in m and remoto) or m.startswith("MIXTO"):
        return "SEMIPRESENCIAL"
    if "BIMODAL" in m:
        return "BIMODAL"
    if "VIRTUAL" in m or "DISTANCIA" in m or "EN LINEA" in m or "EN LÍNEA" in m:
        return "VIRTUAL"
    return re.sub(r"\s*\(.*$", "", m)  # quita un parentesis cortado


def sesiones(sec):
    lista = []
    for mf in sec.get("meetingsFaculty") or []:
        mt = mf.get("meetingTime") or {}
        ini, fin = a_minutos(mt.get("beginTime")), a_minutos(mt.get("endTime"))
        if ini is None or fin is None:
            continue  # reunion sin hora (virtual asincronica, por ejemplo)
        cuarto = " ".join(p for p in (texto(mt.get("room")), texto(mt.get("building"))) if p)
        edificio = texto(mt.get("buildingDescription"))
        aula = f"{cuarto} - {edificio}" if cuarto and edificio else cuarto
        for d, nombre in enumerate(DIAS):
            if mt.get(nombre):
                s = {"dia": d, "ini": ini, "fin": fin, "aula": aula}
                if s not in lista:
                    lista.append(s)
    return sorted(lista, key=lambda s: (s["dia"], s["ini"]))


def sede(sec):
    """Campus de la primera reunion con campus; si no, el de la seccion."""
    for mf in sec.get("meetingsFaculty") or []:
        c = texto((mf.get("meetingTime") or {}).get("campusDescription"))
        if c:
            return c
    return texto(sec.get("campusDescription"))


# ------------------------------------------------- requisitos y correquisitos

def _celdas(fila):
    return [texto(re.sub(r"<[^>]+>", " ", c)) for c in re.findall(r"<td[^>]*>(.*?)</td>", fila, re.S)]


def _filas(html_tabla):
    return [_celdas(f) for f in re.findall(r"<tr[^>]*>(.*?)</tr>", html_tabla, re.S)]


class Materias:
    """Traduce el nombre de una materia ('Biolog&iacute;a -BIF', 'Qu&iacute;mica') a su codigo."""

    def __init__(self, codigos):
        por_nombre = {}
        for codigo, nombre in (codigos or {}).items():
            por_nombre.setdefault(texto(nombre), set()).add(codigo)
        self.por_nombre = {n: next(iter(c)) for n, c in por_nombre.items() if len(c) == 1}

    def codigo(self, nombre):
        m = re.search(r"-\s*([A-Z]{2,4})\s*$", nombre)  # el codigo suele venir al final del nombre
        return m.group(1) if m else self.por_nombre.get(nombre)

    def sigla(self, nombre, numero):
        codigo = self.codigo(nombre)
        return f"{codigo}{numero}" if codigo else f"{nombre} {numero}"


def texto_requisitos(html_pre, mat):
    """Tabla de requisitos de Banner -> '(BIJ403 o BIF405) y (BIJ401 o BIF401)'.
    Columnas: Y/O, '(', examen, puntaje, materia, numero, nivel, nota, ')'."""
    partes = []
    for c in _filas(html_pre or ""):
        if len(c) < 9:
            continue
        y_o, abre, examen, puntaje, materia, numero, _, _, cierra = c[:9]
        if examen:
            termino = f"examen {examen}" + (f" ({puntaje})" if puntaje else "")
        elif materia and numero:
            termino = mat.sigla(materia, numero)
        else:
            continue
        conector = {"and": " y ", "or": " o "}.get(y_o.lower(), " y ") if partes else ""
        partes.append(f"{conector}{'(' if abre else ''}{termino}{')' if cierra else ''}")
    expresion = "".join(partes)
    # requisitos de bloque: 'Prerequisites:Topograf&iacute;a III Nivel II Ciclo' y 'General Requirements: 18.0 credits'
    bloque = re.search(r"Prerequisites:\s*(.*?)\s*</pre>", html_pre or "", re.S)
    creditos = re.search(r"General Requirements:\s*([\d.]+)", html_pre or "")
    extra = []
    if bloque and texto(bloque.group(1)):
        extra.append(f"bloque {texto(bloque.group(1))}")
    if creditos:
        n = float(creditos.group(1))
        extra.append(f"{int(n) if n.is_integer() else n} créditos aprobados")
    return " y ".join(p for p in [expresion, ", ".join(extra)] if p)


def texto_correquisitos(html_co, mat):
    """Tabla de correquisitos (materia, numero, titulo) -> 'CO-BIF401 CO-BIF401L', como la UCR."""
    siglas = []
    for c in _filas(html_co or ""):
        if len(c) >= 2 and c[1] and re.fullmatch(r"\w+", c[1]):
            codigo = mat.codigo(c[0])
            if codigo and f"CO-{codigo}{c[1]}" not in siglas:
                siglas.append(f"CO-{codigo}{c[1]}")
    return " ".join(siglas)


def agrupar(secs, reqs=None, mat=None):
    reqs, mat = reqs or {}, mat or Materias({})
    cursos = {}
    for sec in secs:
        sigla = sec["subjectCourse"]
        curso = cursos.setdefault(sigla, {
            "sigla": sigla,
            "nombre": texto(sec.get("courseTitle")),
            "creditos": int(sec.get("creditHourLow") or sec.get("creditHours") or 0),
            "requisitos": texto_requisitos((reqs.get(sigla) or {}).get("pre"), mat),
            "correquisitos": texto_correquisitos((reqs.get(sigla) or {}).get("co"), mat),
            "tipo": texto(sec.get("scheduleTypeDescription")),
            "escuela": re.sub(r"\s*-\s*[A-Z]{2,4}$", "", texto(sec.get("subjectDescription"))),
            "grupos": [],
        })
        cupo = sec.get("seatsAvailable")
        curso["grupos"].append({
            "id": texto(sec.get("sequenceNumber")) or sec["courseReferenceNumber"],
            "profesor": profesor(sec.get("faculty")),
            "modalidad": modalidad(sec),
            "cerrado": (not sec.get("openSection", True)) or (cupo is not None and cupo <= 0),
            "sede": sede(sec),
            "sesiones": sesiones(sec),
        })
    for c in cursos.values():
        # numero de seccion repetido (raro): se desambigua con el NRC
        vistos = {}
        for g in c["grupos"]:
            vistos[g["id"]] = vistos.get(g["id"], 0) + 1
        for g, sec in zip(c["grupos"], [s for s in secs if s["subjectCourse"] == c["sigla"]]):
            if vistos[g["id"]] > 1:
                g["id"] = f"{g['id']}-{sec['courseReferenceNumber']}"
        c["grupos"].sort(key=lambda g: g["id"])
    return sorted(cursos.values(), key=lambda c: c["sigla"])


def guia(nombre):
    """'CICLO II 2026 (View Only)' -> 'Ciclo'; 'CUATRIMESTRE III 2026' -> 'Cuatrimestre'."""
    limpio = re.sub(r"\s*\(view only\)", "", nombre, flags=re.I)
    return limpio.split()[0].capitalize() if limpio else "Periodo"


def exportar(resultado, salida):
    salida.mkdir(parents=True, exist_ok=True)
    for viejo in salida.glob("*.json"):
        viejo.unlink()
    index = {"universidad": "UNA", "generado": resultado["generado"], "recintos": []}
    reqs, mat = resultado.get("requisitos") or {}, Materias(resultado.get("materias"))
    for t in sorted(resultado["terminos"], key=lambda t: t["codigo"]):
        cursos = agrupar(t["secciones"], reqs, mat)
        if not cursos:
            continue
        nombre = re.sub(r"\s*\(view only\)", "", t["nombre"], flags=re.I).strip()
        nombre = " ".join(p if re.fullmatch(r"[IVX]+|\d{4}", p) else p.capitalize() for p in nombre.split())
        archivo = f"{t['codigo']}.json"
        sedes = sorted({g["sede"] for c in cursos for g in c["grupos"] if g["sede"]})
        datos = {"universidad": "UNA", "guia": guia(t["nombre"]), "ciclo": nombre, "recinto": "Todas las sedes",
                 "generado": resultado["generado"], "cursos": cursos}
        with open(salida / archivo, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False, separators=(",", ":"))
        index["recintos"].append({"archivo": archivo, "guia": datos["guia"], "ciclo": nombre,
                                  "recinto": "Todas las sedes", "sedes": sedes, "cursos": len(cursos)})
    with open(salida / "index.json", "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=2)
    return index


def main():
    ap = argparse.ArgumentParser(description="Scraper de la oferta de cursos de la UNA")
    ap.add_argument("--desde-ano", type=int, default=datetime.now().year, help="primer ano a consultar")
    ap.add_argument("--desde", help="exportar desde un JSON crudo existente, sin scrapear")
    ap.add_argument("--crudo", help="guardar tambien el JSON crudo en esta ruta")
    ap.add_argument("--salida", default=str(SALIDA), help="carpeta de salida")
    ap.add_argument("--sin-requisitos", action="store_true", help="usar solo el cache de requisitos, sin consultar Banner")
    ap.add_argument("--refrescar-requisitos", action="store_true", help="volver a consultar los requisitos de todos los cursos")
    ap.add_argument("--cache", default=str(CACHE), help="archivo del cache de requisitos")
    args = ap.parse_args()

    if args.desde:
        with open(args.desde, encoding="utf-8") as f:
            resultado = json.load(f)
    else:
        resultado = scrape(args.desde_ano, not args.sin_requisitos, args.refrescar_requisitos, Path(args.cache))
        if args.crudo:
            with open(args.crudo, "w", encoding="utf-8") as f:
                json.dump(resultado, f, ensure_ascii=False)

    index = exportar(resultado, Path(args.salida))
    for r in index["recintos"]:
        print(f"  {r['ciclo']}: {r['cursos']} cursos en {len(r['sedes'])} sedes")
    if resultado["errores"]:
        raise SystemExit(f"{len(resultado['errores'])} periodos con error")


if __name__ == "__main__":
    main()
