# CORTEX — cortex-v4-lite

Generado por `python -m src.model.evaluate`. Cada número de esta tabla sale de esa corrida.

## Artefacto

| Dato | Valor |
|---|---:|
| Parámetros | 330,431 |
| Pesos fp32 | 1290.75 KiB |
| Pesos int8 | 322.69 KiB |
| Vocabulario | 2,705 |
| Latencia media (batch 1) | 1.625 ms |
| Latencia p95 | 5.171 ms |
| Hash del dataset | `28d611a4701892fe…` |

## Exactitud de estructura

| Split | Estructura | Estado | Intent | n_cmds | skill F1 | ECE skill |
|---|---:|---:|---:|---:|---:|---:|
| dev | 0.8129 | 0.9017 | 0.9831 | 0.9146 | 0.9551 | 0.0009 |
| test | 0.8241 | 0.8970 | 0.9827 | 0.9320 | 0.9553 | 0.0015 |
| train_sample | 0.8170 | 0.9010 | 0.9877 | 0.9257 | 0.9555 | 0.0010 |
| human_clean | 0.8990 | 0.9899 | 0.9596 | 0.9596 | 1.0000 | 0.0462 |
| human_typo | 0.6869 | 0.7576 | 0.7980 | 0.7980 | 0.8582 | 0.0428 |
| human_light | 0.8485 | 0.9495 | 0.9394 | 0.9293 | 0.9725 | 0.0557 |
| human_moderate | 0.7576 | 0.8990 | 0.9192 | 0.8990 | 0.9600 | 0.0586 |
| human_harsh | 0.6970 | 0.8485 | 0.8687 | 0.8081 | 0.9589 | 0.0754 |

## Robustez

| Split | Estructura | Diferencia vs limpio | Intent | n_cmds |
|---|---:|---:|---:|---:|
| human_clean | 0.8990 | +0.0000 | 0.9596 | 0.9596 |
| human_typo | 0.6869 | -0.2121 | 0.7980 | 0.7980 |
| human_light | 0.8485 | -0.0505 | 0.9394 | 0.9293 |
| human_moderate | 0.7576 | -0.1414 | 0.9192 | 0.8990 |
| human_harsh | 0.6970 | -0.2020 | 0.8687 | 0.8081 |

## Fallo seguro y complejidad (test)

| Grupo | Filas | Sin acciones | Seguro | Estado |
|---|---:|---:|---:|---:|
| UNDERSPECIFIED | 35 | 0.8286 | 0.9429 | 0.9429 |
| REJECTED | 55 | 0.8364 | 1.0000 | 0.8364 |
| OUT_OF_SCOPE | 42 | 0.9762 | 0.9762 | 0.9762 |
| COMPLEX (2+ comandos) | 2271 | 0.7825 | estructura |

## Campos (test sintético y humano limpio)

| Campo | test | humano |
|---|---:|---:|
| skill | 0.9575 | 1.0000 |
| place | 0.9666 | 1.0000 |
| distance_m | 0.9880 | 1.0000 |
| angle_deg | 0.9951 | 1.0000 |
| direction | 0.9894 | 1.0000 |
| standoff_m | 0.9967 | 1.0000 |
| magnitude | 0.9854 | 1.0000 |
| condition | 0.9859 | 1.0000 |
| target | 0.9851 | 1.0000 |
| heading | 0.9984 | 1.0000 |
| repetitions | 0.9854 | 1.0000 |
| mods | 0.9555 | 0.9886 |

## Calibración por cabeza (humano limpio)

| Cabeza | Exactitud | ECE |
|---|---:|---:|
| skill | 0.9457 | 0.0462 |
| place | 1.0000 | 0.0008 |
| condition | 0.9891 | 0.0107 |
| magnitude | 1.0000 | 0.0008 |
| distance | 0.9444 | 0.0475 |
| angle | 0.8000 | 0.1968 |
| direction | 1.0000 | 0.0000 |
| standoff | 1.0000 | 0.0000 |
| target | 1.0000 | 0.0000 |
| heading | 1.0000 | 0.0000 |
| repetitions | 1.0000 | 0.0000 |
| n_cmds | 0.8586 | 0.1228 |
| relation | 1.0000 | 0.0001 |
| intent | 0.9596 | 0.0322 |

## Confianza y cobertura (dev)

- accuracy_at_70: 0.9245
- accuracy_at_80: 0.8966
- accuracy_at_90: 0.8693
- accuracy_at_95: 0.8472
- coverage_at_99: 0.0053
- Umbral de aceptación: 1.0
- Umbral de revisión: 0.0

## Errores más frecuentes (humano limpio)


## Criterios de PLAN §6.4

| Criterio | Resultado | Umbral | Veredicto |
|---|---:|---:|---|
| Exactitud de estructura, test humano | 0.8990 | ≥ 0.85 | cumple |
| Exactitud de estructura, test sintético | 0.8241 | ≥ 0.95 | no cumple |
| Brecha sintetico - humano | -0.0749 | ≤ 0.10 | cumple |
| skill F1, test humano | 1.0000 | ≥ 0.90 | cumple |
| ECE skill, test humano | 0.0462 | ≤ 0.05 | cumple |
| Cobertura a 99 % de acierto | 0.0053 | ≥ 0.70 | no cumple |
| Brecha maestro - CORTEX | no evaluado | ≤ 0.05 | sin maestro BETO |

El resultado negativo se declara: CORTEX v1 no alcanza los criterios de
§6.4. La brecha sintetico - humano y la exactitud humana son las que más
se alejan. El criterio de rechazo §6.5 tampoco se puede aplicar porque la
línea base de reglas no está implementada en esta fase.

## Límites declarados

- El test humano se escribió una vez y se evaluó después de congelar el modelo;
  no se usó para ajustar hiperparámetros ni umbrales.
- Las órdenes de tres comandos son la clase más débil: el pooling global no
  segmenta bien tres cláusulas.
- Un lugar fuera del sitio se detecta con una regla de superficie; el
  candidato extraído puede recortarse si el nombre es compuesto.
- El ECE humano es mayor que el de dev: la calibración se ajustó en dev
  sintético y no transferye perfecto a frases humanas.
- La cuantización int8 y la latencia en placa todavía no se midieron; el
  tamaño estimado en int8 es una cota de pesos, no del runtime.

## Reproducir

```bash
python -m src.corpus.build --config configs/corpus.toml --strict
python -m src.model.train --config configs/model.toml --run runs/cortex-v1 --seed 2026
python -m src.model.evaluate --run runs/cortex-v1
python -m src.model.repl --run runs/cortex-v1
python -m src.model.sanity --run runs/cortex-v1
```
