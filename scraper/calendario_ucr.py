"""
Calendario de la UCR (lo usa calendario.py ucr). La UCR publica su calendario como PDF en el sitio de la ViVE,
en un post que no tiene direccion fija, y las modificaciones como PDF nuevos en el mismo post o en posts nuevos.

Vigia (todos los dias):
  Los posts de la ViVE van numerados (index.php/node/index/<n>). Se revisan los posts de calendario ya conocidos
  (por si agregan un PDF: una modificacion) y los siguientes al ultimo visto (posts nuevos; hay huecos, por eso
  se miran 20 de mas). Un post es de calendario si lleva la etiqueta 'calendario estudiantil' o si su contenido
  habla del Calendario Estudiantil Universitario o de la resolucion de un calendario conocido. Cada uno es:
    calendario     el calendario de un ano ('Calendario Estudiantil Universitario 2027')
    modificacion   una modificacion o adicion a un calendario (se asocia por el numero de resolucion)
    especial       otro calendario (lineamientos para algunas carreras): solo se menciona y se enlaza
  Lo nuevo (post o PDF) se anota para el aviso de Telegram. Los PDF se copian a datos/calendario/ucr-pdf/ y el
  despliegue los publica en data/calendario/ucr/, por si la UCR los quita.

Lector:
  Lee el PDF del calendario: cada actividad es la franja entre rayas o franjas de color que cruzan su columna,
  las columnas de fechas salen de los encabezados Inicio/Final y, arriba, los periodos (I Ciclo, II Ciclo...).
  El resultado pasa por una validacion estricta (validar): si no pasa, no se publican fechas de ese ano y la
  pagina muestra el PDF original y su ultima modificacion. Las modificaciones no se leen (son texto corrido):
  se enlazan y se aplican a mano en el editor (correcciones del calendario).

Validacion:
  forma      titulos, rangos, fechas dentro del ano, filas con ciclo;
  anclas     actividades de todos los anos (calendario_ucr_anclas.json) con su ciclo en su mes: atrapa columnas
             de ciclo cruzadas;
  ano previo cada actividad deberia moverse lo mismo que el resto de su periodo respecto del ano anterior. Las
             pocas que no (un error del PDF o una fila mal leida) no tumban la lectura: se avisan para revisarlas.
  Pruebas con los PDF reales: scraper/pruebas (python -m pytest pruebas).
"""

import hashlib
import json
import re
from datetime import date
from pathlib import Path

import requests
from bs4 import BeautifulSoup

BASE = "https://www.vive.ucr.ac.cr"
POST = BASE + "/index.php/node/index/{}"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; datos-universidades-cr)"}
# posts conocidos al empezar (el vigia sigue desde el mayor): 775 ViVE-233-2025 (especial), 776 calendario
# 2026, 804 y 818 modificaciones del 2026, 832 calendario 2027
SEMILLA = [775, 776, 804, 818, 832]
ADELANTE = 20
FECHA = re.compile(r"^(\d{2})[-/.]?(\d{2})[-/.]?(\d{4})$")
RESOLUCION = re.compile(r"ViVE[\s-]*(\d+)[\s-]+(\d{4})", re.I)


def resolucion(texto):
    m = RESOLUCION.search(texto or "")
    return f"ViVE-{int(m[1])}-{m[2]}" if m else ""


# ---------------------------------------------------------------- vigia

def leer_post(n):
    """None si no existe; si no, titulo, etiquetas, texto del contenido y enlaces a PDF"""
    r = requests.get(POST.format(n), headers=HEADERS, timeout=40)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    s = BeautifulSoup(r.text, "html.parser")
    h1 = s.find("h1")
    if not h1:
        return None
    titulo = h1.get_text(" ", strip=True)
    etiquetas = [a.get_text(" ", strip=True).lower() for a in s.find_all("a", href=True) if "/tag/index/" in a["href"]]
    # el contenido: lo que sigue al titulo (el menu de arriba dice 'Calendario Estudiantil' en todas las paginas)
    todo = s.get_text(" ", strip=True)
    i = todo.find(titulo, todo.find("Contáctenos") + 1 if "Contáctenos" in todo else 0)
    contenido = todo[i:].split("Enlaces - Universidad de Costa Rica")[0] if i >= 0 else ""
    pdfs = []
    for a in s.find_all("a", href=True):
        h = a["href"].strip()
        if h.lower().endswith(".pdf") and ("/uploads/document/" in h or "/gacetas/" in h):
            h = h.replace("http://www.vive.ucr.ac.cr", BASE)
            texto = a.get_text(" ", strip=True)
            previo = next((p for p in pdfs if p["url"] == h), None)
            if previo:
                # 'Descargar' y el nombre largo apuntan al mismo PDF: se queda el nombre largo
                if len(texto) > len(previo["texto"]) and texto.lower() != "descargar":
                    previo["texto"] = texto
            else:
                pdfs.append({"url": h, "texto": texto})
    return {"titulo": titulo, "etiquetas": etiquetas, "contenido": re.sub(r"\s+", " ", contenido)[:3000], "pdfs": pdfs}


