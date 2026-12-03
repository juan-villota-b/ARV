# ARV — robot que obedece órdenes en español

**CORTEX entiende, ARV actúa.** Proyecto final de Robótica (UNAL Manizales, Semestre VIII):
un TurtleBot3 Burger simulado en Gazebo Sim que recibe una orden en español, la convierte
en un contrato JSON, resuelve el lugar contra un mapa y ejecuta una habilidad determinista.

Este repositorio contiene las dos mitades: **CORTEX** (modelo congelado en `cortex/`) y
**ARV** (robot, mapas, navegación y habilidades). El plan completo está en [`PLAN.md`](PLAN.md).

| Dato | Valor |
|---|---|
| Estado | **CORTEX congelado + ARV implementado y demostrado** |
| Corte | 2026-12-02 |
| Simulador | Gazebo Sim 10.5 (`gz sim`), ROS 2 Lyrical |
| Robot | TurtleBot3 Burger |
| Modelo | **CORTEX v4-lite congelado** |
| Mapas | **3 casas reales** (CC BY 4.0) con mundo Gazebo, `site.yaml` y mapa de paredes |
| Pruebas | **125 unit tests ARV OK** + **179 tests CORTEX OK** (verificado 2026-12-02) |
| Demo | Casa 1 con CORTEX v4-lite + Nav2/AMCL y e2e PASS |

Documentación: [entorno](docs/ENVIRONMENT.md) · [mapas](docs/MAPS.md) ·
[arquitectura](docs/ARCHITECTURE.md) · [exploración y nombrado](docs/EXPLORATION.md) ·
[demo y evidencia](docs/DEMO.md) · [flujo explorar → nombrar → navegar](docs/APP.md)

---

## 1. Qué es

```text
 orden en español
        │
        ▼
┌───────────────────┐   contract.json v1.1.0   ┌──────────────────────────────┐
│ CORTEX            │ ───────────────────────► │ cortex_bridge                │
│ CNN 330k params   │   skill, place, mods...   │  STOP por keyword            │
│ en `cortex/`      │                          │  rechazo de manipulación     │
└───────────────────┘                          │  fast path determinista      │
                                               └──────────────┬───────────────┘
                                                              ▼
                                               ┌──────────────────────────────┐
                                               │ task_manager                 │
                                               │  place → pose (site.yaml)    │
                                               │  afordancias + rangos        │
                                               │  cola, PAUSE/RESUME, STOP    │
                                               └───────┬──────────────┬───────┘
                                                       │              │
                                             /cmd_vel  │              │ NavigateToPose
                                                       ▼              ▼
                                                  Gazebo        Nav2 + AMCL
```

La decisión de diseño central: **el robot no entiende lenguaje**. CORTEX le entrega una
pose. Los nombres de los lugares son configuración (`sites/site_<casa>.yaml`), no
entrenamiento. Cambiar de mapa no cambia una línea de código.

---

## 2. Estado actual

| Componente | Estado | Evidencia |
|---|---|---|
| CORTEX v4-lite | **Completo y congelado** | `cortex/runs/cortex-v4-lite/REPORT.md` |
| Contrato JSON v1.1.0 | **Congelado** | `cortex/contract/contract.json` |
| Servicio CORTEX (TCP) | **Funcionando** | `tools/cortex_service.py`, 13–45 ms/frase |
| `arv_core` (contrato, sitio, planner, skills) | **Completo** | 125 tests, `docs/evidence/` |
| Exploración de mapa desconocido | **Completa** | fronteras + A* + barrido, [guía](docs/EXPLORATION.md) |
| Nombrado gráfico de habitaciones | **Completo** | GUI + sitio ARV + vocabulario CORTEX |
| Puente CORTEX → robot | **Completo** | `/arv/text` → `/arv/contract` → `/arv/plan` |
| Mapas de 3 casas reales | **Generados** | `docs/MAPS.md`, `docs/maps/*_gazebo.png` |
| Mapeo SLAM casa 1 | **Completo** | 186×188 celdas, 6 lugares, `_slam.png` |
| Navegación AMCL/Nav2 casa 1 | **Completo** | GOTO, APPROACH, RETURN_HOME, PATROL |
| Ruta planificada (A\*) | **Implementada** | A\* desde cualquier pose + Nav2 de respaldo |
| Habilidades deterministas | **13 + SPIN** | `docs/DEMO.md` |
| STOP en tiempo real | **0.26–0.36 ms** | `docs/evidence/final_arv.log` |
| Limpieza de Gazebo | **Verificada** | `scripts/arv_kill.sh`, `pgrep` = 0 |
| Casas 2/3 | Mapas listos; GOTO verificado en 2 y 3; mapas SLAM rotados rechazados | `house2_goto.log`, `house3_demo.log` |
| Extensión ARV | **SPIN** (además de las 13 habilidades del contrato v1.1.0) | `docs/DEMO.md` |

