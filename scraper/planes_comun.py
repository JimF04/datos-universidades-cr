"""
Partes comunes de los scrapers de planes de estudio (planes_tec.py, planes_ucr.py, planes_una.py).

Los planes casi no cambian: se scrapean una vez al mes y se guardan en el repositorio, en
salida/planes/<u>/ (a diferencia de los horarios, que se generan en cada despliegue):
    index.json          carreras de la universidad, cada una con sus planes (el mas reciente primero)
    <id de plan>.json   cursos del plan por nivel, con requisitos y correquisitos del plan

Si algo falla, no se pierde lo anterior:
  - si no se pudo leer la lista de carreras, el index y los planes quedan como estaban y el scraper
    termina con error (asi el workflow lo reintenta);
  - si la lista de carreras viene con menos del 70 % de las que habia, se toma como un error de lectura
    (la pagina cambio de formato) y tampoco se toca nada;
  - si fallo un plan, se conserva su archivo anterior (si existia);
  - si un plan viene con menos de la mitad de los cursos que tenia, se toma como sospechoso y se
    conserva el anterior.
El historial de git del repositorio es el respaldo de todas las versiones de cada plan.
Al final se reporta que planes son nuevos, cuales cambiaron y cuales fallaron.

Esquema de un plan:
    {"id", "universidad", "carrera", "nombre", "grado", "enfasis",
     "niveles": [{"nombre": "I Ciclo", "cursos": [Curso]}],
     "optativos": [{"nombre": "Optativos del enfasis ...", "cursos": [Curso]}]}
    Curso: {"sigla", "nombre", "creditos",
            "requisitos": [["MA0291", "MA0150"], ["CI0110"]],   # Y de O: (MA0291 o MA0150) y CI0110
            "correquisitos": ["CE1101"],
            "tipo": "obligatorio" | "optativo" | "electivo" | "general" | "repertorio",
            "espacio": true}   # solo en espacios sin curso fijo (Optativo I, Electiva II, Estudios generales)
"""

import hashlib
import json
import os
import re
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

from reporte import anotar

RAIZ = Path(os.environ.get("PLANES_DIR") or Path(__file__).resolve().parent.parent / "salida" / "planes")
# correcciones manuales (las genera el editor de planes): una por plan, en <u>/<id de plan>.json
CORRECCIONES = Path(__file__).resolve().parent / "correcciones"
# lista de carreras sospechosa: tenia al menos MINIMO_CARRERAS y ahora trae menos de esta fraccion
FRACCION_CARRERAS = 0.7
MINIMO_CARRERAS = 10
# plan sospechoso: tenia al menos MINIMO_CURSOS cursos y ahora trae menos de esta fraccion
FRACCION_CURSOS = 0.5
MINIMO_CURSOS = 10
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; datos-universidades-cr)"}


def sin_tildes(t):
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")


def sigla(t):
    """'MA-0291' -> 'MA0291' (como en las guias de horarios)."""
    return re.sub(r"[\s\-]", "", t or "").upper()


def id_archivo(t):
    """Id de plan apto para nombre de archivo."""
    return re.sub(r"[^\w\-]+", "-", sin_tildes(str(t))).strip("-").lower()


def tipo_curso(nombre, codigo=""):
    """Clasifica un curso del plan por su nombre (y codigo). Devuelve (tipo, es_espacio)."""
    n = sin_tildes(f"{codigo} {nombre}").lower()
    if re.search(r"\belectiv", n):
        return "electivo", True
    if re.search(r"\boptativ|\bopt\b|\bopt-", n):
        return "optativo", True
    if re.search(r"estudios? generales?|\best gen\b|curso integrado de humanidades|\bcurso de arte\b|"
                 r"centros de formacion humanistica|actividad (cultural|deportiva)|\beg-|\bef-", n):
        return "general", True
    if re.search(r"\brepertorio\b|\brp-", n):
        return "repertorio", True
    return "obligatorio", False


