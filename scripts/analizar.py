"""Uso: .venv/bin/python scripts/analizar.py [--sin-graficas]

Junta las corridas válidas de la campaña (resultados/e1, e2-*, e3-*, e4-*, e5-*,
h6-*) y escribe en resultados/analisis/:

  corridas.csv          una fila por corrida
  escenarios.csv        una fila por escenario, con la mediana de sus repeticiones
  resumen.md            las tablas de cada experimento
  e2_escalabilidad.png  rendimiento, latencia y CPU con 1, 2 y 3 réplicas
  e3_concurrencia.png   rendimiento y latencia al subir los usuarios virtuales
  e4_fallo.png          solicitudes por segundo antes y después de eliminar un pod
  e5_fallo.png          lo mismo al reiniciar los procesadores o tirar PostgreSQL

Una corrida es válida con el mismo criterio que campana.sh: tiene resumen.txt y
verificacion.csv, y no quedó marcada como abortada, interrumpida, sin medir o con
el fallo cancelado. Las corridas apartadas en resultados/cortadas no se leen.
Las gráficas necesitan matplotlib (requirements-dev.txt); con --sin-graficas solo
se escriben los CSV y el resumen.
"""
import csv
import gzip
import json
import re
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
RESULTADOS = RAIZ / "resultados"
SALIDA = RESULTADOS / "analisis"

ESCENARIO = re.compile(r"^(e[1-5]|h6)(-|$)")
MARCA_INVALIDA = re.compile(r"^(abortada|interrumpida|sin_medir|fallo_cancelado):", re.M)
# Las mismas que suma el resumen de cada corrida como violaciones de integridad
VIOLACIONES = [f"R{i}" for i in range(1, 9)] + [f"A{i}" for i in range(1, 5)] + ["P1", "D1"]
# Segundos tras el fallo en los que se buscan sus efectos (la medición sigue 60 s más)
VENTANA_S = 60

CAMPOS_CORRIDA = [
    "escenario", "corrida", "replicas", "vus", "idempotencia", "fallo",
    "solicitudes", "duracion_s", "solicitudes_s", "p50_ms", "p95_ms", "errores_pct",
    "reintentos", "agotadas", "abandonadas", "conflictos_409", "pedir_dobles",
    "cpu_api_m", "frenado_api_pct", "cpu_procesador_m", "frenado_procesador_pct", "cpu_postgres_m",
    "temp_max_c", "reinicios", "violaciones", "P1", "D", "S1", "S2", "S3", "I2", "I3",
    "listo_s", "bd_s", "errores_fallo", "recuperacion_s", "interrupcion_s",
]
CAMPOS_ESCENARIO = [
    "escenario", "n", "replicas", "vus", "idempotencia",
    "solicitudes_s", "solicitudes_s_min", "solicitudes_s_max", "cv_pct", "mejora_pct",
    "p50_ms", "p95_ms", "errores_pct", "errores_pct_max",
    "frenado_procesador_pct", "cpu_api_m", "frenado_api_pct", "temp_max_c",
    "violaciones", "P1", "D", "S1", "S2", "I3", "agotadas", "conflictos_409", "pedir_dobles",
    "listo_s", "bd_s", "errores_fallo", "recuperacion_s", "interrupcion_s",
]


# ---- Lectura de una corrida ----

def corrida_valida(d):
    p = d / "parametros.txt"
    return (_no_vacio(d / "resumen.txt") and _no_vacio(d / "verificacion.csv")
            and p.exists() and not MARCA_INVALIDA.search(p.read_text()))


def _no_vacio(archivo):
    return archivo.exists() and archivo.stat().st_size > 0


def leer_parametros(d):
    valores = {}
    for linea in (d / "parametros.txt").read_text().splitlines():
        clave, sep, valor = linea.partition(": ")
        if sep:
            valores[clave] = valor.strip()
    return valores


