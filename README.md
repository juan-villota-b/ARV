# ARV — robot que obedece órdenes en español

**CORTEX entiende, ARV actúa.** Proyecto final de Robótica (UNAL Manizales, Semestre VIII):
un TurtleBot3 Burger simulado en Gazebo Sim que recibe una orden en español, la convierte
en un contrato JSON, resuelve el lugar contra un mapa y navega con Nav2.

Este repositorio es la entrega del proyecto final. El plan completo está en [`PLAN.md`](PLAN.md).

| Dato | Valor |
|---|---|
| Estado | **CORTEX congelado y probado; ARV (robot) en fase de implementación** |
| Corte de este README | 2026-11-26 |
| Simulador | Gazebo Sim 10.5 (`gz sim`), ROS 2 Lyrical |
| Robot | TurtleBot3 Burger |
| Modelo de lenguaje | CORTEX v4-lite, checkpoint en `cortex/runs/cortex-v4-lite/` |
| Pruebas | **179 unit tests, OK** (4,1 s, CPU, verificado 2026-11-26) |

---

## 1. Qué es

```
 orden en español
        │
        ▼
┌───────────────────┐   contract.json v1.1.0   ┌──────────────────────────────┐
│ CORTEX            │ ───────────────────────► │ ARV                          │
│ CNN 330k params   │   skill, place, mods...   │ resolver  place → pose       │
│ en `cortex/`      │                          │ validator afordancias        │
└───────────────────┘                          │ task_manager cola + STOP     │
                                               │ nav_adapter → Nav2           │
                                               │ motion_adapter → /cmd_vel    │
                                               └──────────────┬───────────────┘
                                                              ▼
                                               Nav2 + AMCL │ Gazebo Sim
```

La decisión de diseño central: **el robot no entiende lenguaje**. CORTEX le entrega una
pose. Los nombres de los lugares son configuración (`site.yaml`), no entrenamiento. Cambiar
de mapa no cambia una línea de código; ver `PLAN.md` §5.

---

## 2. Estado actual

| Componente | Estado | Evidencia |
|---|---|---|
| CORTEX v4-lite (entendimiento) | **Completo y congelado** | `cortex/runs/cortex-v4-lite/`, métricas abajo |
| Contrato JSON v1.1.0 | **Congelado** | `cortex/contract/contract.json` |
| Suite de pruebas de CORTEX | **179 tests OK** | ejecutado 2026-11-26, torch 2.14.1+cpu |
| Entorno de simulación | **Verificado** | ROS 2 Lyrical, `gz sim` 10.5, `nav2_bringup`, `slam_toolbox`, `turtlebot3_gazebo`, `ros_gz_sim` instalados y usados en el Lab 5 del curso |
| ARV (`src/`, `config/`, `maps/`) | **Pendiente** | `PLAN.md` §8 define la estructura; F1–F6 abajo |

El robot todavía no tiene código propio: lo que existe es el plan cerrado y el cerebro
probado. Las fases F1–F6 son exactamente lo que falta para la demo final.

---

## 3. Resultados de CORTEX

Exactitud de **estructura completa** (toda la salida coincide, no una cabeza suelta).
Pesos `runs/cortex-v4-lite`, semilla 2026, decode actual. Fuente:
[`cortex/runs/cortex-v4-lite/REPORT.md`](cortex/runs/cortex-v4-lite/REPORT.md).

| Split | Estructura | Estado | Intent |
|---|---:|---:|---:|
| test sintético | 0,8241 | 0,8970 | 0,9827 |
| humano limpio | **0,8990** | 0,9899 | 0,9596 |
| humano + typos | 0,6869 | 0,7576 | 0,7980 |
| humano + ruido leve | 0,8485 | 0,9495 | 0,9394 |
| humano + ruido moderado | 0,7576 | 0,8990 | 0,9192 |
| humano + ruido fuerte | 0,6970 | 0,8485 | 0,8687 |

- `skill` F1 humano: **1,0000** · ECE `skill` humano: 0,0462.
- 561 frases ciegas escritas por cinco agentes independientes: **534 correctas = 0,952**.
- Artefacto: 330 431 parámetros, 1 290,75 KiB fp32, cota 322,69 KiB int8, 2 705 palabras.
- Latencia host batch 1: ~1,6 ms media, p95 ~5,2 ms (CPU).

**Límites declarados:** las órdenes de tres comandos son la clase más débil; `conf` está
calibrada sobre el corpus y en frases humanas es sobreconfiada (ECE ≈ 0,10), por lo que
`status` y la validación de ARV mandan, no `conf`; int8 y latencia en ESP32-S3 aún no
medidos.

---

## 4. Pruebas

Verificado en esta máquina el 2026-11-26:

