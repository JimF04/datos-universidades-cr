"""
Lectura de tablas de planes de estudio en PDF (UCR y UNA), por coordenadas.

Los PDF vienen de Excel o Word: como texto plano las columnas se desordenan, pero cada palabra
tiene su posicion. Se agrupan las palabras en filas por su altura (y) y en columnas por la
posicion de los encabezados de la tabla (CODIGO, NOMBRE, REQUISITOS, CREDITOS...).
"""

import re

import pymupdf

from planes_comun import sin_tildes


def palabras(pagina):
    """[(x0, y0, x1, y1, texto)] de una pagina, en orden de lectura."""
    return [(w[0], w[1], w[2], w[3], w[4]) for w in pagina.get_text("words")]


def filas(ws, tolerancia=2.5):
    """Agrupa palabras por altura: [(y, [palabras ordenadas por x])]."""
    resultado = []
    for w in sorted(ws, key=lambda w: (w[1], w[0])):
        centro = (w[1] + w[3]) / 2
        if resultado and abs(resultado[-1][0] - centro) <= tolerancia:
            resultado[-1][1].append(w)
        else:
            resultado.append([centro, [w]])
    return [(y, sorted(fila, key=lambda w: w[0])) for y, fila in resultado]


def texto(fila):
    return " ".join(w[4] for w in fila)


def normal(t):
    return sin_tildes(t).upper()


def abrir(datos):
    return pymupdf.open(stream=datos, filetype="pdf")


def texto_pagina(pagina):
    return "\n".join(texto(f) for _, f in filas(palabras(pagina)))


def entre(fila, x_ini, x_fin):
    """Palabras de la fila cuyo centro cae en [x_ini, x_fin)."""
    return [w for w in fila if x_ini <= (w[0] + w[2]) / 2 < x_fin]


ROMANO = re.compile(r"^(I|II|III|IV|V|VI|VII|VIII|IX|X|XI|XII)$")
