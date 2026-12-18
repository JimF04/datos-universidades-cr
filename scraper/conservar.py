"""
Revision, conservacion y respaldo de las guias de horarios de una universidad, despues de su scraper.

Compara lo que el scraper acaba de generar en salida/data/<u>/ con el almacen de datos (la rama
`datos` del repositorio, en la carpeta datos/) y deja en salida/data/<u>/ lo que se publica:

  - Datos sospechosos: si una guia queda vacia o pierde mas del 30 % de sus cursos (la universidad
    cambio el formato y el scraper "funciono" pero leyo mal), se publica la anterior. Siempre se revisa.
  - Scraper con errores (--fallo): se completa solo lo que fallo. A las guias incompletas (una escuela
    del TEC que fallo) se les agregan los cursos anteriores que no vinieron; lo demas queda con lo nuevo.
  - Ciclos que la universidad ya no publica: se siguen publicando hasta un ano despues de la ultima vez
    que se vieron (`visto`), marcados con `vigente: false`. Despues salen de la pagina.
  - Cambios normales (cursos que se agregan o se quitan de una guia que sigue publicada) se aplican tal cual.

El almacen guarda:
    datos/guias/<u>/      lo publicado: copia de salida/data/<u>/ (respaldo para la proxima corrida)
    datos/archivo/<u>/    la ultima version de toda guia que se haya visto, para siempre (nunca se borra)
y cada corrida es un commit de la rama `datos`, asi que el historial de git guarda todas las versiones.

Si el almacen esta vacio (primera corrida), se usa como respaldo lo publicado en el sitio.

Uso (en GitHub Actions, despues de cada scraper):
    python conservar.py ucr            # el scraper termino bien
    python conservar.py ucr --fallo    # el scraper termino con errores: completa lo que falto
"""

import os
import argparse
import json
import shutil
import sys
import time
from datetime import date, datetime
from pathlib import Path

import requests

from reporte import anotar

RAIZ = Path(__file__).resolve().parent.parent
SITIO = os.environ.get("SITIO_URL", "").rstrip("/")  # opcional: respaldo si el almacen esta vacio
DATOS = Path(os.environ.get("SALIDA_DIR") or RAIZ / "salida") / "data"
ALMACEN = RAIZ / "datos"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; datos-universidades-cr)"}

# una guia es sospechosa si queda vacia o si tenia al menos MINIMO cursos y ahora tiene menos de esta fraccion
FRACCION = 0.7
MINIMO = 20
# dias que se sigue publicando un ciclo que la universidad ya no muestra
DIAS_CONSERVAR = 365


def aviso(u, texto):
    print(f"::warning::{u.upper()}: {texto}")


def leer(ruta):
    with open(ruta, encoding="utf-8") as f:
        return json.load(f)


def escribir(ruta, datos, indent=None):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=indent, separators=None if indent else (",", ":"))


def sospechoso(nuevos, anteriores):
    if anteriores and not nuevos:
        return True
    return anteriores >= MINIMO and nuevos < anteriores * FRACCION


def dia(texto):
    try:
        return date.fromisoformat(str(texto)[:10])
    except ValueError:
        return None


class Previo:
    """Lo publicado antes: del almacen (rama datos) o, si esta vacio, del sitio."""

    def __init__(self, u, almacen, sitio):
        self.u = u
        self.carpeta = almacen / "guias" / u
        self.sitio = sitio
        self.sesion = None
        self.cache = {}
        self.origen = None
        self.index = None
        if (self.carpeta / "index.json").exists():
            self.index = leer(self.carpeta / "index.json")
            self.origen = "almacen"
        else:
            try:
                self.index = self._bajar("index.json")
                self.origen = "sitio"
            except Exception as ex:
                aviso(u, f"no hay respaldo en el almacen y no se pudo bajar el del sitio ({ex})")

    def _bajar(self, archivo):
        if self.sesion is None:
            self.sesion = requests.Session()
            self.sesion.headers.update(HEADERS)
        if not self.sitio:
            raise RuntimeError("no hay SITIO_URL")
        url = f"{self.sitio}/data/{self.u}/{archivo}"
        for intento in range(3):
            try:
                r = self.sesion.get(url, timeout=120)
                r.raise_for_status()
                return r.json()
            except requests.RequestException:
                if intento == 2:
                    raise
                time.sleep(3 * (intento + 1))

    @property
    def entradas(self):
        return (self.index or {}).get("recintos", [])

    def guia(self, archivo):
        """La guia anterior, o None si no se pudo leer (se sigue con los datos nuevos)."""
        if archivo not in self.cache:
            try:
                ruta = self.carpeta / archivo
                self.cache[archivo] = leer(ruta) if self.origen == "almacen" else self._bajar(archivo)
            except Exception as ex:
                aviso(self.u, f"no se pudo leer la guia anterior {archivo}: {ex}")
                self.cache[archivo] = None
        return self.cache[archivo]


