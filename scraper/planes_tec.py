"""
Planes de estudio del TEC, desde la API interna del explorador de planes (TEC Digital):
    ajax/carga_sedes_json                               -> sedes
    ajax/carga_carreras_json?id_sede=CA                 -> carreras (escuelas) de una sede
    ajax/carga_planes_json?id_sede=CA&id_depto=CES      -> planes de una carrera
    ajax/json_draw_angular?id_plan=2103                 -> cursos del plan por nivel, con requisitos,
                                                           correquisitos y grado academico
Incluye todos los planes (tambien los historicos y los de posgrado); el mas reciente (numero mayor)
va primero. Una carrera que se imparte en varias sedes aparece una vez, con todas sus sedes, y cada
plan guarda las sedes donde se imparte (la lista de planes cambia segun la sede).
Los requisitos y correquisitos son del plan: el mismo curso puede tener otros en otra carrera.
Las electivas aparecen como un curso del plan ('CE5701 electiva i') sin lista de cursos posibles.

Uso:
    python planes_tec.py                # scrapea y actualiza salida/planes/tec (ver planes_comun.py)
"""

import argparse
import re
import time

import requests

from planes_comun import HEADERS, curso, guardar

BASE = "https://tecdigital.tec.ac.cr/tds-curriculum-exp/ajax/"
REINTENTOS = 3
PAUSA = 0.3  # segundos entre consultas


def pedir(sesion, ruta, **params):
    for intento in range(REINTENTOS):
        try:
            r = sesion.get(BASE + ruta, params=params, timeout=60)
            r.raise_for_status()
            time.sleep(PAUSA)
            return r.json()
        except (requests.RequestException, ValueError) as ex:
            # 404: el TEC ya no tiene ese plan (planes muy viejos); no vale la pena reintentar
            if intento == REINTENTOS - 1 or getattr(getattr(ex, "response", None), "status_code", 0) == 404:
                raise
            time.sleep(2 * (intento + 1))


def nombre_carrera(t):
    """'Escuela de Administración de Empresas' -> 'Administración de Empresas'."""
    t = re.sub(r"^(escuela|[áa]rea acad[ée]mica)\s+((de|en)\s+)?", "", t.strip(), flags=re.I)
    return t[:1].upper() + t[1:]


def siglas(lista):
    return [x["id"] for x in lista or [] if re.fullmatch(r"[A-Z]{2}\d{4}\w*", x.get("id", ""))]


def plan(sesion, id_plan, carrera):
    d = pedir(sesion, "json_draw_angular", id_plan=id_plan)
    niveles = []
    for nivel in d.get("levels") or []:
        cursos = [curso(c["id_course"], c.get("name", ""), c.get("credits") or 0,
                        [[s] for s in siglas(c.get("requirements"))], siglas(c.get("co_requirements")))
                  for c in nivel.get("courses") or []]
        # 'electiva i' viene en minusculas: se pone la primera letra en mayuscula
        for c in cursos:
            c["nombre"] = c["nombre"][:1].upper() + c["nombre"][1:]
        if cursos:
            niveles.append({"nombre": nivel.get("id", ""), "cursos": cursos})
    return {"id": str(id_plan), "universidad": "TEC", "carrera": carrera, "codigo": str(id_plan),
            "nombre": f"Plan {id_plan} · {d.get('dsc_curriculum') or ''}".strip(" ·"),
            "grado": (d.get("academic_degree") or "Otro").strip(),
            "modalidad": d.get("modality") or "", "enfasis": None, "niveles": niveles, "optativos": []}


def scrape():
    s = requests.Session()
    s.headers.update(HEADERS)
    errores, carreras = [], {}
    try:
        sedes = pedir(s, "carga_sedes_json").get("sedes") or []
    except Exception as ex:
        return None, {}, [f"sedes: {ex}"]
    for sede in sedes:
        try:
            lista = pedir(s, "carga_carreras_json", id_sede=sede["key"]).get("carreras") or []
        except Exception as ex:
            errores.append(f"carreras de {sede['data']}: {ex}")
            continue
        for c in {c["key"]: c for c in lista}.values():
            try:
                planes = pedir(s, "carga_planes_json", id_sede=sede["key"], id_depto=c["key"]).get("planes") or []
            except Exception as ex:
                errores.append(f"planes de {c['data']} ({sede['data']}): {ex}")
                continue
            carrera = carreras.setdefault(c["key"], {"id": c["key"], "nombre": nombre_carrera(c["data"]),
                                                     "sedes": [], "planes": {}, "sedes_plan": {}})
            if planes and sede["data"] not in carrera["sedes"]:
                carrera["sedes"].append(sede["data"])
            for p in planes:
                nombre = re.sub(r"^\d+\.\s*", "", p.get("data") or "")
                carrera["planes"][str(p["key"])] = nombre[:1].upper() + nombre[1:]
                # un plan puede impartirse solo en algunas sedes
                sedes_plan = carrera["sedes_plan"].setdefault(str(p["key"]), [])
                if sede["data"] not in sedes_plan:
                    sedes_plan.append(sede["data"])

    detalles, lista = {}, []
    for c in carreras.values():
        planes = []
        # el numero de plan mas alto es el mas reciente (la API los ordena como texto: '9' antes de '1008')
        for id_plan in sorted(c["planes"], key=lambda x: int(x) if x.isdigit() else 0, reverse=True):
            try:
                detalles[id_plan] = detalles.get(id_plan) or plan(s, id_plan, c["nombre"])
            except requests.HTTPError as ex:
                if ex.response is not None and ex.response.status_code == 404:
                    continue  # el TEC lista el plan pero ya no lo tiene: no se muestra
                errores.append(f"plan {id_plan}: {ex}")
                detalles[id_plan] = None
            except Exception as ex:
                errores.append(f"plan {id_plan}: {ex}")
                detalles[id_plan] = None
            d = detalles[id_plan]
            # varios planes de una carrera se llaman igual: el numero de plan los distingue
            planes.append({"id": id_plan, "codigo": id_plan, "nombre": f"Plan {id_plan} · {c['planes'][id_plan]}",
                           "grado": d["grado"] if d else "Otro", "enfasis": None, "sedes": c["sedes_plan"][id_plan]})
        # el codigo de departamento distingue carreras con el mismo nombre (Computadores: CES e IDC)
        lista.append({"id": c["id"], "codigo": c["id"], "nombre": c["nombre"], "sedes": c["sedes"], "planes": planes})
    return lista, detalles, errores


def main():
    ap = argparse.ArgumentParser(description="Planes de estudio del TEC")
    ap.add_argument("--salida", help="carpeta de salida (por defecto salida/planes/tec)")
    args = ap.parse_args()
    carreras, planes, errores = scrape()
    guardar("tec", "TEC", carreras, planes, errores, args.salida)


if __name__ == "__main__":
    main()
