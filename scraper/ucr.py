"""
Scraper de la Guia de Horarios UCR (guiahorarios.ucr.ac.cr/ggh/).

En vez de recorrer curso por curso, usa el boton "Descargar version PDF",
que genera UN PDF con TODOS los cursos del recinto (~4 requests por recinto).
El PDF se parsea localmente y se exporta al esquema comun.

Flujo (ASP.NET WebForms, postbacks con __VIEWSTATE):
    lnkConsultarGuia -> cboGuia -> cboCiclo -> cboRecinto -> cboEscuela
    -> lnkDescargar -> GET frmDescargaPDF.aspx (PDF del recinto)

Uso:
    python ucr.py                       # scrapea y exporta
    python ucr.py --crudo guia.json     # ademas guarda el JSON crudo
    python ucr.py --desde guia.json     # exporta desde un JSON crudo, sin scrapear

Salida (por defecto en ../salida/data/ucr):
    index.json                          # lista de guias/ciclos/recintos disponibles
    <guia>_<ciclo>_<recinto>.json       # cursos de un recinto
"""
import os
import argparse
import json
import re
import time
from datetime import datetime
from pathlib import Path

import pymupdf
import requests
from bs4 import BeautifulSoup

BASE = "https://guiahorarios.ucr.ac.cr/ggh/"
PDF_URL = BASE + "frmDescargaPDF.aspx"
HEADERS = {"User-Agent": "Mozilla/5.0"}
SALIDA = Path(os.environ.get("SALIDA_DIR") or Path(__file__).resolve().parent.parent / "salida") / "data" / "ucr"
REINTENTOS = 3

RE_RECINTO = re.compile(r"Recinto:\s*(.*?)\.\s*Área:(.*?)\.\s*Facultad:(.*?)\.\s*Escuela:(.*)")
RE_SIGLA = re.compile(r"Sigla:\s*(\S+)\s*-\s*(.*)")
RE_GRUPO = re.compile(r"Grupo:\s*(\S+?)\.\s*Modalidad:\s*(.*)")
RE_HORARIO = re.compile(r"^[LKMJVSD](,[LKMJVSD])*\s+\d")
RE_DIA_HORA = re.compile(r"^([LKMJVSD](?:,[LKMJVSD])*)\s+(\d{1,2}):(\d{2})\s*a\s*(\d{1,2}):(\d{2})")
CAMPOS = {"Requisitos:": "requisitos", "Correquisitos:": "correquisitos",
          "Tipo curso:": "tipo_curso", "Créditos:": "creditos"}
DIAS = "LKMJVSD"  # lunes=0 ... domingo=6


# ---------------------------------------------------------------- scraping

class Guia:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update(HEADERS)
        self.soup = BeautifulSoup(self._request("get", BASE).text, "html.parser")
        self.postback("lnkConsultarGuia")

    def _request(self, method, url, data=None):
        for intento in range(REINTENTOS):
            try:
                resp = self.s.request(method, url, data=data, timeout=120)
                resp.raise_for_status()
                return resp
            except requests.RequestException:
                if intento == REINTENTOS - 1:
                    raise
                time.sleep(2 * (intento + 1))

    def _form_state(self):
        data = {i["name"]: i.get("value", "")
                for i in self.soup.select("input[type=hidden][name]")}
        for sel in self.soup.select("select[name]"):
            opt = sel.find("option", selected=True)
            data[sel["name"]] = opt["value"] if opt else ""
        return data

    def postback(self, target, **values):
        data = self._form_state()
        data.update(values)
        data["__EVENTTARGET"] = target
        data["__EVENTARGUMENT"] = ""
        self.soup = BeautifulSoup(self._request("post", BASE, data).text, "html.parser")

    def options(self, name):
        sel = self.soup.find("select", {"name": name})
        return [(o["value"], o.get_text(strip=True))
                for o in (sel.find_all("option") if sel else []) if o.get("value")]

    def select(self, name, value):
        self.postback(name, **{name: value})

    def pdf_recinto(self):
        """Descarga el PDF del recinto actualmente seleccionado."""
        escuelas = self.options("cboEscuela")
        if not escuelas:
            return None
        self.select("cboEscuela", escuelas[0][0])  # habilita "Descargar version PDF"
        self.postback("lnkDescargar")
        resp = self._request("get", PDF_URL)
        return resp.content if resp.content[:4] == b"%PDF" else None


def lineas_pdf(pdf_bytes):
    """Devuelve cada linea del PDF como lista de segmentos [(x, texto, x_fin)] ordenados por x."""
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        for page in doc:
            filas = {}
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    for span in line["spans"]:
                        texto = span["text"].strip()
                        if texto:
                            y = round(span["origin"][1])
                            filas.setdefault(y, []).append((span["origin"][0], texto, span["bbox"][2]))
            for y in sorted(filas):
                yield sorted(filas[y])