def clasificar(post, resoluciones_conocidas):
    t = post["titulo"]
    inicio = post["contenido"][:400]
    res = resolucion(t)
    mencionadas = {resolucion(m[0]) for m in RESOLUCION.finditer(post["contenido"])}
    es_cal = "calendario estudiantil" in post["etiquetas"] or "calendario estudiantil" in post["contenido"].lower()
    # 'Modificación a la Resolución ViVE-235-2025': la resolucion del titulo es la del calendario que modifica
    relacionada = bool((mencionadas | {res}) & resoluciones_conocidas)
    if not (es_cal or relacionada):
        return None
    if re.search(r"modificaci|adici", t, re.I):
        de = res if res in resoluciones_conocidas else next(iter((mencionadas - {res}) & resoluciones_conocidas), res)
        return {"tipo": "modificacion", "de": de, "resolucion": res, "numero": numero_modificacion(t + " " + inicio)}
    m = re.search(r"Calendario Estudiantil Universitario(?: UCR)? (\d{4})", t + " " + inicio, re.I)
    if m:
        return {"tipo": "calendario", "anio": int(m[1]), "resolucion": res}
    return {"tipo": "especial", "resolucion": res}


def es_modificacion(texto):
    return bool(re.search(r"modificaci|adici", texto, re.I))


def numero_modificacion(texto):
    """'IV Modificación' -> 4; 'Adición I y Modificación III' -> 3 (para saber cual es la ultima)"""
    romanos = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8, "IX": 9, "X": 10}
    nums = [romanos.get(x.upper(), 0) for x in re.findall(r"\b([IVX]{1,4})\s+modificaci|modificaci[oó]n\s+([IVX]{1,4})\b", texto, re.I) for x in x if x]
    return max(nums, default=1)


def copiar_pdf(url, carpeta):
    """Copia el PDF (una vez: cada archivo de la UCR tiene nombre unico). Devuelve el nombre o '' si falla."""
    nombre = url.rsplit("/", 1)[1]
    if "/gacetas/" in url:  # las Gacetas pesan mucho y viven en el sitio del Consejo: solo se enlazan
        return ""
    ruta = carpeta / nombre
    if ruta.exists():
        return nombre
    try:
        r = requests.get(url.replace("http://", "https://"), headers=HEADERS, timeout=90)
        r.raise_for_status()
        if not r.content.startswith(b"%PDF"):
            return ""
        carpeta.mkdir(parents=True, exist_ok=True)
        ruta.write_bytes(r.content)
        return nombre
    except requests.RequestException:
        return ""


def vigia(almacen: Path):
    """Revisa los posts y devuelve (estado, novedades). El estado se guarda en almacen/ucr-vigia.json."""
    ruta = almacen / "ucr-vigia.json"
    primera = not ruta.exists()  # la primera corrida carga lo que ya existe: no avisa de todo eso
    estado = json.loads(ruta.read_text(encoding="utf-8")) if not primera else {"ultimo": max(SEMILLA), "posts": {}}
    carpeta = almacen / "ucr-pdf"
    hoy = date.today().isoformat()
    conocidos = {int(k) for k in estado["posts"]} | set(SEMILLA)
    revisar = sorted(conocidos | set(range(estado["ultimo"] + 1, estado["ultimo"] + 1 + ADELANTE)))
    novedades = []
    leidos, quitados = {}, set()
    for n in revisar:
        try:
            post = leer_post(n)
        except requests.RequestException as ex:
            print(f"  post {n}: no se pudo leer ({ex}); queda como estaba")
            continue
        if post is None:
            quitados.add(n)
            continue
        estado["ultimo"] = max(estado["ultimo"], n)
        leidos[n] = post
    # un post de calendario que la UCR quito: sale de la pagina, pero su registro y sus copias quedan
    for n in quitados:
        p = estado["posts"].get(str(n))
        if p and p.get("presente", True):
            p["presente"] = False
            novedades.append({"tipo": "quitado", "post": n, "titulo": p["titulo"], "url": POST.format(n), "pdfs": []})
    # primero los calendarios: asi una modificacion de esta misma corrida se asocia a su calendario
    resoluciones = {p["resolucion"] for p in estado["posts"].values() if p.get("tipo") == "calendario"}
    orden = sorted(leidos.items(), key=lambda x: 0 if re.search(r"calendario estudiantil universitario", x[1]["titulo"] + x[1]["contenido"][:400], re.I) else 1)
    for n, post in orden:
        clase = clasificar(post, resoluciones)
        if not clase:
            continue
        if clase["tipo"] == "calendario":
            resoluciones.add(clase["resolucion"])
        anterior = estado["posts"].get(str(n))
        previos = {p["url"]: p for p in (anterior or {}).get("pdfs", [])}
        for p in post["pdfs"]:
            p["copia"] = copiar_pdf(p["url"], carpeta)
            p["visto"] = previos.get(p["url"], {}).get("visto", hoy)
        nuevos = [p for p in post["pdfs"] if p["url"] not in previos]
        if not primera and anterior is None:
            novedades.append({"tipo": clase["tipo"], "post": n, "titulo": post["titulo"], "url": POST.format(n),
                              "pdfs": [p["texto"] or "PDF" for p in post["pdfs"]], "anio": clase.get("anio")})
        elif not primera and nuevos:
            novedades.append({"tipo": "pdf", "post": n, "titulo": post["titulo"], "url": POST.format(n),
                              "pdfs": [p["texto"] or "PDF" for p in nuevos], "anio": clase.get("anio")})
        # los PDF que la UCR quito del post salen de la pagina; sus copias quedan en ucr-pdf/ y aqui en 'retirados'
        retirados = (anterior or {}).get("retirados", []) + [p for u, p in previos.items() if u not in {q["url"] for q in post["pdfs"]}]
        estado["posts"][str(n)] = {**clase, "titulo": post["titulo"], "pdfs": post["pdfs"], "retirados": retirados,
                                   "presente": True, "visto": (anterior or {}).get("visto", hoy)}
    almacen.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(estado, ensure_ascii=False, indent=1), encoding="utf-8")
    return estado, novedades


