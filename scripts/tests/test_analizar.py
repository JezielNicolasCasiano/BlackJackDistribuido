"""Pruebas del análisis de la campaña: validez de una corrida, efecto de un fallo
y mejora al escalar. No necesitan matplotlib ni corridas reales."""
import csv
import gzip
from collections import Counter

import analizar


def test_sin_errores_no_hay_recuperacion_ni_interrupcion():
    bien = Counter({s: 10 for s in range(90, 200)})
    efecto = analizar.efecto_del_fallo(bien, Counter(), 100.4)
    assert efecto == {"errores_fallo": 0, "recuperacion_s": 0.0, "interrupcion_s": 0}


def test_rafaga_de_errores_tras_el_fallo():
    # Fallo a los 100.4 s: errores del segundo 100 al 108 y nada bien del 100 al 106
    bien = Counter({s: 10 for s in range(90, 200) if not 100 <= s <= 106})
    mal = Counter({s: 2 for s in range(100, 109)})
    efecto = analizar.efecto_del_fallo(bien, mal, 100.4)
    assert efecto["errores_fallo"] == 18
    assert efecto["recuperacion_s"] == 8.6     # hasta el final del segundo 108
    assert efecto["interrupcion_s"] == 7


def test_errores_fuera_de_la_ventana_no_cuentan():
    bien = Counter({s: 10 for s in range(0, 400)})
    mal = Counter({50: 3, 100 + analizar.VENTANA_S + 5: 4})
    efecto = analizar.efecto_del_fallo(bien, mal, 100.0)
    assert efecto["errores_fallo"] == 0 and efecto["recuperacion_s"] == 0.0


def _corrida(d, parametros="prueba: x\n", verificacion=True):
    d.mkdir(parents=True)
    (d / "parametros.txt").write_text(parametros)
    (d / "resumen.txt").write_text("Medición: ...\n")
    if verificacion:
        (d / "verificacion.csv").write_text("grupo,revision,descripcion,valor\n")
    return d


def test_corrida_valida_con_el_criterio_de_campana(tmp_path):
    assert analizar.corrida_valida(_corrida(tmp_path / "completa"))
    assert not analizar.corrida_valida(_corrida(tmp_path / "sin_verificar", verificacion=False))
    for marca in ("abortada", "interrumpida", "sin_medir", "fallo_cancelado"):
        d = _corrida(tmp_path / marca, parametros=f"prueba: x\n{marca}: motivo\n")
        assert not analizar.corrida_valida(d)


def test_serie_por_segundo_separa_esperadas_de_inesperadas(tmp_path):
    filas = [
        ["http_reqs", "100", "1", "true"],
        ["http_reqs", "100", "1", "false"],
        ["http_reqs", "101", "1", "true"],
        ["http_req_duration", "101", "5.0", "true"],   # otra métrica: no cuenta
    ]
    with gzip.open(tmp_path / "k6.csv.gz", "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(["metric_name", "timestamp", "metric_value", "expected_response"])
        w.writerows(filas)
    bien, mal = analizar.serie_por_segundo(tmp_path)
    assert bien == Counter({100: 1, 101: 1}) and mal == Counter({100: 1})


def _fila(escenario, replicas, rs):
    base = {c: None for c in analizar.CAMPOS_CORRIDA}
    base.update(escenario=escenario, replicas=replicas, vus=45, idempotencia="on",
                solicitudes_s=rs, errores_pct=0.0, violaciones=0)
    return base


def test_mejora_con_la_mediana_de_cada_configuracion():
    filas = [_fila("e2-1rep", 1, r) for r in (29.0, 30.0, 31.0)] + \
            [_fila("e2-3rep", 3, r) for r in (88.0, 90.0, 95.0)]
    res = analizar.resumir(filas)
    assert res["e2-1rep"]["solicitudes_s"] == 30.0 and res["e2-1rep"]["mejora_pct"] == 0.0
    assert res["e2-3rep"]["mejora_pct"] == 200.0
    assert (res["e2-3rep"]["solicitudes_s_min"], res["e2-3rep"]["solicitudes_s_max"]) == (88.0, 95.0)
