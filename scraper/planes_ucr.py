"""
Planes de estudio de grado de la UCR:
    https://www.ucr.ac.cr/estudiantes/carreras/                 lista de carreras (~100, HTML estatico)
    /estudiantes/carreras/<area>/<carrera>.html                 pagina de la carrera: enlace 'Descargar'
                                                                al PDF del plan (malla curricular)
Los PDF del Centro de Evaluacion Academica (cea.ucr.ac.cr) salen de Excel:
    MALLA CURRICULAR DEL PLAN DE ESTUDIOS DE BACHILLERATO EN X, CODIGO 420705, PLAN 01
    ENFASIS EN Y                                (si la carrera tiene enfasis: una malla por enfasis)
    NIVEL Y SIGLA | NOMBRE DEL CURSO | HORAS T P L TP | REQUISITOS | CORREQUISITOS | CREDITOS
    I CICLO ... filas de cursos ... SUBTOTAL
    OPTATIVOS DEL ENFASIS EN Y                  (tabla aparte con la lista de cursos optativos)
Las columnas se ubican por los encabezados, que se vuelven a buscar en cada tabla.
Un PDF con otro formato (algunas carreras de Artes) se reporta como fallido y se conserva el anterior.
Los posgrados (sep.ucr.ac.cr) no se incluyen: no publican la lista de cursos.

Uso:
    python planes_ucr.py                     # scrapea y actualiza salida/planes/ucr
    python planes_ucr.py --pdfs carpeta      # guarda (o reutiliza) los PDF descargados en esa carpeta
"""

import argparse
import html
import re
import time
from pathlib import Path
from urllib.parse import urljoin

import requests

from planes_comun import (HEADERS, curso, grado_de, guardar, guardar_pdf, id_archivo, sigla, sin_tildes,
                          interseccion_cursos as _interseccion, restar_cursos as _restar)
from planes_pdf import abrir, filas, normal, palabras, texto

LISTA = "https://www.ucr.ac.cr/estudiantes/carreras/"
REINTENTOS = 3
PAUSA = 0.5

SIGLA = re.compile(r"^([A-Z]{1,3}-\d{3,4}[A-Z]?|[A-Z]{2,3}-[IVX]*|OPT-?|RP-|EF-|EG-[IVX]*)$")
# encabezados de nivel: 'VIII CICLO', 'IX y X CICLOS' (clinicas anuales), 'CICLO A' (sexto ano).
# Algunas fuentes dibujan la I como '1', 'l' o '!': '11 CICLO' es II, 'VIl' es VII.
ROMANO_PDF = r"[IVX1lL!|]+"
CICLO = re.compile(rf"^({ROMANO_PDF})(?:\s+Y\s+({ROMANO_PDF}))?\s*CICLOS?\b")
CICLO_LETRA = re.compile(r"^CICLO\s+([A-Z])\b")
ANIO = re.compile(r"^(PRIMER|SEGUNDO|TERCER|CUARTO|QUINTO|SEXTO|SETIMO|SEPTIMO|OCTAVO|\d+)\s*ANO\b")
BLOQUE_OPTATIVO = re.compile(r"^BLOQUES?\s+OPTATIV")


def romano_pdf(t):
    """'11' -> 'II', 'VIl' -> 'VII', '!' -> 'I'."""
    return re.sub(r"[1lL!|]", "I", t)
REQ = re.compile(r"[A-Z]{1,3}-?\d{3,4}[A-Z]?")


def pedir(sesion, url):
    for intento in range(REINTENTOS):
        try:
            r = sesion.get(url, timeout=120)
            r.raise_for_status()
            time.sleep(PAUSA)
            return r
        except requests.RequestException:
            if intento == REINTENTOS - 1:
                raise
            time.sleep(3 * (intento + 1))


# Areas de la UCR. La pagina agrupa las carreras en 6 (en la URL: /carreras/<area>/); se separan en las
# 9 de la universidad: Artes y Letras por un lado, y Educacion y Ciencias Economicas, que la pagina
# pone dentro de Ciencias Sociales.
AREAS = {"artes-letras": "Artes", "ciencias-agroalimentarias": "Ciencias Agroalimentarias",
         "ciencias-basicas": "Ciencias Básicas", "ciencias-sociales": "Ciencias Sociales",
         "ingenieria": "Ingeniería", "salud": "Salud"}
LETRAS = re.compile(r"filolog|filosof|frances|ingles|literatura|linguistic")
EDUCACION = re.compile(r"educacion|ensenanza|bibliotec|orientacion|docencia|pedagog|movimiento humano")
ECONOMICAS = re.compile(r"econom|contadur|estadistic|administracion (aduanera|publica|de negocios)|"
                        r"direccion de empresas|gestion y logistica")


def area_ucr(slug, nombre):
    """Area (facultad) de una carrera: 'artes-letras', 'Filologia Espanola' -> 'Letras'."""
    n = sin_tildes(nombre).lower()
    area = AREAS.get(slug, "")
    if area == "Artes" and LETRAS.search(n):
        return "Letras"
    if area == "Ciencias Sociales":
        if EDUCACION.search(n):
            return "Educación"
        if ECONOMICAS.search(n):
            return "Ciencias Económicas"
    return area