def documentos(estado):
    """Por ano: el post del calendario, su PDF y las modificaciones (de su post y de posts aparte), y los
    calendarios especiales"""
    anios, especiales = {}, []
    # solo lo que la UCR publica hoy (presente); lo que quito queda en el estado, no en la pagina
    posts = {int(k): v for k, v in estado["posts"].items() if v.get("presente", True)}
    for n, p in sorted(posts.items()):
        if p["tipo"] != "calendario":
            continue
        principal = next((d for d in p["pdfs"] if re.search(r"calendario", d["texto"], re.I) and not es_modificacion(d["texto"])), None) \
            or next((d for d in p["pdfs"] if not es_modificacion(d["texto"]) and not re.search(r"resoluci", d["texto"], re.I)), None)
        mods = [{"titulo": d["texto"], "oficial": d["url"], "copia": d.get("copia", ""), "orden": (numero_modificacion(d["texto"]), n, i)}
                for i, d in enumerate(p["pdfs"]) if es_modificacion(d["texto"])]
        # el post del calendario tambien enlaza las modificaciones publicadas en La Gaceta (no son PDF del sitio)
        anios[p["anio"]] = {"anio": p["anio"], "url": POST.format(n), "resolucion": p["resolucion"],
                            "pdf": principal and principal.get("copia", ""), "pdfOficial": principal and principal["url"], "modificaciones": mods}
    por_res = {v["resolucion"]: v for v in anios.values()}
    for n, p in sorted(posts.items()):
        if p["tipo"] == "modificacion" and p.get("de") in por_res:
            doc = next((d for d in p["pdfs"] if "/uploads/document/" in d["url"] and "gaceta" not in d["texto"].lower()), None) \
                or (p["pdfs"][0] if p["pdfs"] else None)
            if doc:
                por_res[p["de"]]["modificaciones"].append(
                    {"titulo": p["titulo"], "oficial": doc["url"], "copia": doc.get("copia", ""), "orden": (p.get("numero") or numero_modificacion(p["titulo"]), n, 0), "post": POST.format(n)})
        elif p["tipo"] == "especial":
            doc = next((d for d in p["pdfs"] if "/uploads/document/" in d["url"]), None)
            especiales.append({"titulo": p["titulo"], "resumen": p.get("resumen", ""), "url": POST.format(n),
                               "pdf": doc and doc.get("copia", ""), "pdfOficial": doc and doc["url"]})
    for a in anios.values():
        # la misma modificacion puede estar en el post del calendario y en su propio post: una vez
        vistas, unicas = set(), []
        for m in sorted(a["modificaciones"], key=lambda m: m["orden"]):
            if m["oficial"] in vistas:
                continue
            vistas.add(m["oficial"])
            unicas.append(m)
        a["modificaciones"] = [{k: v for k, v in m.items() if k != "orden"} for m in unicas]
    return sorted(anios.values(), key=lambda a: a["anio"]), especiales


# ---------------------------------------------------------------- lector

def _rayas(page):
    segs = []
    for dr in page.get_drawings():
        for it in dr["items"]:
            if it[0] == "l" and abs(it[1].y - it[2].y) < 1:
                segs.append((it[1].y, min(it[1].x, it[2].x), max(it[1].x, it[2].x)))
            elif it[0] == "re" and it[1].height < 2.5:
                segs.append((it[1].y0, it[1].x0, it[1].x1))
            elif it[0] == "re" and it[1].height < 250:
                segs.append((it[1].y0, it[1].x0, it[1].x1))
                segs.append((it[1].y1, it[1].x0, it[1].x1))
    unidos = []
    for y, x0, x1 in sorted(segs, key=lambda s: (round(s[0]), s[1])):
        if unidos and abs(unidos[-1][0] - y) < 1.5 and x0 <= unidos[-1][2] + 3:
            unidos[-1] = (unidos[-1][0], unidos[-1][1], max(unidos[-1][2], x1))
        else:
            unidos.append((y, x0, x1))
    return unidos


