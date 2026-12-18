"""
Scraper de la Guia de Horarios del TEC (tec-appsext.itcr.ac.cr/guiahorarios/).

La guia carga sus datos con WebMethods de ASP.NET que devuelven JSON:
    escuela.aspx/cargaEscuelas          -> lista de escuelas
    escuela.aspx/getdatosEscuelaAno     -> sesiones de una escuela en un ano (todas las modalidades)
    verano.aspx/getdatosVerano          -> sesiones de verano de todas las escuelas en un ano
Cada fila es una sesion (un dia de un grupo). La sede va por grupo, no por archivo.

Uso:
    python tec.py                       # scrapea el ano actual y el siguiente, y exporta
    python tec.py --anos 2026           # solo esos anos
    python tec.py --crudo tec.json      # ademas guarda el JSON crudo
    python tec.py --desde tec.json      # exporta desde un JSON crudo, sin scrapear

Salida (por defecto en ../salida/data/tec):
    index.json                          # lista de ciclos disponibles
    <ano>_<modalidad>_<periodo>.json    # cursos de un ciclo, todas las sedes
"""

import os
import argparse
import json
import re
import time
from datetime import datetime
from pathlib import Path

import requests

BASE = "https://tec-appsext.itcr.ac.cr/guiahorarios/"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; datos-universidades-cr)", "Content-Type": "application/json; charset=utf-8"}
SALIDA = Path(os.environ.get("SALIDA_DIR") or Path(__file__).resolve().parent.parent / "salida") / "data" / "tec"
REINTENTOS = 3
PAUSA = 0.3  # segundos entre consultas, para no cargar el servidor del TEC

DIAS = {"LUNES": 0, "MARTES": 1, "MIERCOLES": 2, "MIÉRCOLES": 2, "JUEVES": 3,
        "VIERNES": 4, "SABADO": 5, "SÁBADO": 5, "DOMINGO": 6}

# TIPO_CURSO del TEC -> modalidad en el mismo estilo que la UCR
MODALIDADES = {"REGULAR": "PRESENCIAL", "SEMIPRESENCIAL": "SEMIPRESENCIAL",
               "VIRTUAL": "VIRTUAL", "TUTORÍA": "TUTORÍA", "TUTORIA": "TUTORÍA"}

ROMANOS = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"]


# ---------------------------------------------------------------- scraping

class Guia:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update(HEADERS)

    def metodo(self, pagina, nombre, cuerpo=""):
        """Llama un WebMethod y devuelve la lista de filas ([] si no hay datos)."""
        for intento in range(REINTENTOS):
            try:
                resp = self.s.post(BASE + f"{pagina}/{nombre}", data=cuerpo, timeout=120)
                resp.raise_for_status()
                break
            except requests.RequestException:
                if intento == REINTENTOS - 1:
                    raise
                time.sleep(2 * (intento + 1))
        time.sleep(PAUSA)
        d = resp.json().get("d")
        if not d or d in ("NO DATOS", "false"):
            return []
        return json.loads(d)

    def escuelas(self):
        vistas, lista = set(), []
        for e in self.metodo("escuela.aspx", "cargaEscuelas"):
            if e["IDE_DEPTO"] not in vistas:  # hay codigos repetidos
                vistas.add(e["IDE_DEPTO"])
                lista.append(e)
        return lista

    def escuela_ano(self, escuela, ano):
        return self.metodo("escuela.aspx", "getdatosEscuelaAno", json.dumps({"escuela": escuela, "ano": str(ano)}))

    def verano(self, ano):
        return self.metodo("verano.aspx", "getdatosVerano", json.dumps({"ano": str(ano)}))


def scrape(anos):
    """Devuelve el resultado crudo: todas las filas de todas las escuelas y veranos."""
    g = Guia()
    errores, filas = [], []
    escuelas = g.escuelas()
    for ano in anos:
        for e in escuelas:
            try:
                # el verano sale completo de su propia consulta
                filas += [f for f in g.escuela_ano(e["IDE_DEPTO"], ano) if f.get("IDE_MODALIDAD") != "V"]
            except Exception as ex:
                errores.append({"ruta": [ano, e["IDE_DEPTO"]], "error": str(ex)})
        try:
            filas += g.verano(ano)
        except Exception as ex:
            errores.append({"ruta": [ano, "verano"], "error": str(ex)})
    return {"generado": datetime.now().isoformat(timespec="seconds"), "anos": anos,
            "filas": filas, "errores": errores}


