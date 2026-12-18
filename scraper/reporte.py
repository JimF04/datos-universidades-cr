"""
Resumen de una corrida para las notificaciones (avisar.py). Cada paso agrega una linea JSON al archivo
que indica la variable RESUMEN_CORRIDA; sin esa variable (corridas a mano) no se anota nada.
"""

import json
import os


def anotar(**datos):
    ruta = os.environ.get("RESUMEN_CORRIDA")
    if not ruta:
        return
    with open(ruta, "a", encoding="utf-8") as f:
        f.write(json.dumps(datos, ensure_ascii=False) + "\n")


def leer(ruta):
    try:
        with open(ruta, encoding="utf-8") as f:
            return [json.loads(l) for l in f if l.strip()]
    except FileNotFoundError:
        return []