def leer_k6(d):
    datos = json.loads((d / "resumen.json").read_text())
    m = datos["metrics"]

    def valor(metrica, campo, defecto=0):
        return m.get(metrica, {}).get("values", {}).get(campo, defecto)

    solicitudes = valor("http_reqs{fase:medicion}", "count")
    duracion = datos.get("medicion", {}).get("duracion_efectiva_s", 0)
    p50 = valor("http_req_duration{fase:medicion}", "med", None)
    p95 = valor("http_req_duration{fase:medicion}", "p(95)", None)
    return {
        "solicitudes": solicitudes,
        "duracion_s": round(duracion, 1),
        "solicitudes_s": round(solicitudes / duracion, 2) if duracion else None,
        "p50_ms": round(p50, 1) if p50 is not None else None,
        "p95_ms": round(p95, 1) if p95 is not None else None,
        "errores_pct": round(100 * valor("http_req_failed{fase:medicion}", "rate"), 3),
        "reintentos": valor("reintentos", "count"),
        "agotadas": valor("acciones_agotadas", "count"),
        "abandonadas": valor("partidas_abandonadas", "count"),
        "conflictos_409": valor("conflictos", "count"),
        "pedir_dobles": valor("pedir_dobles", "count"),
    }


def leer_cpu(d):
    """CPU de la API, de PostgreSQL y promedio de los procesadores que estuvieron toda
    la medición (un pod eliminado por el fallo no aparece en cpu.csv)."""
    fila = {"cpu_api_m": None, "frenado_api_pct": None, "cpu_procesador_m": None,
            "frenado_procesador_pct": None, "cpu_postgres_m": None}
    archivo = d / "cpu.csv"
    if not archivo.exists():
        return fila
    procesadores = []
    with open(archivo, newline="") as f:
        for r in csv.DictReader(f):
            mc, fr = float(r["cpu_milicores"]), float(r["periodos_frenados_pct"])
            if r["pod"].startswith("api-"):
                fila["cpu_api_m"], fila["frenado_api_pct"] = mc, fr
            elif r["pod"].startswith("postgres-"):
                fila["cpu_postgres_m"] = mc
            elif r["pod"].startswith("procesador-"):
                procesadores.append((mc, fr))
    if procesadores:
        fila["cpu_procesador_m"] = round(statistics.mean(p[0] for p in procesadores), 1)
        fila["frenado_procesador_pct"] = round(statistics.mean(p[1] for p in procesadores), 1)
    return fila


def leer_verificacion(d):
    with open(d / "verificacion.csv", newline="") as f:
        return {r["revision"]: int(r["valor"]) for r in csv.DictReader(f)}


def leer_temperatura(d):
    archivo = d / "temperatura.csv"
    if not archivo.exists():
        return None
    with open(archivo, newline="") as f:
        temps = [float(r["temperatura_c"]) for r in csv.DictReader(f) if r["temperatura_c"]]
    return max(temps) if temps else None


def leer_fallo(d):
    archivo = d / "fallos.csv"
    if not archivo.exists():
        return None
    with open(archivo, newline="") as f:
        filas = list(csv.DictReader(f))
    return filas[0] if filas else None


def serie_por_segundo(d):
    """Respuestas por segundo según k6: (bien, mal). k6 marca cada solicitud con el
    segundo en que terminó; "mal" es una respuesta inesperada (5xx o sin respuesta;
    el 409 es esperado y cuenta como bien)."""
    bien, mal = Counter(), Counter()
    with gzip.open(d / "k6.csv.gz", "rt", newline="") as f:
        lector = csv.reader(f)
        encabezado = next(lector)
        i_metrica, i_marca = encabezado.index("metric_name"), encabezado.index("timestamp")
        i_esperada = encabezado.index("expected_response")
        for r in lector:
            if r[i_metrica] == "http_reqs":
                (bien if r[i_esperada] == "true" else mal)[int(r[i_marca])] += 1
    return bien, mal


def efecto_del_fallo(bien, mal, t0, ventana=VENTANA_S):
    """Efecto de un fallo provocado en el instante t0 (segundos Unix, con decimales).

    errores:      respuestas malas en los `ventana` segundos posteriores
    recuperacion: desde t0 hasta el final del último segundo con errores en esa
                  ventana, es decir, hasta el primer segundo sin errores (0 si no hubo)
    interrupcion: segundos de la ventana en los que ninguna solicitud salió bien
    La resolución es de 1 s, porque k6 marca cada solicitud con segundos enteros.
    """
    inicio = int(t0)
    segundos = range(inicio, inicio + ventana)
    con_error = [s for s in segundos if mal[s]]
    recuperacion = max(0.0, con_error[-1] + 1 - t0) if con_error else 0.0
    return {
        "errores_fallo": sum(mal[s] for s in segundos),
        "recuperacion_s": round(recuperacion, 1),
        "interrupcion_s": sum(1 for s in segundos if not bien[s]),
    }