def carreras_ucr(sesion):
    """[(url de la carrera, nombre)] de la lista de carreras."""
    t = pedir(sesion, LISTA).text
    vistos = {}
    for href, nombre in re.findall(r'<a[^>]+href="([^"]*/estudiantes/carreras/[^"?#]+\.html)"[^>]*>(.*?)</a>', t, re.S):
        nombre = html.unescape(re.sub(r"<[^>]+>|\s+", " ", nombre)).strip()
        url = urljoin(LISTA, href)
        if nombre and url not in vistos:
            vistos[url] = re.sub(r"\s*\((RQ|SR)\*?\)", "", nombre).strip(" *")
    return list(vistos.items())


def sedes_de(pagina):
    """Tabla 'Impartida en' de la pagina de la carrera: 'Sede de Occidente (Recinto San Ramon), ...'."""
    i = pagina.find("Impartida en")
    if i < 0:
        return []
    tabla = pagina[i:pagina.find("</table>", i)] if "</table>" in pagina[i:] else pagina[i:i + 4000]
    sedes = []
    for fila in re.findall(r"<tr[^>]*>(.*?)</tr>", tabla, re.S):
        celdas = re.findall(r"<td[^>]*>(.*?)</td>", fila, re.S)
        if celdas:
            texto_celda = html.unescape(re.sub(r"<[^>]+>|\s+", " ", celdas[0])).strip()
            sedes += [x.strip(" ,") for x in re.split(r",\s*(?=Sede|Recinto|Ciudad|Finca)", texto_celda) if x.strip(" ,")]
    return list(dict.fromkeys(sedes))


def pdf_del_plan(pagina, url):
    """Enlace al PDF del plan (no el de requisitos especiales)."""
    pdfs = [urljoin(url, html.unescape(h)) for h in re.findall(r'href="([^"]+\.pdf)"', pagina, re.I)]
    planes = [p for p in pdfs if not re.search(r"requisito", p, re.I)]
    return planes[0] if planes else None


def requisitos(texto_req):
    """'MA-0291 o MA-0150, CI-0110' -> [['MA0291', 'MA0150'], ['CI0110']].
    Una alternativa con 'y' ('MA-1002 y MA-1004 o MA-1023') queda como 'MA1002+MA1004'."""
    grupos = []
    for parte in re.split(r",|;", texto_req):
        alternativas = []
        for alt in re.split(r"\s+o\s+|\s+O\s+", parte):
            s = [sigla(x) for x in REQ.findall(alt.upper())]
            if s:
                alternativas.append("+".join(s))
        if alternativas:
            grupos.append(alternativas)
    return grupos


def columnas(fila):
    """Encabezado de una tabla del plan -> {columna: x0}."""
    x = {}
    for w in fila:
        n = normal(w[4])
        if n in ("SIGLA", "NIVEL"):
            x.setdefault("sigla", w[0])
        elif n == "NOMBRE":
            x.setdefault("nombre", w[0])
        elif n == "HORAS" or n in ("T", "TP"):
            x["horas"] = min(x.get("horas", 9999), w[0])
        elif n == "REQUISITOS":
            x["requisitos"] = w[0]
        elif n == "CORREQUISITOS":
            x["correquisitos"] = w[0]
        elif n.startswith("CREDITO"):
            x["creditos"] = w[0]
    if {"nombre", "requisitos"} <= x.keys() and "creditos" not in x and "correquisitos" in x:
        x["creditos"] = x["correquisitos"] + 85  # algunas mallas no rotulan la columna de creditos
    return x if {"nombre", "requisitos", "creditos"} <= x.keys() else None


def cols_en_fila(fila):
    """La fila es un encabezado de tabla (no un titulo)."""
    return any(normal(w[4]) in ("REQUISITOS", "CREDITOS", "SIGLA") for w in fila)


