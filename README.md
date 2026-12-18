# datos-universidades-cr

Scrapers y almacén de datos académicos públicos de universidades públicas de Costa Rica (UCR, TEC y UNA):
guías de horarios, planes de estudio y calendario institucional. Todo se genera con GitHub Actions y se
guarda en la rama `datos`, en JSON.

## Contenido

- `scraper/`: un scraper por universidad y tipo de dato, más las revisiones que evitan publicar datos
  sospechosos (`conservar.py`) y las correcciones manuales (`scraper/correcciones/`).
- `.github/workflows/`: `guias.yml` (diario), `calendario.yml`, `planes.yml` (trimestral), `reintento.yml`,
  `telegram.yml`, `pruebas.yml` y `latido.yml`.
- Rama `datos`: `guias/<u>/`, `calendario/`, `planes/<u>/` y las copias de los PDF oficiales.

## Uso local

```
pip install -r scraper/requirements.txt
python scraper/ucr.py        # deja el resultado en salida/data/ucr
python -m pytest scraper/pruebas
```

`SALIDA_DIR` cambia la carpeta de salida (por defecto `salida/`).

## Configuración en GitHub (Settings > Secrets and variables > Actions)

Secretos: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `BOT_ADMINS`, `DEPLOY_TOKEN` y `DEPLOY_REPO`
(para avisar por `repository_dispatch` de que hay datos nuevos); opcionales `SITIO_URL`.
Variable: `BOT_ACTIVO` (`true` si un bot recibe las correcciones al instante).

Los datos son información pública de las propias universidades; este repositorio no está afiliado a ninguna.