def leer_corrida(d):
    p = leer_parametros(d)
    vus = re.search(r"\bVUS=(\d+)", p.get("valores", ""))
    fila = {
        "escenario": d.parent.name,
        "corrida": d.name,
        "replicas": int(p["replicas_procesador"]) if p.get("replicas_procesador", "").isdigit() else None,
        "vus": int(vus.group(1)) if vus else None,
        "idempotencia": p.get("idempotencia"),
        "fallo": p.get("fallo", ""),
        "reinicios": p.get("reinicios", ""),
        "temp_max_c": leer_temperatura(d),
    }
    fila.update(leer_k6(d))
    fila.update(leer_cpu(d))
    v = leer_verificacion(d)
    fila["violaciones"] = sum(v.get(c, 0) for c in VIOLACIONES)
    for c in ("P1", "D", "S1", "S2", "S3", "I2", "I3"):
        fila[c] = v.get(c)
    fallo = leer_fallo(d)
    if fallo:
        fila["listo_s"] = float(fallo["segundos_hasta_listo"]) if fallo["segundos_hasta_listo"] else None
        fila["bd_s"] = float(fallo["segundos_hasta_bd"]) if fallo["segundos_hasta_bd"] else None
        t0 = datetime.fromisoformat(fallo["marca_fallo"]).timestamp()
        bien, mal = serie_por_segundo(d)
        fila.update(efecto_del_fallo(bien, mal, t0))
        # Para las gráficas; no va al CSV
        fila["_serie"], fila["_t0"] = (bien, mal), t0
    return fila


def corridas(raiz=RESULTADOS):
    filas = []
    for esc in sorted(raiz.iterdir()):
        if not esc.is_dir() or not ESCENARIO.match(esc.name):
            continue
        for d in sorted(esc.iterdir()):
            if d.is_dir() and corrida_valida(d):
                filas.append(leer_corrida(d))
    return filas


# ---- Resumen por escenario ----

def mediana(valores):
    v = [x for x in valores if x is not None]
    return round(statistics.median(v), 2) if v else None


def suma(valores):
    v = [x for x in valores if x is not None]
    return sum(v) if v else None


def resumir(filas):
    grupos = defaultdict(list)
    for f in filas:
        grupos[f["escenario"]].append(f)
    resumen = {}
    for esc, fs in grupos.items():
        col = lambda c: [f.get(c) for f in fs]  # noqa: E731
        rs = [x for x in col("solicitudes_s") if x is not None]
        r = {
            "escenario": esc, "n": len(fs),
            "replicas": fs[0]["replicas"], "vus": fs[0]["vus"], "idempotencia": fs[0]["idempotencia"],
            "solicitudes_s": mediana(rs),
            "solicitudes_s_min": min(rs) if rs else None,
            "solicitudes_s_max": max(rs) if rs else None,
            "cv_pct": round(100 * statistics.pstdev(rs) / statistics.mean(rs), 1) if len(rs) > 1 else None,
            "mejora_pct": None,
            "errores_pct_max": max(x for x in col("errores_pct") if x is not None),
            "temp_max_c": max((x for x in col("temp_max_c") if x is not None), default=None),
        }
        for c in ("p50_ms", "p95_ms", "errores_pct", "frenado_procesador_pct", "cpu_api_m",
                  "frenado_api_pct", "listo_s", "bd_s", "errores_fallo", "recuperacion_s", "interrupcion_s"):
            r[c] = mediana(col(c))
        for c in ("violaciones", "P1", "D", "S1", "S2", "I3", "agotadas", "conflictos_409", "pedir_dobles"):
            r[c] = suma(col(c))
        resumen[esc] = r
    # Mejora (%) = (Rn - R1) / R1 x 100, con R la mediana de cada configuración de E2
    base = resumen.get("e2-1rep", {}).get("solicitudes_s")
    for esc, r in resumen.items():
        if esc.startswith("e2-") and base and r["solicitudes_s"] is not None:
            r["mejora_pct"] = round(100 * (r["solicitudes_s"] - base) / base, 1)
    return resumen


def escribir_csv(archivo, campos, filas):
    with open(archivo, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=campos, extrasaction="ignore")
        w.writeheader()
        w.writerows(filas)


# ---- resumen.md ----

def _f(x, dec=1, sufijo=""):
    if x is None:
        return "—"
    return f"{x:.{dec}f}{sufijo}" if isinstance(x, float) else f"{x}{sufijo}"


