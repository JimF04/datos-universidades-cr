"""
Planes de estudio de grado de la UNA, desde el repositorio institucional (DSpace):
    https://documentos.una.ac.cr/handle/unadocs/13575   coleccion 'Planes de estudio - Grado'
    .../browse?type=title&rpp=100&offset=N               lista de items (un item por carrera)
    /handle/unadocs/<id>                                 item: uno o varios PDF (un plan por PDF)
Casi todos los PDF siguen la plantilla de la Vicerrectoria de Docencia:
    encabezado: grado y carrera ('BACHILLERATO Y LICENCIATURA EN ORIENTACION'),
                codigo de plan ('BA-ORIENT 2023-10 / LIC-ORIENT 2020-10'), sede regional si aplica
    tabla:      NIVEL | CICLO | CODIGO | NOMBRE DEL CURSO | No. CREDITOS | horas por semana
Algunos planes viejos ponen el codigo primero; las columnas se ubican por los encabezados.
Los PDF no traen requisitos: la app usa los de Banner (una.py).
La coleccion no tiene todas las carreras de la UNA (unas 80 de mas de 100).

El servidor corta la conexion si se le consulta muy rapido: se espera PAUSA entre consultas.

Uso:
    python planes_una.py                    # scrapea y actualiza salida/planes/una
    python planes_una.py --pdfs carpeta     # ademas guarda los PDF descargados (para revisar)
"""

import argparse
import html
import json
import os
import re
import time
from pathlib import Path

import requests

from planes_comun import (HEADERS, curso, grado_de, guardar, guardar_pdf, id_archivo, sin_tildes,
                          interseccion_cursos, restar_cursos)
from planes_pdf import ROMANO, abrir, entre, filas, normal, palabras, texto, texto_pagina

BASE = "https://documentos.una.ac.cr"
COLECCION = "/handle/unadocs/13575"
REINTENTOS = 5
PAUSA = 1.0

CODIGO = re.compile(r"^(EST\.?\s?GEN\.?|OPT\w*\.?|[A-Z]{2,4}[\s\-]?\d{3}[A-Z]?)(?:\s+|$)(.*)$")


def pedir(sesion, url, **params):
    for intento in range(REINTENTOS):
        try:
            r = sesion.get(url, params=params, timeout=120)
            r.raise_for_status()
            time.sleep(PAUSA)
            return r
        except requests.RequestException:
            if intento == REINTENTOS - 1:
                raise
            time.sleep(5 * (intento + 1))


def items(sesion):
    """{handle: titulo} de la coleccion."""
    encontrados, offset = {}, 0
    while True:
        t = pedir(sesion, BASE + COLECCION + "/browse", type="title", rpp=100, offset=offset,
                  sort_by=1, order="ASC", etal=-1).text
        antes = len(encontrados)
        for h, titulo in re.findall(r'href="(/handle/unadocs/\d+)"[^>]*>\s*(?:<[^>]+>\s*)*([^<]{3,})<', t):
            if h not in (COLECCION, "/handle/unadocs/13569"):
                encontrados.setdefault(h, html.unescape(titulo).strip())
        if len(encontrados) == antes or offset > 1000:
            return encontrados
        offset += 100


def es_plan(titulo):
    t = sin_tildes(titulo).lower()
    return not re.search(r"brochure|^requisitos|folleto", t)


def abreviado(titulo):
    """Titulos de item escritos con abreviaturas: mejor tomar el nombre del PDF."""
    return bool(re.search(r"^EC\b|\b(Bach|Ing|Ingen|Mate|Mov|Hum|Aplic|Biotec|Lic)\b\.?(?!\w)", titulo))


MENORES = {"de", "del", "la", "las", "los", "en", "y", "e", "con", "para", "el", "a", "al", "o", "u"}


def bonito(t):
    """'BACHILLERATO Y LICENCIATURA EN ORIENTACION' -> 'Bachillerato y Licenciatura en Orientacion'."""
    t = re.sub(r"\s+", " ", t).strip()
    if not t.isupper():
        return t
    palabras = t.lower().split()
    return " ".join(p if i and p in MENORES else p[:1].upper() + p[1:] for i, p in enumerate(palabras))