def leer_pdf(datos):
    """PDF -> {'titulo', 'codigo', 'plan', 'mallas': [{'enfasis', 'niveles', 'optativos'}]}"""
    doc = abrir(datos)
    mallas, malla, cols = [], None, None
    titulo = codigo = numero_plan = ""
    seccion, nivel, ultimo, ultimo_y = "niveles", None, None, 0
    anio = ""  # 'Sexto': para nombrar los ciclos A y B de ese ano
    titulo_lista = ""  # ultima linea de titulo: nombre de una lista de cursos que viene despues

    def nueva_malla(enfasis, grado=None):
        nonlocal malla
        malla = next((m for m in mallas if m["enfasis"] == enfasis), None)
        if malla is None:
            malla = {"enfasis": enfasis, "niveles": {}, "optativos": {}, "grado": None}
            mallas.append(malla)
        # el grado de esta malla: el de su propio titulo ('... DE LA LICENCIATURA EN ...'), no el del PDF.
        # Solo mientras no tenga cursos: el titulo de la malla siguiente no le cambia el grado a esta.
        if grado and grado != "Otro" and not malla["niveles"]:
            malla["grado"] = grado

    for pagina in doc:
        fs = filas(palabras(pagina))
        for i, (y, fila) in enumerate(fs):
            t = texto(fila)
            n = normal(t)
            if re.search(r"(MALLA|ESTRUCTURA) CURRICULAR", n):
                titulo = titulo or t
                m = re.search(r"CODIGO\s+(\d+)", n)
                codigo = codigo or (m.group(1) if m else "")
                m = re.search(r"PLAN\s+(\d+)", n)
                numero_plan = numero_plan or (m.group(1) if m else "")
                seccion = "niveles"
                # el enfasis puede ir en el mismo titulo ('... CON ENFASIS EN X, CODIGO 420201'), partido
                # en dos lineas, o en la linea siguiente ('ENFASIS EN X')
                siguiente = " ".join(texto(f) for yy, f in fs[i + 1:i + 3] if yy - y < 30)
                junto = f"{t} {siguiente}"
                m = re.search(r"[ÉE]NFASIS EN (.+?)(?:,?\s*C[ÓO]DIGO\b|\s+(REQUISITOS|NIVEL|SIGLA|HORAS)\b|$)", junto, re.I)
                enfasis = f"Énfasis en {m.group(1).strip(' ,').lower()}" if m else None
                # el grado, de la primera linea del titulo (las de abajo pueden nombrar otro grado)
                grado_titulo = grado_de(t) if grado_de(t) != "Otro" else grado_de(junto)
                nueva_malla(enfasis if m else (malla["enfasis"] if malla else None), grado_titulo)
                continue
            if malla is None:
                nueva_malla(None)
            # 'LICENCIATURA EN BIOLOGIA CON ENFASIS EN ZOOLOGIA': encabezado de un enfasis sin titulo de malla.
            # Suele venir despues de un bloque comun (el bachillerato) y seguir en los ciclos siguientes.
            m = re.match(r"^(BACHILLERATO|LICENCIATURA)\b.*?\bCON [ÉE]NFASIS EN (.+?)(?:,?\s*C[ÓO]DIGO\b.*)?$", t.strip())
            if m and t.isupper() and not cols_en_fila(fila) and not SIGLA.match(fila[0][4]):
                nueva_malla(f"Énfasis en {m.group(2).strip(' ,:.').lower()}", grado_de(t))
                seccion = "niveles"
                continue
            # 'BACHILLERATO' solo, debajo del titulo: el grado del bloque que sigue
            if n.strip() in ("BACHILLERATO", "LICENCIATURA") and malla is not None and not malla["niveles"]:
                malla["grado"] = n.strip().capitalize()
                continue
            # 'ENFASIS EN SISTEMAS DE POTENCIA' como encabezado suelto (sin repetir el titulo de la malla):
            # empieza la malla de ese enfasis
            m = re.match(r"^[ÉE]NFASIS EN (.+)$", t.strip())
            if m and t.isupper() and len(fila) <= 12 and not cols_en_fila(fila):
                nueva_malla(f"Énfasis en {m.group(1).strip(' ,:.').lower()}")
                seccion = "niveles"
                continue
            cabecera = columnas(fila)
            if cabecera:
                # 'HORAS' y 'T P L TP' suelen ir en las lineas de arriba y abajo del encabezado
                vecinas = [w for yy, f in fs if 0 < abs(yy - y) <= 12 for w in f]
                horas = [w[0] for w in vecinas if normal(w[4]) in ("HORAS", "T", "TP")]
                if horas:
                    cabecera["horas"] = min(horas + [cabecera.get("horas", 9999)])
                cols = cabecera
                # la malla dice 'NIVEL Y SIGLA'; una tabla que solo dice 'SIGLA' es una lista de cursos
                # (optativos, repertorios...) que no van en un ciclo: se guardan con el titulo de arriba
                if not any(normal(w[4]) == "NIVEL" for w in fila + vecinas):
                    seccion = titulo_lista or "Otros cursos"
                    malla["optativos"].setdefault(seccion, [])
                continue
            # posible titulo de una lista de cursos: una linea de texto corta, sin sigla ni creditos
            if not cabecera and len(fila) < 16 and not re.search(r"\d", t) and not SIGLA.match(fila[0][4]) \
                    and not re.search(r"SUBTOTAL|TOTAL|CICLO|ANO\b|INFORME|NOTA|HORAS|REQUISITOS|NOMBRE DEL", n) \
                    and not all(len(w[4]) <= 2 for w in fila):  # 'T P L TP' (encabezado de horas)
                titulo_lista = re.sub(r"\s+", " ", t).strip().capitalize()
            # 'LISTA DE CURSOS OPTATIVOS': lo que sigue es una lista, aunque sus tablas digan 'NIVEL Y SIGLA'
            # (sin esto, los cursos de la lista quedaban en el ultimo ciclo de la malla)
            if re.match(r"^LISTA(DO)? DE CURSOS\b", n.strip()) and len(fila) < 20 and not cols_en_fila(fila):
                seccion = re.sub(r"\s+", " ", t).strip().capitalize()
                malla["optativos"].setdefault(seccion, [])
                continue
            if re.match(r"^OPTATIV(O|A)S\b", n.strip()) and len(fila) < 20:
                seccion = t.strip().capitalize()
                malla["optativos"].setdefault(seccion, [])
                continue
            if not cols:
                continue
            x_nom, x_req = cols["nombre"], cols["requisitos"] - 25
            x_co = cols.get("correquisitos", cols["creditos"]) - 20
            x_cred = cols["creditos"] - 10
            x_horas = cols.get("horas", x_req) - 8
            izquierda = [w for w in fila if w[0] < x_nom - 3]
            nombre = [w for w in fila if x_nom - 3 <= w[0] < x_horas]
            # fila de un curso: el nombre es lo que sigue a la sigla. La columna se ubica por el encabezado
            # 'NOMBRE DEL CURSO', que a veces va centrado: los nombres empiezan antes y se cortaban o, si
            # cabian enteros antes del encabezado, el curso se perdia ('IM-0505 SEGURIDAD HUMANA')
            if len(fila) > 1 and SIGLA.match(fila[0][4]) and fila[1][0] < x_horas:
                izquierda = [fila[0]]
                nombre = [w for w in fila[1:] if w[0] < x_horas]
            req = [w for w in fila if x_req <= (w[0] + w[2]) / 2 < x_co]
            co = [w for w in fila if x_co <= (w[0] + w[2]) / 2 < x_cred]
            cred = [w[4] for w in fila if (w[0] + w[2]) / 2 >= x_cred and re.fullmatch(r"\d{1,2}", w[4])]
            izq = texto(izquierda)
            n_izq = normal(izq).strip()
            m = ANIO.match(n_izq)
            if m:
                anio = m.group(1).capitalize() if not m.group(1).isdigit() else f"{m.group(1)}.º"
                continue
            m = CICLO.match(n_izq)
            if m:
                a = romano_pdf(m.group(1))
                nivel = f"{a} y {romano_pdf(m.group(2))} ciclos" if m.group(2) else f"{a} ciclo"
                seccion = "niveles"
                continue
            m = CICLO_LETRA.match(n_izq)
            if m:
                nivel = f"{anio} año, ciclo {m.group(1)}" if anio else f"Ciclo {m.group(1)}"
                seccion = "niveles"
                continue
            if BLOQUE_OPTATIVO.match(n.strip()) and not SIGLA.match(izquierda[0][4] if izquierda else ""):
                # 'BLOQUE OPTATIVO I (III ciclo)': lista de cursos optativos de ese bloque
                seccion = re.sub(r"\s+", " ", t).strip().capitalize()
                malla["optativos"].setdefault(seccion, [])
                continue
            if re.search(r"SUBTOTAL|^\s*TOTAL|INFORME CURRICULAR|^NOTAS?:|ACTUALIZADO", n):
                continue
            cod = izquierda[0][4] if izquierda else ""
            if SIGLA.match(cod) and nombre:
                c = curso(cod, texto(nombre), int(cred[0]) if cred else 0,
                          requisitos(texto(req)), [x for g in requisitos(texto(co)) for x in g])
                if seccion == "niveles":
                    malla["niveles"].setdefault(nivel or "Sin nivel", []).append(c)
                else:
                    malla["optativos"].setdefault(seccion, []).append(c)
                ultimo, ultimo_y = c, y
            elif ultimo and y - ultimo_y < 14 and not izquierda:
                # continuacion: el nombre o los requisitos siguen en la linea de abajo
                if nombre and not re.search(r"\d", texto(nombre)):
                    ultimo["nombre"] = f"{ultimo['nombre']} {texto(nombre)}"
                if req:
                    ultimo["requisitos"] += requisitos(texto(req))
                if co:
                    ultimo["correquisitos"] += [x for g in requisitos(texto(co)) for x in g]
                if cred and not ultimo["creditos"]:
                    ultimo["creditos"] = int(cred[0])
                ultimo_y = y
    for m in mallas:
        for c in [c for cs in list(m["niveles"].values()) + list(m["optativos"].values()) for c in cs]:
            c.update({k: v for k, v in curso(c["sigla"], c["nombre"], c["creditos"]).items() if k in ("tipo", "espacio")})
            c["nombre"] = re.sub(r"\s+", " ", c["nombre"]).strip()
            c["nombre"] = sin_notas(c["nombre"])
            if c["nombre"].isupper():
                c["nombre"] = c["nombre"].capitalize()
            c["correquisitos"] = list(dict.fromkeys(c["correquisitos"]))
    mallas = [m for m in mallas if sum(len(v) for v in m["niveles"].values()) >= 3]
    unir_bloque_comun(mallas)
    return {"titulo": titulo, "codigo": codigo, "plan": numero_plan, "mallas": mallas}