def _tabla(encabezado, filas):
    lineas = ["| " + " | ".join(encabezado) + " |", "|" + "---|" * len(encabezado)]
    lineas += ["| " + " | ".join(str(c) for c in fila) + " |" for fila in filas]
    return "\n".join(lineas)


def _orden_e3(esc):
    return int(re.search(r"(\d+)vus", esc).group(1))


def escribir_resumen_md(archivo, res):
    partes = ["# Resultados de la campaña",
              "",
              "Generado por `scripts/analizar.py`. Cada valor es la mediana de las repeticiones válidas "
              "salvo que diga otra cosa. Las violaciones, las perdidas (P1), las duplicadas (D) y las "
              "agotadas son la suma de todas las repeticiones."]

    if "e1" in res:
        r = res["e1"]
        partes += ["", "## E1 (línea base)", "",
                   _tabla(["Repeticiones", "Solicitudes/s", "Variación", "p50", "p95", "Errores", "Procesador frenado", "Violaciones"],
                          [[r["n"], _f(r["solicitudes_s"]), _f(r["cv_pct"], 1, " %"), _f(r["p50_ms"], 1, " ms"),
                            _f(r["p95_ms"], 1, " ms"), _f(r["errores_pct"], 2, " %"),
                            _f(r["frenado_procesador_pct"], 0, " %"), r["violaciones"]]])]

    e2 = sorted((e for e in res if e.startswith("e2-")), key=lambda e: res[e]["replicas"] or 0)
    if e2:
        partes += ["", "## E2 (escalabilidad)", "",
                   _tabla(["Réplicas", "Repeticiones", "Solicitudes/s (mín–máx)", "Mejora", "p50", "p95",
                           "Errores (peor corrida)", "Procesador frenado", "API frenada", "Violaciones"],
                          [[res[e]["replicas"], res[e]["n"],
                            f'{_f(res[e]["solicitudes_s"])} ({_f(res[e]["solicitudes_s_min"])}–{_f(res[e]["solicitudes_s_max"])})',
                            _f(res[e]["mejora_pct"], 1, " %") if res[e]["mejora_pct"] else "referencia",
                            _f(res[e]["p50_ms"], 0, " ms"), _f(res[e]["p95_ms"], 0, " ms"),
                            _f(res[e]["errores_pct_max"], 2, " %"), _f(res[e]["frenado_procesador_pct"], 0, " %"),
                            _f(res[e]["frenado_api_pct"], 1, " %"), res[e]["violaciones"]] for e in e2])]

    e3 = sorted((e for e in res if e.startswith("e3-")), key=_orden_e3)
    if e3:
        partes += ["", "## E3 (concurrencia)", "",
                   _tabla(["Usuarios virtuales", "Repeticiones", "Solicitudes/s", "p50", "p95", "Errores (peor corrida)",
                           "Procesador frenado", "Pedir dobles", "Respuestas 409", "Violaciones"],
                          [[res[e]["vus"], res[e]["n"], _f(res[e]["solicitudes_s"]), _f(res[e]["p50_ms"], 0, " ms"),
                            _f(res[e]["p95_ms"], 0, " ms"), _f(res[e]["errores_pct_max"], 2, " %"),
                            _f(res[e]["frenado_procesador_pct"], 0, " %"), res[e]["pedir_dobles"],
                            res[e]["conflictos_409"], res[e]["violaciones"]] for e in e3])]

    fallos = [e for e in res if e.startswith(("e4-", "e5-", "h6-"))]
    if fallos:
        partes += ["", "## E4 (fallo de instancia), E5 (persistencia) y H6 (control de idempotencia)", "",
                   "La recuperación va desde el fallo hasta el primer segundo sin errores, y la interrupción "
                   "cuenta los segundos sin ninguna solicitud bien respondida, ambas con resolución de 1 s.", "",
                   _tabla(["Escenario", "Idempotencia", "Repeticiones", "Pod listo", "Recuperación", "Interrupción",
                           "Errores tras el fallo", "Agotadas", "Perdidas (P1)", "Duplicadas (D)",
                           "Sin confirmar (S1)", "409 con efecto (S2)", "Violaciones"],
                          [[e, res[e]["idempotencia"], res[e]["n"], _f(res[e]["listo_s"], 1, " s"),
                            _f(res[e]["recuperacion_s"], 1, " s"), _f(res[e]["interrupcion_s"], 0, " s"),
                            _f(res[e]["errores_fallo"], 0), res[e]["agotadas"], res[e]["P1"], res[e]["D"],
                            res[e]["S1"], res[e]["S2"], res[e]["violaciones"]] for e in sorted(fallos)])]

    archivo.write_text("\n".join(partes) + "\n")


