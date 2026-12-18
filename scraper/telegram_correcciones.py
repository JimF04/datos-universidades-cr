"""
Correcciones manuales por Telegram, sin servidor: lo corre .github/workflows/telegram.yml cada 12 horas.

Lee los mensajes nuevos del bot. Por cada archivo .json que mando un usuario autorizado, lo revisa y lo
guarda: el del editor de planes en scraper/correcciones/<u>/<plan>.json y el del editor del calendario en
scraper/correcciones/calendario/<u>-<ano>.json. El workflow hace el commit y lanza 'Planes de estudio' o
'Calendario institucional'. Tambien responde /pendientes. A cada mensaje le contesta que paso.

Si el bot tiene un webhook (el Worker de Cloudflare, bot/worker.js, esta activo), no hace nada: el
Worker ya guarda las correcciones al instante. Telegram guarda los mensajes pendientes 24 horas.

Necesita: TELEGRAM_BOT_TOKEN y BOT_ADMINS (ids de Telegram autorizados, separados por coma).
"""

import json
import os
import re
import sys
from pathlib import Path

import requests

RAIZ = Path(__file__).resolve().parent
UNIVERSIDADES = ("ucr", "tec", "una")
ID_PLAN = re.compile(r"^[a-z0-9][a-z0-9-]{0,100}$")
FECHA = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CAMPOS_CALENDARIO = ("titulo", "desde", "hasta", "periodo", "categoria", "seccion")
SITIO = os.environ.get("SITIO_URL", "").rstrip("/")


def api(token, metodo, **datos):
    r = requests.post(f"https://api.telegram.org/bot{token}/{metodo}", json=datos, timeout=60)
    r.raise_for_status()
    return r.json()["result"]


def revisar(c):
    """La misma revision que hace el Worker: None si la correccion sirve, o el motivo."""
    if not isinstance(c, dict):
        return "no es una corrección del editor"
    if c.get("universidad") not in UNIVERSIDADES:
        return "universidad desconocida"
    if not isinstance(c.get("plan"), str) or not ID_PLAN.match(c["plan"]):
        return "id de plan inválido"
    if not isinstance(c.get("motivo"), str) or not c["motivo"].strip():
        return "falta el motivo"
    d = c.get("datos")
    if not isinstance(d, dict) or not isinstance(d.get("niveles"), list):
        return "faltan los niveles del plan"
    listas = d["niveles"] + d.get("optativos", []) + [l for o in d.get("opcionesEnfasis", []) for l in o.get("niveles", []) + o.get("optativos", [])]
    for l in listas:
        if not isinstance(l.get("nombre"), str) or not isinstance(l.get("cursos"), list):
            return "un nivel o lista está mal formado"
        for x in l["cursos"]:
            if not isinstance(x.get("nombre"), str) or not isinstance(x.get("sigla"), str) or not isinstance(x.get("creditos"), (int, float)):
                return f"un curso está mal formado ({x.get('sigla', '?')})"
    return None


def es_calendario(c):
    """La correccion del calendario (#editor/calendario) se reconoce por el ano sin plan"""
    return isinstance(c, dict) and "anio" in c and "plan" not in c


def revisar_calendario(c):
    """La misma revision que hace el Worker (revisarCalendario): None si sirve, o el motivo."""
    if c.get("universidad") not in UNIVERSIDADES:
        return "universidad desconocida"
    if not isinstance(c.get("anio"), int) or isinstance(c["anio"], bool) or not 2000 <= c["anio"] <= 2100:
        return "año inválido"
    if not isinstance(c.get("motivo"), str) or not c["motivo"].strip():
        return "falta el motivo"
    cambiar = c.get("cambiar", {})
    if not isinstance(cambiar, dict):
        return "“cambiar” está mal formado"
    for id_, cambio in cambiar.items():
        if not isinstance(cambio, dict):
            return f"el cambio de {id_} está mal formado"
        for k, v in cambio.items():
            if k != "base" and k not in CAMPOS_CALENDARIO:
                return f"campo desconocido en {id_}: {k}"
            if not isinstance(v, str):
                return f"el campo {k} de {id_} no es texto"
            if k in ("desde", "hasta") and not FECHA.match(v):
                return f"fecha inválida en {id_}: {v}"
    if not isinstance(c.get("quitar", {}), (dict, list)):
        return "“quitar” está mal formado"
    if not isinstance(c.get("agregar", []), list):
        return "“agregar” está mal formado"
    for a in c.get("agregar", []):
        if not isinstance(a, dict) or not isinstance(a.get("titulo"), str) or not a["titulo"].strip():
            return "una fecha agregada no tiene título"
        if not FECHA.match(a.get("desde") or "") or (a.get("hasta") and not FECHA.match(a["hasta"])):
            return f"fecha inválida en “{a['titulo']}”"
    if not isinstance(c.get("reemplazar", False), bool):
        return "“reemplazar” debe ser true o false"
    return None