def sin_notas(nombre):
    """
    Quita del final del nombre las horas y las notas al pie: ' 3 -', ' a/', ' *', '/1', ' 1/'. Se repite
    hasta que no quede nada, porque a veces vienen juntas ('PRECALCULO 1/ 5': la nota y las horas).
    """
    while True:
        limpio = re.sub(r"(\s+[\d\-]+)+$|\s+[a-z]/$|\s*\*+$|\s*/\d+$|\s+\d+/$", "", nombre).strip()
        if limpio == nombre:
            return limpio
        nombre = limpio


def plan_con_enfasis(mallas):
    """
    Un plan con varios enfasis -> el bloque comun (niveles y listas que comparten) y una opcion por enfasis
    con SOLO sus cursos propios. Asi el estudiante elige el enfasis y su malla se arma: bloque comun mas
    los cursos de ese enfasis. Dos grupos de enfasis:
      - 'principal': los que cubren la carrera desde el inicio (Diseno, Computacion, el bachillerato de
        Ingenieria Electrica); se elige uno.
      - 'continuacion': los que siguen despues del bloque comun (la licenciatura de Biologia, de Ingenieria
        Electrica); es opcional (sin elegir, se ve solo el bachillerato).
    Devuelve (niveles, optativos, opciones); opciones vacia si el plan no tiene enfasis.
    """
    con = [m for m in mallas if m["enfasis"]]
    comun = next((m for m in mallas if m["enfasis"] is None), None)
    if not con or (len(con) == 1 and comun is None):
        m = mallas[0]
        return m["niveles"], m["optativos"], []

    def inicio(m):
        return min((o for o in map(orden_nivel, m["niveles"]) if o), default=1)

    # las mallas que arrancan desde el primer nivel definen el bloque comun; las demas continuan despues
    primero = min(inicio(m) for m in mallas)
    completas = [m for m in con if inicio(m) == primero]
    partir = None
    if comun is not None:
        base_niv = {k: list(v) for k, v in comun["niveles"].items()}
        base_opt = {k: list(v) for k, v in comun["optativos"].items()}
    elif len(completas) == 1:
        # una sola malla completa: es el bloque comun, salvo que otros enfasis empiecen antes de que termine
        # (Administracion Aduanera: tres enfasis para IX y X ciclo; la completa trae el suyo). Entonces la
        # base es lo anterior a esos ciclos y la malla completa es un enfasis mas.
        otros = [m for m in con if m is not completas[0]]
        desde = min((inicio(m) for m in otros), default=None)
        if desde and desde <= max((o for o in map(orden_nivel, completas[0]["niveles"]) if o), default=0):
            partir = completas[0]
            base_niv = {k: list(v) for k, v in partir["niveles"].items() if (orden_nivel(k) or 0) < desde}
            base_opt = {}
        else:
            partir = None
            base_niv = {k: list(v) for k, v in completas[0]["niveles"].items()}
            base_opt = {k: list(v) for k, v in completas[0]["optativos"].items()}
    else:
        niveles = [k for k in completas[0]["niveles"] if all(k in m["niveles"] for m in completas)]
        base_niv = {k: _interseccion([m["niveles"][k] for m in completas]) for k in niveles}
        base_niv = {k: v for k, v in base_niv.items() if v}
        base_opt = {k: v for k, v in completas[0]["optativos"].items()
                    if all(m["optativos"].get(k) == v for m in completas)}
    fin = max((o for o in map(orden_nivel, base_niv) if o), default=0)

    opciones = []
    for m in con:
        if comun is None and len(completas) == 1 and m is completas[0] and partir is None:
            continue  # es el bloque comun mismo (Educacion Preescolar: el bachillerato)
        niveles = {}
        for k, cursos in m["niveles"].items():
            propios = _restar(cursos, base_niv.get(k, []))
            if propios:
                niveles[k] = propios
        optativos = {k: v for k, v in m["optativos"].items() if base_opt.get(k) != v and v}
        if not niveles and not optativos:
            continue
        continua = all((orden_nivel(k) or 0) > fin for k in niveles) and bool(niveles)
        nombre_enfasis = sin_notas(m["enfasis"])
        opciones.append({
            "id": id_archivo(nombre_enfasis.removeprefix("Énfasis en ").removeprefix("énfasis en ")),
            "nombre": nombre_enfasis[0].upper() + nombre_enfasis[1:],
            "grupo": "continuacion" if continua else "principal",
            "grado": m.get("grado"),
            "niveles": [{"nombre": nombre_ciclo(k), "cursos": v} for k, v in niveles.items()],
            "optativos": [{"nombre": k, "cursos": v} for k, v in optativos.items()],
        })
    return base_niv, base_opt, opciones


