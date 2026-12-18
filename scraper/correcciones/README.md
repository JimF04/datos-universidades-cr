# Correcciones manuales de planes de estudio

Cuando una universidad cambia el formato de un PDF (o el scraper lee mal un plan), el plan se corrige a mano
y la corrección se guarda aquí. Los scrapers de planes (UCR, TEC y UNA) la aplican en **cada** corrida, así
que no se pierde cuando se vuelven a leer los planes.

## Cómo corregir un plan

1. Abre el editor de planes (la dirección está en el aviso de Telegram de cada corrida).
2. Elige la universidad y el plan. Las carreras cuyo PDF no se pudo leer salen arriba, en
   "Sin plan": el editor deja escribir su plan desde cero.
3. Corrige lo necesario (niveles, cursos, créditos, requisitos, listas de optativos), revisa la vista
   previa en PDF y escribe el motivo.
4. **Descargar corrección** baja `<id del plan>.json`. Guárdalo en `scraper/correcciones/<u>/`
   (`ucr`, `tec` o `una`) y súbelo al repositorio.
5. Se aplica en la próxima corrida de **Planes de estudio** (GitHub Actions); se puede correr a mano.

## Formato

```json
{
  "plan": "filosofia",
  "universidad": "ucr",
  "fecha": "2026-11-27",
  "motivo": "El PDF cambió de formato",
  "base": "5b9009f2d78c",
  "datos": { "carrera": "...", "nombre": "...", "grado": "...", "niveles": [...], "optativos": [...] }
}
```

- `datos` reemplaza los campos del plan que leyó el scraper (o del anterior, si no se pudo leer).
- `base` es la huella del plan tal como lo leyó el scraper cuando se hizo la corrección. Si la universidad
  cambia ese plan, la huella ya no coincide: la corrección se sigue aplicando, pero el aviso de Telegram
  pide revisarla (puede que la universidad ya lo haya arreglado, o que haya cursos nuevos).
- El plan publicado queda marcado con `corregido: { fecha, motivo }`.
- Para quitar una corrección, se borra su archivo.

# Correcciones manuales del calendario institucional

Para corregir una fecha mal leída, aplicar una modificación de la UCR (son texto corrido: el lector no las
lee) o publicar a mano un año que el lector todavía no entiende. Se guardan en `calendario/<u>-<año>.json`
(uno por universidad y año: `ucr-2027.json`) y el scraper del calendario las aplica en **cada** corrida.


## Cómo corregir el calendario

1. Abre el editor del calendario desde el bot de Telegram (`/start`, **Abrir el editor del calendario**).
2. Elige la universidad y el año. A la par sale el PDF (UCR) o la página oficial, para copiar de ahí.
3. Corrige fechas, títulos, periodos o categorías; quita filas o agrega fechas nuevas. Con
   **Reemplazar todo el año**, el año entero sale de lo que escribas (lo leído se ignora).
4. Escribe el motivo y toca **Descargar corrección**: baja `<u>-<año>.json` con la corrección que ya
   existía más lo que cambiaste. Guárdalo en `scraper/correcciones/calendario/` y súbelo a `main`, o
   mándaselo al bot de Telegram. Dentro de Telegram, **Enviar corrección** lo guarda directo.
5. Al guardarse en `main` corre **Calendario institucional** (GitHub Actions) y se publica.

## Formato

```json
{
  "universidad": "ucr",
  "anio": 2026,
  "fecha": "2026-12-01",
  "motivo": "IV Modificación: graduaciones de Sedes Regionales hasta el 31 de octubre",
  "base": "776_6af392e1e16b6.pdf",
  "reemplazar": false,
  "cambiar": { "<id>": { "hasta": "2026-10-31", "base": "<título>|<desde>|<hasta>|<periodo>" } },
  "quitar": { "<id>": { "base": "<título>|<desde>|<hasta>|<periodo>", "titulo": "..." } },
  "agregar": [
    { "titulo": "...", "desde": "2026-10-26", "hasta": "2026-10-31", "periodo": "II Ciclo",
      "grupo": "...", "seccion": "...", "categoria": "graduaciones" }
  ]
}
```

- `id`: el de cada fecha publicada. No depende de las fechas (universidad, año, tabla, sección, periodo y
  título sin tildes), así que la corrección sigue encontrando su fila aunque la universidad la mueva. La
  misma actividad dos veces en la misma tabla y periodo lleva `#2`, `#3` (por fecha).
- `cambiar`: solo los campos que se corrigen (`titulo`, `desde`, `hasta`, `periodo`, `categoria`, `seccion`).
- `base` de cada fecha: lo que se había leído cuando se corrigió. Si la universidad la cambia, la corrección
  se sigue aplicando y Telegram pide revisarla. `base` del archivo: el PDF con que se trabajó (UCR).
- Si la fila corregida o quitada ya no existe, la corrección no se aplica y Telegram avisa.
- Las fechas agregadas se quedan mientras la universidad publique ese año. Un año que la universidad deja
  de publicar no muestra sus correcciones (el archivo queda).
- Cada fecha corregida o agregada sale marcada en la página ("corregida a mano", con el motivo).
- `reemplazar: true` publica el año entero desde `agregar`; en la UCR sirve también para un año cuyo PDF no
  pasa la validación (sale con las fechas manuales y el PDF plegado).
- Para quitar una corrección, se borra su archivo.
