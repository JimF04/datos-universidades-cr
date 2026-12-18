"""
Pruebas del lector de la UCR con los PDF reales (pruebas/ucr/<ano>.pdf) y filas revisadas a mano contra el
documento (pruebas/ucr/<ano>.json). Cada arreglo del lector tiene que seguir pasando estas pruebas.

    cd scraper && python -m pytest pruebas
"""

import json
from functools import cache
from pathlib import Path

import pytest

import calendario_ucr as ucr

CARPETA = Path(__file__).resolve().parent / "ucr"
ANIOS = sorted(int(p.stem) for p in CARPETA.glob("*.json"))


@cache
def filas(anio):
    return ucr.leer_pdf(CARPETA / f"{anio}.pdf", anio)


def esperado(anio):
    return json.loads((CARPETA / f"{anio}.json").read_text(encoding="utf-8"))


def coincide(fila, e):
    titulo = fila["titulo"] == e["titulo"] if "titulo" in e else e["titulo_contiene"] in fila["titulo"]
    return fila["pagina"] == e["pagina"] and titulo


@pytest.mark.parametrize("anio", ANIOS)
def test_pasa_la_validacion(anio):
    ok, motivos = ucr.validar(filas(anio), anio)
    assert ok, motivos
    assert len(filas(anio)) >= esperado(anio)["minimo_fechas"]


@pytest.mark.parametrize("anio", ANIOS)
def test_filas_revisadas_a_mano(anio):
    faltan = []
    for e in esperado(anio)["filas"]:
        candidatas = [f for f in filas(anio) if coincide(f, e)]
        if not any(f["periodo"] == e["periodo"] and f["desde"] == e["desde"] and f["hasta"] == e["hasta"] for f in candidatas):
            leidas = [(f["periodo"], f["desde"], f["hasta"]) for f in candidatas]
            faltan.append(f"p. {e['pagina']} {e.get('titulo') or e['titulo_contiene']!r} {e['periodo']} {e['desde']}..{e['hasta']}; se leyo {leidas}")
    assert not faltan, "\n".join(faltan)


def cruzar(lista, paginas=None):
    """I Ciclo <-> II Ciclo (en todo el PDF o solo en algunas paginas): una columna leida en el lugar de otra"""
    cambio = {"I Ciclo": "II Ciclo", "II Ciclo": "I Ciclo"}
    return [{**f, "periodo": cambio.get(f["periodo"], f["periodo"])} if paginas is None or f["pagina"] in paginas else f for f in lista]


@pytest.mark.parametrize("anio", ANIOS)
def test_columnas_cruzadas_no_pasan(anio):
    ok, motivos = ucr.validar(cruzar(filas(anio)), anio)
    assert not ok
    assert any("fuera de su mes" in m for m in motivos)


def test_columnas_cruzadas_en_pocas_paginas_no_pasan():
    # solo en las tablas de Medicina y Marina Civil (paginas 14 y 15): las anclas lo notan
    assert not ucr.validar(cruzar(filas(2027), {14, 15}), 2027)[0]
    # solo en una pagina sin anclas: lo nota la comparacion con el ano anterior
    assert ucr.validar(cruzar(filas(2027), {9}), 2027)[0]
    assert not ucr.validar(cruzar(filas(2027), {9}), 2027, filas(2026), 2026)[0]


def test_comparacion_con_el_ano_anterior():
    ok, motivos = ucr.validar(filas(2027), 2027, filas(2026), 2026)
    assert ok, motivos
    # los cuatrimestres se corrieron 4 meses en 2027 (cambio real, todo el periodo): no cuenta como movida.
    # Las que quedan sospechosas son errores del propio PDF 2027
    _, comparadas, movidas = ucr.comparar_anterior(filas(2027), 2027, filas(2026), 2026)
    assert comparadas > 200
    assert sorted((p, d) for p, _, d, _ in movidas) == [("I Ciclo", "2027-06-26"), ("I Ciclo", "2027-12-31"), ("III Ciclo", "2027-08-04")]


def test_anclas_faltantes():
    sin_lecciones = [f for f in filas(2027) if "lecciones" not in f["titulo"].lower()]
    motivos = ucr.revisar_anclas(sin_lecciones, 2027)
    assert motivos and "no aparecen" in motivos[0]