def curso(codigo, nombre, creditos=0, requisitos=None, correquisitos=None, tipo=None):
    t, espacio = tipo_curso(nombre, codigo)
    c = {"sigla": sigla(codigo), "nombre": re.sub(r"\s+", " ", nombre).strip(), "creditos": creditos,
         "requisitos": requisitos or [], "correquisitos": correquisitos or [], "tipo": tipo or t}
    if espacio and not tipo:
        c["espacio"] = True
    return c


def grado_de(texto):
    """'MALLA ... DE BACHILLERATO Y LICENCIATURA EN ...' -> 'Bachillerato y Licenciatura'."""
    t = sin_tildes(texto).upper()
    grados = [g for g, patron in [("Diplomado", r"DIPLOMADO|\bDIPL\."), ("Profesorado", r"PROFESORADO"),
                                  ("Bachillerato", r"BACHILLER|\bBACH(\.|\b)"), ("Licenciatura", r"LICENCIATURA|\bLIC(\.|\b)"),
                                  ("Técnico", r"TECNICO"), ("Maestría", r"MAESTRIA"), ("Doctorado", r"DOCTORADO"),
                                  ("Especialidad", r"ESPECIALIDAD")] if re.search(patron, t)]
    return " y ".join(grados[:2]) if grados else "Otro"


def guardar_pdf(carpeta, nombre, datos):
    """Copia del PDF oficial del plan (para mostrarlo en la app aunque la universidad lo quite).
    Solo se reescribe si cambio, para que el historial de la rama datos no crezca de mas."""
    if not carpeta:
        return
    ruta = Path(carpeta) / nombre
    ruta.parent.mkdir(parents=True, exist_ok=True)
    if not ruta.exists() or ruta.read_bytes() != datos:
        ruta.write_bytes(datos)