def revisar(u, fallo, datos=DATOS, almacen=ALMACEN, sitio=SITIO, hoy=None):
    hoy = hoy or date.today()
    carpeta = datos / u
    ruta_index = carpeta / "index.json"
    previo = Previo(u, almacen, sitio)
    anteriores = {r["archivo"]: r for r in previo.entradas}
    generado_previo = (previo.index or {}).get("generado", "")
    rep = {"tipo": "guias", "u": u.upper(), "fallo": fallo, "nuevas": [], "actualizadas": [], "restauradas": [],
           "completadas": [], "conservadas": [], "retiradas": [], "avisos": []}

    def avisar(texto):
        aviso(u, texto)
        rep["avisos"].append(texto)

    if ruta_index.exists():
        index = leer(ruta_index)
    elif previo.index is None:
        anotar(**rep, error="el scraper no genero datos y no hay respaldo")
        sys.exit(f"{u.upper()}: el scraper no genero datos y no hay respaldo")
    else:
        # el scraper no genero nada: se sigue con lo anterior (cada guia se conserva o se retira por fecha)
        index = {**previo.index, "recintos": []}
        fallo = True
        avisar("el scraper no genero datos; se publican los anteriores")
    entradas = index["recintos"]
    hoy_txt = hoy.isoformat()

    # 1) cada guia nueva contra la anterior del mismo ciclo y recinto
    for r in entradas:
        r["visto"] = hoy_txt
        r.pop("vigente", None)
        previa = anteriores.get(r["archivo"])
        if not previa:
            rep["nuevas"].append(f"{r['ciclo']} · {r['recinto']} ({r['cursos']} cursos)")
            continue
        ruta = carpeta / r["archivo"]
        guia = leer(ruta)
        n_nuevo, n_previo = len(guia["cursos"]), previa.get("cursos", 0)
        if sospechoso(n_nuevo, n_previo):
            anterior = previo.guia(r["archivo"])
            if anterior is None:
                avisar(f"{r['archivo']} vino con {n_nuevo} cursos (antes {n_previo}) y no hay respaldo: se publica asi")
                continue
            escribir(ruta, anterior)
            r.clear()
            # la universidad la sigue publicando: cuenta como vista hoy
            r.update({**{k: v for k, v in previa.items() if k != "vigente"}, "visto": hoy_txt})
            rep["restauradas"].append(f"{r['archivo']}: vino con {n_nuevo} cursos (antes {n_previo})")
            avisar(f"{r['archivo']} vino con {n_nuevo} cursos (antes {n_previo}); se publica la guia anterior")
            continue
        anterior = previo.guia(r["archivo"])
        if anterior is None:
            continue
        vinieron = {c["sigla"] for c in guia["cursos"]}
        antes = {c["sigla"] for c in anterior["cursos"]}
        if fallo and n_nuevo < n_previo:
            # scraper con errores: se agregan los cursos anteriores que no vinieron (una escuela que fallo)
            faltan = [c for c in anterior["cursos"] if c["sigla"] not in vinieron]
            if faltan:
                guia["cursos"] += faltan
                escribir(ruta, guia)
                r["cursos"] = len(guia["cursos"])
                rep["completadas"].append(f"{r['archivo']}: {len(faltan)} cursos")
                avisar(f"{r['archivo']}: se completaron {len(faltan)} cursos con los datos anteriores")
                continue
        agregados, quitados = len(vinieron - antes), len(antes - vinieron)
        if agregados or quitados or {k: v for k, v in guia.items() if k != "generado"} != {k: v for k, v in anterior.items() if k != "generado"}:
            detalle = f"+{agregados} −{quitados} cursos" if agregados or quitados else "cambios en grupos u horarios"
            rep["actualizadas"].append(f"{r['ciclo']} · {r['recinto']}: {detalle}")

    # 2) guias anteriores que no vinieron: la universidad ya no las publica (o el scraper fallo).
    #    Se siguen publicando un ano desde la ultima vez que se vieron; despues se retiran.
    orden = list(anteriores)
    for i, archivo in enumerate(orden):
        if any(r["archivo"] == archivo for r in entradas):
            continue
        previa = dict(anteriores[archivo])
        visto = dia(previa.get("visto")) or dia(generado_previo) or hoy
        nombre = f"{previa.get('ciclo')} · {previa.get('recinto')}"
        if (hoy - visto).days > DIAS_CONSERVAR:
            # antes de retirarla, que quede en el archivo permanente
            destino = almacen / "archivo" / u / archivo
            if almacen.exists() and not destino.exists() and previo.guia(archivo) is not None:
                escribir(destino, previo.guia(archivo))
            rep["retiradas"].append(nombre)
            print(f"{u.upper()}: {archivo} se retira de la pagina (no se publica desde {visto}); queda en el archivo")
            continue
        anterior = previo.guia(archivo)
        if anterior is None:
            continue
        escribir(carpeta / archivo, anterior)
        previa["visto"] = visto.isoformat()
        if fallo:
            avisar(f"{archivo} no se pudo actualizar; se publica la guia anterior")
        else:
            previa["vigente"] = False
            if anteriores[archivo].get("vigente", True):
                rep["conservadas"].append(nombre)
                print(f"{u.upper()}: {archivo} ya no esta en la guia de la universidad; se conserva hasta un ano")
        # se ubica despues de la guia que la precedia en el indice anterior (el orden importa en la app)
        previas = set(orden[:i])
        pos = max((k + 1 for k, r in enumerate(entradas) if r["archivo"] in previas), default=0)
        entradas.insert(pos, previa)

    escribir(ruta_index, index, indent=2)
    # lo que no esta en el indice no se publica (guias retiradas o de corridas viejas)
    publicadas = {r["archivo"] for r in entradas} | {"index.json"}
    for viejo in carpeta.glob("*.json"):
        if viejo.name not in publicadas:
            viejo.unlink()

    guardar_almacen(u, carpeta, almacen, index)
    anotar(**rep, guias=len(entradas))
    print(f"{u.upper()}: {len(entradas)} guias publicadas; {len(rep['nuevas'])} nuevas, {len(rep['actualizadas'])} "
          f"actualizadas, {len(rep['conservadas'])} conservadas, {len(rep['retiradas'])} retiradas")


