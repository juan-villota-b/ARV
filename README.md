# ARV — CORTEX entiende, ARV actúa

<div align="center">

<img src="docs/media/banner.svg" alt="ARV: plano, ruta y robot" width="100%" />

**Navegación autónoma en español, 100 % local, sobre ROS 2 y Gazebo.**

[![ROS 2](https://img.shields.io/badge/ROS_2-Lyrical-1f3a5f?style=flat-square)](https://docs.ros.org/)
[![Gazebo](https://img.shields.io/badge/Gazebo_Sim-10.5-b4532a?style=flat-square)](https://gazebosim.org/)
[![Tests](https://img.shields.io/badge/tests-306_OK-3f6b53?style=flat-square)](#pruebas)
[![IA local](https://img.shields.io/badge/IA-local_·_sin_nube-1f3a5f?style=flat-square)](#por-qué-cortex)

[**Video · mapeo autónomo (7:22)**](https://www.youtube.com/watch?v=9y8qmBGDqDk) ·
[**Video · navegación por voz**](https://www.youtube.com/watch?v=1ngp6zhQDaE) ·
[**Diapositivas (PDF)**](presentation/PRESENTACION_ARV.pdf) ·
[**Repositorio**](https://github.com/juan-villota-b/ARV)

</div>

---

## Qué es

ARV es un **TurtleBot3 Burger** simulado en Gazebo que recibe una orden en español,
la convierte en un contrato JSON y ejecuta una habilidad determinista sobre un mapa.
El proyecto final de Robótica (UNAL Manizales, Semestre VIII) cierra el lazo completo:
**lenguaje → intención → pose → ruta → movimiento**.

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

La decisión de diseño central: **el robot no entiende lenguaje**. CORTEX le entrega
una pose. Los nombres de los lugares son configuración (`sites/site_<casa>.yaml`),
no entrenamiento. Cambiar de casa no cambia una línea de código.

---

## Por qué CORTEX

Una CNN de caracteres de **330 431 parámetros**, 2 705 palabras, 3 cláusulas y 13
habilidades. No es un LLM: es un parser supervisado, pequeño y cuantizable.

| Dato | Valor |
|---|---:|
| Parámetros | **330 431** |
| Pesos fp32 | 1 290.75 KiB |
| Pesos int8 | **322.69 KiB** |
| Latencia host (batch 1) | 1.6 ms media · 5.2 ms p95 |
| Latencia por TCP | 13–45 ms |
| Exactitud de estructura · humano limpio | **0.899** |
| Status · humano limpio | 0.990 |
| Skill F1 · humano | **1.000** |
| 561 frases ciegas | **534 correctas = 95.2 %** |

**¿Por qué una red y no reglas?** Porque la gente no habla en comandos: dice
«andá a la sala y después volvé», «acercate al baño», «date cinco vueltas», o
escribe `bano`, `bñao`, `salaa`. Un ASR agrega ruido, elisiones y sustituciones.
Con reglas, cada sinónimo, typo o composición es una regla nueva; con la red, la
misma intención se generaliza desde ejemplos. Lo determinista no desaparece:
`STOP`, los rechazos y el fast path siguen siendo reglas. **La red entiende; las
reglas protegen.**

> El modelo se exporta a **int8 (322.69 KiB)**: los pesos entran en un ESP32-S3
> con PSRAM y el runtime completo pide menos de 1 MiB. La medición embebida es
> trabajo futuro; lo medido es 1.6 ms en CPU host. La inferencia puede vivir en el
> robot, no en un servidor: sin latencia de red, sin cuota y sin mandar audio o
> datos de la casa a la nube.

---

## Las tres casas

Planos reales del dataset **Modified Swiss Dwellings (enriched)**, CC BY 4.0:
geometría vectorial en metros de apartamentos suizos. Cada casa tiene su mundo
Gazebo, su mapa de ocupación, su `site.yaml` y sus nombres humanos.

| Casa | Huella | Habitaciones | Preview | Gazebo |
|---|---|---|---|---|
| `msd-040a1411-piso-compacto` | 9.7 × 9.6 m | 6 | [PNG](docs/maps/msd-040a1411-piso-compacto.png) | [PNG](docs/maps/msd-040a1411-piso-compacto_gazebo.png) |
| `msd-0869a4d4-piso-balcones` | 9.9 × 12.1 m | 6 | [PNG](docs/maps/msd-0869a4d4-piso-balcones.png) | [PNG](docs/maps/msd-0869a4d4-piso-balcones_gazebo.png) |
| `msd-3b8fe289-piso-5d` | 10.6 × 10.9 m | 8 | [PNG](docs/maps/msd-3b8fe289-piso-5d.png) | [PNG](docs/maps/msd-3b8fe289-piso-5d_gazebo.png) |

Los nombres viven en el sitio, no en el modelo:

```text
home · sala · cocina · corredor · baño · habitación 1 · habitación 2
(ids: sala_comedor, pasillo_1, bano_1, dormitorio_1, dormitorio_2)
```

El **mapa 2D** dibuja los muros y un punto por habitación con su nombre y su
coordenada `(x, y)` en el frame `map`. La resolución es **0.05 m/celda**; la casa 1
ocupa 216 × 224 celdas (10.8 × 11.2 m). Detalle en [`docs/MAPS.md`](docs/MAPS.md).

---

## Exploración y navegación

<div align="center">

<a href="https://www.youtube.com/watch?v=9y8qmBGDqDk">
<img src="docs/media/video_mapeo.jpg" alt="Mapeo autónomo en RViz y Gazebo" width="82%" />
</a>

<sub><strong>Mapeo autónomo (7:22).</strong> RViz a la izquierda; Gazebo a la derecha.</sub>

</div>

### Explorar sin mapa

`arv_explore` implementa una ley de **fronteras**: celdas libres que tocan lo
desconocido. No hay una ruta fija por habitaciones.

1. Detecta y agrupa fronteras; descarta ruido de SLAM.
2. Elige la celda con **más holgura** —el centro del hueco de la puerta, no una
   esquina—; la distancia solo desempata.
3. Planifica A* sobre lo conocido, probando holguras de 5/2/1 celdas.
4. Puntúa novedad, profundidad y proporción de espacio abierto.
5. Se detiene solo cuando no queda ninguna frontera alcanzable.

El mapa lo construye `slam_toolbox` asíncrono (4 Hz, sin loop closing, alineado a
los ejes). La corrida de evidencia recorrió **188.53 m** en **1 704 muestras** y
cubrió **68.4 %** de las celdas libres de referencia; la sala quedó parcial porque
la meta de frontera se eligió en una esquina del marco. Esa causa se corrigió: la
meta ahora es el **centro de la puerta**. El mapa de navegación final usa el plano
de referencia; el mapa explorado se regenera en cada corrida.

### Navegar sin pegarse a las paredes

- **A\*** sobre la grilla de ocupación con costo suave de **eje medial**: prefiere
  el centro del pasillo (20 celdas ≈ 1.0 m), no el borde.
- Holgura dura de 8 celdas y mínimo continuo de **0.35 m**.
- Seguidor *pure pursuit* con carrot de **0.32 m**, ganancia de rumbo 1.1, giro
  máximo 0.7 rad/s y parada de seguridad a **0.24 m** del LiDAR.
- `Nav2` + `AMCL` localizan; la ruta A* se publica en **`/arv/route`** para verla
  en RViz. Nav2 queda como respaldo.
- Rutas verificadas: baño **4.62 m**, sala **6.14 m**, vuelta a casa **2.55 m**.

<div align="center">

<a href="https://www.youtube.com/watch?v=1ngp6zhQDaE">
<img src="docs/media/video_navegacion.jpg" alt="Navegación por comandos de voz" width="82%" />
</a>

<sub><strong>Navegación por comandos de voz en español.</strong> RViz con mapa, láser y ruta.</sub>

</div>

### Un armario aparece en la ruta

El robot no necesita un mapa nuevo: el LiDAR detecta el objeto, el `task_manager`
lo guarda como un disco transitorio y **replanifica A\*** hacia la misma meta.

```bash
# coordenadas del mapa (las mismas de la línea roja)
scripts/arv_obstacle.sh add -2.55 -2.70
scripts/arv_obstacle.sh list
scripts/arv_obstacle.sh remove armario_<nombre>
scripts/arv_obstacle.sh clear
```

El armario por defecto mide **0.6 × 0.6 × 1.8 m**, tiene colisión y es visible.
La meta no cambia; cambia la ruta.

---

## Voz local con Whisper

El demo de voz usa **Whisper (OpenAI)** para pasar audio a texto; el texto entra a
CORTEX. Todo corre en la máquina.

```text
micrófono → Whisper (STT local) → texto en español → CORTEX → JSON → ARV
```

**¿Por qué Whisper?** Es multilingüe y fuerte en español con acentos y ruido;
puntúa y separa frases, así el texto llega listo para el parser; y se ejecuta
local y se cuantiza a int8. No hay API, no hay cuota y el audio no sale de la casa.
Vosk es más liviano pero menos robusto; la nube resuelve precisión a cambio de
latencia, costo y privacidad.

```bash
python3 -m venv ~/venvs/whisper
. ~/venvs/whisper/bin/activate
pip install faster-whisper sounddevice
# alternativa oficial: pip install -U openai-whisper

# modelos: tiny 39M · base 74M · small 244M · medium 769M
# en el robot: faster-whisper, compute_type="int8"
```

En una Raspberry Pi 5 entra `small`; en una Pi 4 conviene `base`. Whisper **solo
transcribe**; la comprensión sigue siendo de CORTEX. Esa separación permite cambiar
micrófono, modelo o idioma sin tocar la navegación.

---

## Arranque rápido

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
# Ran 127 tests ... OK
```

Mapear una casa desde cero (Gazebo + RViz en vivo):

```bash
scripts/arv_flow.sh explore msd-040a1411-piso-compacto --rviz --gui --timeout=1800
# guarda maps/<casa>_explored.yaml/.pgm y la evidencia en docs/evidence/
```

Navegar con el mapa y el sitio de la casa:

```bash
scripts/arv_flow.sh navigate msd-040a1411-piso-compacto --gui
scripts/arv_console.sh
# dentro:  ve a la sala
#          acercate al baño
#          andá a la sala y después volvé
#          pará
```

Una orden suelta:

```bash
scripts/arv_console.sh --once "ve a la cocina" --wait 40
scripts/arv_flow.sh stop
```

Si cerrás la ventana de Gazebo, la simulación sigue; reabrí solo el cliente con
`scripts/arv_gui.sh`.

---

## Habilidades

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
modelo**. Evidencia de cada orden en [`docs/DEMO.md`](docs/DEMO.md).

---

## Estructura del repositorio

```text
ARV/
├── README.md                  # este archivo
├── PLAN.md                    # plan v2 del proyecto
├── cortex/                    # CORTEX: modelo congelado, contrato, tests
├── src/
│   ├── arv_core/              # contrato, sitio, afordancias, planner, nodos
│   ├── arv_bringup/           # launch, mundos, params Nav2/SLAM, RViz
│   └── arv_explore/           # exploración de fronteras + A* sobre grilla
├── tools/                     # plan2world, cortex_service, map_info, previews
├── scripts/                   # build, sim, nav, mapping, demo, e2e, obstacle, kill
├── maps/
│   ├── plans/*.json           # planos editables de las 3 casas
│   ├── <casa>_gt.yaml/.pgm    # mapas de referencia
│   └── <casa>.yaml/.pgm       # mapas de AMCL/Nav2
├── sites/site_<casa>.yaml     # nombres → poses
├── docs/
│   ├── ENVIRONMENT.md         # entorno verificado
│   ├── MAPS.md                # las 3 casas y sus imágenes
│   ├── ARCHITECTURE.md        # nodos, skills, mapeo
│   ├── EXPLORATION.md         # ley de fronteras y sitio
│   ├── DEMO.md                # órdenes y evidencia
│   ├── evidence/              # logs crudos
│   └── maps/                  # previews 2D y screenshots de Gazebo
├── presentation/              # diapositivas Slidev + PDF
├── test/                      # tests puros (core, grilla, ruta, fronteras, nombres)
└── research/floorplans.json   # fuente de los planos reales
```

---

## Pruebas

```bash
scripts/arv_build.sh
# colcon build --symlink-install
# Ran 127 tests ... OK

cd cortex && .venv/bin/python -m unittest discover -s tests
# Ran 179 tests ... OK
```

Cubren: validación del contrato, resolución de lugares y alias, afordancias y
rangos, planner (GOTO, APPROACH, secuencias, PATROL, SPIN, rechazos), STOP por
keyword, fast path (`N vueltas`, `MOVE_UNTIL`, repeticiones), cinemática, LiDAR,
ruta A* sobre el mapa, seguidor de waypoints, fronteras y mapa.

Integración real en Gazebo:

```bash
scripts/arv_e2e.sh msd-040a1411-piso-compacto
scripts/arv_nav_verify.sh
```

---

## Limitaciones y trabajo futuro

1. **Hardware real.** Todo el movimiento es simulación. El siguiente hito es
   TurtleBot3 físico + Raspberry Pi 5, con ROS 2 y el benchmark de CORTEX int8 en
   ESP32-S3.
2. **Exploración completa.** La ley de fronteras está implementada y probada en
   simulación unitaria; la corrida de evidencia cubrió 68.4 % y sirvió para
   encontrar el problema de la meta en la esquina de la puerta, ya corregido.
   Falta una corrida larga que cierre el 100 % de la casa.
3. **Voz.** Whisper local funciona para el demo; falta wake word, diálogo
   multi-turno y confirmación antes de actuar.
4. **Casas 2/3.** Los mapas y sitios están listos y `GOTO` está verificado; el
   SLAM de esas casas salió rotado y el gate de calidad lo rechaza. Se usa el mapa
   de referencia.
5. **Asistente.** Memoria de la casa, rutinas y preguntas compuestas son el
   siguiente paso natural, siempre con inferencia local.

---

## Créditos y licencias

- **Autores:** Jhon Hesneydert Londoño · Juan David Villota.
- **Planos:** [Modified Swiss Dwellings (enriched)](https://huggingface.co/datasets/philippds/modified-swiss-dwellings-enriched), CC BY 4.0.
- **Libro:** Peter Corke, *Robotics, Vision and Control*, 3rd ed., Springer 2023.
- **Stack:** ROS 2 Lyrical, Gazebo Sim 10.5, Nav2, AMCL, `slam_toolbox`, TurtleBot3.
- **Modelo:** CORTEX v4-lite, congelado en `cortex/runs/cortex-v4-lite`.
- **Videos:** [mapeo autónomo](https://www.youtube.com/watch?v=9y8qmBGDqDk) · [navegación por voz](https://www.youtube.com/watch?v=1ngp6zhQDaE).
- **Presentación:** [`presentation/`](presentation/) (Slidev) y PDF exportado.

<div align="center">

**CORTEX entiende, ARV actúa.**

</div>
