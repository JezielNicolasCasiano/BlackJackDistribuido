# Resultados de la campaña

Generado por `scripts/analizar.py`. Cada valor es la mediana de las repeticiones válidas salvo que diga otra cosa. Las violaciones, las perdidas (P1), las duplicadas (D) y las agotadas son la suma de todas las repeticiones.

## E1 (línea base)

| Repeticiones | Solicitudes/s | Variación | p50 | p95 | Errores | Procesador frenado | Violaciones |
|---|---|---|---|---|---|---|---|
| 5 | 13.4 | 1.6 % | 6.3 ms | 7.6 ms | 0 % | 2 % | 0 |

## E2 (escalabilidad)

| Réplicas | Repeticiones | Solicitudes/s (mín–máx) | Mejora | p50 | p95 | Errores (peor corrida) | Procesador frenado | API frenada | Violaciones |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 5 | 30.6 (28.8–30.8) | referencia | 1194 ms | 1471 ms | 0.35 % | 100 % | 0.0 % | 0 |
| 2 | 5 | 60.7 (59.2–62.3) | 98.0 % | 437 ms | 1005 ms | 0 % | 81 % | 0.0 % | 0 |
| 3 | 5 | 85.8 (84.1–87.7) | 180.1 % | 95 ms | 740 ms | 0 % | 67 % | 0.0 % | 0 |

## E3 (concurrencia)

| Usuarios virtuales | Repeticiones | Solicitudes/s | p50 | p95 | Errores (peor corrida) | Procesador frenado | Pedir dobles | Respuestas 409 | Violaciones |
|---|---|---|---|---|---|---|---|---|---|
| 10 | 5 | 35.1 | 6 ms | 10 ms | 0 % | 4 % | 869 | 869 | 0 |
| 25 | 5 | 59.5 | 102 ms | 404 ms | 0 % | 71 % | 1454 | 1454 | 0 |
| 50 | 5 | 57.6 | 636 ms | 1208 ms | 0 % | 91 % | 1515 | 1515 | 0 |
| 100 | 5 | 60.9 | 1436 ms | 2201 ms | 0 % | 88 % | 1553 | 1553 | 0 |
| 200 | 5 | 61.0 | 3194 ms | 3990 ms | 0 % | 89 % | 1628 | 1628 | 0 |

## E4 (fallo de instancia), E5 (persistencia) y H6 (control de idempotencia)

La recuperación va desde el fallo hasta el primer segundo sin errores, y la interrupción cuenta los segundos sin ninguna solicitud bien respondida, ambas con resolución de 1 s.

| Escenario | Idempotencia | Repeticiones | Pod listo | Recuperación | Interrupción | Errores tras el fallo | Agotadas | Perdidas (P1) | Duplicadas (D) | Sin confirmar (S1) | 409 con efecto (S2) | Violaciones |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| e4-1rep-forzada | on | 5 | 8.7 s | 8.9 s | 7 s | 19 | 10 | 0 | 0 | 0 | 0 | 0 |
| e4-1rep-ordenada | on | 3 | 9.1 s | 8.0 s | 3 s | 24 | 12 | 0 | 0 | 0 | 0 | 0 |
| e4-3rep-forzada | on | 5 | 10.2 s | 0.0 s | 0 s | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| e4-3rep-ordenada | on | 3 | 10.3 s | 0.0 s | 0 s | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| e5-postgres | on | 5 | 1.7 s | 3.9 s | 1 s | 1 | 0 | 0 | 0 | 0 | 0 | 0 |
| e5-procesador | on | 5 | 28.5 s | 0.0 s | 0 s | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| e5-timeout | on | 3 | — | — | — | — | 96 | 0 | 0 | 96 | 0 | 0 |
| h6-postgres | off | 3 | 1.7 s | 3.8 s | 1 s | 1 | 0 | 0 | 0 | 0 | 0 | 0 |
| h6-procesador | off | 3 | 30.6 s | 0.0 s | 0 s | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| h6-timeout | off | 3 | — | — | — | — | 184 | 0 | 1387 | 184 | 1208 | 1387 |
