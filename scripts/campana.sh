#!/usr/bin/env bash
# Uso: campana.sh [--lista] [ESCENARIO ...]
# Corre la campaña de experimentos (E1 a E5 y el control H6) con sus repeticiones.
#   sin argumentos      corre todo lo que falte, en el orden de la tabla
#   ESCENARIO ...       solo esos; vale el nombre completo (e2-3rep) o un prefijo (e2, e4, h6)
#   --lista             muestra cada escenario, sus repeticiones válidas y el tiempo que falta
# Se puede detener con Ctrl+C y retomar después: cuenta las corridas válidas que ya
# hay en resultados/<escenario>/ y solo corre las que faltan. Una corrida abortada
# por calor, sin medir o con el fallo cancelado no cuenta y se repite.
# Antes de cada corrida revisa que el turbo esté apagado y la frecuencia fija.
# Para correrla por partes, con descanso del equipo entre una y otra, se pasan prefijos:
#   campana.sh e3   →   campana.sh e4   →   campana.sh e5 h6
# Tras cada corrida fuerza la escritura a disco y deja una copia de su escenario en
# RESPALDO (por omisión ~/Respaldos/BlackjackDistribuido/campana-<versión>), de modo que
# si el equipo se apaga solo se pierde la corrida en curso. Una corrida cortada así (sin
# verificación ni marca de por qué terminó) se aparta a resultados/cortadas/ al retomar.
set -euo pipefail
source "$(dirname "$0")/comun.sh"

# ---- Tabla de escenarios ----
# escenario NOMBRE REPETICIONES RÉPLICAS IDEMPOTENCIA [NOMBRE=valor ...]
# Comunes a todos: 15 s de calentamiento y 0.5 s de pausa entre acciones.
COMUNES=(PAUSA_S=0.5 CALENTAMIENTO_S=15)
nombres=(); repeticiones=(); replicas_de=(); modos=(); argumentos=()
escenario() {
  nombres+=("$1"); repeticiones+=("$2"); replicas_de+=("$3"); modos+=("$4"); shift 4
  local IFS=$'\x1f'; argumentos+=("$*")   # separador que no aparece en los valores
}

# E1 (línea base): carga moderada, la mayor con menos del 5 % de periodos frenados
escenario e1 5 1 on VUS=4 DURACION_S=60
# E2 (escalabilidad): la misma carga saturante con 1, 2 y 3 réplicas
for n in 1 2 3; do escenario "e2-${n}rep" 5 "$n" on VUS=45 DURACION_S=60; done
# E3 (concurrencia): 2 réplicas, carga creciente; el 30 % de las partidas manda dos
# pedir simultáneos con la misma versión (un doble clic), que es lo que pone a
# prueba el bloqueo y la versión, puesto que un jugador nunca los manda por sí solo
for v in 10 25 50 100 200; do escenario "e3-${v}vus" 5 2 on VUS="$v" DURACION_S=60 CONCURRENTES=0.3; done
# E4 (fallo de instancia): se elimina un pod del procesador a mitad de la medición.
# La caída ordenada lleva 3 repeticiones: se recupera igual de rápido que la forzada
for n in 1 3; do
  escenario "e4-${n}rep-forzada"  5 "$n" on VUS=8 DURACION_S=120 "FALLO=procesador forzada" FALLO_S=60
  escenario "e4-${n}rep-ordenada" 3 "$n" on VUS=8 DURACION_S=120 "FALLO=procesador ordenada" FALLO_S=60
done
# E5 (persistencia): 3 réplicas; se reinician los procesadores o se tira PostgreSQL
escenario e5-procesador 5 3 on VUS=8 DURACION_S=120 "FALLO=procesador reinicio" FALLO_S=60
escenario e5-postgres   5 3 on VUS=8 DURACION_S=120 "FALLO=postgres forzada" FALLO_S=60
# H6 (control de idempotencia): lo mismo que E5 sin la clave; es una demostración,
# por eso lleva 3 repeticiones
escenario h6-procesador 3 3 off VUS=8 DURACION_S=120 "FALLO=procesador reinicio" FALLO_S=60
escenario h6-postgres   3 3 off VUS=8 DURACION_S=120 "FALLO=postgres forzada" FALLO_S=60