def pendientes():
    filas = []
    if not SITIO:
        return "Sin SITIO_URL: no se puede consultar la lista de carreras sin plan."
    for u in UNIVERSIDADES:
        try:
            idx = requests.get(f"{SITIO}/planes/{u}/index.json", timeout=60).json()
        except Exception:
            continue
        filas += [f"{u.upper()} · {x['nombre']}" for x in idx.get("sinPlan", [])]
    return ("Carreras sin plan (el PDF no se pudo leer):\n" + "\n".join(filas)) if filas else "No hay carreras sin plan."


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    admins = {x.strip() for x in os.environ.get("BOT_ADMINS", "").split(",") if x.strip()}
    if not token or not admins:
        print("::notice::Sin TELEGRAM_BOT_TOKEN o BOT_ADMINS: no se revisa Telegram")
        return
    if api(token, "getWebhookInfo").get("url"):
        print("El Worker de Cloudflare recibe los mensajes del bot: no hay nada que revisar aquí.")
        return

    updates = api(token, "getUpdates", timeout=0, allowed_updates=["message"])
    guardadas, calendario = [], []
    for u in updates:
        m = u.get("message") or {}
        chat = (m.get("chat") or {}).get("id")
        if not chat:
            continue
        if str((m.get("from") or {}).get("id")) not in admins:
            api(token, "sendMessage", chat_id=chat, text="Este bot es para mantener estos datos. Tu usuario no tiene acceso.")
            continue
        doc = m.get("document")
        if doc:
            if not doc.get("file_name", "").lower().endswith(".json") or doc.get("file_size", 0) > 2_000_000:
                api(token, "sendMessage", chat_id=chat, text="Mándame el archivo .json que descarga el editor de planes o el del calendario.")
                continue
            ruta = api(token, "getFile", file_id=doc["file_id"])["file_path"]
            try:
                c = requests.get(f"https://api.telegram.org/file/bot{token}/{ruta}", timeout=60).json()
            except Exception:
                api(token, "sendMessage", chat_id=chat, text="El archivo no es un JSON válido.")
                continue
            cal = es_calendario(c)
            error = revisar_calendario(c) if cal else revisar(c)
            if error:
                api(token, "sendMessage", chat_id=chat, text=f"No se guardó: {error}")
                continue
            c["autor"] = (m.get("from") or {}).get("username") or str(m["from"]["id"])
            if cal:
                destino = RAIZ / "correcciones" / "calendario" / f"{c['universidad']}-{c['anio']}.json"
                destino.parent.mkdir(parents=True, exist_ok=True)
                with open(destino, "w", encoding="utf-8", newline="\n") as f:
                    json.dump(c, f, ensure_ascii=False, indent=1)
                    f.write("\n")
                calendario.append(f"{c['universidad'].upper()} {c['anio']}")
                api(token, "sendMessage", chat_id=chat,
                    text=f"Corrección del calendario guardada: {c['universidad'].upper()} {c['anio']}.\nMotivo: {c['motivo']}\n"
                         "Se publica en cuanto termine “Calendario institucional”.")
                continue
            destino = RAIZ / "correcciones" / c["universidad"] / f"{c['plan']}.json"
            destino.parent.mkdir(parents=True, exist_ok=True)
            with open(destino, "w", encoding="utf-8", newline="\n") as f:
                json.dump(c, f, ensure_ascii=False, indent=1)
                f.write("\n")
            guardadas.append(f"{c['universidad'].upper()} {c['plan']}")
            api(token, "sendMessage", chat_id=chat,
                text=f"Corrección guardada: {c['universidad'].upper()} {c['plan']}.\nMotivo: {c['motivo']}\nSe aplica en la próxima actualización de los planes.")
        elif (m.get("text") or "").startswith("/pendientes"):
            api(token, "sendMessage", chat_id=chat, text=pendientes())
        elif (m.get("text") or "").startswith("/"):
            api(token, "sendMessage", chat_id=chat,
                text="Sin el Worker de Cloudflare, el bot revisa los mensajes cada 12 horas: mándame el archivo .json del editor o usa /pendientes.")
    if updates:
        # confirma lo leido para no procesarlo otra vez
        api(token, "getUpdates", offset=updates[-1]["update_id"] + 1, timeout=0)
    print(f"Correcciones de planes guardadas: {len(guardadas)}" + (f" ({', '.join(guardadas)})" if guardadas else ""))
    print(f"Correcciones del calendario guardadas: {len(calendario)}" + (f" ({', '.join(calendario)})" if calendario else ""))
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"guardadas={len(guardadas) + len(calendario)}\nplanes={len(guardadas)}\ncalendario={len(calendario)}\n")


if __name__ == "__main__":
    try:
        main()
    except requests.RequestException as ex:
        sys.exit(f"No se pudo hablar con Telegram: {ex}")