def carrera_de(titulo):
    """'Orientación  (Bachillerato y Licenciatura en)' -> 'Orientación';
    'BACHILLERATO Y LICENCIATURA EN INGENIERÍA EN X BA-ICTEPR 2026-10' -> 'Ingeniería en X'."""
    t = re.sub(r"\s+", " ", titulo).strip()
    t = re.sub(r"\s*\(.*$", "", t)  # quita '(Bachillerato y Licenciatura en)'
    t = re.sub(r"\s+\b(BA|LI|LIC|DI|DIP)[\-\s][A-Z]+.*$", "", t)  # quita el codigo de plan
    t = re.sub(r"^(EC\s+)?(BACH(ILLERATO)?\.?|LIC(ENCIATURA)?\.?|DIPLOMADO)(\s+(Y|E)\s+(LICENCIATURA|BACHILLERATO))?\s+(EN\s+)?",
               "", t, flags=re.I)
    t = re.sub(r"\s*[–-]\s*GRADO DE .*$", "", t, flags=re.I)
    t = re.sub(r"\s+CON SALIDA LATERAL.*$", "", t, flags=re.I)
    t = bonito(t)
    return t[:1].upper() + t[1:]


def encabezado(doc):
    """Grado, nombre del plan, codigo de plan y sede, de la primera pagina."""
    lineas = [l.strip() for l in texto_pagina(doc[0]).split("\n") if l.strip()]
    titulo = next((l for l in lineas if re.search(r"\b(BACHILLERATO|LICENCIATURA|DIPLOMADO|PROFESORADO)\b", normal(l))
                   and not re.search(r"INFORMACION ACTUALIZADA", normal(l))), "")
    codigos = re.findall(r"\b((?:BA|LI|LIC|DI|DIP|PR)[\-\s][A-Z]+[\-\s]*\d{4}[\-]?\d{2})", " ".join(lineas[:25]))
    sede = ""  # solo el nombre: 'INFORMACION ACTUALIZADA A ... SEDE REGIONAL BRUNCA' -> 'Sede Regional Brunca'
    for l in lineas[:12]:
        m = re.search(r"\b(SEDE (REGIONAL|INTERUNIVERSITARIA)|SECCI[OÓ]N REGIONAL|CAMPUS)\s+[A-ZÁÉÍÓÚÑ ]+[A-ZÁÉÍÓÚÑ]", l)
        if m:
            sede = m.group(0).title()
            break
    return titulo, [re.sub(r"\s+", " ", c) for c in codigos], sede


def columnas(fs):
    """Busca la fila de encabezados y devuelve {columna: x0} o None."""
    for i, (y, fila) in enumerate(fs):
        t = normal(texto(fila))
        if "CODIGO" in t and re.search(r"NOMBRE|CURSO", t):
            cerca = [w for yy, f in fs if abs(yy - y) <= 14 for w in f]
            x = {}
            for w in cerca:
                n = normal(w[4])
                if n.startswith("NIV"):
                    x.setdefault("nivel", w[0])
                elif n.startswith("CICL"):
                    x.setdefault("ciclo", w[0])
                elif n.startswith("CODIGO"):
                    x.setdefault("codigo", w[0])
                elif n.startswith("NOMBRE") or (n == "CURSO" and "nombre" not in x):
                    x.setdefault("nombre", w[0])
                elif n in ("NO.", "NO", "CR.", "CR") or n.startswith("CREDITO"):
                    x["creditos"] = min(x.get("creditos", 9999), w[0])
                elif n.startswith("HORAS") or n in ("T", "P", "L", "EI", "HT", "HD", "TH"):
                    x["horas"] = min(x.get("horas", 9999), w[0])
            if {"codigo", "nombre", "creditos"} <= x.keys():
                return y, x
    return None


def romano(t):
    """Numero romano de la tabla; algunos PDF usan 'l' minuscula por 'I' ('ll' = II)."""
    t = t.replace("l", "I") if re.fullmatch(r"[lIVX]+", t) else t
    return t if ROMANO.match(t) else None