# ---- Funciones ----

# Una corrida cuenta si terminó completa: tiene resumen y verificación, y no quedó
# marcada como abortada, interrumpida, sin medir o con el fallo cancelado
corrida_valida() {
  [ -s "$1/resumen.txt" ] && [ -s "$1/verificacion.csv" ] \
    && ! grep -qE '^(abortada|interrumpida|sin_medir|fallo_cancelado):' "$1/parametros.txt"
}
validas() {
  local n=0 d
  for d in "$RAIZ/resultados/$1"/*/; do [ -d "$d" ] && corrida_valida "$d" && n=$((n + 1)); done
  echo "$n"
}
# Segundos de una corrida: calentamiento + medición + ~15 s de preparación y verificación
segundos_por_corrida() {
  local IFS=$'\x1f' par d=0
  for par in ${argumentos[$1]}; do [[ $par == DURACION_S=* ]] && d=${par#*=}; done
  echo $(( 15 + d + 15 ))
}
seleccionado() {   # $1 = índice; sin filtros se seleccionan todos
  local f
  [ "${#filtros[@]}" -eq 0 ] && return 0
  for f in "${filtros[@]}"; do [[ ${nombres[$1]} == "$f" || ${nombres[$1]} == "$f"-* ]] && return 0; done
  return 1
}
modo_actual() {   # off solo si el Deployment sobrescribe la variable (idempotencia.sh off)
  local v; v=$(k get deploy procesador -o jsonpath='{.spec.template.spec.containers[0].env[?(@.name=="IDEMPOTENCIA")].value}')
  [ "$v" = off ] && echo off || echo on
}
# Una corrida cortada (el equipo se apagó o se colgó a la mitad) no llegó a la
# verificación ni dejó marca de por qué terminó; se aparta para que el análisis solo
# vea corridas terminadas, pero se conserva como evidencia
apartar_cortadas() {   # $1 = escenario
  local d destino="$RAIZ/resultados/cortadas/$1"
  for d in "$RAIZ/resultados/$1"/*/; do
    [ -d "$d" ] || continue
    [ -s "$d/verificacion.csv" ] && continue
    grep -qE '^(abortada|interrumpida|sin_medir|fallo_cancelado):' "$d/parametros.txt" 2>/dev/null && continue
    mkdir -p "$destino"
    mv "$d" "$destino/" && msg "$1: corrida cortada $(basename "$d") apartada en resultados/cortadas/$1"
  done
}
# Escribe a disco lo que está en memoria y copia el escenario al respaldo. Sin esto, ext4
# puede tardar hasta ~30 s en escribir lo recién creado y un apagado lo deja vacío
respaldar() {   # $1 = escenario
  mkdir -p "$respaldo"
  { tar -cf "$respaldo/$1.tar.tmp" -C "$RAIZ/resultados" "$1" && mv "$respaldo/$1.tar.tmp" "$respaldo/$1.tar" \
      && cp "$registro" "$respaldo/"; } || msg "AVISO: no se pudo respaldar $1 en $respaldo"
  sync -f "$RAIZ/resultados"; sync -f "$respaldo"
}
revisar_equipo() {
  local ok=0
  if [ "$(cat /sys/devices/system/cpu/intel_pstate/no_turbo 2>/dev/null)" = 0 ]; then
    msg "ERROR: turbo encendido. Apágalo con: echo 1 | sudo tee /sys/devices/system/cpu/intel_pstate/no_turbo"; ok=1
  fi
  if ! frecuencia_fija; then
    msg "ERROR: frecuencia de la CPU libre. Fíjala con: $(comando_fijar_frecuencia)"; ok=1
  fi
  return "$ok"
}

# ---- Argumentos ----
lista=false; filtros=()
for a in "$@"; do
  case "$a" in
    --lista) lista=true ;;
    -*) sed -n '2,16p' "$0"; exit 1 ;;
    *) filtros+=("$a") ;;
  esac
done
for f in "${filtros[@]}"; do
  encontrado=false
  for i in "${!nombres[@]}"; do [[ ${nombres[$i]} == "$f" || ${nombres[$i]} == "$f"-* ]] && encontrado=true; done
  $encontrado || { msg "Escenario desconocido: $f"; exit 1; }
done