def _periodo(t):
    t = re.sub(r"\bl(I+)\b", r"I\1", t)
    t = re.sub(r"\s+lectivo\b|\s+\d{4}$|^\d{4}\s+", "", t, flags=re.I).strip()
    return " ".join(w.capitalize() if w.lower() in ("ciclo", "cuatrimestre") else w for w in t.split())


TITULOS_COL = ("actividades", "actividad", "fecha", "fechas")


def _etiquetas(ws):
    """Agrupa palabras de encabezado: seguidas en el mismo renglon, o una debajo de otra ('Tercer / Cuatrimestre')"""
    etiquetas = []
    for w in sorted(ws, key=lambda w: (round(w[1] / 6), w[0])):
        for e in etiquetas:
            if (abs(w[1] - e["y0"]) < 4 and 0 <= w[0] - e["x1"] < 12) or \
               (0 <= w[1] - e["y1"] < 9 and min(w[2], e["x1"]) - max(w[0], e["x0"]) > -4):
                e["x0"], e["x1"], e["y1"] = min(e["x0"], w[0]), max(e["x1"], w[2]), max(e["y1"], w[3])
                e["t"] += " " + w[4]
                break
        else:
            etiquetas.append({"x0": w[0], "x1": w[2], "y0": w[1], "y1": w[3], "t": w[4]})
    return etiquetas


def _niveles(etiquetas):
    """Etiquetas agrupadas por renglon del encabezado, de arriba hacia abajo (los anos sueltos no cuentan)"""
    niveles = []
    for e in sorted([e for e in etiquetas if not re.fullmatch(r"\d{4}", e["t"].strip())], key=lambda e: e["y0"]):
        if niveles and abs(niveles[-1][0]["y0"] - e["y0"]) < 5:
            niveles[-1].append(e)
        else:
            niveles.append([e])
    return niveles


def _nombre(x, niveles):
    """Nombre de la columna en x: la etiqueta mas cercana de cada nivel ('I Ciclo · Primera cuota')"""
    partes = []
    for nivel in niveles:
        e = min(nivel, key=lambda e: abs((e["x0"] + e["x1"]) / 2 - x))
        if abs((e["x0"] + e["x1"]) / 2 - x) <= max(90, (e["x1"] - e["x0"]) / 2 + 40):  # no una de otra tabla al lado
            t = e["t"].lower().strip(" :")
            partes.append("" if t in TITULOS_COL else _periodo(e["t"]))
    partes = [p for p in partes if p]
    # 'Tercer' y 'Cuatrimestre' en dos renglones: 'Tercer Cuatrimestre'
    ordinal = next((p for p in partes if p.lower() in ("primer", "segundo", "tercer", "i", "ii", "iii")), None)
    tipo = next((p for p in partes if p.lower() in ("cuatrimestre", "ciclo", "semestre")), None)
    if ordinal and tipo:
        partes = [f"{ordinal} {tipo}"] + [p for p in partes if p not in (ordinal, tipo)]
    elif ordinal and ordinal in ("I", "II", "III"):
        partes = [f"{ordinal} Ciclo"] + [p for p in partes if p != ordinal]  # en la UCR, 'I' solo es el I Ciclo
    return " · ".join(partes)


def _columnas(ws, x_fechas=None):
    """Columnas de fechas: [(x_centro, rol, periodo)]. Rol 'inicio'/'fin' (encabezado con Inicio y Final) o
    'rango' (encabezado solo con los periodos; cada celda trae 'del 09-03-2026 al 09-07-2026').
    x_fechas: donde empiezan las fechas; lo de la izquierda es la actividad, no un periodo."""
    en_fechas = [w for w in ws if x_fechas is None or w[0] >= x_fechas - 10]
    cols = [((w[0] + w[2]) / 2, "inicio" if w[4].lower().startswith("inicio") else "fin", w[3])
            for w in en_fechas if w[4].lower() in ("inicio", "final", "fin")]
    if cols:
        y_cab = min(c[2] for c in cols)
        niveles = _niveles(_etiquetas([w for w in en_fechas if w[3] <= y_cab - 2 and w[4].lower() not in TITULOS_COL]))
        return [(x, rol, _nombre(x, niveles)) for x, rol, _ in sorted(cols)]
    # sin Inicio/Final ('Actividad | I ciclo 2026 | II ciclo 2026', 'Motivo | Fecha'): las columnas son las
    # etiquetas del renglon mas bajo del encabezado; los de arriba les dan el nombre ('I Ciclo · Primera cuota')
    etiquetas = _etiquetas(en_fechas)
    if x_fechas is None:
        etiquetas = sorted(etiquetas, key=lambda e: e["x0"])[1:]  # la primera es la actividad
    niveles = _niveles(etiquetas)
    if not niveles:
        return []
    abajo = niveles[-1]
    return [((e["x0"] + e["x1"]) / 2, "rango", _nombre((e["x0"] + e["x1"]) / 2, niveles)) for e in sorted(abajo, key=lambda e: e["x0"])]


