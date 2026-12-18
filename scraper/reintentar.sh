#!/usr/bin/env bash
# Corre un scraper hasta INTENTOS veces (3 por defecto), esperando cada vez mas entre intentos
# (ESPERA segundos, luego el doble...): las paginas de matricula a veces se caen un rato.
# Anota el resultado en el resumen de la corrida (RESUMEN_CORRIDA) para la notificacion.
#
# Uso: bash scraper/reintentar.sh UCR python scraper/ucr.py
set -u
nombre=$1
shift
intentos=${INTENTOS:-3}
espera=${ESPERA:-300}

anotar() {
  [ -n "${RESUMEN_CORRIDA:-}" ] && echo "{\"tipo\":\"scraper\",\"u\":\"$nombre\",\"ok\":$1,\"intentos\":$2}" >> "$RESUMEN_CORRIDA"
  return 0
}

for i in $(seq 1 "$intentos"); do
  if "$@"; then
    anotar true "$i"
    exit 0
  fi
  if [ "$i" -lt "$intentos" ]; then
    pausa=$((espera * i))
    echo "::warning::$nombre: el intento $i fallo; se reintenta en $((pausa / 60)) min"
    sleep "$pausa"
  fi
done
anotar false "$intentos"
exit 1