---

## 3. Las tres casas

Planos reales del dataset **Modified Swiss Dwellings (enriched)**, CC BY 4.0, con geometría
vectorial en metros. Cada casa tiene su mundo Gazebo, su preview 2D, su screenshot de
Gazebo, su mapa de ocupación y su `site.yaml`.

| Casa | Huella | Habitaciones | Preview | Gazebo |
|---|---|---|---|---|
| `msd-040a1411-piso-compacto` | 9.7 × 9.6 m | 6 | [PNG](docs/maps/msd-040a1411-piso-compacto.png) | [PNG](docs/maps/msd-040a1411-piso-compacto_gazebo.png) |
| `msd-0869a4d4-piso-balcones` | 9.9 × 12.1 m | 6 | [PNG](docs/maps/msd-0869a4d4-piso-balcones.png) | [PNG](docs/maps/msd-0869a4d4-piso-balcones_gazebo.png) |
| `msd-3b8fe289-piso-5d` | 10.6 × 10.9 m | 8 | [PNG](docs/maps/msd-3b8fe289-piso-5d.png) | [PNG](docs/maps/msd-3b8fe289-piso-5d_gazebo.png) |

El **mapa 2D** no usa áreas de color: dibuja los muros y **un punto por
habitación** con su nombre (`cocina`, `baño`, `sala`, `corredor`,
`habitación 1`, …) y su coordenada `(x, y)` en el frame `map`. Los mundos de
Gazebo usan un suelo neutro. Detalle, fuentes y decisiones de simulación:
[`docs/MAPS.md`](docs/MAPS.md).

---

## 4. Arranque rápido

Requisitos: ROS 2 Lyrical, `gz sim` 10.5, `nav2_bringup`, `slam_toolbox`,
`turtlebot3_gazebo`, `ros_gz_*`. El venv de CORTEX se crea una vez:

```bash
cd cortex
python3 -m venv .venv
.venv/bin/pip install --index-url https://download.pytorch.org/whl/cpu torch numpy pyyaml matplotlib
cd ..
```

Construir y probar:

```bash
scripts/arv_build.sh
# colcon build --symlink-install
# Ran 125 tests ... OK
```

Flujo completo de una casa nueva en un solo comando:

```bash
scripts/arv_all.sh
# opcional: scripts/arv_all.sh <house> <timeout_s>
```

Interfaz gráfica primero (mapa en vivo, Gazebo y consola):

```bash
scripts/arv_app.sh
```

Demo completa (casa 1 ya mapeada):

```bash
scripts/arv_demo.sh start msd-040a1411-piso-compacto          # headless
scripts/arv_demo.sh start msd-040a1411-piso-compacto --gui    # + ventana Gazebo
scripts/arv_console.sh
# o el test end-to-end completo:
scripts/arv_e2e.sh msd-040a1411-piso-compacto
```

RViz (en otra terminal), con la ruta A* en `/arv/route`:

```bash
source /opt/ros/lyrical/setup.bash
source install/setup.bash
rviz2 -d install/arv_bringup/share/arv_bringup/rviz/arv.rviz \
      --ros-args -p use_sim_time:=true
# el Path ya apunta a /arv/route (no uses /plan: Nav2 publica el suyo)
```

