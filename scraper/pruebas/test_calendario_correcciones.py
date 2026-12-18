"""
Pruebas de los ids estables y las correcciones manuales del calendario (calendario.py), sin red.

    cd scraper && python -m pytest pruebas
"""

import copy

import calendario as cal

URL = "https://ejemplo/2026"


def leer(desde_matricula="2026-02-12"):
    """Una lectura de mentira de la UCR 2026: lo que devolveria el lector"""
    ev = lambda t, d, h, p="I Ciclo", s="": cal.evento("UCR", t, d, h, 2026, URL, p, "Calendario", s)
    return cal.con_ids([
        ev("Matrícula ordinaria", desde_matricula, "2026-02-16"),
        ev("Matrícula ordinaria", "2026-07-16", "2026-07-20", "II Ciclo"),
        ev("Inicio de lecciones", "2026-03-09", "2026-03-09"),
        ev("Inicio de lecciones", "2026-03-09", "2026-03-09"),  # la misma fila en dos tablas iguales
        ev("Pago de aranceles", "2026-05-07", "2026-05-28"),
        ev("Pago de aranceles", "2026-06-17", "2026-06-17"),  # misma actividad, otras fechas
    ])


def fuentes(leido=True):
    return [{"anio": 2026, "url": URL, "nota": "", "pdf": "776_a.pdf", "leido": leido}]


def buscar(eventos, titulo, periodo="I Ciclo"):
    return [e for e in eventos if e["titulo"] == titulo and e.get("periodo") == periodo]


def test_ids_estables():
    a, b = leer(), leer(desde_matricula="2026-02-13")  # la universidad movio la matricula
    assert buscar(a, "Matrícula ordinaria")[0]["id"] == buscar(b, "Matrícula ordinaria")[0]["id"]
    assert len(buscar(a, "Inicio de lecciones")) == 1  # repetida: una vez
    pagos = sorted(buscar(a, "Pago de aranceles"), key=lambda e: e["desde"])
    assert pagos[1]["id"] == pagos[0]["id"] + "#2"
    # titulo con otras mayusculas, tildes o espacios: el mismo id
    assert cal.ident_evento("UCR", 2026, "g", "", "I Ciclo", "MATRÍCULA  Ordinaria") == \
        cal.ident_evento("UCR", 2026, "g", "", "I Ciclo", "matricula ordinaria")


def correccion(lectura, **extra):
    mat = buscar(lectura, "Matrícula ordinaria")[0]
    pago = sorted(buscar(lectura, "Pago de aranceles"), key=lambda e: e["desde"])[1]
    return {
        "universidad": "ucr", "anio": 2026, "fecha": "2026-12-01", "motivo": "IV Modificación", "base": "776_a.pdf",
        "cambiar": {mat["id"]: {"hasta": "2026-02-18", "base": cal.huella_evento(mat)}},
        "quitar": {pago["id"]: {"base": cal.huella_evento(pago), "titulo": pago["titulo"]}},
        "agregar": [{"titulo": "Graduaciones de Sedes Regionales", "desde": "2026-10-26", "hasta": "2026-10-31",
                     "periodo": "II Ciclo", "categoria": "graduaciones"}],
        **extra,
    }


def test_cambiar_quitar_agregar_y_sobrevive_a_otra_lectura():
    c = correccion(leer())
    for _ in range(2):  # cada corrida vuelve a leer: la correccion se aplica igual
        eventos, quitados, avisos, resumen = cal.aplicar_correcciones("UCR", leer(), fuentes(), {2026: c})
        mat = buscar(eventos, "Matrícula ordinaria")[0]
        assert mat["hasta"] == "2026-02-18"
        assert mat["corregido"] == {"fecha": "2026-12-01", "motivo": "IV Modificación", "antes": {"hasta": "2026-02-16"}}
        assert len(buscar(eventos, "Pago de aranceles")) == 1 and len(quitados) == 1
        nueva = buscar(eventos, "Graduaciones de Sedes Regionales", "II Ciclo")[0]
        assert nueva["corregido"]["agregada"] and nueva["categoria"] == "graduaciones" and nueva["id"].startswith("m-")
        assert not avisos
        assert resumen == [{"anio": 2026, "cambiadas": 1, "quitadas": 1, "agregadas": 1, "reemplazar": False}]


def test_cambio_en_la_fuente_avisa_y_se_aplica():
    c = correccion(leer())
    movida = leer(desde_matricula="2026-02-13")  # nueva version del PDF
    f = fuentes()
    f[0]["pdf"] = "776_b.pdf"
    eventos, _, avisos, _ = cal.aplicar_correcciones("UCR", movida, f, {2026: c})
    assert buscar(eventos, "Matrícula ordinaria")[0]["hasta"] == "2026-02-18"  # lo manual gana
    assert sorted(a["tipo"] for a in avisos) == ["conflicto", "conflicto"]  # el PDF y la fila


def test_huerfana_no_se_aplica():
    c = correccion(leer(), cambiar={"no-existe": {"titulo": "X"}}, quitar=["tampoco"])
    eventos, quitados, avisos, _ = cal.aplicar_correcciones("UCR", leer(), fuentes(), {2026: c})
    assert [a["tipo"] for a in avisos] == ["huerfana", "huerfana"]
    assert not quitados and not any(e["titulo"] == "X" for e in eventos)


def test_reemplazar_publica_un_ano_que_no_paso_la_validacion():
    c = {"fecha": "2026-12-01", "motivo": "Formato nuevo", "reemplazar": True,
         "agregar": [{"titulo": "Inicio de lecciones", "desde": "2026-03-09", "periodo": "I Ciclo"}]}
    f = fuentes(leido=False)
    eventos, _, _, resumen = cal.aplicar_correcciones("UCR", [], f, {2026: c})
    assert [e["titulo"] for e in eventos] == ["Inicio de lecciones"]
    assert f[0]["leido"] and f[0]["manual"] and f[0]["correccion"]["reemplazar"]
    # con lectura: lo leido se ignora
    eventos, _, _, _ = cal.aplicar_correcciones("UCR", leer(), fuentes(), {2026: c})
    assert len(eventos) == 1


def test_ano_retirado_no_muestra_sus_correcciones():
    c = correccion(leer())
    eventos, quitados, avisos, resumen = cal.aplicar_correcciones("UCR", leer(), [], {2026: c})
    assert not resumen and not quitados and not any(e.get("corregido") for e in eventos)


def test_leido_de_devuelve_lo_leido():
    lectura = leer()
    eventos, quitados, _, _ = cal.aplicar_correcciones("UCR", copy.deepcopy(lectura), fuentes(), {2026: correccion(lectura)})
    publicado = {"eventos": eventos, "quitados": quitados}
    clave = lambda l: sorted((e["id"], e["titulo"], e["desde"], e["hasta"]) for e in l)
    assert clave(cal.leido_de("UCR", publicado)) == clave(lectura)


def test_migrar_archivo():
    viejo = {"u": "UCR", "eventos": [
        {**e, "id": cal.ident("UCR", e["desde"]), "visto": "2026-11-01"} for e in leer()
    ] + [{**buscar(leer(desde_matricula="2026-02-13"), "Matrícula ordinaria")[0], "id": "viejo", "visto": "2026-11-20"}]}
    cal.migrar_archivo("UCR", viejo)
    assert viejo["ids"] == 2
    ids = {e["id"] for e in viejo["eventos"]}
    assert ids == {e["id"] for e in leer()}  # los ids nuevos, sin repetidos
    assert buscar(viejo["eventos"], "Matrícula ordinaria")[0]["desde"] == "2026-02-13"  # la ultima vista