# ---------------------------------------------------------- esquema comun

def a_minutos(hhmm):
    h, m = (hhmm or "0:0").split(":")
    return int(h) * 60 + int(m)


def profesor_nombre_primero(nombre):
    """
    El TEC da 'APELLIDO1 APELLIDO2 NOMBRE(S)'; la app espera 'NOMBRE(S) APELLIDO1 APELLIDO2'.
    Si un dia trae varios profesores en el mismo campo (separados por '/', ',' o ';'), se ordena cada
    uno y se unen con ' / ', como en la UCR y la UNA.
    """
    def uno(n):
        p = n.split()
        if len(p) < 2:
            return " ".join(p)
        apellidos, nombres = (p[:2], p[2:]) if len(p) >= 3 else (p[:1], p[1:])
        return " ".join(nombres + apellidos)
    partes = [uno(n) for n in re.split(r"\s*[/;,]\s*", nombre or "")]
    return " / ".join(dict.fromkeys(p for p in partes if p))


def sumar_profesor(grupo, nombre):
    """Cada sesion trae su profesor: teoria y laboratorio pueden tenerlo distinto. Se juntan todos."""
    actuales = [p for p in grupo["profesor"].split(" / ") if p]
    for p in nombre.split(" / "):
        if p and p not in actuales:
            actuales.append(p)
    grupo["profesor"] = " / ".join(actuales)


def nombre_ciclo(modalidad, periodo, ano, dsc_modalidad):
    """('S', 1, 2026) -> 'I Semestre 2026'; ('V', 1, 2026) -> 'Verano 2026'."""
    tipo = dsc_modalidad.capitalize()
    if modalidad in ("V", "A", "N"):
        return f"{tipo} {ano}"
    romano = ROMANOS[periodo - 1] if 1 <= periodo <= len(ROMANOS) else str(periodo)
    return f"{romano} {tipo} {ano}"


def reserva(f):
    partes = [("sede", f.get("RESERVA_SEDE")), ("escuela", f.get("RESERVA_DEPTO")), ("plan", f.get("RESERVA_PLAN"))]
    return ", ".join(f"{k} {v.strip()}" for k, v in partes if v and v.strip())


def agrupar(filas):
    """Filas (una por sesion) -> {ciclo: {sigla: curso}} en el esquema comun."""
    ciclos = {}
    for f in filas:
        clave_ciclo = (f["NUM_ANO"], f["IDE_MODALIDAD"], f["IDE_PER_MOD"])
        ciclo = ciclos.setdefault(clave_ciclo, {"dsc": f["DSC_MODALIDAD"], "cursos": {}})
        sigla = f["IDE_MATERIA"]
        curso = ciclo["cursos"].setdefault(sigla, {
            "sigla": sigla,
            "nombre": (f["DSC_MATERIA"] or "").strip(),
            "creditos": int(f.get("CAN_CREDITOS") or 0),
            "requisitos": "",
            "correquisitos": "",
            "tipo": "",
            "escuela": (f["DSC_DEPTO"] or "").strip(),
            "grupos": {},
        })
        sede = (f["DSC_SEDE"] or "").strip()
        # el mismo numero de grupo puede existir en sedes distintas
        grupo = curso["grupos"].setdefault((str(f["IDE_GRUPO"]), sede), {
            "id": str(f["IDE_GRUPO"]),
            "profesor": profesor_nombre_primero(f.get("NOM_PROFESOR")),
            "modalidad": MODALIDADES.get((f.get("TIPO_CURSO") or "").strip().upper(),
                                         (f.get("TIPO_CURSO") or "").strip().upper()),
            "cerrado": False,  # el TEC no publica si el grupo esta lleno
            "sede": sede,
            "sesiones": [],
        })
        sumar_profesor(grupo, profesor_nombre_primero(f.get("NOM_PROFESOR")))
        if r := reserva(f):
            grupo["reserva"] = r
        dia = DIAS.get((f.get("NOM_DIA") or "").strip().upper())
        if dia is None or not f.get("HINICIO"):
            continue
        sesion = {"dia": dia, "ini": a_minutos(f["HINICIO"]), "fin": a_minutos(f["HFIN"]), "aula": ""}
        if sesion not in grupo["sesiones"]:
            grupo["sesiones"].append(sesion)
    return ciclos