# ---- Gráficas ----

TINTA, TINTA2, TENUE = "#0b0b0b", "#52514e", "#898781"
REJILLA, EJE, NEUTRO = "#e1e0d9", "#c3c2b7", "#f0efec"
SERIE1, SERIE2 = "#2a78d6", "#eb6834"   # paleta validada: azul y naranja


def _estilo(plt):
    plt.rcParams.update({
        "font.size": 10, "axes.titlesize": 11, "axes.titleweight": "bold", "axes.titlelocation": "left",
        "axes.titlecolor": TINTA, "axes.labelcolor": TINTA2, "axes.edgecolor": EJE,
        "axes.spines.top": False, "axes.spines.right": False,
        "axes.grid": True, "axes.grid.axis": "y", "grid.color": REJILLA, "grid.linewidth": 0.8,
        "axes.axisbelow": True, "xtick.color": TENUE, "ytick.color": TENUE,
        "xtick.labelcolor": TINTA2, "ytick.labelcolor": TINTA2, "legend.frameon": False,
        "figure.facecolor": "white", "axes.facecolor": "white", "savefig.dpi": 200,
    })


def _titulo(fig, titulo, subtitulo):
    fig.text(0.01, 0.98, titulo, ha="left", va="top", fontsize=13, fontweight="bold", color=TINTA)
    fig.text(0.01, 0.925, subtitulo, ha="left", va="top", fontsize=9.5, color=TINTA2)


def grafica_e2(plt, res, archivo):
    escs = sorted((e for e in res if e.startswith("e2-")), key=lambda e: res[e]["replicas"])
    if not escs:
        return False
    x = [res[e]["replicas"] for e in escs]
    rs = [res[e]["solicitudes_s"] for e in escs]
    r1 = res[escs[0]]["solicitudes_s"]
    fig, (a, b, c) = plt.subplots(1, 3, figsize=(12, 4.2))

    # Rendimiento, con el crecimiento lineal como referencia
    err = [[r - res[e]["solicitudes_s_min"] for r, e in zip(rs, escs)],
           [res[e]["solicitudes_s_max"] - r for r, e in zip(rs, escs)]]
    a.bar(x, rs, width=0.55, color=SERIE1, yerr=err, ecolor=TINTA2, capsize=3, error_kw={"lw": 1})
    a.plot(x, [n * r1 for n in x], color=TENUE, lw=1, marker="o", ms=5, mfc="white", zorder=3)
    a.annotate("lineal (n × R₁)", (x[-1], x[-1] * r1), xytext=(6, 0), textcoords="offset points",
               va="center", fontsize=8.5, color=TINTA2)
    for xi, r, e in zip(x, rs, escs):
        m = res[e]["mejora_pct"]
        etiqueta = f"{r:.1f}/s" + (f"\n+{m:.0f} %" if m else "")
        a.annotate(etiqueta, (xi, res[e]["solicitudes_s_max"]), xytext=(0, 4), textcoords="offset points",
                   ha="center", va="bottom", fontsize=8.5, color=TINTA)
    a.set_title("Rendimiento")
    a.set_ylabel("solicitudes por segundo")
    a.set_ylim(0, max(x[-1] * r1, max(res[e]["solicitudes_s_max"] for e in escs)) * 1.25)

    # Latencia: p50 y p95 lado a lado
    ancho = 0.34
    b.bar([xi - ancho / 2 - 0.01 for xi in x], [res[e]["p50_ms"] for e in escs], ancho, color=SERIE1, label="p50")
    b.bar([xi + ancho / 2 + 0.01 for xi in x], [res[e]["p95_ms"] for e in escs], ancho, color=SERIE2, label="p95")
    for xi, e in zip(x, escs):
        b.annotate(f'{res[e]["p95_ms"]:.0f}', (xi + ancho / 2, res[e]["p95_ms"]), xytext=(0, 3),
                   textcoords="offset points", ha="center", fontsize=8.5, color=TINTA)
    b.set_title("Latencia")
    b.set_ylabel("milisegundos")
    b.legend(loc="upper right")

    # CPU: cuánto frena el límite a cada procesador
    fr = [res[e]["frenado_procesador_pct"] for e in escs]
    c.bar(x, fr, width=0.55, color=SERIE1)
    for xi, v in zip(x, fr):
        c.annotate(f"{v:.0f} %", (xi, v), xytext=(0, 3), textcoords="offset points", ha="center",
                   fontsize=8.5, color=TINTA)
    c.set_title("Procesador frenado por su límite")
    c.set_ylabel("% de periodos de 100 ms frenados")
    c.set_ylim(0, 110)

    for ax in (a, b, c):
        ax.set_xticks(x)
        ax.set_xlabel("réplicas del procesador")
    n = min(res[e]["n"] for e in escs)
    _titulo(fig, "E2 (escalabilidad): 1, 2 y 3 réplicas con la misma carga",
            f'{res[escs[0]]["vus"]} usuarios virtuales · mediana de {n} repeticiones · '
            "barras de error = mínimo y máximo de las repeticiones")
    fig.tight_layout(rect=(0, 0, 1, 0.88))
    fig.savefig(archivo)
    plt.close(fig)
    return True