# ---- Lista ----
if $lista; then
  total=0
  printf "%-18s %-9s %-8s %-6s %s\n" ESCENARIO VÁLIDAS RÉPLICAS CLAVE "FALTA (min)"
  for i in "${!nombres[@]}"; do
    seleccionado "$i" || continue
    hechas=$(validas "${nombres[$i]}"); faltan=$(( repeticiones[i] - hechas )); [ "$faltan" -gt 0 ] || faltan=0
    s=$(( faltan * $(segundos_por_corrida "$i") )); total=$((total + s))
    printf "%-18s %-9s %-8s %-6s %s\n" "${nombres[$i]}" "$hechas/${repeticiones[$i]}" "${replicas_de[$i]}" "${modos[$i]}" "$(( (s + 59) / 60 ))"
  done
  echo "Tiempo estimado de lo que falta: $(( total / 3600 )) h $(( total % 3600 / 60 )) min"
  exit 0
fi

# ---- Campaña ----
revisar_equipo || exit 1
esperar_cadena || { msg "El clúster no responde; corre scripts/preparar_entorno.sh"; exit 1; }
registro="$RAIZ/resultados/campana.log"
mkdir -p "$RAIZ/resultados"
respaldo=${RESPALDO:-$HOME/Respaldos/BlackjackDistribuido/campana-$(imagen_viva procesador | cut -d: -f2)}
msg "Imágenes: $(imagen_viva api), $(imagen_viva procesador). Registro de la campaña en resultados/campana.log"
msg "Respaldo de cada escenario en $respaldo"

# Al terminar, de cualquier forma, la idempotencia vuelve a on
restaurar() { [ "$(modo_actual 2>/dev/null)" = off ] && "$RAIZ/scripts/idempotencia.sh" on || true; }
trap restaurar EXIT

for i in "${!nombres[@]}"; do
  seleccionado "$i" || continue
  nombre=${nombres[$i]}; meta=${repeticiones[$i]}
  apartar_cortadas "$nombre"
  hechas=$(validas "$nombre")
  [ "$hechas" -lt "$meta" ] || { msg "$nombre: completo ($hechas/$meta)"; continue; }

  [ "$(replicas procesador)" = "${replicas_de[$i]}" ] || "$RAIZ/scripts/escalar.sh" "${replicas_de[$i]}"
  [ "$(modo_actual)" = "${modos[$i]}" ] || "$RAIZ/scripts/idempotencia.sh" "${modos[$i]}"
  IFS=$'\x1f' read -r -a args <<< "${argumentos[$i]}"

  intentos=0
  while [ "$hechas" -lt "$meta" ]; do
    # Tope de intentos para no repetir sin fin si algo falla siempre (p. ej. el calor)
    if [ "$intentos" -ge $(( meta * 2 )) ]; then
      msg "ERROR: $nombre no completó sus repeticiones en $intentos intentos; revisa resultados/$nombre"; exit 1
    fi
    revisar_equipo || exit 1
    intentos=$((intentos + 1))
    msg "== $nombre: repetición $((hechas + 1)) de $meta (intento $intentos)"
    "$RAIZ/scripts/jugar.sh" "$nombre" "${COMUNES[@]}" "${args[@]}" || { msg "jugar.sh falló o se interrumpió; la campaña se detiene"; exit 1; }
    ultima=$(ls -d "$RAIZ/resultados/$nombre"/*/ | tail -1)
    if corrida_valida "$ultima"; then estado=valida; else estado=no_cuenta; fi
    # Cuenta, porque terminó completa, pero queda señalada: un reinicio es un hallazgo
    if [ "$estado" = valida ] && grep -qE '^reinicios: .*=[1-9]' "$ultima/parametros.txt"; then
      estado=valida_con_reinicios; msg "AVISO: $nombre $(basename "$ultima") tuvo reinicios de contenedores"
    fi
    echo "$(ahora),$nombre,$(basename "$ultima"),$estado" >> "$registro"
    respaldar "$nombre"
    [ "$estado" = valida ] || msg "$nombre: la corrida $(basename "$ultima") no cuenta y se repite"
    hechas=$(validas "$nombre")
  done
done
msg "Campaña terminada para lo seleccionado. Revisa el avance con: scripts/campana.sh --lista"