def abreviar_sede(sede):
    """'CAMPUS TECNOLOGICO LOCAL SAN JOSE' -> 'SJ'; se usa solo para desambiguar grupos."""
    for clave, abrev in (("CARTAGO", "CA"), ("SAN JOSE", "SJ"), ("SAN CARLOS", "SC"),
                         ("ALAJUELA", "AL"), ("LIMON", "LI")):
        if clave in sede.upper():
            return abrev
    return (sede.split() or ["X"])[-1][:2].upper()


def ids_unicos(grupos):
    """Si un numero de grupo se repite en varias sedes, le agrega la sede: '1' -> '1-SJ'."""
    repetidos = {g["id"] for g in grupos if sum(x["id"] == g["id"] for x in grupos) > 1}
    for g in grupos:
        if g["id"] in repetidos:
            g["id"] = f"{g['id']}-{abreviar_sede(g['sede'])}"
    return grupos


def exportar(resultado, salida):
    salida.mkdir(parents=True, exist_ok=True)
    for viejo in salida.glob("*.json"):  # ciclos que ya no existen no deben quedar publicados
        viejo.unlink()
    index = {"universidad": "TEC", "generado": resultado["generado"], "recintos": []}
    orden = {"S": 0, "V": 1}
    ciclos = agrupar(resultado["filas"])
    for (ano, mod, per) in sorted(ciclos, key=lambda k: (k[0], orden.get(k[1], 9), k[1], k[2])):
        ciclo = ciclos[(ano, mod, per)]
        cursos = []
        for c in sorted(ciclo["cursos"].values(), key=lambda c: c["sigla"]):
            grupos = sorted(c["grupos"].values(), key=lambda g: (g["sede"], int(g["id"]) if g["id"].isdigit() else 0))
            for g in grupos:
                g["sesiones"].sort(key=lambda s: (s["dia"], s["ini"]))
            cursos.append({**c, "grupos": ids_unicos(grupos)})
        archivo = f"{ano}_{mod}_{per}.json"
        nombre = nombre_ciclo(mod, per, ano, ciclo["dsc"])
        sedes = sorted({g["sede"] for c in cursos for g in c["grupos"]})
        datos = {"universidad": "TEC", "guia": ciclo["dsc"].capitalize(), "ciclo": nombre,
                 "recinto": "Todas las sedes", "generado": resultado["generado"], "cursos": cursos}
        with open(salida / archivo, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False, separators=(",", ":"))
        index["recintos"].append({"archivo": archivo, "guia": datos["guia"], "ciclo": nombre,
                                  "recinto": "Todas las sedes", "sedes": sedes, "cursos": len(cursos)})
    with open(salida / "index.json", "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=2)
    return index


def main():
    ap = argparse.ArgumentParser(description="Scraper de la guia de horarios del TEC")
    ap.add_argument("--anos", nargs="+", type=int, help="anos a consultar (por defecto el actual y el siguiente)")
    ap.add_argument("--desde", help="exportar desde un JSON crudo existente, sin scrapear")
    ap.add_argument("--crudo", help="guardar tambien el JSON crudo en esta ruta")
    ap.add_argument("--salida", default=str(SALIDA), help="carpeta de salida")
    args = ap.parse_args()

    if args.desde:
        with open(args.desde, encoding="utf-8") as f:
            resultado = json.load(f)
    else:
        ano = datetime.now().year
        resultado = scrape(args.anos or [ano, ano + 1])
        if args.crudo:
            with open(args.crudo, "w", encoding="utf-8") as f:
                json.dump(resultado, f, ensure_ascii=False)

    index = exportar(resultado, Path(args.salida))
    for r in index["recintos"]:
        print(f"  {r['ciclo']}: {r['cursos']} cursos en {len(r['sedes'])} sedes")
    if resultado["errores"]:
        raise SystemExit(f"{len(resultado['errores'])} consultas con error")


if __name__ == "__main__":
    main()