def grafica_e3(plt, res, archivo):
    escs = sorted((e for e in res if e.startswith("e3-")), key=_orden_e3)
    if not escs:
        return False
    x = list(range(len(escs)))
    vus = [res[e]["vus"] for e in escs]
    fig, (a, b) = plt.subplots(1, 2, figsize=(11, 4.2))

    rs = [res[e]["solicitudes_s"] for e in escs]
    a.fill_between(x, [res[e]["solicitudes_s_min"] for e in escs], [res[e]["solicitudes_s_max"] for e in escs],
                   color=SERIE1, alpha=0.15, lw=0)
    a.plot(x, rs, color=SERIE1, lw=2, marker="o", ms=6)
    r1 = res.get("e2-1rep", {}).get("solicitudes_s")
    if r1:
        a.axhline(2 * r1, color=TENUE, lw=1)
        a.annotate(f"2 × capacidad de 1 réplica en E2 ({2 * r1:.0f}/s)", (0, 2 * r1), xytext=(0, 4),
                   textcoords="offset points", fontsize=8.5, color=TINTA2)
    a.set_title("Rendimiento")
    a.set_ylabel("solicitudes por segundo")
    a.set_ylim(0, max(max(rs), 2 * r1 if r1 else 0) * 1.2)

    for clave, color, nombre in (("p50_ms", SERIE1, "p50"), ("p95_ms", SERIE2, "p95")):
        ys = [res[e][clave] for e in escs]
        b.plot(x, ys, color=color, lw=2, marker="o", ms=6, label=nombre)
        b.annotate(f"{nombre} {ys[-1]:.0f} ms", (x[-1], ys[-1]), xytext=(6, 0), textcoords="offset points",
                   va="center", fontsize=8.5, color=TINTA)
    b.set_title("Latencia")
    b.set_ylabel("milisegundos")
    b.set_ylim(0, None)
    b.legend(loc="upper left")

    for ax in (a, b):
        ax.set_xticks(x, [str(v) for v in vus])
        ax.set_xlabel("usuarios virtuales")
        ax.set_xlim(-0.3, len(x) - 0.4)
    n = min(res[e]["n"] for e in escs)
    viol = sum(res[e]["violaciones"] or 0 for e in escs)
    _titulo(fig, "E3 (concurrencia): 2 réplicas con carga creciente",
            f"mediana de {n} repeticiones · banda = mínimo y máximo · el 30 % de las partidas manda dos "
            f"pedir simultáneos · {viol} violaciones de integridad en total")
    fig.tight_layout(rect=(0, 0, 1, 0.88))
    fig.savefig(archivo)
    plt.close(fig)
    return True


def _serie_alineada(filas, desde=-20, hasta=40):
    """Mediana de respuestas bien y promedio de respuestas mal por segundo, con el
    segundo 0 en el que ocurrió el fallo, sobre todas las repeticiones."""
    offsets = list(range(desde, hasta))
    bien = {o: [] for o in offsets}
    mal = {o: [] for o in offsets}
    for f in filas:
        (b, m), t0 = f["_serie"], int(f["_t0"])
        for o in offsets:
            bien[o].append(b[t0 + o])
            mal[o].append(m[t0 + o])
    return (offsets, [statistics.median(bien[o]) for o in offsets],
            [statistics.mean(mal[o]) for o in offsets])