```bash
cd cortex
python3 -m venv .venv && . .venv/bin/activate
pip install --index-url https://download.pytorch.org/whl/cpu torch==2.14.1
pip install numpy==2.5.4

python -m unittest discover -s tests -q
# Ran 179 tests in 4.116s
# OK
```

Cubren contrato, preprocesamiento, splitter, pipeline de inferencia, determinismo,
robustez, API pública, corpus, modelo y regresiones (`cortex/tests/`).

### Demo de inferencia (salida real)

```bash
$ python cortex_model.py "ve a la cocina despacio"
{"contract_version": "1.1.0", "status": "accepted", "noul": 1.0, "n_cmds": 1,
 "relation": null, "commands": [{"skill": "GOTO", "place": "cocina", ...,
 "mods": ["slow"], "conf": 1.0}], "model": {"version": "1.0.0", "target": "python"}}

$ python cortex_model.py "andá a la sala y después volvé"
{"contract_version": "1.1.0", "status": "accepted", "noul": 1.0, "n_cmds": 2,
 "relation": "sequence", "commands": [{"skill": "GOTO", "place": "sala", ...},
 {"skill": "RETURN_HOME", ...}], "model": {"version": "1.0.0", "target": "python"}}
```

---

## 5. Dónde va el proyecto final (hoja de ruta)

`PLAN.md` §9. Criterio de cada fase y estado a la fecha:

| Fase | Entregable | Criterio de aceptación | Estado |
|---|---|---|---|
| **F0** | Entorno verificado | Nav2 arranca; el Burger se teleopera con `TwistStamped` | **Verificado** (instalado y usado en Lab 5) |
| **F1** | Mapa de la casa | `map.pgm` + `map.yaml`; AMCL converge en 3 puntos | Pendiente |
| **F2** | Nav2 + sitio | Llega a 3 waypoints enseñados, sin chocar | Pendiente |
| **F3** | Puente CORTEX | Un JSON de prueba mueve el robot: `GOTO` y `MOVE_DISTANCE` | Pendiente |
| **F4** | Cola y seguridad | Secuencia de 2 comandos; `STOP` cancela en < 100 ms | Pendiente |
| **F5** | Segundo mapa | Mismo código en `site_arena.yaml` sin recompilar | Pendiente |
| **F6** | Métricas e informe | Éxito por habilidad, latencia, tasa de aclaración | Pendiente |

Objetivos medibles del entregable (`PLAN.md` §10): éxito de tarea ≥ 0,90 · resolución de
lugares 1,00 · rechazo correcto ≥ 0,95 · latencia de `STOP` < 100 ms · 0 colisiones.

La demo final son ocho órdenes en tres minutos, incluida una **negativa** (`abrí la
puerta`) y el **cambio de mapa en caliente** (`site.yaml`), que es lo que distingue a ARV
de un laboratorio más.

---

## 6. Estructura del repositorio

```
arv/
├── PLAN.md                  # plan v2: robot, arquitectura, fases, evaluación
├── README.md                # este archivo
├── cortex/                  # CORTEX: modelo de lenguaje (completo y congelado)
│   ├── contract/            # contrato JSON v1.1.0
│   ├── runs/cortex-v4-lite/ # pesos, vocabulario, umbrales, REPORT.md
│   ├── tests/               # 179 unit tests
│   └── README.md            # documentación del modelo
└── (pendiente: src/, config/, maps/, eval/, test/ — F1 a F6)
```

---

## 7. Cómo correr todo

CORTEX (independiente del robot):

```bash
cd cortex
python cortex_model.py "girá noventa grados a la izquierda"
python -m src.model.repl            # consola: /prev, /noise, /metrics
make eval                           # métricas desde el dataset congelado
```

ARV (cuando exista F1+; requiere ROS 2 Lyrical):

```bash
ros2 launch turtlebot3_gazebo turtlebot3_house.launch.py
ros2 launch nav2_bringup bringup_launch.py map:=maps/casa.yaml use_sim_time:=true
ros2 run arv teach_waypoint --name cocina --aliases "cocina,la cocina,kitchen"
```

Notas verificadas del entorno: `/cmd_vel` es `geometry_msgs/TwistStamped` en Lyrical
(`teleop_twist_keyboard --ros-args -p stamped:=true`); SLAM y AMCL son mutuamente
excluyentes; los workspaces ROS 2 se recompilan en su ruta actual.

---

## 8. Documentación

- [`PLAN.md`](PLAN.md) — plan v2 completo: correcciones al plan v1, entorno, sitio,
  habilidades, contrato, fases, riesgos y diferencias con Microduck.
- [`cortex/README.md`](cortex/README.md) — uso del modelo, estados del contrato,
  métricas, reproducción y límites.
- [`cortex/contract/contract.json`](cortex/contract/contract.json) — el único
  acoplamiento entre CORTEX y ARV.