def leer_pdf(datos):
    """Un PDF de plan -> (niveles, optativos, titulo, codigos, sede)."""
    doc = abrir(datos)
    titulo, codigos, sede = encabezado(doc)
    niveles, optativos = {}, []
    cols, nivel, ciclo, en_optativos = None, None, None, False
    ultimo, sueltas = None, []  # ultimo curso leido; lineas de nombre todavia sin curso

    def soltar_en(c):
        """Lineas de nombre sueltas: completan el nombre del curso anterior."""
        nonlocal sueltas
        if c is not None:
            for _, t in sueltas:
                c["nombre"] = f"{c['nombre']} {t}".strip()
        sueltas = []

    for pagina in doc:
        fs = filas(palabras(pagina))
        encontrado = columnas(fs)
        if encontrado:
            y_cab, cols = encontrado
        elif not cols:
            continue
        else:
            y_cab = -1
        # cada columna empieza un poco antes de su encabezado (los valores pueden ir centrados)
        inicio = sorted(((k, x - 6) for k, x in cols.items()), key=lambda kv: kv[1])
        x_cred = cols["creditos"] - 8

        def columna(w):
            centro = (w[0] + w[2]) / 2
            if centro >= x_cred:
                return "creditos+"
            actual = inicio[0][0]
            for k, x in inicio:
                if w[0] >= x or centro >= x + 6:
                    actual = k
            return actual

        for y, fila in fs:
            if y <= y_cab + 14:
                continue
            t = normal(texto(fila))
            if re.search(r"SUBTOTAL|^TOTAL|PAGINA \d|^\*", t):
                soltar_en(ultimo[0] if ultimo else None)
                continue
            if re.search(r"OPTATIV", t) and not re.search(r"\d", t) and len(fila) < 12:
                soltar_en(ultimo[0] if ultimo else None)
                en_optativos = True
                continue
            por_col = {}
            for w in fila:
                por_col.setdefault(columna(w), []).append(w)
            creditos = [w[4] for w in por_col.get("creditos+", []) if re.fullmatch(r"\d{1,2}", w[4])]
            n_niv = [romano(w[4]) or w[4] for w in por_col.get("nivel", [])]
            n_cic = [romano(w[4]) or w[4] for w in por_col.get("ciclo", [])]
            cuerpo = " ".join(w[4] for w in sorted(por_col.get("codigo", []) + por_col.get("nombre", []),
                                                   key=lambda w: w[0])).strip()
            m = CODIGO.match(cuerpo)
            if m and creditos:
                nivel = n_niv[0] if n_niv else nivel
                ciclo = n_cic[0] if n_cic else ciclo
                cod = re.sub(r"[\s.]", "", m.group(1))
                c = curso("EST GEN" if cod.startswith("ESTGEN") else cod, m.group(2), int(creditos[0]))
                if not m.group(2).strip():
                    # nombre centrado en dos lineas: la de arriba ya paso, la de abajo viene despues
                    arriba = [(yy, tt) for yy, tt in sueltas if y - yy < 10]
                    sueltas = [(yy, tt) for yy, tt in sueltas if y - yy >= 10]
                    soltar_en(ultimo[0] if ultimo else None)
                    c["nombre"] = " ".join(tt for _, tt in arriba)
                else:
                    soltar_en(ultimo[0] if ultimo else None)
                if en_optativos and not n_niv:
                    optativos.append(c)
                else:
                    en_optativos = False
                    clave = (f"Nivel {nivel}" + (f", ciclo {ciclo}" if ciclo else "")) if nivel else "Sin nivel"
                    niveles.setdefault(clave, []).append(c)
                ultimo = (c, y)
            elif cuerpo and not creditos and not n_niv and len(cuerpo) < 90 and not re.search(r"HORAS|TEORIA", t):
                sueltas.append((y, cuerpo))
        soltar_en(ultimo[0] if ultimo else None)
    # el tipo se calcula con el nombre completo (puede venir en dos lineas)
    for c in [c for cs in niveles.values() for c in cs] + optativos:
        c.update({k: v for k, v in curso(c["sigla"], c["nombre"], c["creditos"]).items() if k in ("tipo", "espacio")})
    return ([{"nombre": k, "cursos": v} for k, v in niveles.items()],
            optativos, titulo, codigos, sede)


