# ARV — Informe técnico

**Robot autónomo que obedece órdenes en español, 100 % local.**

| Dato | Valor |
|---|---|
| Curso | Robótica · UNAL Manizales · Semestre VIII · 2026-2 |
| Autores | Jhon Hesneydert Londoño · Juan David Villota |
| Robot | TurtleBot3 Burger simulado |
| Simulador | Gazebo Sim 10.5 (`gz sim`) |
| Middleware | ROS 2 Lyrical |
| Modelo | CORTEX v4-lite congelado |
| Mapas | 3 casas reales del dataset MSD (CC BY 4.0) |
| Pruebas | **127 tests ARV + 179 tests CORTEX = 306 OK** |
| Estado | Mapeo, navegación, voz y obstáculos dinámicos implementados y verificados |

**Material audiovisual**

- [Mapeo autónomo — 7:22](https://www.youtube.com/watch?v=9y8qmBGDqDk)
- [Navegación por comandos de voz en español](https://www.youtube.com/watch?v=1ngp6zhQDaE)
- [Diapositivas de sustentación](presentation/PRESENTACION_ARV.pdf)
- [Repositorio](https://github.com/juan-villota-b/ARV)

---

## Contenido

1. [Resumen](#1-resumen)
2. [Introducción](#2-introducción)
3. [Arquitectura general](#3-arquitectura-general)
4. [Estructura del repositorio](#4-estructura-del-repositorio)
5. [CORTEX: comprensión del lenguaje](#5-cortex-comprensión-del-lenguaje)
6. [Mapas y sitios](#6-mapas-y-sitios)
7. [Mapeo autónomo](#7-mapeo-autónomo)
8. [Navegación con mapa conocido](#8-navegación-con-mapa-conocido)
9. [Voz local con Whisper](#9-voz-local-con-whisper)
10. [Pruebas y evidencia](#10-pruebas-y-evidencia)
11. [Limitaciones y trabajo futuro](#11-limitaciones-y-trabajo-futuro)
12. [Reproducibilidad](#12-reproducibilidad)
13. [Referencias](#13-referencias)

---

## 1. Resumen

ARV es un sistema completo de robótica móvil que recibe una orden en español, la
convierte en una intención estructurada, resuelve el lugar contra un mapa y
ejecuta una habilidad de navegación sobre ROS 2.

El proyecto separa dos responsabilidades:

- **CORTEX** entiende el lenguaje. Es una CNN pequeña y congelada que transforma
  la frase en un contrato JSON.
- **ARV** actúa. Resuelve el lugar, valida la acción, planifica la ruta y mueve
  el robot.

La decisión de diseño central es que **el robot no entiende lenguaje** y
**CORTEX no conoce el mapa**. Se encuentran en un contrato JSON. Los nombres de
las habitaciones son configuración (`site.yaml`), no entrenamiento: cambiar de
casa no cambia una línea de código.

El sistema cubre dos fases completas:

1. **Mapeo desde cero**: el robot entra a una casa desconocida, explora con una
   ley de fronteras, construye el mapa con SLAM y lo guarda.
2. **Navegación con mapa**: AMCL localiza al robot, A\* planifica sobre el mapa,
   pure pursuit ejecuta la ruta y el LiDAR permite replanificar alrededor de
   obstáculos que no están en el mapa.

---

## 2. Introducción

### 2.1 Problema

Los laboratorios tradicionales de robótica resuelven una pregunta aislada:
cinemática directa, cinemática inversa, control, trayectorias o mapeo. Un robot
útil necesita cerrar el lazo completo:

```text
lenguaje → intención → pose → ruta → movimiento
```

Además, la mayoría de los asistentes comerciales dependen de la nube. Eso agrega
latencia, costo por consulta y exposición de datos privados. ARV propone lo
contrario: **inferencia y navegación locales**, en el borde.

### 2.2 Objetivo

Construir un robot simulado que:

- entienda órdenes en español con ambigüedad, sinónimos y errores de ASR;
- navegue en casas reales representadas en Gazebo;
- explore una casa sin mapa previo;
- esquive obstáculos dinámicos y replanifique en tiempo real;
- funcione sin enviar audio, texto ni mapas a la nube.

### 2.3 Alcance

El entregable incluye:

- modelo CORTEX congelado y su contrato;
- tres casas reales con mundo Gazebo, mapa y sitio;
- exploración autónoma por fronteras;
- navegación con AMCL/Nav2 y A\* propio;
- skills deterministas y consola en español;
- demo de voz con Whisper local;
- pruebas unitarias y evidencia de corridas reales.

No incluye hardware físico. Todo el movimiento se simula en Gazebo.

---

## 3. Arquitectura general

### 3.1 Dos mitades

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
                                               │  A* + memoria de obstáculos  │
                                               └───────┬──────────────┬───────┘
                                                       │              │
                                             /cmd_vel  │              │ /arv/route
                                                       ▼              ▼
                                                  Gazebo        Nav2 + AMCL
```

### 3.2 Flujo de una orden

1. La consola publica el texto en `/arv/text`.
2. `cortex_bridge` reconoce `STOP` y acciones imposibles antes del modelo.
3. CORTEX devuelve un contrato JSON con una o más habilidades.
4. `task_manager` valida el contrato, resuelve `place → pose` y revisa
   afordancias.
5. La habilidad se ejecuta con A\* + pure pursuit, o con `/cmd_vel` directo.
6. El resultado se publica en `/arv/skill_result` y el estado en `/arv/status`.

### 3.3 Componentes

| Componente | Responsabilidad |
|---|---|
| `cortex/` | Modelo congelado, contrato, tests y servicio TCP. |
| `cortex_bridge` | Puente ROS ↔ CORTEX, STOP, rechazos y fast path. |
| `task_manager` | Resolución del sitio, afordancias, cola, A\*, replanificación. |
| `arv_explore` | Ley de fronteras, A\* sobre mapa parcial y control de exploración. |
| `path_follow` | Pure pursuit con corrección de rumbo y protección LiDAR. |
| `obstacles` | Memoria temporal de obstáculos detectados por LiDAR. |
| `arv_bringup` | Launch, mundos Gazebo, parámetros Nav2/SLAM, RViz. |
| `tools/` | Generación de planos, mapas, servicio CORTEX y validadores. |
| `scripts/` | Build, simulación, mapeo, navegación, demo, evidencia y limpieza. |
| `test/` | Pruebas puras sin ROS. |
| `presentation/` | Deck Slidev y PDF de sustentación. |

### 3.4 Funcionalidades

| Funcionalidad | Estado | Dónde |
|---|---|---|
| Órdenes en español → contrato JSON | Completo | `cortex/`, `cortex_bridge` |
| STOP por keyword en microsegundos | Completo | `language.py`, `task_manager` |
| Rechazo de acciones imposibles | Completo | `affordances.py` |
| Nombres → poses sin reentrenar | Completo | `site.py`, `sites/*.yaml` |
| Tres casas reales en Gazebo | Completo | `src/arv_bringup/worlds/` |
| Mapeo SLAM desde cero | Completo | `arv_explore`, `slam_toolbox` |
| Exploración por fronteras | Completo | `frontier.py`, `explore.py` |
| Navegación A\* con eje medial | Completo | `grid_planner.py`, `task_manager` |
| Pure pursuit con seguridad LiDAR | Completo | `path_follow.py` |
| Replanificación por obstáculos dinámicos | Completo | `obstacles.py`, `task_manager` |
| Navegación de respaldo con Nav2/AMCL | Completo | `nav2.launch.py` |
| Voz local con Whisper | Demo | pipeline externo + CORTEX |
| Evidencia y pruebas | Completo | `test/`, `docs/evidence/` |

---

## 4. Estructura del repositorio

```text
ARV/
├── README.md                       # este informe
├── PLAN.md                         # plan original del proyecto
├── cortex/                         # CORTEX: modelo, contrato, tests
│   ├── runs/cortex-v4-lite/        # pesos congelados y reporte
│   ├── contract/contract.json      # contrato v1.1.0
│   ├── configs/                    # vocabularios por casa
│   └── tests/                      # 179 tests
├── src/
│   ├── arv_core/                   # contrato, sitio, planner, skills, nodos
│   │   ├── arv_core/nodes/         # task_manager, cortex_bridge, consola
│   │   ├── arv_core/grid_planner.py# A* sobre grilla
│   │   ├── arv_core/path_follow.py # pure pursuit
│   │   └── arv_core/obstacles.py   # memoria de obstáculos
│   ├── arv_bringup/                # launch, mundos, params, RViz
│   └── arv_explore/                # exploración por fronteras
├── tools/                          # plan2world, mapas, servicio CORTEX
├── scripts/                        # build, sim, nav, mapping, demo, obstacle
├── maps/
│   ├── plans/*.json                # planos editables
│   ├── <casa>_gt.yaml/.pgm         # mapas de referencia
│   └── <casa>.yaml/.pgm            # mapas de AMCL/Nav2
├── sites/site_<casa>.yaml          # nombres → poses
├── docs/
│   ├── ARCHITECTURE.md
│   ├── EXPLORATION.md
│   ├── MAPS.md
│   ├── DEMO.md
│   ├── ENVIRONMENT.md
│   ├── evidence/                   # logs crudos
│   └── maps/                       # previews 2D y screenshots
├── presentation/                   # Slidev + PDF
├── test/                           # 127 tests ARV
└── research/floorplans.json        # fuente de los planos reales
```

---

## 5. CORTEX: comprensión del lenguaje

### 5.1 Modelo

CORTEX es una **CNN de caracteres**, no un LLM. No usa atención ni recurrencia.
Convierte hasta tres cláusulas de 32 tokens en un contrato con 13 habilidades.

| Parámetro | Valor |
|---|---:|
| Parámetros | **330 431** |
| Vocabulario | 2 705 palabras |
| Dimensión de embedding | 40 |
| Embedding de carácter | 14 → 28 |
| Longitud de carácter | 16 |
| Canales | 80 · 96 · 128 |
| Capa oculta | 160 |
| Cláusulas | 3 |
| Dropout | 0.3 |
| Pesos fp32 | 1 290.75 KiB |
| Pesos int8 | **322.69 KiB** |
| Latencia host (batch 1) | 1.6 ms media · 5.2 ms p95 |
| Latencia por TCP | 13–45 ms |

### 5.2 ¿Por qué una red y no reglas?

La gente no habla en comandos. Dice:

```text
andá a la sala y después volvé
acercate al baño
girá hasta mirar la cocina
date cinco vueltas
```

o escribe `bano`, `bñao`, `salaa`. Un ASR agrega ruido, elisiones y
sustituciones. Con reglas, cada sinónimo, typo o composición de dos órdenes es
una regla nueva; el espacio crece combinatorialmente.

La red generaliza desde ejemplos: la misma intención con distintas palabras, la
misma palabra con distinto ruido. Lo determinista no desaparece:

- `STOP` se reconoce antes del modelo;
- las acciones imposibles se rechazan en ARV;
- el fast path cubre estructuras exactas que el modelo congelado no maneja.

**La red entiende; las reglas protegen.**

### 5.3 Resultados

Exactitud de estructura completa, no de una cabeza aislada:

| Split | Estructura | Status | Intent |
|---|---:|---:|---:|
| test sintético | 0.824 | 0.897 | 0.983 |
| **humano limpio** | **0.899** | **0.990** | **0.960** |
| humano + typos | 0.687 | 0.758 | 0.798 |
| humano + ruido leve | 0.849 | 0.950 | 0.939 |
| humano + ruido fuerte | 0.697 | 0.849 | 0.869 |

- `skill` F1 humano: **1.000**.
- 561 frases ciegas: **534 correctas = 95.2 %**.
- Los typos fuertes bajan a 68.7 %; por eso el sistema no usa la red sola en el
  camino crítico.

### 5.4 Huella para hardware

El modelo se exporta a int8:

```text
fp32: 1 290.75 KiB
int8:   322.69 KiB
```

Los pesos entran en un ESP32-S3 con PSRAM; el runtime y las activaciones piden
menos de 1 MiB. La latencia embebida todavía no se midió en placa: es el
siguiente hito. Lo medido es 1.6 ms en CPU host y 322.69 KiB de pesos.

La inferencia puede vivir en el robot, no en un servidor. Eso elimina latencia
de red, costo por consulta y el riesgo de mandar audio o datos de la casa a la
nube.

---

## 6. Mapas y sitios

### 6.1 Tres casas reales

Los planos vienen de **Modified Swiss Dwellings (enriched)**, CC BY 4.0:
geometría vectorial en metros de apartamentos reales. No son dibujos inventados.

| Casa | Huella | Habitaciones | Preview | Gazebo |
|---|---|---|---|---|
| `msd-040a1411-piso-compacto` | 9.7 × 9.6 m | 6 | [PNG](docs/maps/msd-040a1411-piso-compacto.png) | [PNG](docs/maps/msd-040a1411-piso-compacto_gazebo.png) |
| `msd-0869a4d4-piso-balcones` | 9.9 × 12.1 m | 6 | [PNG](docs/maps/msd-0869a4d4-piso-balcones.png) | [PNG](docs/maps/msd-0869a4d4-piso-balcones_gazebo.png) |
| `msd-3b8fe289-piso-5d` | 10.6 × 10.9 m | 8 | [PNG](docs/maps/msd-3b8fe289-piso-5d.png) | [PNG](docs/maps/msd-3b8fe289-piso-5d_gazebo.png) |

**Figura 1.** Casa 1: mapa 2D con nombres y coordenadas, y su mundo en Gazebo.

| Mapa 2D | Gazebo |
|---|---|
| ![Mapa 2D casa 1](docs/maps/msd-040a1411-piso-compacto.png) | ![Gazebo casa 1](docs/maps/msd-040a1411-piso-compacto_gazebo.png) |

### 6.2 Del plano al mundo Gazebo

```text
research/floorplans.json
        │
        ▼
maps/plans/<casa>.json          # muros, puertas, habitaciones, inicio
        │
        ▼
tools/plan2world.py
        │
        ├── src/arv_bringup/worlds/<casa>.sdf
        ├── maps/<casa>_gt.yaml/.pgm
        └── sites/site_<casa>.yaml
```

Decisiones de simulación:

- muros de **0.12 m** de espesor;
- muebles **visuales sin colisión**;
- el LiDAR ignora la decoración con una máscara de visibilidad;
- un solo suelo neutro para toda la casa;
- resolución de mapa **0.05 m/celda**;
- casa 1: **216 × 224** celdas (10.8 × 11.2 m).

Así el mapa de Nav2 coincide con la casa y el robot no inventa obstáculos en un
armario decorativo.

### 6.3 Nombres, sitios y coordenadas

El robot nunca recibe la palabra «cocina»: recibe una pose `(x, y, yaw)` en el
frame `map`. La única fuente de nombres es `sites/site_<casa>.yaml`.

Ejemplo de la casa 1:

```text
home · sala · cocina · corredor · baño · habitación 1 · habitación 2
ids: sala_comedor, pasillo_1, bano_1, dormitorio_1, dormitorio_2
```

Cada waypoint tiene:

```yaml
cocina:
  pose: [-2.545, 0.615, 0.0]
  tolerance: {xy: 0.3, yaw: 0.35}
  aliases: [cocina, kitchen]
```

Los alias conservan la tilde y las palabras que la persona usa. Si una casa
tiene dos baños, el alias genérico `baño` no se asigna a ninguno de los dos:
sería ambiguo. El mismo vocabulario se exporta a CORTEX con
`tools/site_to_cortex.py`.

Cambiar de casa es cambiar el YAML y el mapa; no se recompila ni se reentrena el
modelo.

---

## 7. Mapeo autónomo

Esta es la fase en la que **no existe mapa**. El robot debe explorar la casa,
construir el mapa y guardarlo.

### 7.1 Pipeline

```text
Gazebo + TurtleBot3 + LiDAR 360°
        │
        ├── /scan ─────────────► slam_toolbox ───► /map
        │                                           │
        └── TF map → base_footprint ────────────────┤
                                                    ▼
                                        arv_explore (ley de fronteras)
                                                    │
                                                    ▼
                                          /cmd_vel (TwistStamped)
                                                    │
                                                    ▼
                                             map_saver
```

[![Mapeo autónomo en RViz y Gazebo](docs/media/video_mapeo.jpg)](https://www.youtube.com/watch?v=9y8qmBGDqDk)

*Video 1. Mapeo autónomo: RViz a la izquierda, Gazebo a la derecha.*

### 7.2 SLAM

- `slam_toolbox` en modo **asíncrono**.
- Procesa escaneos a **4 Hz**.
- **Sin loop closing**.
- `use_sim_time` en SLAM, bridge y `robot_state_publisher`.
- El frame `map` queda fijado en la pose inicial.
- El robot espera **4 s** quieto para estabilizar el frame.
- No hace giro inicial de 360°: el LiDAR ya ve todo, y girar en el sitio
  acumulaba rotación por desfases entre `/scan` y TF.

El mapa es una grilla de ocupación:

```text
0    = ocupado
254  = libre
205  = desconocido
```

### 7.3 Ley de fronteras

Una **frontera** es una celda libre conocida que toca una celda desconocida.

En cada ciclo:

1. **Detecta** todas las fronteras.
2. **Agrupa** por conectividad.
3. **Descarta** grupos de menos de 4 celdas (ruido de SLAM).
4. **Elige la celda objetivo**:
   - primero, la celda de frontera con **más holgura** (el centro del hueco de
     una puerta, no una esquina del marco);
   - la distancia solo desempata;
   - se prueban las celdas no visitadas hasta encontrar una alcanzable.
5. **Planifica** con A\* sobre celdas libres conocidas.
6. **Puntúa** la frontera y elige la mejor.
7. **Conduce** hasta ella con un carrot.
8. **Marca** la frontera como visitada.
9. Repite hasta que no quede ninguna frontera alcanzable.

#### Función de utilidad

```text
U = (ganancia / (1 + d/6 m))
    × (1 + 0.6 · novedad)
    × (0.6 + 0.4 · open_ratio)
    × (1 + 0.20 · derecha + 0.10 · adelante)
```

- **ganancia**: tamaño del grupo y área desconocida alrededor.
- **d**: longitud real de la ruta A\*, no distancia euclidiana.
- **novedad**: qué tan lejos está de todo lo ya visitado.
- **open_ratio**: fracción de la ruta que va por espacio abierto.
- **derecha/adelante**: desempate frente-derecha, no un seguidor de pared puro.

También hay histéresis: si la nueva meta está a menos de 0.8 m de la anterior y
todavía no expiró la ventana, se favorece con un 20 %.

#### Holguras de planificación

SLAM engorda las paredes 1–2 celdas. Una puerta real de 0.8 m puede parecer de
0.25 m. Por eso el planificador prueba, en orden:

```text
5 celdas = 0.25 m
2 celdas = 0.10 m
1 celda  = 0.05 m  (último recurso)
```

La última holgura permite cruzar huecos por los que el robot cabe físicamente,
sin terminar la exploración en la puerta.

#### Parada

La exploración termina solo cuando **no queda ninguna frontera alcanzable**, o
cuando se agota el timeout. Una frontera fallida se bloquea temporalmente; si el
mapa crece detrás de ella, puede volver a elegirse.

### 7.4 A\* de exploración

A\* busca el camino de menor costo en la grilla:

```text
f(n) = g(n) + h(n)
```

- `g(n)`: costo real desde el inicio.
- `h(n)`: distancia euclidiana a la meta (admisible).
- 8 vecinos: recto cuesta 1, diagonal cuesta √2.
- No se permiten diagonales que corten una pared.
- Se agrega un costo suave de **eje medial** para preferir el centro del pasillo.

### 7.5 Control de movimiento

El explorador no usa Nav2: planifica sobre el mapa parcial y publica `/cmd_vel`
directamente.

| Parámetro | Valor |
|---|---:|
| Velocidad lineal | 0.18 m/s |
| Velocidad angular máxima | 0.60 rad/s |
| Lookahead del carrot | 0.45 m |
| Guarda frontal LiDAR | 0.17 m |
| Tolerancia de llegada | 0.20 m |
| Detección de atasco | 15 s |
| Espera inicial | 4 s |
| Giro inicial | 0° |
| Giro por frontera | 0° |

El control es un **seguidor tipo carrot/pure pursuit**:

- avanza sin detenerse en cada waypoint;
- corrige el rumbo con el error angular;
- reduce la velocidad si el error es grande;
- frena si el LiDAR frontal ve algo;
- si se atasca, retrocede, gira hacia el lado libre y replanifica.

No hace giros de 360°: el LiDAR ya es de 360° y girar en el sitio acumulaba
rotación en SLAM.

### 7.6 Guardado y calidad

Al terminar:

```bash
ros2 run nav2_map_server map_saver_cli -f maps/<casa>_explored
```

Se generan:

```text
maps/<casa>_explored.yaml
maps/<casa>_explored.pgm
```

Solo si la exploración terminó sola se escribe:

```text
maps/<casa>_explored.ready
```

Si hubo timeout, el mapa queda parcial y **no** se marca como completo.

`tools/map_quality.py` mide la dirección dominante de las paredes. Si el mapa
SLAM sale rotado más de 8°, no se promueve a mapa de AMCL y se conserva como
evidencia.

### 7.7 Resultados del mapeo

La corrida de evidencia de la casa 1 recorrió:

| Métrica | Valor |
|---|---:|
| Trayectoria | **188.53 m** |
| Muestras de pose | **1 704** |
| Duración | ~8 min |
| Cobertura conocida | **68.4 %** |
| Cobertura mínima por cuarto | 11.5 % |
| Desviación de paredes | 7.5° (`ok=true`) |

| Cuarto | Cobertura |
|---|---:|
| habitación 1 | 96.5 % |
| sala | 11.5 % |
| corredor | 89.3 % |
| cocina | 98.1 % |
| habitación 2 | 66.7 % |
| baño | 93.5 % |

La sala quedó parcial porque la meta de frontera se eligió en una esquina del
marco de la puerta: el robot se trabó, la marcó como visitada y no quedó otra
frontera alcanzable. Esa causa se corrigió después: la meta ahora es la celda de
frontera con **más holgura**, es decir, el centro del hueco, y la distancia solo
desempata.

La simulación unitaria de `test_frontier.py` sí exige y verifica la cobertura
completa de tres habitaciones sintéticas, incluida la ruta por las puertas y la
parada por ausencia de fronteras.

El mapa de navegación final de la casa 1 es el **plano de referencia**; el mapa
explorado se regenera en cada corrida y no se versiona.

---

## 8. Navegación con mapa conocido

Cuando ya existe un mapa, cambia todo el stack: el robot se localiza, resuelve
el nombre del lugar y planifica sobre paredes conocidas.

### 8.1 Pipeline de una orden

```text
orden en español
      │
      ▼
CORTEX ──► contrato JSON ──► task_manager
                                  │
                                  ├── place → pose (site.yaml)
                                  ├── afordancias + rangos
                                  ├── A* sobre el mapa
                                  └── /arv/route
                                          │
                                          ▼
                                   pure pursuit
                                          │
                                          ▼
                                      /cmd_vel
```

[![Navegación por comandos de voz](docs/media/video_navegacion.jpg)](https://www.youtube.com/watch?v=1ngp6zhQDaE)

*Video 2. Navegación por comandos de voz en español.*

### 8.2 Localización y mapa

- `nav2_map_server` carga `maps/<casa>.yaml`.
- **AMCL** localiza al robot con el LiDAR y publica la TF `map → base_footprint`.
- Nav2 usa:
  - `global_costmap`: `static_layer` + `inflation_layer`;
  - `local_costmap`: `voxel_layer` suscrito a `/scan`, con `marking` y `clearing`.
- `task_manager` usa la pose corregida por AMCL/TF (`pose_source=auto`).
- Si la pose de AMCL y la odometría divergen más de 0.5 m, la navegación se
  detiene para no mover el robot con una localización inválida.

### 8.3 Planificación A\* con eje medial

ARV no usa solamente el planificador de Nav2. Planifica su propia ruta A\* sobre
la misma grilla y la publica en `/arv/route`.

| Parámetro | Valor |
|---|---:|
| Resolución | 0.05 m/celda |
| Holgura dura | 8 celdas = 0.40 m |
| Holgura mínima continua | 0.35 m |
| Holgura suave (eje medial) | 20 celdas ≈ 1.0 m |
| Peso del costo suave | 10 |
| Espaciado de waypoints | 0.20 m |
| Intentos por ruta | 3 |
| Velocidad de ruta | 0.12 m/s |
| Timeout por ruta | 180 s |

La función de costo suave es:

```text
penalización = w · ((soft_clearance - clearance) / soft_clearance)²
```

Así la ruta prefiere el centro del pasillo y no el borde de la pared. Si no hay
ruta con 8 celdas, baja la holgura; si aun así no hay ruta, recurre a Nav2.

### 8.4 Seguimiento pure pursuit

| Parámetro | Valor |
|---|---:|
| Lookahead | 0.32 m |
| Ganancia de rumbo | 1.1 |
| Giro máximo | 0.7 rad/s |
| Giro mínimo | 0.35 rad/s |
| Parada de seguridad | 0.24 m |
| Frenado gradual | 0.55 m |
| Tolerancia de meta | 0.10 m |
| Error máximo para avanzar | 0.6 rad |

La ley clásica de pure pursuit es:

```text
κ = 2 · sin(α) / L
ω = v · κ
```

donde `α` es el ángulo al punto de avance y `L` el lookahead. ARV usa una
variante con corrección proporcional de rumbo y reducción de velocidad según el
error y la distancia al obstáculo.

El seguidor:

- avanza continuamente, sin girar en el sitio en cada waypoint;
- reduce la velocidad al acercarse a una pared;
- si el frente se bloquea, intenta rodear por el lado libre;
- si no puede, retrocede y reporta `blocked` para que el `task_manager`
  replanifique.

### 8.5 Obstáculos dinámicos y replanificación

El mapa es estático. Una silla, una caja o una persona no están en él. El LiDAR
las detecta y el sistema las convierte en discos temporales.

```text
LiDAR /scan
   → seguidor detecta bloqueo frontal
   → descarta paredes conocidas
   → ObstacleMemory guarda (x, y, r)
   → A* replanifica desde la pose actual
   → publica /arv/route
   → pure pursuit ejecuta la nueva ruta
```

Detalles:

- El radio de planificación es:
  ```text
  r = radio_objeto + radio_Burger + margen
    = 0.12 + 0.113 + 0.05
    ≈ 0.283 m
  ```
- Los impactos cercanos se fusionan para no llenar el pasillo de discos.
- Cada disco tiene un **TTL de 25 s**: si el objeto desaparece, la ruta vuelve a
  pasar por ahí.
- `hit_is_known_wall()` evita crear obstáculos fantasma sobre paredes que ya
  están en el mapa.
- El `voxel_layer` de Nav2 también ve `/scan` y marca el obstáculo si se usa
  Nav2 como respaldo.

Para probarlo:

```bash
scripts/arv_obstacle.sh add -2.55 -2.70
scripts/arv_obstacle.sh list
scripts/arv_obstacle.sh remove armario_<nombre>
scripts/arv_obstacle.sh clear
```

El armario por defecto mide **0.6 × 0.6 × 1.8 m**, tiene colisión y es visible.
La meta no cambia; cambia la ruta.

### 8.6 Habilidades y comandos

| Habilidad | Ejecuta | Frase típica |
|---|---|---|
| `MOVE_DISTANCE` | `/cmd_vel` + odometría | avanzá dos metros |
| `ROTATE` | `/cmd_vel` + odometría | girá noventa grados |
| `RETREAT` | `/cmd_vel` + odometría | retrocedé medio metro |
| `MOVE_UNTIL` | `/cmd_vel` + LiDAR | avanzá hasta que veas algo |
| `TURN_UNTIL` | mapa + odometría | girá hasta mirar la cocina |
| `GOTO` | A\* sobre el mapa; Nav2 de respaldo | ve a la cocina |
| `APPROACH` | A\* + odometría; Nav2 de respaldo | acercate al baño |
| `RETURN_HOME` | A\* al inicio; Nav2 de respaldo | volvé |
| `PATROL` | rutas A\* × repeticiones | patrullá la sala y la cocina |
| `PAUSE` / `RESUME` | cancelar + reemitir | esperá / seguí |
| `STOP` | cancelar todo + cero | pará |
| `STATUS` | pose + lugar cercano | ¿dónde estás? |
| `SPIN` | N vueltas (extensión ARV) | date cinco vueltas |

`STOP` y las acciones imposibles (`abrí`, `agarrá`, `subí`, …) **no pasan por el
modelo**. El STOP publica cero en 0.26–0.36 ms.

### 8.7 Resultados de navegación

Rutas verificadas sobre el mapa de la casa 1:

```text
baño:        4.62 m
sala:        6.14 m
home:        2.55 m
```

Otras verificaciones:

- `GOTO`, `APPROACH`, secuencias, `PATROL`, `SPIN` y `STOP`.
- Rechazo de `abrí la puerta`.
- `house2_goto.log`: `GOTO cocina` en la casa 2.
- `house3_demo.log`: `GOTO cocina` en la casa 3.
- `arv_nav_verify.sh`: e2e con obstáculo dinámico y replanificación.

### 8.8 Mapa explorado vs. mapa de referencia

En el repositorio conviven dos mapas:

- `maps/<casa>_explored.yaml`: lo que construyó SLAM en la exploración.
- `maps/<casa>.yaml`: el mapa de referencia limpio, sin muebles, que usa
  AMCL/Nav2.

`scripts/arv_flow.sh navigate` usa el explorado si existe; si no, cae al mapa de
referencia. La casa 1 terminó usando el mapa de referencia porque el SLAM viejo
no coincidía con el rediseño de paredes. Para forzar el mapa limpio, se borran
los `_explored` y se navega con el canónico.

---

## 9. Voz local con Whisper

El demo de voz usa **Whisper (OpenAI)** para pasar audio a texto; el texto entra
a CORTEX. Todo corre en la máquina.

```text
micrófono → Whisper (STT local) → texto en español → CORTEX → JSON → ARV
```

### 9.1 Por qué Whisper

- Es multilingüe y fuerte en español con acentos y ruido.
- Puntúa y separa frases: el texto llega listo para el parser.
- Se ejecuta local y se cuantiza a int8.
- No hay API, no hay cuota y el audio no sale de la casa.

Vosk es más liviano pero menos robusto con ruido y acentos. La nube resuelve
precisión a cambio de latencia, costo y privacidad. Whisper local es el punto
medio.

### 9.2 Instalación

```bash
python3 -m venv ~/venvs/whisper
. ~/venvs/whisper/bin/activate
pip install faster-whisper sounddevice
# alternativa oficial: pip install -U openai-whisper
```

Modelos:

| Modelo | Parámetros | Uso sugerido |
|---|---:|---|
| `tiny` | 39 M | pruebas, placa muy limitada |
| `base` | 74 M | Raspberry Pi 4 |
| `small` | 244 M | Raspberry Pi 5 / PC |
| `medium` | 769 M | PC con GPU |

En el robot se usa `faster-whisper` con `compute_type="int8"`. Whisper **solo
transcribe**; la comprensión sigue siendo de CORTEX. Esa separación permite
cambiar micrófono, modelo o idioma sin tocar la navegación.

---

## 10. Pruebas y evidencia

### 10.1 Suites

```bash
scripts/arv_build.sh
# colcon build --symlink-install
# Ran 127 tests ... OK

cd cortex && .venv/bin/python -m unittest discover -s tests
# Ran 179 tests ... OK
```

Cubren:

- validación del contrato;
- resolución de lugares y alias;
- afordancias y rangos;
- planner (GOTO, APPROACH, secuencias, PATROL, SPIN, rechazos);
- STOP por keyword;
- fast path (`N vueltas`, `MOVE_UNTIL`, repeticiones);
- cinemática, LiDAR y seguidor de waypoints;
- ruta A\* sobre el mapa;
- fronteras, mapa y cobertura.

### 10.2 Evidencia

Los logs crudos están en [`docs/evidence/`](docs/evidence/). Allí se incluyen:

- 127 tests ARV;
- 179 tests CORTEX;
- e2e de la casa 1;
- GOTO en casas 2 y 3;
- órdenes de consola;
- exploración con cobertura por cuarto;
- calidad del mapa SLAM.

### 10.3 Integración real

```bash
scripts/arv_e2e.sh msd-040a1411-piso-compacto
scripts/arv_nav_verify.sh
```

`arv_nav_verify.sh` verifica STATUS, GOTO, MOVE_DISTANCE, STOP, rechazo,
limpieza de Gazebo y el rodeo de un obstáculo dinámico con replanificación.

---

## 11. Limitaciones y trabajo futuro

1. **Hardware real.** Todo el movimiento es simulación. El siguiente hito es un
   TurtleBot3 físico + Raspberry Pi 5, con ROS 2 y benchmark de CORTEX int8 en
   ESP32-S3.
2. **Exploración completa.** La ley de fronteras está implementada y probada en
   simulación unitaria; la corrida de evidencia cubrió 68.4 % y sirvió para
   encontrar el problema de la meta en la esquina de la puerta, ya corregido.
   Falta una corrida larga que cierre el 100 % de la casa.
3. **Voz.** Whisper local funciona para el demo; falta wake word, diálogo
   multi-turno y confirmación antes de actuar.
4. **Casas 2/3.** Los mapas y sitios están listos y `GOTO` está verificado; el
   SLAM de esas casas salió rotado y el gate de calidad lo rechaza. Se usa el
   mapa de referencia.
5. **Asistente.** Memoria de la casa, rutinas y preguntas compuestas son el
   siguiente paso natural, siempre con inferencia local.
6. **Licencia.** El código no declara una licencia propia; los planos del
   dataset son CC BY 4.0.

---

## 12. Reproducibilidad

### 12.1 Requisitos

- Ubuntu con ROS 2 Lyrical.
- `gz sim` 10.5.
- `nav2_bringup`, `slam_toolbox`, `turtlebot3_gazebo`, `ros_gz_*`.
- Python 3 y el venv de CORTEX.

### 12.2 Construir

```bash
cd ~/Documentos/Semestre_VIII/Robótica/ARV
scripts/arv_build.sh
```

### 12.3 Mapear una casa

```bash
scripts/arv_flow.sh explore msd-040a1411-piso-compacto --rviz --gui --timeout=1800
```

### 12.4 Navegar con el mapa

```bash
scripts/arv_flow.sh navigate msd-040a1411-piso-compacto --gui
scripts/arv_console.sh
```

Dentro de la consola:

```text
ve a la sala
acercate al baño
andá a la sala y después volvé
date cinco vueltas
pará
```

### 12.5 Obstáculo dinámico

```bash
scripts/arv_obstacle.sh add -2.55 -2.70
scripts/arv_obstacle.sh list
scripts/arv_obstacle.sh clear
```

### 12.6 Pruebas

```bash
scripts/arv_build.sh
cd cortex && .venv/bin/python -m unittest discover -s tests
```

---

## 13. Referencias

- Peter Corke, *Robotics, Vision and Control*, 3rd ed., Springer, 2023.
- [Modified Swiss Dwellings (enriched)](https://huggingface.co/datasets/philippds/modified-swiss-dwellings-enriched), CC BY 4.0.
- [ROS 2 Lyrical](https://docs.ros.org/)
- [Gazebo Sim](https://gazebosim.org/)
- [Nav2](https://docs.nav2.org/)
- [`slam_toolbox`](https://github.com/SteveMacenski/slam_toolbox)
- [Whisper (OpenAI)](https://github.com/openai/whisper)
- [faster-whisper](https://github.com/SYSTRAN/faster-whisper)
- Yamauchi, *A frontier-based approach for autonomous exploration*, 1997.
- A\*: Hart, Nilsson y Raphael, *A Formal Basis for the Heuristic Determination of Minimum Cost Paths*, 1968.
- Pure pursuit: Coulter, *Implementation of the Pure Pursuit Path Tracking Algorithm*, 1992.

---

<div align="center">

**ARV · Robótica · UNAL Manizales · 2026-2**

</div>