Órdenes de ejemplo:

```text
¿dónde estás?
girá noventa grados a la izquierda
avanzá medio metro
ve a la sala
andá a la sala y después volvé
acercate al baño
girá hasta mirar la cocina
avanzá hasta que veas algo
date cinco vueltas
patrullá la sala y la cocina dos veces
andá a la sala, la cocina y el baño
abrí la puerta          ← rechazo
pará                    ← cero en < 1 ms
```

Una orden suelta sin consola:

```bash
scripts/arv_console.sh --once "ve a la cocina" --wait 40
scripts/arv_demo.sh stop
```

Si cerrás la ventana de Gazebo, la simulación sigue; reabrí solo la GUI con
`scripts/arv_gui.sh`.

Mapear una casa desde cero:

```bash
scripts/arv_mapping.sh msd-040a1411-piso-compacto
# guarda maps/<casa>.pgm/.yaml y docs/maps/<casa>_slam.png
```

> Regla del proyecto: **nunca** abrir Gazebo sin ejecutar antes `scripts/arv_kill.sh`
> (o `scripts/arv_sim.sh stop`). Los scripts ya lo hacen al arrancar y al cerrar.

---

## 5. Habilidades

| Habilidad | Ejecuta | Frase típica |
|---|---|---|
| `MOVE_DISTANCE` | `/cmd_vel` + odometría | avanzá dos metros |
| `ROTATE` | `/cmd_vel` + odometría | girá noventa grados |
| `RETREAT` | `/cmd_vel` + odometría | retrocedé medio metro |
| `MOVE_UNTIL` | `/cmd_vel` + LiDAR | avanzá hasta que veas algo |
| `TURN_UNTIL` | mapa + odometría | girá hasta mirar la cocina |
| `GOTO` | A\* sobre el mapa + odometría; Nav2 de respaldo | ve a la cocina |
| `APPROACH` | A\* + odometría; Nav2 de respaldo | acercate al baño |
| `RETURN_HOME` | A\* al inicio; Nav2 de respaldo | volvé |
| `PATROL` | rutas A\* × repeticiones | patrullá la sala y la cocina dos veces |
| `PAUSE` / `RESUME` | cancelar + reemitir | esperá / seguí |
| `STOP` | cancelar todo | pará |
| `STATUS` | pose + lugar cercano | ¿dónde estás? |
| `SPIN` | N vueltas (extensión ARV) | date cinco vueltas |

`STOP` y las acciones imposibles (`abrí`, `agarrá`, `subí`, …) **no pasan por el modelo**.
La tabla de evidencias, con la salida real de cada orden, está en [`docs/DEMO.md`](docs/DEMO.md).

---

## 6. Resultados de CORTEX

Exactitud de **estructura completa** (toda la salida coincide, no una cabeza suelta).
Pesos `runs/cortex-v4-lite`, semilla 2026. Fuente:
[`cortex/runs/cortex-v4-lite/REPORT.md`](cortex/runs/cortex-v4-lite/REPORT.md).

| Split | Estructura | Estado | Intent |
|---|---:|---:|---:|
| test sintético | 0,8241 | 0,8970 | 0,9827 |
| humano limpio | **0,8990** | 0,9899 | 0,9596 |
| humano + typos | 0,6869 | 0,7576 | 0,7980 |
| humano + ruido leve | 0,8485 | 0,9495 | 0,9394 |
| humano + ruido moderado | 0,7576 | 0,8990 | 0,9192 |
| humano + ruido fuerte | 0,6970 | 0,8485 | 0,8687 |

`skill` F1 humano: **1,0000** · 561 frases ciegas: **534 correctas = 0,952**.
Latencia host batch 1: ~1,6 ms media, p95 ~5,2 ms (CPU); por TCP, 13–45 ms.

**Límites declarados:** las órdenes de tres comandos son la clase más débil; `conf` está
calibrada sobre el corpus y en frases humanas es sobreconfiada, por lo que `status` y la
validación de ARV mandan. `MOVE_UNTIL` y las rutas de tres lugares se resuelven en el
fast path determinista de ARV; `abrí la puerta` se rechaza en ARV.