def _franjas(segs, x0, y0, x1, y1):
    """Limites de fila de una tabla: rayas (o bordes de franjas de color) que la cruzan casi entera. El 2026
    dibuja ademas una franja por renglon solo sobre la actividad: esas no la parten."""
    # (y sobre esta tabla: en el 2027 hay dos tablas lado a lado y las franjas de una no parten a la otra)
    ancho = x1 - x0
    ys = sorted({y0, y1, *[y for y, a, b in segs if y0 - 1 <= y <= y1 + 1 and a <= x0 + ancho * 0.15 and b >= x1 - ancho * 0.15]})
    return [(a, b) for a, b in zip(ys, ys[1:]) if b - a >= 4]


def leer_pdf(ruta, anio=None, traza=None):
    """Filas: {titulo, periodo, seccion, desde, hasta, pagina}. Con 'anio', las fechas fuera de anio +-1 se
    descartan (el PDF de 2026 trae un '30-01-2206')."""
    import pymupdf

    d = pymupdf.open(ruta)
    filas = []
    previa = None  # (bbox, columnas) de la ultima tabla: una tabla que sigue en la pagina siguiente no repite encabezado
    titulo_tabla = ""  # el texto de arriba de la tabla ('Calendario de emision y cobro de aranceles...'); sigue si no hay otro
    for pn, page in enumerate(d):
        segs = _rayas(page)
        todas = [w for w in page.get_text("words") if w[4].strip()]
        tablas_pag = page.find_tables().tables
        cajas = [t.bbox for t in tablas_pag]
        for t in tablas_pag:
            x0, y0, x1, y1 = t.bbox
            # el encabezado a veces queda un poco arriba del borde que detecta find_tables: se mira 14 px mas arriba
            enc = [w for w in todas if x0 - 2 <= w[0] and w[2] <= x1 + 2 and y0 - 14 <= w[1] and w[3] <= y1 + 2]
            if not enc:
                continue
            bandas = _franjas(segs, x0, y0, x1, y1)
            # la ultima fila a veces sobresale unos puntos del borde (2027, pagina 29: 'Inicio de lecciones' de
            # Medicina): si la ultima franja quedo sin palabras, se suman las que empiezan en ella
            if bandas and bandas[-1][1] == y1:
                a = bandas[-1][0]
                if not [w for w in enc if a - 1 <= (w[1] + w[3]) / 2 <= y1 + 1]:
                    enc += [w for w in todas if x0 - 2 <= w[0] and w[2] <= x1 + 2 and a - 1 <= w[1] < y1 < w[3] <= y1 + 14]
            # las ultimas filas, en blanco y sin raya abajo, a veces quedan fuera del borde que detecta find_tables
            # (2027, pagina 9: 'Citas de matricula de inclusion WEB'; 2026, pagina 46: 'Retiro...' y 'Fin de la PDG'):
            # los bloques de texto pegados debajo, con fechas en las columnas de fechas, son filas mas
            otra = lambda w: any(c != t.bbox and c[0] - 2 <= w[0] and w[2] <= c[2] + 2 and c[1] - 2 <= w[1] <= c[3] + 2 for c in cajas)
            debajo = sorted([w for w in todas if x0 - 2 <= w[0] and w[2] <= x1 + 15 and y1 < w[1] < y1 + 250 and not otra(w)], key=lambda w: w[1])
            bloques = []  # renglones seguidos (menos de 12 puntos entre uno y otro)
            for w in debajo:
                if bloques and w[1] - bloques[-1]["y1"] <= 12:
                    bloques[-1]["y1"] = max(bloques[-1]["y1"], w[3])
                    bloques[-1]["ws"].append(w)
                elif w[1] - (bloques[-1]["y1"] if bloques else y1) > 30:
                    break
                else:
                    bloques.append({"y0": w[1], "y1": w[3], "ws": [w]})
            corte = x0 + (x1 - x0) * 0.3
            filas_extra = []
            for b in bloques:
                # una nota al pie ('*El periodo de recepcion...') empieza un poco a la izquierda de la tabla: no es fila
                primera = min([w for w in todas if x0 - 25 <= w[0] < corte and b["y0"] - 1 <= w[1] <= b["y0"] + 4], key=lambda w: w[0], default=None)
                # y sin actividad a la izquierda es una fila que sigue en la pagina siguiente (alli tiene su titulo)
                if not any(FECHA.match(w[4]) and w[0] > corte for w in b["ws"]) or not any(w[0] < corte for w in b["ws"])                         or (primera and primera[4].startswith("*")):
                    break
                filas_extra.append(b)
            extra = set()
            if filas_extra:
                y_fin = filas_extra[-1]["y1"] + 1
                limites = {y1, y_fin} | {(a["y1"] + b["y0"]) / 2 for a, b in zip(filas_extra, filas_extra[1:])}
                limites |= {y for par in _franjas(segs, x0, y1, x1, y_fin) for y in par}  # rayas o franjas de color
                limites = sorted(limites)
                extra = {(a, b) for a, b in zip(limites, limites[1:]) if b - a >= 4}
                bandas += sorted(extra)
                enc += [w for b in filas_extra for w in b["ws"]]
                y1 = y_fin
            # titulo de la tabla: hasta dos renglones justo arriba (sin la leyenda de abreviaturas 'U.A. = ...', ni
            # restos de la tabla anterior con fechas u horas, ni la numeracion '8.1.')
            arriba = [w for w in todas if x0 - 30 <= w[0] and w[2] <= x1 + 30 and y0 - 70 <= w[1] < y0 - 14 and w[1] > 80]
            renglones_arriba = {}
            for w in arriba:
                renglones_arriba.setdefault(round(w[1] / 5), []).append(w)
            elegidos, y_prev = [], y0 - 14
            for k in sorted(renglones_arriba, reverse=True):
                ws_r = sorted(renglones_arriba[k], key=lambda w: w[0])
                texto_r = " ".join(w[4] for w in ws_r)
                if "=" in texto_r or any(FECHA.match(w[4]) for w in ws_r) or re.search(r"\b[ap]\.\s?m\.", texto_r) or y_prev - ws_r[0][3] > 18:
                    break
                # una nota no es titulo: sigue de otra (empieza en minuscula), es una leyenda ('S.R.S.R.: ...') o un '* ...'
                if texto_r[:1].islower() or texto_r.startswith("*") or re.match(r"^[A-Z][A-Za-z.]*\.:", texto_r):
                    break
                elegidos.insert(0, texto_r)
                y_prev = ws_r[0][1]
                if len(elegidos) == 2:
                    break
            texto_arriba = re.sub(r"^\d+(\.\d+)*\.?\s*", "", " ".join(elegidos)).strip()
            if 8 <= len(texto_arriba) <= 160:
                titulo_tabla = texto_arriba
            en = lambda ya, yb: [w for w in enc if ya - 1 <= (w[1] + w[3]) / 2 <= yb + 1]
            # encabezado: el renglon con Inicio/Final (y lo de arriba); si no, la primera fila si no tiene fechas
            renglones = {}
            for w in enc:
                renglones.setdefault(round(w[1] / 4), []).append(w)
            y_cab = None
            for k in sorted(renglones):
                ws_r = renglones[k]
                if sum(w[4].lower() in ("inicio", "final", "fin") for w in ws_r) >= 2 and not any(FECHA.match(w[4]) for w in ws_r):
                    y_cab = max(w[3] for w in ws_r)
                    break
            if y_cab is None:
                # el renglon que empieza con 'Actividad'/'Motivo'... (en los primeros), sin fechas
                for k in sorted(renglones)[:3]:
                    ws_r = sorted(renglones[k], key=lambda w: w[0])
                    if ws_r[0][0] < x0 + (x1 - x0) * 0.45 and ws_r[0][4].lower().strip(":") in TITULOS_COL + ("motivo", "actividad", "evento")                             and not any(FECHA.match(w[4]) for w in ws_r):
                        y_cab = max(w[3] for w in ws_r)
                        break
            if y_cab is None and bandas:
                primera = en(*bandas[0])
                if primera and not any(FECHA.match(w[4]) for w in primera):
                    y_cab = max(w[3] for w in primera)
            # donde empiezan las fechas: en cada fila, la primera fecha; el primer cuartil de eso (una fecha dentro
            # del texto de una actividad no mueve el borde; la mediana caia en las celdas centradas de las tablas
            # con pocas filas, como Residencias 2027). Lo de la izquierda es la actividad
            primeras = sorted(min(w[0] for w in f) for f in
                              ([w for w in en(a, b) if FECHA.match(w[4])] for a, b in bandas if (a, b) not in extra) if f)
            x_datos = primeras[len(primeras) // 4] - 15 if primeras else None
            cabecera = [w for w in enc if w[3] <= y_cab + 1] if y_cab else []
            cols = _columnas(cabecera, x_datos) if y_cab else []
            # lo de la izquierda del encabezado que no es 'Actividad' es una seccion ('MODALIDAD SEMESTRAL...')
            seccion_cab = " ".join(w[4] for w in sorted([w for w in cabecera if x_datos and w[2] <= x_datos and w[1] >= y0 - 2
                                                         and w[4].lower() not in TITULOS_COL], key=lambda w: (round(w[1] / 4), w[0])))
            if not cols and previa and abs(previa[0][0] - x0) < 15 and abs(previa[0][2] - x1) < 15:
                cols = previa[1]  # continuacion de la tabla anterior
            if not cols:
                continue
            previa = ((x0, y0, x1, y1), cols)
            if traza == pn + 1:
                print("tabla", [int(v) for v in t.bbox], "y_cab", y_cab, "bandas", [(int(a), int(b)) for a, b in bandas][:8])
                print("  columnas", [(int(c[0]), c[1], c[2]) for c in cols])
            x_fechas = min(c[0] for c in cols) - 40
            if x_datos:
                x_fechas = min(x_fechas, x_datos)
            seccion = re.sub(r"\s+", " ", seccion_cab).strip()
            for ya, yb in bandas:
                if y_cab and yb <= y_cab + 2:
                    continue
                ws = [w for w in en(ya, yb) if not y_cab or w[1] > y_cab]
                if not ws:
                    continue
                texto = " ".join(w[4] for w in sorted([w for w in ws if w[2] <= x_fechas + 15], key=lambda w: (round(w[1] / 4), w[0])))
                # 'SEMANA UNIVERSITARIA del': el 'del' es de la celda 'del 20-04-2026 al 26-04-2026'
                texto = re.sub(r"\s+(?:del|al)$", "", re.sub(r"\s+", " ", texto).strip())
                fechas = []
                for w in ws:
                    m = FECHA.match(w[4])
                    if m and w[0] >= x_fechas - 15:
                        if anio and not (anio - 1 <= int(m[3]) <= anio + 1):
                            continue
                        cx = (w[0] + w[2]) / 2
                        _, rol, periodo = min(cols, key=lambda c: abs(c[0] - cx))
                        fechas.append((periodo, rol, f"{m[3]}-{m[2]}-{m[1]}"))
                if not fechas:
                    if texto and len(texto) < 110:
                        seccion = texto
                    continue
                por_periodo = {}
                for periodo, rol, f in fechas:
                    por_periodo.setdefault(periodo, {}).setdefault(rol, []).append(f)
                for periodo, roles in por_periodo.items():
                    todas_f = sorted(sum(roles.values(), []))
                    desde = min(roles.get("inicio", todas_f))
                    hasta = max(roles.get("fin", todas_f))
                    filas.append({"pagina": pn + 1, "titulo": texto, "periodo": periodo, "seccion": seccion, "tabla": titulo_tabla,
                                  "desde": min(desde, hasta), "hasta": max(desde, hasta)})
    return filas


SIGLAS = {"UCR", "ORI", "OBAS", "SAE", "WEB", "IT", "ITP", "RM", "SEP", "ViVE", "VIVE", "TR-1", "TR-2", "DAR", "CASED", "VAS", "OAF",
          "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "PDF", "SINPE", "UA", "SR"}


def titulo_ucr(texto):
    """'RENUNCIA DE MATERIAS (Trámite en la O.R.I.)' -> 'Renuncia de materias (Trámite en la O.R.I.)': el 2026 viene
    casi todo en mayusculas (con direcciones en minuscula); las siglas se respetan"""
    letras = [c for c in texto.split("(")[0] or texto if c.isalpha()]  # lo de los parentesis ya suele venir bien
    if not letras:
        return texto
    if sum(c.isupper() for c in letras) / len(letras) < 0.7:
        # 'REGISTRO O ACTUALIZACIÓN DE CUENTA BANCARIA. Rige a partir...': solo el tramo inicial en mayusculas
        palabras = texto.split()
        n = 0
        while n < len(palabras) and palabras[n].upper() == palabras[n] and any(c.isalpha() for c in palabras[n]):
            n += 1
        if n < 2:
            return texto
        return titulo_ucr(" ".join(palabras[:n])) + (" " + " ".join(palabras[n:]) if n < len(palabras) else "")
    salida = []
    for w in texto.split():
        limpio = w.strip("()[],.:;*“”\"'")
        if "." in limpio.strip(".") or any(ch.isdigit() for ch in w) or limpio in SIGLAS or "://" in w or "@" in w:
            salida.append(w)
        else:
            salida.append(w.lower())
    t = " ".join(salida)
    i = next((k for k, c in enumerate(t) if c.isalpha()), 0)
    return t[:i] + t[i:i + 1].upper() + t[i + 1:]


CONECTORES = {"de", "del", "y", "la", "el", "los", "las", "para", "por", "a", "al", "en", "con", "o", "que"}
ANCLAS = Path(__file__).resolve().parent / "calendario_ucr_anclas.json"


def _normal(texto):
    import unicodedata
    t = "".join(c for c in unicodedata.normalize("NFD", texto or "") if unicodedata.category(c) != "Mn").lower()
    return re.sub(r"\s+", " ", t).strip()


def _mes(fecha, anio):
    """Mes de la fecha contado desde el ano del calendario: enero = 1, diciembre del ano anterior = 0,
    enero del siguiente = 13"""
    return (int(fecha[:4]) - anio) * 12 + int(fecha[5:7])


def revisar_anclas(filas, anio, anclas=None):
    """Actividades que la UCR publica todos los anos en el mismo mes (anclas.json). Cada ancla tiene que
    aparecer con su periodo y, la mayoria de sus filas, en su ventana de meses +-1. Devuelve los motivos de
    falla (vacio si pasa). Atrapa columnas de ciclo cruzadas: el I Ciclo con fechas de agosto."""
    cfg = anclas or json.loads(ANCLAS.read_text(encoding="utf-8"))
    tolerancia = cfg.get("tolerancia", 0.25)
    faltan, fuera = [], []
    for a in cfg["anclas"]:
        patron = re.compile(a["titulo"])
        lista = [f for f in filas if patron.search(_normal(f["titulo"])) and (a.get("periodo") is None or f["periodo"] == a["periodo"])]
        if not lista:
            faltan.append(a["nombre"])
            continue
        m0, m1 = a["meses"]
        afuera = [f for f in lista if not (m0 - 1 <= _mes(f["desde"], anio) <= m1 + 1)]
        if len(afuera) / len(lista) > tolerancia:
            fuera.append(f"{a['nombre']} ({len(afuera)} de {len(lista)} fuera de su mes)")
    motivos = []
    if len(faltan) > cfg.get("faltantes", 1):
        motivos.append(f"no aparecen {len(faltan)} actividades de siempre: {', '.join(faltan)}")
    if fuera:
        motivos.append("fechas fuera de su mes: " + "; ".join(fuera))
    return motivos


def _clave_actividad(titulo):
    """'MATRÍCULA ORDINARIA (La U.A. ...' y 'Matricula ordinaria(La U.A. ...' son la misma actividad"""
    return re.sub(r"[^a-z0-9]", "", _normal(titulo))


def comparar_anterior(filas, anio, anteriores, anio_anterior, max_dias=45, max_pct=10, minimo=30):
    """Compara con el calendario del ano anterior: cada actividad que esta en los dos (mismo titulo y periodo,
    las mismas veces) deberia moverse lo mismo que el resto de su periodo. Un periodo entero puede correrse (en
    2027 los cuatrimestres empiezan 4 meses despues que en 2026): se mide contra la mediana del corrimiento de
    cada periodo. Devuelve (motivos, comparadas, movidas: [(periodo, titulo, desde, desde del ano anterior)])."""
    def por_clave(lista, a):
        salida = {}
        for f in lista:
            if f.get("titulo") and f.get("periodo"):
                dia = (date.fromisoformat(f["desde"]) - date(a, 1, 1)).days
                salida.setdefault((_clave_actividad(f["titulo"]), f["periodo"]), []).append((dia, f["desde"], f["titulo"]))
        return salida
    ahora, antes = por_clave(filas, anio), por_clave(anteriores, anio_anterior)
    pares = {}  # periodo -> [(corrimiento, fila de ahora, fila de antes)]
    for k, dias in ahora.items():
        previos = antes.get(k)
        if not previos or len(previos) != len(dias):
            continue  # una actividad que se repite distinto numero de veces no se puede emparejar
        for d, p in zip(sorted(dias), sorted(previos)):
            pares.setdefault(k[1], []).append((d[0] - p[0], d, p))
    comparadas, movidas = 0, []
    for periodo, lista in pares.items():
        corrimientos = sorted(x[0] for x in lista)
        mediana = corrimientos[len(corrimientos) // 2]
        comparadas += len(lista)
        movidas += [(periodo, d[2], d[1], p[1]) for c, d, p in lista if abs(c - mediana) > max_dias]
    if comparadas < minimo:
        return [], comparadas, movidas  # muy pocas en comun: no dice nada
    pct = round(100 * len(movidas) / comparadas, 1)
    motivos = [f"{pct} % de las fechas se movio mas de {max_dias} dias respecto de {anio_anterior} (columnas cruzadas?)"] if pct > max_pct else []
    return motivos, comparadas, movidas


def validar(filas, anio, anteriores=None, anio_anterior=None):
    """Validacion estricta: solo se publican fechas si el PDF se leyo bien. Revisa la forma (titulos, rangos,
    ciclos), las actividades ancla y, si se da el calendario del ano anterior (filas con titulo, periodo y
    desde), que las fechas no se hayan movido de mas. Devuelve (ok, motivos)."""
    motivos = []
    n = len(filas)
    if n < 150:
        return False, [f"solo {n} fechas leidas"]
    def dias(f):
        return (date.fromisoformat(f["hasta"]) - date.fromisoformat(f["desde"])).days
    pct = lambda k: round(100 * k / n, 1)
    sin_titulo = sum(1 for f in filas if not f["titulo"])
    cortados = sum(1 for f in filas if f["titulo"] and f["titulo"].split()[-1].lower().strip(".,") in CONECTORES)
    largos = sum(1 for f in filas if dias(f) > 120)
    fuera = sum(1 for f in filas if not (anio - 1 <= int(f["desde"][:4]) <= anio + 1))
    con_periodo = sum(1 for f in filas if f["periodo"])
    if pct(sin_titulo) > 2:
        motivos.append(f"{pct(sin_titulo)} % sin titulo")
    if pct(cortados) > 3:
        motivos.append(f"{pct(cortados)} % con el titulo cortado")
    if pct(largos) > 5:
        motivos.append(f"{pct(largos)} % con rangos de mas de 4 meses (columnas mezcladas)")
    if pct(fuera) > 10:
        motivos.append(f"{pct(fuera)} % fuera del ano {anio}")
    if pct(con_periodo) < 40:
        motivos.append(f"solo {pct(con_periodo)} % con ciclo")
    motivos += revisar_anclas(filas, anio)
    if anteriores:
        motivos += comparar_anterior(filas, anio, anteriores, anio_anterior or anio - 1)[0]
    return not motivos, motivos


def huella(ruta):
    return hashlib.sha1(Path(ruta).read_bytes()).hexdigest()[:12]