def _leer(ruta):
    try:
        with open(ruta, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def _escribir(ruta, datos):
    with open(ruta, "w", encoding="utf-8", newline="\n") as f:
        json.dump(datos, f, ensure_ascii=False, indent=1)
        f.write("\n")


def _clave_curso(c):
    return (c["sigla"], c["nombre"].lower())


def interseccion_cursos(listas_de_cursos):
    """Cursos que estan en todas las listas (contando repetidos: 'OPT' puede ir varias veces)."""
    from collections import Counter
    cuenta = Counter(_clave_curso(c) for c in listas_de_cursos[0])
    for otra in listas_de_cursos[1:]:
        cuenta &= Counter(_clave_curso(c) for c in otra)
    quedan, comunes = dict(cuenta), []
    for c in listas_de_cursos[0]:
        if quedan.get(_clave_curso(c), 0) > 0:
            quedan[_clave_curso(c)] -= 1
            comunes.append(c)
    return comunes


def restar_cursos(cursos, base):
    """Los cursos que no estan en la base (contando repetidos)."""
    from collections import Counter
    quedan = Counter(_clave_curso(c) for c in base)
    propios = []
    for c in cursos:
        if quedan.get(_clave_curso(c), 0) > 0:
            quedan[_clave_curso(c)] -= 1
        else:
            propios.append(c)
    return propios


def huella(plan):
    """Huella de un plan tal como lo leyo el scraper (sin correcciones): dice si la universidad lo cambio."""
    datos = {k: v for k, v in plan.items() if k not in ("huella", "corregido")}
    return hashlib.sha1(json.dumps(datos, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:12]


def correccion_de(u, id_plan):
    """La correccion manual de un plan, si la hay (scraper/correcciones/<u>/<id>.json)."""
    return _leer(CORRECCIONES / u / f"{id_archivo(id_plan)}.json")


def aplicar_correccion(correccion, leido, anterior, id_plan, codigo_u):
    """
    El plan corregido: los datos de la correccion sobre lo que leyo el scraper (o, si fallo, sobre el
    anterior). Conserva la huella de lo leido, para saber despues si la universidad cambio el plan.
    """
    base = leido or anterior or {"id": id_plan, "universidad": codigo_u}
    plan = {**base, **correccion.get("datos", {}), "id": id_plan}
    plan["huella"] = (leido or anterior or {}).get("huella", "")
    plan["corregido"] = {"fecha": correccion.get("fecha", ""), "motivo": correccion.get("motivo", "")}
    return plan


def aviso(texto):
    """En GitHub Actions sale como advertencia en el resumen de la corrida."""
    print(f"::warning::{texto}" if "GITHUB_ACTIONS" in os.environ else f"  AVISO: {texto}", file=sys.stderr)


def guardar(u, codigo_u, carreras, planes, errores, salida=None, aceptar_cambios=False):
    """
    aceptar_cambios: no revisa si un plan vino sospechoso (con muchos menos cursos). Para cuando se
              mejora el scraper a proposito y los numeros viejos estaban inflados por un error de lectura.
    carreras: [{"id", "nombre", "sedes"?, "planes": [{"id", "nombre", "grado", "enfasis"?}]}] o None si la
              lista no se pudo leer (entonces no se toca nada).
    planes:   {id de plan: plan completo, o None si fallo}
    """
    carpeta = Path(salida) if salida else RAIZ / u
    carpeta.mkdir(parents=True, exist_ok=True)
    for e in errores:
        aviso(f"{codigo_u}: {e}")
    previo = {c["id"]: c for c in (_leer(carpeta / "index.json") or {}).get("carreras", [])}
    if carreras is not None and len(previo) >= MINIMO_CARRERAS and len(carreras) < len(previo) * FRACCION_CARRERAS:
        aviso(f"{codigo_u}: la lista de carreras vino con {len(carreras)} (antes {len(previo)}); se toma como error")
        carreras = None
    if carreras is None:
        aviso(f"{codigo_u}: no se pudo leer la lista de carreras; se conservan los planes anteriores")
        anotar(tipo="planes", u=codigo_u, error="no se pudo leer la lista de carreras; se conservan los planes anteriores")
        sys.exit(1)

    nuevos, cambiaron, conservados, perdidos, sospechosos = [], [], [], [], []
    corregidos, desactualizadas = [], []
    sin_plan = []  # carreras cuyo plan no se pudo leer nunca: el editor les puede crear uno a mano
    vigentes = set()
    for c in carreras:
        # si fallaron todos los planes de una carrera, se recupera su lista anterior completa
        # (una carrera con varios enfasis tenia varios planes)
        if c["id"] in previo and all(planes.get(p["id"]) is None for p in c["planes"]):
            c["planes"] = [{k: v for k, v in p.items() if k != "archivo"} for p in previo[c["id"]]["planes"]]
        quedan = []
        for p in c["planes"]:
            archivo = f"{id_archivo(p['id'])}.json"
            ruta = carpeta / archivo
            anterior = _leer(ruta)
            plan = planes.get(p["id"])
            if plan is not None:
                plan["huella"] = huella(plan)
            if plan is not None and anterior is not None:
                n_nuevo, n_antes = _cursos(plan), _cursos(anterior)
                if not aceptar_cambios and n_antes >= MINIMO_CURSOS and n_nuevo < n_antes * FRACCION_CURSOS:
                    aviso(f"{codigo_u}: {p['id']} vino con {n_nuevo} cursos (antes {n_antes}); se conserva el anterior")
                    sospechosos.append(p["id"])
                    plan = None
            # correccion manual: se aplica siempre (tambien si el scraper no pudo leer el plan). Si la
            # universidad cambio el plan desde que se hizo la correccion, se avisa para revisarla.
            correccion = correccion_de(u, p["id"])
            if correccion:
                if plan is not None and correccion.get("base") and correccion["base"] != plan["huella"]:
                    desactualizadas.append(p["id"])
                    aviso(f"{codigo_u}: {p['id']} cambio en la universidad desde su correccion manual; revisala en el editor")
                plan = aplicar_correccion(correccion, plan, anterior, p["id"], codigo_u)
                corregidos.append(p["id"])
                p = {**p, **{k: plan[k] for k in ("nombre", "grado", "enfasis") if plan.get(k)}}
            if plan is None:
                if anterior is None:
                    perdidos.append(p["id"])
                    sin_plan.append({"carrera": c["id"], "nombre": c["nombre"], "plan": p["id"],
                                     "motivo": next((e for e in errores if e.startswith(f"{c['nombre']}:")), "")})
                    continue
                if p["id"] not in sospechosos:
                    conservados.append(p["id"])
                p = {**p, "grado": anterior.get("grado") or p.get("grado")}
            elif anterior is None:
                nuevos.append(p["id"])
                _escribir(ruta, plan)
            elif anterior != plan:
                cambiaron.append(p["id"])
                _escribir(ruta, plan)
            vigentes.add(archivo)
            quedan.append({**p, "archivo": archivo})
        c["planes"] = quedan
    carreras = [c for c in carreras if c["planes"]]

    # planes que ya no aparecen en la lista de la universidad (quedan en el historial de git)
    quitados = []
    for viejo in carpeta.glob("*.json"):
        if viejo.name not in ("index.json", "correquisitos.json") and viejo.name not in vigentes:
            quitados.append(viejo.stem)
            viejo.unlink()

    index = {"universidad": codigo_u, "generado": datetime.now().isoformat(timespec="seconds"),
             "carreras": sorted(carreras, key=lambda c: sin_tildes(c["nombre"]).lower())}
    if sin_plan:
        index["sinPlan"] = sorted(sin_plan, key=lambda x: sin_tildes(x["nombre"]).lower())
    anterior = _leer(carpeta / "index.json")
    if not anterior or {k: v for k, v in anterior.items() if k != "generado"} != {k: v for k, v in index.items() if k != "generado"}:
        _escribir(carpeta / "index.json", index)

    correquisitos_generales(carpeta)

    total = sum(len(c["planes"]) for c in carreras)
    print(f"  {codigo_u}: {len(carreras)} carreras, {total} planes; {len(nuevos)} nuevos, "
          f"{len(cambiaron)} cambiaron, {len(conservados)} fallaron (se usa el anterior), {len(perdidos)} sin datos")
    if cambiaron:
        print("  cambiaron: " + ", ".join(cambiaron))
    if corregidos:
        print(f"  corregidos a mano: {', '.join(corregidos)}")
    anotar(tipo="planes", u=codigo_u, carreras=len(carreras), planes=total, nuevos=nuevos, cambiaron=cambiaron,
           quitados=quitados, fallidos=conservados + perdidos, sospechosos=sospechosos,
           errores=list(errores), corregidos=corregidos, desactualizadas=desactualizadas)


def _cursos(plan):
    """Cursos de un plan (niveles y listas de optativos)."""
    listas = plan.get("niveles", []) + plan.get("optativos", [])
    for o in plan.get("opcionesEnfasis", []):  # los cursos propios de cada enfasis tambien cuentan
        listas += o.get("niveles", []) + o.get("optativos", [])
    return sum(len(n.get("cursos", [])) for n in listas)


def correquisitos_generales(carpeta):
    """
    correquisitos.json: correquisitos que valen en toda la universidad, para quien no eligio carrera.
    'A pide B' entra solo si se cumple en todos los planes que tienen a A y a B (en el TEC algunos
    dependen de la carrera: Fisica II pide Calculo en unas carreras y en otras no).
    """
    planes = []
    for archivo in carpeta.glob("*.json"):
        if archivo.name not in ("index.json", "correquisitos.json"):
            cursos = [c for n in (_leer(archivo) or {}).get("niveles", []) for c in n["cursos"] if not c.get("espacio")]
            planes.append(({c["sigla"] for c in cursos}, {(c["sigla"], o) for c in cursos for o in c.get("correquisitos", [])}))
    pide = {}
    for siglas_plan, pares in planes:
        for a, b in pares:
            if b in siglas_plan:
                pide[(a, b)] = pide.get((a, b), 0) + 1
    generales = {}
    for (a, b), n in pide.items():
        juntos = sum(1 for siglas_plan, _ in planes if a in siglas_plan and b in siglas_plan)
        if n == juntos:
            generales.setdefault(a, []).append(b)
    ruta = carpeta / "correquisitos.json"
    if generales:
        datos = {k: sorted(v) for k, v in sorted(generales.items())}
        if _leer(ruta) != datos:
            _escribir(ruta, datos)
    elif ruta.exists():
        ruta.unlink()