---

## 7. Estructura del repositorio

```text
ARV/
├── PLAN.md                    # plan v2 del proyecto
├── README.md                  # este archivo
├── cortex/                    # CORTEX: modelo congelado, contrato, tests
├── src/
│   ├── arv_core/              # contrato, sitio, afordancias, planner, nodos
│   ├── arv_bringup/           # launch, mundos, params Nav2/SLAM, config
│   └── arv_explore/           # ruta de mapeo + A* sobre grilla
├── tools/                     # plan2world, cortex_service, previews, map_info
├── scripts/                   # build, sim, nav, mapping, demo, e2e, kill, preview
├── maps/
│   ├── plans/*.json           # planos editables de las 3 casas
│   ├── <casa>_gt.yaml/.pgm    # mapas de referencia
│   └── <casa>.yaml/.pgm       # mapas de AMCL/Nav2 (SLAM o referencia)
├── sites/site_<casa>.yaml     # nombres → poses
├── docs/
│   ├── ENVIRONMENT.md         # entorno verificado
│   ├── MAPS.md                # las 3 casas y sus imágenes
│   ├── ARCHITECTURE.md        # nodos, skills, mapeo
│   ├── DEMO.md                # órdenes y evidencia
│   ├── evidence/              # logs crudos de la demo
│   └── maps/                  # previews 2D y screenshots de Gazebo
├── test/                      # tests puros (core, grilla, ruta, fronteras, nombres, cobertura)
└── research/floorplans.json   # fuente de los planos reales
```

---

## 8. Pruebas

```bash
scripts/arv_build.sh
# colcon build --symlink-install
# Ran 125 tests in 0.0XXs
# OK
```

Exploración de una casa sin mapa y nombrado de habitaciones:

```bash
scripts/arv_explore.sh msd-040a1411-piso-compacto --timeout=780
scripts/arv_label.sh msd-040a1411-piso-compacto
```

Cubren: validación del contrato, resolución de lugares y alias, afordancias y rangos,
planner (GOTO, APPROACH, secuencias, PATROL, SPIN, rechazos), STOP por keyword,
fast path (`N vueltas`, `MOVE_UNTIL`, repeticiones), cinemática, LiDAR, ruta A* sobre el
mapa (incluida la pose que sellaba Nav2) y el seguidor de waypoints con robot simulado.

Integración (Gazebo real, sin mocks):

```bash
scripts/arv_mapping.sh msd-040a1411-piso-compacto
scripts/arv_demo.sh start msd-040a1411-piso-compacto          # headless
scripts/arv_demo.sh start msd-040a1411-piso-compacto --gui    # + ventana Gazebo
scripts/arv_console.sh --once "ve a la sala" --wait 40
scripts/arv_demo.sh stop
```

---

## 9. Limitaciones y siguientes pasos

1. **Casas 2/3**: los mapas y sitios están listos; el mismo código navega en las casas 2 y
   3 sobre el mapa de referencia (`house2_goto.log`, `house3_demo.log`). Las rutas de
   mapeo completaron 5/5 y 7/7 lugares, pero los mapas SLAM salieron rotados; el gate de
   calidad los rechaza y se usa el mapa de referencia. La casa 1 también usa el mapa de
   referencia tras el rediseño visual; el SLAM viejo queda como `_slam_old`.
   La exploración de fronteras ya está implementada en `docs/EXPLORATION.md`; queda
   integrar el mapa explorado con la navegación por nombres y mejorar el SLAM de las
   casas 2/3.
2. **Modelo**: CORTEX no cubre todas las frases del plan; el fast path determinista cubre
   las que faltan. Reentrenar CORTEX con `MOVE_UNTIL` y rutas de tres lugares es trabajo
   futuro, no bloquea la demo.
3. **Hardware**: todo es simulación. El ESP32-S3, int8 y la latencia embebida no se midieron.
4. **CPU**: los nodos Python procesan el reloj de simulación; los mundos ya lo bajan a
   250 Hz. CORTEX v4-lite responde en 13–45 ms por frase.