def orden_nivel(nombre):
    """'IX ciclo' -> 9, 'IX y X ciclos' -> 9; None si el nivel no es un ciclo numerado ('Sexto año, ciclo A')."""
    m = re.match(r"^([IVXL]+)\b", nombre)
    if not m:
        return None
    valores = {"I": 1, "V": 5, "X": 10, "L": 50}
    total, previo = 0, 0
    for letra in reversed(m.group(1)):
        v = valores[letra]
        total, previo = (total - v, previo) if v < previo else (total + v, v)
    return total


def unir_bloque_comun(mallas):
    """
    Planes con un bloque comun y despues enfasis (Biologia: el bachillerato de I a VIII ciclo y luego la
    licenciatura de cada enfasis, de IX a XI). El PDF trae el bloque comun una sola vez; cada enfasis que
    empieza despues de donde termina el bloque comun lo recibe completo antes de sus propios ciclos, con
    sus listas de optativos. El bloque comun sigue siendo su propio plan (es un grado: el bachillerato).
    Los enfasis que repiten la malla entera (Computacion, Ingenieria Electrica) no se tocan.
    """
    comun = next((m for m in mallas if m["enfasis"] is None and m["niveles"]), None)
    if comun is None:
        return
    fin = max((o for o in map(orden_nivel, comun["niveles"]) if o), default=None)
    if fin is None:
        return
    for m in mallas:
        if m is comun or not m["enfasis"]:
            continue
        inicio = min((o for o in map(orden_nivel, m["niveles"]) if o), default=None)
        if inicio is not None and inicio > fin:
            m["niveles"] = {**comun["niveles"], **m["niveles"]}
            m["optativos"] = {**comun["optativos"], **m["optativos"]}
            m["bloque_comun"] = len(comun["niveles"])  # cuantos de sus primeros niveles son del bloque comun


