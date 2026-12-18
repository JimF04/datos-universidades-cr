"""
Notificacion por Telegram al terminar una corrida: lee el resumen que fueron anotando los pasos
(reporte.py) y manda un mensaje con las actualizaciones y los fallos.

Necesita dos secretos del repositorio (Settings > Secrets and variables > Actions):
    TELEGRAM_BOT_TOKEN   token del bot (lo da @BotFather al crearlo)
    TELEGRAM_CHAT_ID     chat o grupo al que se envia (escribirle al bot y ver getUpdates)
Sin ellos solo imprime el mensaje (asi se puede probar a mano).

Uso:
    python avisar.py --titulo "Guias de horarios" --estado success --url <enlace a la corrida>
    python avisar.py ... --siempre      # manda el mensaje aunque no haya cambios ni fallos
"""

import argparse
import html
import os
import sys

import requests

from reporte import leer

EDITOR = os.environ.get("SITIO_URL", "").rstrip("/") + "/#editor"  # para corregir a mano los planes que no se pueden leer
EDITOR_CAL = EDITOR + "/calendario"  # y las fechas del calendario institucional
MAX = 3900  # Telegram acepta hasta 4096 caracteres por mensaje
LISTA = 6  # cuantos elementos de cada lista se muestran


def lista(titulo, cosas):
    if not cosas:
        return []
    lineas = [f"{titulo} ({len(cosas)}):"] + [f"  • {html.escape(c)}" for c in cosas[:LISTA]]
    if len(cosas) > LISTA:
        lineas.append(f"  • y {len(cosas) - LISTA} más")
    return lineas