def grafica_fallos(plt, filas, res, paneles, columnas, titulo, archivo):
    """paneles: lista de (escenario, título del panel); los que no tengan corridas se omiten."""
    paneles = [(e, t) for e, t in paneles if any(f["escenario"] == e and "_serie" in f for f in filas)]
    if not paneles:
        return False
    renglones = -(-len(paneles) // columnas)
    fig, ejes = plt.subplots(renglones, columnas, figsize=(5.5 * columnas, 3.4 * renglones + 0.8),
                             sharex=True, sharey=True, squeeze=False)
    for ax in ejes.flat[len(paneles):]:
        ax.set_visible(False)
    for ax, (esc, nombre) in zip(ejes.flat, paneles):
        fs = [f for f in filas if f["escenario"] == esc and "_serie" in f]
        offs, bien, mal = _serie_alineada(fs)
        listo = res[esc]["listo_s"]
        if listo:
            ax.axvspan(0, listo, color=NEUTRO, lw=0, zorder=0)
            ax.annotate(f"pod nuevo listo\n({listo:.1f} s)", (listo, 1), xycoords=("data", "axes fraction"),
                        xytext=(4, -4), textcoords="offset points", va="top", fontsize=8, color=TINTA2)
        ax.axvline(0, color=TINTA2, lw=1)
        ax.bar(offs, mal, width=0.8, color=SERIE2, label="fallidas (promedio)")
        ax.plot(offs, bien, color=SERIE1, lw=2, drawstyle="steps-mid", label="respondidas bien (mediana)")
        ax.set_title(f"{nombre} (n = {len(fs)})")
        ax.set_xlim(offs[0], offs[-1])
    for ax in ejes[-1]:
        ax.set_xlabel("segundos desde el fallo")
    for ax in ejes[:, 0]:
        ax.set_ylabel("solicitudes por segundo")
    manejadores, etiquetas = ejes.flat[0].get_legend_handles_labels()
    fig.legend(manejadores[::-1], etiquetas[::-1], loc="upper right", ncol=2, bbox_to_anchor=(0.99, 0.99))
    _titulo(fig, titulo, "8 usuarios virtuales · línea vertical = momento del fallo · zona gris = hasta que "
            "las réplicas vuelven a estar listas")
    fig.tight_layout(rect=(0, 0, 1, 1 - 0.75 / fig.get_figheight()))
    fig.savefig(archivo)
    plt.close(fig)
    return True


def graficas(filas, res):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    _estilo(plt)
    hechas = []
    if grafica_e2(plt, res, SALIDA / "e2_escalabilidad.png"):
        hechas.append("e2_escalabilidad.png")
    if grafica_e3(plt, res, SALIDA / "e3_concurrencia.png"):
        hechas.append("e3_concurrencia.png")
    if grafica_fallos(plt, filas, res, [
            ("e4-1rep-forzada", "1 réplica · caída forzada"), ("e4-1rep-ordenada", "1 réplica · caída ordenada"),
            ("e4-3rep-forzada", "3 réplicas · caída forzada"), ("e4-3rep-ordenada", "3 réplicas · caída ordenada")],
            2, "E4 (fallo de instancia): se elimina un pod del procesador", SALIDA / "e4_fallo.png"):
        hechas.append("e4_fallo.png")
    if grafica_fallos(plt, filas, res, [
            ("e5-procesador", "Reinicio de los procesadores"), ("e5-postgres", "Caída forzada de PostgreSQL")],
            2, "E5 (persistencia): 3 réplicas, con la clave de idempotencia", SALIDA / "e5_fallo.png"):
        hechas.append("e5_fallo.png")
    return hechas


def main(argv):
    filas = corridas()
    if not filas:
        print("No hay corridas válidas en resultados/.")
        return 1
    SALIDA.mkdir(exist_ok=True)
    res = resumir(filas)
    escribir_csv(SALIDA / "corridas.csv", CAMPOS_CORRIDA, filas)
    escribir_csv(SALIDA / "escenarios.csv", CAMPOS_ESCENARIO, res.values())
    escribir_resumen_md(SALIDA / "resumen.md", res)
    escritos = ["corridas.csv", "escenarios.csv", "resumen.md"]
    if "--sin-graficas" not in argv:
        escritos += graficas(filas, res)
    print(f"{len(filas)} corridas válidas de {len(res)} escenarios.")
    print(f"Escrito en {SALIDA.relative_to(RAIZ)}/: " + ", ".join(escritos))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