def leer_sae(datos):
    """Fasciculo del Sistema de Aplicaciones Estudiantiles (SAE), el reporte oficial de un plan:
        Carrera 600130 BACHILLERATO EN X / Plan de Estudio 1 / Enfasis 0 Bloque Comun(no hay enfasis)
        Ciclo | Curso | Nombre del curso | T P L TP | Requisitos y Req. Equivalentes | Correquisitos ... | Cred.
    Requisitos separados por ';' (todos) y equivalencias de planes viejos tras 'Equiv.:' (se omiten).
    Cada enfasis se arma con el bloque comun mas sus propios cursos."""
    doc = abrir(datos)
    titulo = codigo = numero_plan = ""
    bloques, actual, cols, ultimo, ultimo_y = {}, None, None, None, 0
    for pagina in doc:
        fs = filas(palabras(pagina))
        ultimo = None  # una continuacion no cruza de pagina (arriba va el encabezado del reporte)
        for y, fila in fs:
            t = texto(fila)
            n = normal(t)
            m = re.match(r"^CARRERA\s+(\d+)\s+(.*)$", n)
            if m:
                codigo = codigo or m.group(1)
                titulo = titulo or t.split(None, 2)[-1]
                continue
            m = re.match(r"^PLAN DE ESTUDIO\s+(\d+)", n)
            if m:
                numero_plan = numero_plan or m.group(1)
                continue
            m = re.match(r"^ENFASIS\s+(\d+)\s+(.*)$", n)
            if m:
                actual = "" if m.group(1) == "0" else re.sub(r"^([ÉE]nfasis\s+\d+\s*)+", "", t.split(None, 2)[-1].strip(), flags=re.I)
                bloques.setdefault(actual, {})
                continue
            if n.startswith("CICLO") and "CURSO" in n and "REQUISITOS" in n:
                cols = {}
                for w in fila:
                    k = normal(w[4])
                    if k == "CURSO" and "curso" not in cols:
                        cols["curso"] = w[0]
                    elif k == "NOMBRE":
                        cols["nombre"] = w[0]
                    elif k == "T":
                        cols["horas"] = w[0]
                    elif k == "REQUISITOS":
                        cols["requisitos"] = w[0]
                    elif k == "CORREQUISITOS":
                        cols["correquisitos"] = w[0]
                    elif k.startswith("CRED"):
                        cols["creditos"] = w[0]
                continue
            if not cols or actual is None or re.search(r"^GRADO:|^TOTAL|OBSERVACIONES", n.strip()):
                continue
            x_req = cols["requisitos"] - 4
            x_co = cols.get("correquisitos", 9999) - 4
            x_cred = cols.get("creditos", max(x_co, x_req) + 150) - 20
            # el codigo empieza un poco antes del encabezado 'Curso': ciclo = numero al inicio, codigo = lo demas
            antes = [w for w in fila if w[0] < cols["nombre"] - 2]
            ciclo = antes[:1] if antes and re.fullmatch(r"\d{1,2}", antes[0][4]) and antes[0][0] < cols["curso"] - 12 else []
            cod = antes[len(ciclo):]
            nombre = [w for w in fila if cols["nombre"] - 2 <= w[0] < cols["horas"] - 6]
            req = texto([w for w in fila if x_req <= w[0] < x_co]).split("Equiv.:")[0]
            co = texto([w for w in fila if x_co <= w[0] < x_cred]).split("Equiv.:")[0]
            cred = [w[4] for w in fila if w[0] >= x_cred and re.fullmatch(r"\d{1,2}", w[4])]
            if ciclo and cod and re.fullmatch(r"[A-Z]{2,3}\d{3,4}[A-Z]?|[A-Z]{2,3}-\w*", cod[0][4]):
                c = curso(cod[0][4], texto(nombre), int(cred[-1]) if cred else 0,
                          requisitos(req.replace(";", ",")), [x for g in requisitos(co.replace(";", ",")) for x in g])
                bloques[actual].setdefault(f"{romano_de(int(ciclo[0][4]))} ciclo", []).append(c)
                ultimo, ultimo_y = c, y
            elif ultimo and y - ultimo_y < 14 and not ciclo and not cod:
                if req.strip():
                    ultimo["requisitos"] += requisitos(req.replace(";", ","))
                if nombre and not re.search(r"\d", texto(nombre)):
                    ultimo["nombre"] = f"{ultimo['nombre']} {texto(nombre)}"
    comun = bloques.pop("", {})
    mallas = []
    for enfasis, niveles in (bloques.items() if bloques else [(None, {})]):
        juntos = {k: list(v) for k, v in comun.items()}
        for k, v in niveles.items():
            juntos.setdefault(k, []).extend(v)
        orden = sorted(juntos, key=lambda k: ROMANOS.index(k.split()[0]) if k.split()[0] in ROMANOS else 99)
        mallas.append({"enfasis": enfasis.capitalize() if enfasis else None,
                       "niveles": {k: juntos[k] for k in orden}, "optativos": {}})
    for m in mallas:
        for c in [c for cs in m["niveles"].values() for c in cs]:
            c["nombre"] = re.sub(r"\s+", " ", c["nombre"]).strip()
            c["nombre"] = sin_notas(c["nombre"])
            if c["nombre"].isupper():
                c["nombre"] = c["nombre"].capitalize()
            c.update({k: v for k, v in curso(c["sigla"], c["nombre"], c["creditos"]).items() if k in ("tipo", "espacio")})
    mallas = [m for m in mallas if sum(len(v) for v in m["niveles"].values()) >= 3]
    return {"titulo": titulo, "codigo": codigo, "plan": numero_plan, "mallas": mallas}