def scrape(carpeta_pdfs=None, copias=None):
    s = requests.Session()
    s.headers.update(HEADERS)
    errores, carreras, planes = [], {}, {}
    try:
        lista = items(s)
    except Exception as ex:
        return None, {}, [f"lista de carreras: {ex}"]
    if not lista:
        return None, {}, ["la coleccion no devolvio carreras"]
    for handle, titulo_item in lista.items():
        if not es_plan(titulo_item):
            continue
        id_item = handle.rsplit("/", 1)[-1]
        try:
            pagina = pedir(s, BASE + handle).text
            pdfs = [html.unescape(b) for b in dict.fromkeys(
                re.findall(r'href="(/bitstream/handle/unadocs/\d+/[^"]+\.pdf[^"]*)"', pagina, re.I))]
        except Exception as ex:
            errores.append(f"{titulo_item}: {ex}")
            continue
        leidos = []  # (id de plan, resultado de leer_pdf o None)
        url_pdf = {}  # id de plan -> enlace directo al PDF oficial (la app lo muestra si no hay copia)
        for i, url in enumerate(pdfs):
            id_plan = f"{id_item}-{i + 1}"
            url_pdf[id_plan] = url
            try:
                datos = pedir(s, BASE + url).content
                if carpeta_pdfs:
                    Path(carpeta_pdfs).mkdir(parents=True, exist_ok=True)
                    (Path(carpeta_pdfs) / f"{id_plan}.pdf").write_bytes(datos)
                guardar_pdf(copias, f"{id_plan}.pdf", datos)
                leido = leer_pdf(datos)
                if sum(len(n["cursos"]) for n in leido[0]) < 3:
                    raise ValueError("no se encontro la tabla de cursos")
                leidos.append((id_plan, leido))
            except Exception as ex:
                errores.append(f"{titulo_item} (PDF {i + 1}): {ex}")
                leidos.append((id_plan, None))
        # el titulo del item a veces viene abreviado ('EC LIC INGEN BIOTEC APLIC'): se usa el del PDF
        titulo_pdf = next((l[2] for _, l in leidos if l and l[2]), "")
        nombre_carrera = carrera_de(titulo_pdf if abreviado(titulo_item) and titulo_pdf else titulo_item)
        carrera = carreras.setdefault(id_archivo(nombre_carrera), {"id": id_archivo(nombre_carrera),
                                                                    "nombre": nombre_carrera, "sedes": [], "planes": []})
        for id_plan, leido in leidos:
            if not leido:
                planes[id_plan] = None
                carrera["planes"].append({"id": id_plan, "nombre": nombre_carrera, "grado": grado_de(titulo_item),
                                          "codigo": "", "enfasis": None})
                continue
            niveles, optativos, titulo, codigos, sede = leido
            grado = grado_de(titulo or titulo_item)
            nombre = bonito(titulo) if titulo else nombre_carrera
            codigo = " / ".join(codigos)
            if sede and sede not in carrera["sedes"]:
                carrera["sedes"].append(sede)
            planes[id_plan] = {"id": id_plan, "universidad": "UNA", "carrera": nombre_carrera, "nombre": nombre,
                               "codigo": codigo, "grado": grado, "sede": sede, "enfasis": None,
                               "fuente": BASE + handle, "pdf": f"{id_plan}.pdf", "pdfOficial": BASE + url_pdf[id_plan], "niveles": niveles,
                               "optativos": [{"nombre": "Cursos optativos", "cursos": optativos}] if optativos else []}
            # solo los planes de sedes regionales dicen su sede; los demas no lo indican
            carrera["planes"].append({"id": id_plan, "nombre": nombre, "grado": grado, "codigo": codigo, "enfasis": None,
                                      "sedes": [sede] if sede else []})
    for c in carreras.values():
        unir_pdfs(c, planes)
    # el plan mas reciente primero: por el ano del codigo de plan ('2026-10'), si lo tiene
    anio = lambda p: max((int(a) for a in re.findall(r"(20\d{2}|19\d{2})", p.get("codigo") or "")), default=0)
    lista_carreras = []
    for c in carreras.values():
        c["planes"].sort(key=anio, reverse=True)
        # codigo de la carrera: la sigla del codigo de plan ('BA-ICTEPR 2026-10' -> 'ICTEPR')
        siglas = [m for p in c["planes"] for m in re.findall(r"\b(?:BA|LI|LIC|DI|DIP|PR)[\-\s]([A-Z]+)", p.get("codigo") or "")]
        c["codigo"] = siglas[0] if siglas else ""
        lista_carreras.append(c)
    return lista_carreras, planes, errores