def armar(entradas, titulo, estado, url, nota=""):
    partes, hay_cambios, hay_fallos = [], False, estado not in ("success", "")
    for e in entradas:
        nombre = f"<b>{html.escape(e.get('u', ''))}</b>"
        if e.get("tipo") == "scraper":
            if not e.get("ok"):
                hay_fallos = True
                n = e.get("intentos", 1)
                partes.append(f"❌ {nombre}: el scraper falló{f' tras {n} intentos' if n > 1 else ''}; se usan los datos anteriores")
            elif e.get("intentos", 1) > 1:
                partes.append(f"⚠️ {nombre}: el scraper funcionó al intento {e['intentos']}")
            continue
        if e.get("error"):
            hay_fallos = True
            partes.append(f"❌ {nombre}: {html.escape(e['error'])}")
            continue
        if e.get("tipo") == "calendario-ucr":
            # avisos del vigia de la UCR: calendario nuevo, modificacion, PDF nuevo o quitado
            nombres = {"calendario": "Calendario nuevo", "modificacion": "Modificación", "especial": "Calendario especial",
                       "pdf": "PDF nuevo", "quitado": "Ya no está en el sitio"}
            for n in e.get("novedades", []):
                hay_cambios = True
                pdfs = f" ({html.escape(', '.join(n['pdfs']))})" if n.get("pdfs") else ""
                partes.append(f"📅 {nombre} · {nombres.get(n['tipo'], n['tipo'])}: "
                              f'<a href="{html.escape(n["url"])}">{html.escape(n["titulo"])}</a>{pdfs}')
            for x in e.get("lectura", []):
                if x.get("manual"):
                    partes.append(f"✍️ {nombre} {x['anio']}: {x['fechas']} fechas escritas a mano (el PDF no pasó la validación: "
                                  f"{html.escape(x.get('motivo', ''))})")
                elif x.get("leido"):
                    partes.append(f"📅 {nombre} {x['anio']}: {x['fechas']} fechas leídas del PDF")
                else:
                    partes.append(f"📄 {nombre} {x['anio']}: se muestra el PDF ({html.escape(x.get('motivo', ''))})")
                if x.get("sospechosas"):
                    # pasan la validacion, pero se movieron distinto que el resto de su ciclo respecto del ano anterior:
                    # un error del PDF o una fila mal leida. Se corrigen a mano en el editor (no cuentan como novedad:
                    # el vigia diario no las repite; salen en el aviso del mes y cuando hay otra novedad)
                    partes.append("\n".join(lista(f"Fechas raras respecto de {x['anio'] - 1} (revisar en el PDF)", x["sospechosas"])
                                            + [f'<a href="{EDITOR_CAL}/ucr/{x["anio"]}">Corregir en el editor</a>']))
            # una modificacion nueva no se lee sola: se aplica a mano en el editor
            mods = [n for n in e.get("novedades", []) if n["tipo"] in ("modificacion", "pdf")]
            if mods:
                partes.append(f'✍️ Aplicar las modificaciones en el <a href="{EDITOR_CAL}/ucr">editor del calendario</a>')
            continue
        if e.get("tipo") == "calendario-correcciones":
            r = e.get("resumen", [])
            hechas = [f"{x['anio']}: " + ("el año entero a mano" if x.get("reemplazar") else
                      ", ".join(f"{n} {t}" for n, t in ((x["cambiadas"], "corregidas"), (x["quitadas"], "quitadas"), (x["agregadas"], "agregadas")) if n))
                      for x in r]
            avisos = e.get("avisos", [])
            hay_fallos |= bool(avisos)
            nombres = {"conflicto": "cambió en la universidad", "huerfana": "ya no existe"}
            partes.append("\n".join([f"{'⚠️' if avisos else '✍️'} {nombre}: correcciones manuales del calendario"]
                                    + lista("Aplicadas", hechas)
                                    + lista("Revisar la corrección", [f"{a['anio']} ({nombres.get(a['tipo'], a['tipo'])}): {a['texto']}" for a in avisos])
                                    + ([f'<a href="{html.escape(e.get("editor", EDITOR_CAL))}">Abrir el editor del calendario</a>'] if avisos else [])))
            continue
        if e.get("tipo") == "calendario":
            retirados = e.get("retirados", [])
            partes.append(f"📅 {nombre}: {e.get('eventos', 0)} fechas en el calendario"
                          + (f" (ya no publica {', '.join(map(str, retirados))}: sale de la página, queda en el archivo)" if retirados else ""))
            continue
        if e.get("tipo") == "guias":
            cambios = [k for k in ("nuevas", "actualizadas", "conservadas", "retiradas", "restauradas", "completadas") if e.get(k)]
            hay_cambios |= bool(cambios)
            hay_fallos |= bool(e.get("restauradas") or e.get("completadas") or e.get("fallo"))
            cab = f"{'⚠️' if e.get('fallo') or e.get('restauradas') else '📚'} {nombre}: {e.get('guias', 0)} guías publicadas"
            partes.append("\n".join([cab]
                                    + lista("Nuevas", e.get("nuevas", []))
                                    + lista("Actualizadas", e.get("actualizadas", []))
                                    + lista("Ya no las publica la universidad (se conservan un año)", e.get("conservadas", []))
                                    + lista("Retiradas de la página (más de un año)", e.get("retiradas", []))
                                    + lista("Datos sospechosos: se publicó la versión anterior", e.get("restauradas", []))
                                    + lista("Completadas con datos anteriores", e.get("completadas", []))))
        elif e.get("tipo") == "planes":
            cambios = e.get("nuevos", []) + e.get("cambiaron", []) + e.get("quitados", [])
            hay_cambios |= bool(cambios)
            problemas = e.get("fallidos") or e.get("sospechosos") or e.get("errores") or e.get("desactualizadas")
            hay_fallos |= bool(problemas)
            cab = f"{'⚠️' if problemas else '🎓'} {nombre}: {e.get('carreras', 0)} carreras, {e.get('planes', 0)} planes"
            # un PDF con otro formato no se arregla solo: se corrige a mano en el editor
            formato = [x for x in e.get("errores", []) if "formato" in x.lower()]
            otros = [x for x in e.get("errores", []) if x not in formato]
            partes.append("\n".join([cab]
                                    + lista("Planes nuevos", e.get("nuevos", []))
                                    + lista("Planes que cambiaron", e.get("cambiaron", []))
                                    + lista("Planes que ya no aparecen", e.get("quitados", []))
                                    + lista("PDF con un formato que el scraper no reconoce (corregir en el editor)", formato)
                                    + lista("Errores al leer", otros)
                                    + lista("No se pudieron leer (se usa el anterior)", e.get("fallidos", []))
                                    + lista("Datos sospechosos (se usa el anterior)", e.get("sospechosos", []))
                                    + lista("Corregidos a mano", e.get("corregidos", []))
                                    + lista("Cambiaron en la universidad desde su corrección manual: revisarla", e.get("desactualizadas", []))
                                    + ([f'<a href="{EDITOR}">Abrir el editor de planes</a>'] if formato or e.get("desactualizadas") else [])))
    if estado == "failure":
        partes.append("❌ La corrida terminó con error: revisa el registro.")
    elif estado == "cancelled":
        partes.append("⚠️ La corrida se canceló.")
    if nota:
        partes.append(f"🔁 {html.escape(nota)}")
    icono = "❌" if hay_fallos else ("🔄" if hay_cambios else "✅")
    texto = "\n\n".join([f"{icono} <b>{html.escape(titulo)}</b>"] + partes
                        + ([f'<a href="{html.escape(url)}">Ver la corrida</a>'] if url else []))
    if len(texto) > MAX:
        texto = texto[:MAX].rsplit("\n", 1)[0] + "\n…"
    return texto, hay_cambios, hay_fallos


def main():
    ap = argparse.ArgumentParser(description="Manda el resumen de la corrida por Telegram")
    ap.add_argument("--titulo", required=True)
    ap.add_argument("--estado", default="success", help="job.status de GitHub Actions")
    ap.add_argument("--url", default="")
    ap.add_argument("--resumen", default=os.environ.get("RESUMEN_CORRIDA", ""))
    ap.add_argument("--nota", default="", help="linea extra al final (por ejemplo, que se va a reintentar)")
    ap.add_argument("--siempre", action="store_true", help="avisar aunque no haya cambios ni fallos")
    args = ap.parse_args()

    texto, cambios, fallos = armar(leer(args.resumen) if args.resumen else [], args.titulo, args.estado, args.url, args.nota)
    print(texto)
    if not (cambios or fallos or args.siempre):
        print("Sin cambios ni fallos: no se avisa.")
        return
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print("::notice::Sin TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID: no se envia la notificacion")
        return
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=30,
                          json={"chat_id": chat, "text": texto, "parse_mode": "HTML", "disable_web_page_preview": True})
        r.raise_for_status()
    except requests.RequestException as ex:
        # una notificacion que falla no debe tumbar la corrida
        print(f"::warning::No se pudo enviar la notificacion de Telegram: {ex}", file=sys.stderr)


if __name__ == "__main__":
    main()
