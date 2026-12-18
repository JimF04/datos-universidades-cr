# datos-universidades-cr

Scrapers y almacén de datos académicos públicos de universidades públicas de Costa Rica (UCR, TEC y UNA):
guías de horarios, planes de estudio y calendario institucional. Todo se genera con GitHub Actions y se
guarda en la rama `datos`, en JSON. Los datos son información pública de las propias universidades; este
repositorio no está afiliado a ninguna. Licencia MIT.

## Qué hay

- `scraper/`: un scraper por universidad y tipo de dato, las revisiones que evitan publicar datos
  sospechosos (`conservar.py`) y las correcciones manuales (`scraper/correcciones/`).
- `.github/workflows/`: los workflows que corren todo.
- Rama `datos`: lo generado. `guias/<u>/` (lo publicado y respaldo de la próxima corrida), `archivo/<u>/`
  (la última versión de toda guía vista, para siempre), `calendario/`, `planes/<u>/` y `planes-pdf/<u>/`
  (copias de los PDF oficiales).

| Workflow | Cuándo | Qué hace |
|---|---|---|
| `guias.yml` | Todos los días, 5:23 hora de Costa Rica | Guías de horarios de las tres universidades, revisión y respaldo |
| `reintento.yml` | Lo lanza `guias.yml` si un scraper falla | Espera 15 min y reintenta solo lo que falló |
| `calendario.yml` | Día 1 de cada mes; la UCR a diario | Calendario institucional |
| `planes.yml` | 1 de enero, abril, julio y octubre | Planes de estudio |
| `telegram.yml` | Cada 12 horas (se salta si hay un bot activo) | Lee correcciones mandadas a un bot de Telegram |
| `pruebas.yml` | Al cambiar el lector del calendario | Pruebas con PDF reales |
| `latido.yml` | Día 7 de cada mes | Un commit para que GitHub no desactive los workflows por inactividad |

Cuando hay datos nuevos, los workflows avisan al repositorio que los consume con un `repository_dispatch`.

## Cómo decide `conservar.py`

Después de cada scraper de guías, compara lo nuevo con la guía anterior del almacén (o, en la primera corrida,
con `SITIO_URL` si está definido). Cada reemplazo queda como advertencia en el resumen y en el aviso de Telegram.

- Una guía que quedó vacía o que perdió más del 30 % de sus cursos (con 20 o más antes) se reemplaza por la anterior.
- Si el scraper falló, se agregan solo los cursos que faltan (por ejemplo, una escuela del TEC que falló).
- Una guía anterior que no vino se sigue publicando durante un año desde la última vez que la universidad la mostró (`vigente: false` si ya no la muestra); después sale de lo publicado y queda en `archivo/`.
- El orden del índice importa: quien consume los datos elige el ciclo por defecto según ese orden.

## Reintentos

`guias.yml` corre cada scraper una sola vez, para publicar rápido. Si uno falla, se conservan sus datos anteriores
y se lanza `reintento.yml`, que espera 15 minutos y vuelve a correr solo esos scrapers (hasta 3 intentos, esperando 5 y 10
minutos). Si trae algo nuevo, guarda la rama `datos` y avisa de nuevo. No se relanza a sí mismo. Todos los workflows
que escriben la rama `datos` comparten un grupo de concurrencia.

## Planes de estudio

- Cada plan que no se pudo leer conserva su archivo anterior. Si falla la lista de carreras (o viene con menos del 70 % de las que había), todo queda como estaba y se reintenta hasta 3 veces. Un plan con menos de la mitad de sus cursos se toma como sospechoso y se conserva el anterior.
- Las correcciones manuales (`scraper/correcciones/<u>/`) se aplican en cada corrida; si la universidad cambia el plan después, se avisa por Telegram para revisarla. Formato en `scraper/correcciones/README.md`.
- `planes_ucr.py --aceptar-cambios` acepta planes con muchos menos cursos que antes, para regenerar después de mejorar el scraper a propósito.
- UNA: publica cada parte de una carrera en un PDF aparte; `unir_pdfs` (`planes_una.py`) los junta en un plan por carrera.
- `planes_ucr.py` y `planes_una.py` guardan una copia de cada PDF oficial con `--copias` (en `datos/planes-pdf/<u>/`).
- Requisitos de la UNA: se guardan en un cache (`scraper/cache/`, persistido por GitHub Actions); cada corrida consulta solo los cursos nuevos y un lote de los más viejos (más de 28 días, hasta 400).

## Uso local

```
pip install -r scraper/requirements.txt
python scraper/ucr.py                    # guías de la UCR, en salida/data/ucr
python scraper/tec.py
python scraper/una.py [--sin-requisitos | --refrescar-requisitos]
python scraper/conservar.py ucr [--fallo] [--datos carpeta] [--almacen datos]
python scraper/planes_tec.py             # planes, en salida/planes
python -m pytest scraper/pruebas
```

`SALIDA_DIR` cambia la carpeta de salida de las guías y el calendario (por defecto `salida/`) y `PLANES_DIR`
la de los planes. `ucr`, `tec` y `una` aceptan `--crudo archivo.json` (guardar lo descargado) y
`--desde archivo.json` (exportar sin descargar).

## Configuración en GitHub (Settings > Secrets and variables > Actions)

Secretos: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `BOT_ADMINS`, `DEPLOY_TOKEN` y `DEPLOY_REPO`
(`usuario/repositorio` que recibe el aviso de datos nuevos); opcional `SITIO_URL`.
Variable: `BOT_ACTIVO` (`true` si un bot recibe las correcciones al instante).

## Limitaciones

Los datos dependen de los sitios de cada universidad: si uno cambia su formato, el scraper falla o lee mal, y
`conservar.py` publica entonces los datos anteriores de esa guía hasta corregirlo. Los posgrados de la UCR no
publican la lista de cursos; el repositorio de planes de la UNA no incluye todas las carreras.