def guardar_almacen(u, carpeta, almacen, index):
    """Copia lo publicado al almacen (respaldo de la proxima corrida) y al archivo permanente."""
    if not almacen.exists():
        print(f"{u.upper()}: sin carpeta {almacen}; no se guarda el respaldo")
        return
    guias = almacen / "guias" / u
    shutil.rmtree(guias, ignore_errors=True)
    shutil.copytree(carpeta, guias)

    # archivo: la ultima version de cada guia, para siempre, con un indice de todo lo que se ha visto
    archivo = almacen / "archivo" / u
    archivo.mkdir(parents=True, exist_ok=True)
    ruta = archivo / "index.json"
    todas = {r["archivo"]: r for r in (leer(ruta) if ruta.exists() else {}).get("recintos", [])}
    for r in index["recintos"]:
        shutil.copy2(carpeta / r["archivo"], archivo / r["archivo"])
        todas[r["archivo"]] = {k: v for k, v in r.items() if k != "vigente"}
    escribir(ruta, {"universidad": index.get("universidad", u.upper()),
                    "actualizado": datetime.now().isoformat(timespec="seconds"),
                    "recintos": sorted(todas.values(), key=lambda r: r["archivo"])}, indent=2)


def main():
    ap = argparse.ArgumentParser(description="Revisa las guias nuevas, conserva las anteriores y guarda el respaldo")
    ap.add_argument("universidad", help="ucr, tec o una")
    ap.add_argument("--fallo", action="store_true", help="el scraper termino con errores")
    ap.add_argument("--sitio", default=SITIO)
    ap.add_argument("--datos", default=str(DATOS), help="carpeta con las guias generadas (salida/data)")
    ap.add_argument("--almacen", default=str(ALMACEN), help="carpeta de la rama datos")
    args = ap.parse_args()
    try:
        revisar(args.universidad, args.fallo, Path(args.datos), Path(args.almacen), args.sitio)
    except SystemExit:
        raise
    except Exception as ex:
        anotar(tipo="guias", u=args.universidad.upper(), error=str(ex))
        sys.exit(f"No se pudieron revisar o recuperar los datos de {args.universidad}: {ex}")


if __name__ == "__main__":
    main()