VALOR_ROMANO = {"I": 1, "V": 5, "X": 10, "L": 50}


def de_romano(t):
    total, previo = 0, 0
    for letra in reversed(t.upper()):
        v = VALOR_ROMANO.get(letra, 0)
        total, previo = (total - v, previo) if v < previo else (total + v, v)
    return total


def a_romano(n):
    pares = [(10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")]
    r = ""
    for v, l in pares:
        while n >= v:
            r, n = r + l, n - v
    return r


def nivel_de(nombre):
    """'Nivel IV, ciclo II' -> 4; None si no dice el nivel."""
    m = re.match(r"^Nivel\s+([IVXL]+)\b", nombre)
    return de_romano(m.group(1)) if m else None


def nombre_parte(nombre):
    """'Licenciatura en Administracion con Especialidad en Gestion Financiera' -> 'Especialidad en Gestion Financiera'."""
    m = re.search(r"\b(Énfasis|Enfasis|Especialidad)\s+[Ee]n:?\s+(.+)$", nombre)
    return f"{m.group(1).replace('Enfasis', 'Énfasis')} en {m.group(2).strip()}" if m else nombre


def unir_pdfs(c, planes):
    """
    La UNA publica cada parte de una carrera en un PDF aparte: el bachillerato, cada licenciatura o
    especialidad, a veces un bachillerato por enfasis (Musica: uno por instrumento). Se juntan en un solo
    plan por carrera, como en la UCR: el bachillerato es el bloque comun; las licenciaturas son enfasis de
    continuacion (opcionales) y los bachilleratos por enfasis, enfasis principales (se elige uno). Cada
    parte guarda su PDF oficial. Las licenciaturas que vuelven a empezar en 'Nivel I' se renumeran para
    seguir despues del bachillerato ('Nivel V').
    """
    por_item = {}
    for p in c["planes"]:
        por_item.setdefault(p["id"].rsplit("-", 1)[0], []).append(p)
    nuevos = []
    for item, resumenes in por_item.items():
        partes = [(r, planes.get(r["id"])) for r in resumenes]
        if len(partes) < 2 or any(pl is None for _, pl in partes):
            nuevos += resumenes  # una sola parte, o alguna no se pudo leer: quedan como estaban
            continue
        # PDF repetidos (los mismos cursos): uno solo
        unicas, vistas = [], set()
        for r, pl in partes:
            firma = json.dumps([[x["sigla"] for x in n["cursos"]] for n in pl["niveles"]])
            if firma not in vistas:
                vistas.add(firma)
                unicas.append((r, pl))
        primero = lambda pl: nivel_de(pl["niveles"][0]["nombre"]) if pl["niveles"] else None
        # el bachillerato es la base aunque no empiece en 'Nivel I' (Educacion Especial empieza en el III)
        bach = [(r, pl) for r, pl in unicas if "bachiller" in pl["grado"].lower()]
        lic = [(r, pl) for r, pl in unicas if (r, pl) not in bach]
        if not bach or len(unicas) < 2:
            nuevos += [r for r, _ in unicas]
            continue
        base_r, base_pl = bach[0]
        opciones, defecto = [], {}
        if len(bach) > 1:
            # varios bachilleratos (uno por enfasis): el bloque comun es lo que comparten
            nombres = [pl["nombre"] for _, pl in bach]
            prefijo = os.path.commonprefix(nombres)
            niveles = [n["nombre"] for n in base_pl["niveles"]]
            base_niv = [{"nombre": k, "cursos": interseccion_cursos(
                [next((n["cursos"] for n in pl["niveles"] if n["nombre"] == k), []) for _, pl in bach])} for k in niveles]
            base_niv = [n for n in base_niv if n["cursos"]]
            for r, pl in bach:
                propios = []
                for n in pl["niveles"]:
                    base = next((b["cursos"] for b in base_niv if b["nombre"] == n["nombre"]), [])
                    resto = restar_cursos(n["cursos"], base)
                    if resto:
                        propios.append({"nombre": n["nombre"], "cursos": resto})
                nombre = pl["nombre"][len(prefijo):].strip(" :,-") or pl["nombre"]
                opciones.append({"id": id_archivo(nombre), "nombre": nombre[0].upper() + nombre[1:], "grupo": "principal",
                                 "grado": pl["grado"], "niveles": propios, "optativos": pl.get("optativos", []),
                                 "fuente": pl.get("fuente"), "pdf": pl.get("pdf"), "pdfOficial": pl.get("pdfOficial")})
            defecto["principal"] = opciones[0]["id"]
        else:
            base_niv = base_pl["niveles"]
        fin = max((nivel_de(n["nombre"]) or 0 for n in base_niv), default=0)
        nombres_base = {n["nombre"] for n in base_niv}
        for r, pl in lic:
            # la licenciatura sigue despues del bachillerato: si reinicia en 'Nivel I', se renumera
            desplazar = fin if primero(pl) == 1 and fin else 0
            niveles = []
            for n in pl["niveles"]:
                nombre = n["nombre"]
                k = nivel_de(nombre)
                if desplazar and k:
                    nombre = re.sub(r"^Nivel\s+[IVXL]+\b", f"Nivel {a_romano(k + desplazar)}", nombre)
                if nombre in nombres_base:
                    nombre = f"Licenciatura · {nombre}"
                niveles.append({"nombre": nombre, "cursos": n["cursos"]})
            nombre = nombre_parte(pl["nombre"])
            opciones.append({"id": id_archivo(nombre), "nombre": nombre, "grupo": "continuacion", "grado": pl["grado"],
                             "niveles": niveles, "optativos": pl.get("optativos", []),
                             "fuente": pl.get("fuente"), "pdf": pl.get("pdf"), "pdfOficial": pl.get("pdfOficial")})
        grados = [g for g in dict.fromkeys([base_pl["grado"]] + [o["grado"] for o in opciones]) if g and g != "Otro"]
        grado = " y ".join(dict.fromkeys(x for g in grados for x in re.split(r"\s+y\s+", g)))
        plan = {**base_pl, "id": item, "grado": grado, "niveles": base_niv,
                "opcionesEnfasis": opciones, "enfasisPorDefecto": defecto}
        planes[item] = plan
        nuevos.append({**base_r, "id": item, "nombre": base_pl["nombre"], "grado": grado,
                       "opcionesEnfasis": [{"id": o["id"], "nombre": o["nombre"], "grupo": o["grupo"]} for o in opciones],
                       "enfasisPorDefecto": defecto})
    c["planes"] = nuevos


def main():
    ap = argparse.ArgumentParser(description="Planes de estudio de grado de la UNA")
    ap.add_argument("--salida", help="carpeta de salida (por defecto salida/planes/una)")
    ap.add_argument("--pdfs", help="guardar los PDF descargados en esta carpeta")
    ap.add_argument("--copias", help="guardar una copia de cada PDF oficial en esta carpeta (para publicarla)")
    args = ap.parse_args()
    carreras, planes, errores = scrape(args.pdfs, args.copias)
    guardar("una", "UNA", carreras, planes, errores, args.salida)


if __name__ == "__main__":
    main()