ROMANOS = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII", "XIII", "XIV", "XV", "XVI"]


def romano_de(n):
    return ROMANOS[n - 1] if 1 <= n <= len(ROMANOS) else str(n)


def leer(datos):
    """Malla del CEA o fasciculo del SAE, segun el PDF."""
    doc = abrir(datos)
    inicio = normal(" ".join(doc[i].get_text()[:800] for i in range(min(3, doc.page_count))))  # a veces la 1.a va en blanco
    r = leer_sae(datos) if "SISTEMA DE APLICACIONES ESTUDIANTILES" in inicio else leer_pdf(datos)
    r["inicio"] = inicio  # para buscar el grado si el titulo no lo dice
    return r


def nombre_ciclo(n):
    return n[:1].upper() + n[1:] if n else n


def scrape(carpeta_pdfs=None, copias=None):
    s = requests.Session()
    s.headers.update(HEADERS)
    errores, carreras, planes = [], [], {}
    try:
        lista = carreras_ucr(s)
    except Exception as ex:
        return None, {}, [f"lista de carreras: {ex}"]
    if not lista:
        return None, {}, ["la lista de carreras vino vacia"]
    for url, nombre in lista:
        id_carrera = id_archivo(url.rsplit("/", 1)[-1].removesuffix(".html"))
        slug = re.search(r"/carreras/([^/]+)/[^/]+\.html$", url)
        area = area_ucr(slug[1] if slug else "", nombre)
        try:
            pagina = pedir(s, url).text
            sedes = sedes_de(pagina)
            pdf = pdf_del_plan(pagina, url)
            if not pdf:
                continue  # la carrera no publica plan
            archivo = Path(carpeta_pdfs) / f"{id_carrera}.pdf" if carpeta_pdfs else None
            if archivo and archivo.exists():
                datos = archivo.read_bytes()
            else:
                datos = pedir(s, pdf).content
                if archivo:
                    archivo.parent.mkdir(parents=True, exist_ok=True)
                    archivo.write_bytes(datos)
            guardar_pdf(copias, f"{id_carrera}.pdf", datos)
            leido = leer(datos)
            if not leido["mallas"]:
                raise ValueError("formato de PDF no reconocido")
        except Exception as ex:
            errores.append(f"{nombre}: {ex}")
            # se conserva el plan anterior, si habia (guardar() busca los archivos por id)
            planes[f"{id_carrera}"] = None
            carreras.append({"id": id_carrera, "nombre": nombre, "area": area, "sedes": [],
                             "planes": [{"id": id_carrera, "nombre": nombre, "grado": grado_de(nombre), "enfasis": None}]})
            continue
        grado = next((g for g in (grado_de(t) for t in (leido["titulo"], nombre, leido["inicio"]) if t) if g != "Otro"), "Otro")
        # varias carreras comparten un PDF con un enfasis cada una ('Diseno Ceramico'): el suyo primero
        clave = set(re.findall(r"\w{5,}", sin_tildes(nombre).lower()))
        # el bloque comun (si lo hay) va primero: es la base de los enfasis que siguen despues de el
        leido["mallas"].sort(key=lambda m: (m["enfasis"] is not None,
                                            -len(clave & set(re.findall(r"\w{5,}", sin_tildes(m["enfasis"] or "").lower())))))
        base_niv, base_opt, opciones = plan_con_enfasis(leido["mallas"])
        if opciones:
            # varias carreras comparten un PDF con un enfasis cada una ('Diseno Ceramico'): el suyo por defecto
            # el principal se elige siempre (el que mas se parece al nombre de la carrera); el de continuacion
            # (la licenciatura) es opcional: sin elegir, se ve el bachillerato
            defecto = {}
            principales = [o for o in opciones if o["grupo"] == "principal"]
            if principales:
                defecto["principal"] = max(principales, key=lambda o: len(clave & set(re.findall(r"\w{5,}", sin_tildes(o["nombre"]).lower()))))["id"]
            grados_plan = [g for g in dict.fromkeys([grado] + [o["grado"] for o in opciones]) if g and g != "Otro"]
            grado_plan = " y ".join(dict.fromkeys(x for g in grados_plan for x in g.split(" y ")))
            nombre_plan = f"Plan {leido['plan'] or '1'}"
            planes[id_carrera] = {
                "id": id_carrera, "universidad": "UCR", "carrera": nombre, "nombre": nombre_plan,
                "codigo": f"{leido['codigo']}-{leido['plan']}".strip("-"), "grado": grado_plan, "enfasis": None,
                "fuente": pdf, "pdf": f"{id_carrera}.pdf", "pdfOficial": pdf,
                "niveles": [{"nombre": nombre_ciclo(k), "cursos": v} for k, v in base_niv.items()],
                "optativos": [{"nombre": k, "cursos": v} for k, v in base_opt.items() if v],
                "opcionesEnfasis": opciones,
                "enfasisPorDefecto": defecto,
            }
            resumen = [{"id": o["id"], "nombre": o["nombre"], "grupo": o["grupo"]} for o in opciones]
            codigo = leido["codigo"] or (re.match(r"(\d{6})", pdf.rsplit("/", 1)[-1]) or [None, ""])[1]
            carreras.append({"id": id_carrera, "codigo": codigo, "nombre": nombre, "area": area, "sedes": sedes,
                             "planes": [{"id": id_carrera, "nombre": nombre_plan, "grado": grado_plan, "enfasis": None,
                                         "sedes": sedes, "opcionesEnfasis": resumen, "enfasisPorDefecto": defecto}]})
            continue
        lista_planes = []
        for i, m in enumerate(leido["mallas"]):
            id_plan = id_carrera if len(leido["mallas"]) == 1 else f"{id_carrera}-{i + 1}"
            grado_malla = m.get("grado") or grado
            # el bloque comun de un plan con enfasis se nombra asi (si no, se veria solo 'Plan 2')
            comun = m["enfasis"] is None and any(x.get("bloque_comun") for x in leido["mallas"])
            etiqueta = m["enfasis"] or ("Bloque común" if comun else None)
            nombre_plan = f"Plan {leido['plan'] or '1'}" + (f" · {etiqueta}" if etiqueta else "")
            planes[id_plan] = {
                "id": id_plan, "universidad": "UCR", "carrera": nombre, "nombre": nombre_plan,
                "codigo": f"{leido['codigo']}-{leido['plan']}".strip("-"), "grado": grado_malla, "enfasis": m["enfasis"],
                "fuente": pdf, "pdf": f"{id_carrera}.pdf", "pdfOficial": pdf,
                "niveles": [{"nombre": nombre_ciclo(k), "cursos": v} for k, v in m["niveles"].items()],
                "optativos": [{"nombre": k, "cursos": v} for k, v in m["optativos"].items() if v],
                # planes de enfasis armados sobre un bloque comun: cuantos niveles son del bloque comun
                **({"bloqueComun": m["bloque_comun"]} if m.get("bloque_comun") else {}),
            }
            lista_planes.append({"id": id_plan, "nombre": nombre_plan, "grado": grado_malla, "enfasis": m["enfasis"], "sedes": sedes})
        # codigo de carrera: el del titulo del PDF o, si no lo trae, el del nombre del archivo ('420705-01.pdf')
        codigo = leido["codigo"] or (re.match(r"(\d{6})", pdf.rsplit("/", 1)[-1]) or [None, ""])[1]
        carreras.append({"id": id_carrera, "codigo": codigo, "nombre": nombre, "area": area, "sedes": sedes,
                         "planes": lista_planes})
    return carreras, planes, errores


def main():
    ap = argparse.ArgumentParser(description="Planes de estudio de grado de la UCR")
    ap.add_argument("--salida", help="carpeta de salida (por defecto salida/planes/ucr)")
    ap.add_argument("--pdfs", help="guardar (o reutilizar) los PDF descargados en esta carpeta")
    ap.add_argument("--copias", help="guardar una copia de cada PDF oficial en esta carpeta (para publicarla)")
    ap.add_argument("--aceptar-cambios", action="store_true",
                    help="aceptar planes con muchos menos cursos que antes (tras mejorar el scraper a proposito)")
    args = ap.parse_args()
    carreras, planes, errores = scrape(args.pdfs, args.copias)
    guardar("ucr", "UCR", carreras, planes, errores, args.salida, args.aceptar_cambios)


if __name__ == "__main__":
    main()