def columna_profesor(lineas):
    """Donde empieza el nombre del profesor (x) y hasta donde llega la columna (x_fin mas lejano)."""
    xs = sorted(segs[i][0] for segs in lineas for i in range(1, len(segs)) if segs[i - 1][1] == "Profesor:")
    if not xs:
        return None, None
    col = xs[len(xs) // 2]
    limite = max(s[2] for segs in lineas for s in segs if abs(s[0] - col) < 3)
    return col, limite


def otro_profesor(fin_anterior, x, texto, x_fin, limite):
    """
    Una linea en la columna del profesor puede ser el resto de un nombre largo que no cupo
    ('LUIS GERARDO DE LOS ANGELES GONZALEZ' / 'AGUILAR') u otro profesor del mismo grupo. Es el resto
    solo si su primera palabra no cabia al final de la linea anterior; si cabia, es otra persona.
    """
    if fin_anterior is None:
        return True
    letra = (x_fin - x) / max(len(texto), 1)  # ancho aproximado de una letra
    primera = len(texto.split()[0])
    return fin_anterior + letra * (primera + 1) <= limite


def parsear_pdf(pdf_bytes):
    cursos, ctx = [], {}
    curso = grupo = None
    en_horarios = False
    lineas = list(lineas_pdf(pdf_bytes))
    col, limite = columna_profesor(lineas)
    fin_nombre = None  # donde termino el ultimo nombre de profesor del grupo (None: no hay nombre antes)

    for segs in lineas:
        primero = segs[0][1]

        if m := RE_RECINTO.match(primero):
            ctx = {"area": m[2].strip(), "facultad": m[3].strip(), "escuela": m[4].strip()}
            curso = grupo = None
        elif m := RE_SIGLA.match(primero):
            curso = {"sigla": m[1], "nombre": m[2].strip(), **ctx, "grupos": []}
            cursos.append(curso)
            grupo = None
        elif curso and grupo is None and primero.split(":")[0] + ":" in CAMPOS:
            clave, _, valor = primero.partition(":")
            curso[CAMPOS[clave + ":"]] = valor.strip()
        elif curso and (m := RE_GRUPO.match(primero)):
            modalidad = m[2]
            grupo = {"grupo": m[1],
                     "modalidad": modalidad.replace("*** CERRADO ***", "").strip(),
                     "cerrado": "CERRADO" in modalidad,
                     "profesor": " ".join(t for _, t, _ in segs[1:] if t != "Profesor:"),
                     "horarios": []}
            curso["grupos"].append(grupo)
            nombres = [s for s in segs[1:] if s[1] != "Profesor:"]
            fin_nombre = nombres[-1][2] if nombres else None
            en_horarios = False
        elif grupo and primero == "Día y Hora":
            en_horarios = True
        elif grupo and en_horarios and RE_HORARIO.match(primero):
            aula = " ".join(t for _, t, _ in segs[1:]).strip()
            grupo["horarios"].append({"dia_hora": primero,
                                      "aula_edificio": "" if aula == "-" else aula})
        elif grupo and not en_horarios:
            # mas lineas en el bloque del profesor: el resto de un nombre largo, otro profesor del grupo
            # (se separan con ' / ', como en la UNA) o una nota ('A CONVENIR CON EL PROFESOR')
            nuevo = False
            for x, t, x_fin in segs:
                if t == "Profesor:":
                    nuevo = True
                    continue
                if col is not None and abs(x - col) < 3:
                    sep = " / " if grupo["profesor"] and (nuevo or otro_profesor(fin_nombre, x, t, x_fin, limite)) else " "
                    fin_nombre = x_fin
                    nuevo = False
                else:
                    sep = " "
                    fin_nombre = None  # despues de una nota, un nombre es otro profesor
                grupo["profesor"] = (grupo["profesor"] + sep + t).strip()

    return cursos


def scrape():
    """Recorre todas las guias/ciclos/recintos y devuelve el resultado crudo."""
    g = Guia()
    errores = []
    resultado = {"generado": datetime.now().isoformat(timespec="seconds"),
                 "guias": [], "errores": errores}

    for guia_id, guia_nom in g.options("cboGuia"):
        g.select("cboGuia", guia_id)
        guia = {"id": guia_id, "nombre": guia_nom, "ciclos": []}
        resultado["guias"].append(guia)

        for ciclo_id, ciclo_nom in g.options("cboCiclo"):
            g.select("cboCiclo", ciclo_id)
            ciclo = {"id": ciclo_id, "nombre": ciclo_nom, "recintos": []}
            guia["ciclos"].append(ciclo)

            for rec_id, rec_nom in g.options("cboRecinto"):
                try:
                    g.select("cboRecinto", rec_id)
                    pdf = g.pdf_recinto()
                    cursos = parsear_pdf(pdf) if pdf else []
                except Exception as e:
                    errores.append({"ruta": [guia_id, ciclo_id, rec_id], "error": str(e)})
                    cursos = []
                ciclo["recintos"].append({"id": rec_id, "nombre": rec_nom, "cursos": cursos})

    return resultado


# ---------------------------------------------------------- esquema comun

def a_minutos(h, m):
    return int(h) * 60 + int(m)


def parsear_dia_hora(dia_hora, aula):
    """'L,J 07:00 a 08:50' -> [{dia:0, ini:420, fin:530, aula}, {dia:3, ...}]"""
    m = RE_DIA_HORA.match(dia_hora)
    if not m:
        return []
    ini, fin = a_minutos(m[2], m[3]), a_minutos(m[4], m[5])
    return [{"dia": DIAS.index(d), "ini": ini, "fin": fin, "aula": aula}
            for d in m[1].split(",")]


def limpiar(valor):
    valor = (valor or "").strip()
    return "" if valor in ("-", ".") else valor


def normalizar_curso(c, sede=""):
    try:
        creditos = int(c.get("creditos", "0"))
    except ValueError:
        creditos = 0
    return {
        "sigla": c["sigla"],
        "nombre": c["nombre"],
        "creditos": creditos,
        "requisitos": limpiar(c.get("requisitos")),
        "correquisitos": limpiar(c.get("correquisitos")),
        "tipo": limpiar(c.get("tipo_curso")),
        "escuela": limpiar(c.get("escuela")),
        "grupos": [{
            "id": g["grupo"],
            "profesor": g["profesor"],
            "modalidad": g["modalidad"],
            "cerrado": g["cerrado"],
            "sede": sede,
            "sesiones": [s for h in g["horarios"]
                         for s in parsear_dia_hora(h["dia_hora"], h["aula_edificio"])],
        } for g in c["grupos"]],
    }


def unir_duplicados(cursos):
    """Una sigla puede aparecer bajo varias escuelas: se unen sus grupos."""
    por_sigla = {}
    for c in cursos:
        if c["sigla"] in por_sigla:
            existentes = {g["id"] for g in por_sigla[c["sigla"]]["grupos"]}
            por_sigla[c["sigla"]]["grupos"] += [g for g in c["grupos"] if g["id"] not in existentes]
        else:
            por_sigla[c["sigla"]] = c
    return list(por_sigla.values())


def exportar(resultado, salida):
    salida.mkdir(parents=True, exist_ok=True)
    index = {"universidad": "UCR", "generado": resultado["generado"], "recintos": []}

    for guia in resultado["guias"]:
        for ciclo in guia["ciclos"]:
            for rec in ciclo["recintos"]:
                if not rec["cursos"]:
                    continue
                archivo = f"{guia['id']}_{ciclo['id']}_{rec['id']}.json"
                cursos = unir_duplicados([normalizar_curso(c, rec["nombre"]) for c in rec["cursos"]])
                datos = {"universidad": "UCR", "guia": guia["nombre"], "ciclo": ciclo["nombre"],
                         "recinto": rec["nombre"], "generado": resultado["generado"],
                         "cursos": cursos}
                with open(salida / archivo, "w", encoding="utf-8") as f:
                    json.dump(datos, f, ensure_ascii=False, separators=(",", ":"))
                index["recintos"].append({"archivo": archivo, "guia": guia["nombre"],
                                          "ciclo": ciclo["nombre"], "recinto": rec["nombre"],
                                          "cursos": len(cursos)})

    with open(salida / "index.json", "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=2)
    return index


def main():
    ap = argparse.ArgumentParser(description="Scraper de la guia de horarios UCR")
    ap.add_argument("--desde", help="exportar desde un JSON crudo existente, sin scrapear")
    ap.add_argument("--crudo", help="guardar tambien el JSON crudo en esta ruta")
    ap.add_argument("--salida", default=str(SALIDA), help="carpeta de salida")
    args = ap.parse_args()

    if args.desde:
        with open(args.desde, encoding="utf-8") as f:
            resultado = json.load(f)
    else:
        resultado = scrape()
        if args.crudo:
            with open(args.crudo, "w", encoding="utf-8") as f:
                json.dump(resultado, f, ensure_ascii=False, indent=2)

    exportar(resultado, Path(args.salida))
    if resultado["errores"]:
        raise SystemExit(f"{len(resultado['errores'])} recintos con error")


if __name__ == "__main__":
    main()
