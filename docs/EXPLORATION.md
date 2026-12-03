# Exploración de una casa desconocida y nombrado de habitaciones

Esta es la **primera etapa** del flujo de ARV: el robot llega a una casa de la
que no tiene mapa, la recorre sola hasta cubrir todas las habitaciones, guarda
el mapa SLAM y después los nombres reales se escriben en un `site.yaml`. El
resultado es un sitio de ARV y un vocabulario de CORTEX con los mismos
identificadores, sin reentrenar el modelo.

```text
Gazebo + SLAM          ley de fronteras              mapa .pgm/.yaml
     │                       │                              │
     └── /map, /scan ────────┤                              ▼
                             └── /cmd_vel ──► robot    site.yaml + CORTEX
                                                              │
                                          ┌───────────────────┴──────────────┐
                                          ▼                                  ▼
                                  sites/site_<casa>.yaml      cortex/configs/site_<casa>.json
                                          │                                  │
                                          └──────────► place → pose ◄────────┘
```

## 1. La ley de control

El problema es de **exploración de fronteras**: en cada instante el mapa tiene
zonas libres conocidas, zonas ocupadas y zonas desconocidas (`-1`). Una
*frontera* es una celda libre que toca una desconocida.

Cada ciclo, `arv_explore.frontier`:

1. **Detecta** todas las fronteras y las agrupa por conectividad.
2. **Descarta** grupos menores a `min_frontier_cells` (ruido de SLAM).
3. **Elige el objetivo** de cada grupo: una celda de frontera real sobre el
   borde de lo desconocido, no el centroide del grupo. Cuando la frontera es el
   borde completo de una habitación, su centroide cae en el centro ya conocido:
   el robot "llegaba" a la frontera sin avanzar y declaraba la casa terminada
   tras unos metros (el mapa tipo *pizza*). Se prueban las celdas no visitadas
   más cercanas hasta encontrar una alcanzable.
4. **Planifica** con A* sobre las celdas **libres conocidas** (nunca sobre
   desconocidas: podrían ser paredes). Prueba holguras de 5, 2 y 1 celda
   (0.25, 0.10 y 0.05 m): las paredes de SLAM son 1–2 celdas más gruesas que el
   plano, así que una puerta real de 0.8 m puede parecer de 0.25 m. La última
   holgura es la que deja cruzar los huecos por los que el robot cabe.
5. **Puntúa** cada frontera como
   $U = \dfrac{\text{ganancia}}{1 + d/6\,\text{m}} \times (1 + 0.6\,n) \times (0.6 + 0.4\,r)$,
   donde la ganancia combina el tamaño del grupo y el área desconocida
   alrededor, $d$ es la longitud real del camino (no la euclidiana), $n$ es la
   novedad (qué tan lejos está de todo lo ya visitado) y $r$ es la fracción del
   camino que va por espacio abierto. Así el siguiente movimiento prioriza
   zonas nuevas, largas y despejadas en vez de mordisquear la frontera más
   cercana.
6. Aplica **histéresis** hacia la última zona elegida para no oscilar entre dos
   fronteras parecidas.
7. Usa un **desempate frente-derecha**: si dos fronteras tienen utilidad
   parecida, prefiere la que está adelante y a la derecha. No es un seguidor de
   pared puro (eso puede entrar en bucles en espacios abiertos); la ganancia y
   la longitud real de la ruta siguen mandando, y el objetivo elegido se
   conserva hasta alcanzarlo, perderlo o agotar su tiempo.

Al llegar a la frontera el robot la marca como visitada y continúa con la
siguiente, sin girar en el sitio. La espera inicial de 8 s se redujo a 4 s y el
barrido inicial de 360° se eliminó: con un LiDAR de 360° y 5 Hz no aporta
información nueva, y girando en el sitio los desfases de timestamp entre
`/scan` y TF hacían que SLAM acumulara una rotación global de ~15°. Con
`use_sim_time` también en el bridge y en `robot_state_publisher` el mapa queda
alineado con los ejes. Una frontera fallida se **bloquea temporalmente**; si el
mapa crece detrás de ella, puede volver a elegirse. La exploración termina solo
cuando **no queda ninguna frontera alcanzable**; no hay un tiempo fijo ni una
ruta preprogramada por cuartos.

El ejecutor ROS (`arv_explore/explore.py`) hace tres cosas más:

- usa la TF `map → base_footprint` de SLAM (con `/odom` como respaldo antes de
  que SLAM publique) y publica `/cmd_vel` como `TwistStamped`, el tipo que
  espera el bridge de Lyrical;
- frena con el LiDAR frontal de 360° antes de tocar algo, y detecta
  atascamiento por progreso de pose, no por tiempo de pared;
- publica `/arv/exploration_status` (JSON), `/arv/exploration_done` y, si se le
  pasa `trajectory_path`, una línea JSON por muestra para la evidencia;
- el lanzador de simulación pone `use_sim_time:=true` también en el bridge y en
  `robot_state_publisher` (no solo en SLAM): sin eso los timestamps de `/scan`
  y de TF no coinciden y el mapa SLAM sale rotado aunque el recorrido sea
  correcto.

## 2. Correr la exploración

```bash
source /opt/ros/lyrical/setup.bash
source install/setup.bash

scripts/arv_explore.sh msd-040a1411-piso-compacto --timeout=780
# guarda maps/<casa>_explored.pgm/.yaml y docs/evidence/exploration_*.{json,md}
```

El recorrido es continuo: el ejecutor sigue la ruta con un *carrot* de 0.45 m
por delante en vez de frenar en cada waypoint de 0.35 m, y no hace giros de
360° ni al inicio ni en cada frontera: el LiDAR ya ve la habitación entera y,
girando en el sitio, los desfases de timestamp entre `/scan` y TF hacían que
SLAM acumulara una rotación global (el mapa salía inclinado ~15°). Sin esos
giros el mapa queda alineado con los ejes. Eso subió la velocidad efectiva de
~0.04 m/s a ~0.07–0.15 m/s.

El planificador prueba holguras de 5, 2 y 1 celda: las paredes de SLAM son
1–2 celdas más gruesas que el plano, así que una puerta real de 0.8 m puede
parecer de 0.25 m; con la última holgura el robot cruza los huecos por los que
cabe en vez de terminar la exploración en la puerta.

Si la corrida termina sola (`/arv/exploration_done` en `true`, salida 0), el
script escribe `maps/<casa>_explored.ready` con la cobertura. Ese marcador es la
señal de **mapa completo** que usa la interfaz; un timeout o un kill deja el
mapa parcial **sin** marcador.

El script **no llama a `scripts/arv_kill.sh`**: ese script mata todos los Gazebo
de la máquina. Para poder correr junto a otro agente usa su propio proceso,
`ROS_DOMAIN_ID=47` y un `GZ_PARTITION` exclusivo, y al salir mata solo sus
grupos y los `gz sim` que llevan esa partición. El lanzador
`arv_explore/launch/exploration_sim.launch.py` replica el mundo, el Burger y los
bridges de `arv_bringup` sin el hook de limpieza global. Si ya hay una
simulación corriendo en tu propio dominio, se puede usar directamente:

```bash
ros2 launch arv_explore explore.launch.py house:=msd-040a1411-piso-compacto
```

## 3. El sitio: nombres → poses

El robot no recibe la palabra «cocina»: recibe una pose en el frame `map`. La
única fuente de nombres es `sites/site_<casa>.yaml`, escrito a mano o generado
por `tools/plan2world.py` a partir del plano. Cada lugar tiene un `id` ASCII
estable, una pose `(x, y, yaw)`, una tolerancia y una lista de alias que la
persona puede decir.

```yaml
waypoints:
  cocina:
    pose: [-2.54, 0.62, 0.0]
    aliases: [cocina, la cocina, kitchen]
  bano_1:
    pose: [-3.05, -2.74, 0.0]
    aliases: [bano_1, baño, aseo, wc, baño 1, aseo 1]
  dormitorio_1:
    pose: [-1.95, 2.95, 0.0]
    aliases: [dormitorio_1, habitación 1, hab 1, cuarto 1]
  pasillo_1:
    pose: [0.0, -0.02, 0.0]
    aliases: [pasillo_1, corredor, pasillo, hall]
```

Los alias conservan la tilde y las palabras que la persona usa. Si la casa tiene
dos baños, el alias genérico `baño` no se asigna a ninguno de los dos: sería
ambiguo. Si solo hay uno, `baño`, `aseo`, `wc` y `servicio` resuelven a ese
lugar. El mismo vocabulario se exporta a CORTEX con:

```bash
python3 tools/site_to_cortex.py sites/site_<casa>.yaml \
  cortex/configs/site_<casa>.json
```

Así, cambiar de casa es cambiar el YAML y el mapa; no se recompila ni se
reentrena el modelo.

## 4. CORTEX

`tools/site_to_cortex.py` escribe `cortex/configs/site_<casa>.json` con el mismo
contrato que ya consume el modelo:

```json
{
  "places": [
    {"id": "bano_2", "aliases": ["baño 2", "bano 2", "aseo 2", "wc 2"]},
    {"id": "cuarto_de_juguetes", "aliases": ["cuarto de juguetes"]}
  ]
}
```

CORTEX resuelve el nombre contra ese archivo antes de emitir el contrato; el
`place` que sale ya es el `id` que ARV tiene en su sitio. Verificado con el
modelo v4-lite congelado:

```text
ve al baño 2               → accepted  GOTO bano_2
andá a la habitación 1     → accepted  GOTO habitacion_1
ve al cuarto de juguetes   → accepted  GOTO cuarto_de_juguetes
acercate al baño 1         → accepted  APPROACH bano_1
```

El vocabulario del modelo sigue siendo cerrado para las palabras que no están
en ningún sitio; por eso el archivo exportado es la única configuración que hay
que cambiar al pasar de una casa a otra. `tools/cortex_service.py --site
cortex/configs/site_<casa>.json` arranca el servicio con ese vocabulario y
`arv.launch.py` ya elige el archivo de la casa.

## 5. Evidencia

- `test/test_frontier.py`: grilla, fronteras, ruta con holgura, segmentación y
  una simulación completa de la ley con un sensor 360° sobre una casa de tres
  habitaciones; exige que **todas** las celdas libres de la verdad terminen
  conocidas y que la ruta no cruce paredes.
- `test/test_naming.py`: ids para `baño 1`, `baño 2`, `hab 1`, `cocina`,
  `corredor`; alias sin ambigüedad; numeración consecutiva (`baño 2` sin
  `baño 1` falla); sitio y CORTEX con ids idénticos; ida y vuelta YAML/JSON.
- `test/test_report.py`: cobertura, desfase de origen y geometría del reporte.
- `docs/evidence/exploration_<casa>.json` y `.md`: cobertura de la corrida real
  en Gazebo, por cuarto, y longitud de la trayectoria.

## 6. Resultado de la corrida de verificación

La corrida de evidencia en Gazebo recorrió **188.53 m** y tomó **1 704
muestras** de pose. El reporte
`docs/evidence/exploration_msd-040a1411-piso-compacto.md` registra una cobertura
conocida del **68.4 %** de las celdas libres de referencia, con el corredor al
89.3 %, la cocina al 98.1 %, el baño al 93.5 % y la habitación 1 al 96.5 %. La
sala quedó al 11.5 % porque la meta de frontera se eligió en una esquina del
marco de la puerta: el robot se trabó, la marcó como visitada y no quedó otra
frontera alcanzable. Esa causa se corrigió después: la meta ahora es la celda
de frontera con **más holgura**, es decir, el centro del hueco de la puerta, y
la distancia solo desempata.

El mapa SLAM quedó alineado con los ejes (desviación **7.5°**, `ok=true`). El
mapa de navegación final de la casa 1 es el **plano de referencia**; el mapa
explorado se genera en cada corrida y no se versiona. El comando reproducible
es:

```bash
scripts/arv_explore.sh msd-040a1411-piso-compacto --timeout=1800
```

La simulación unitaria de `test_frontier.py` sí exige y verifica la cobertura
completa de las tres habitaciones sintéticas, incluida la ruta por las puertas y
la parada por ausencia de fronteras. El sitio de la casa 1 usa los ids estables
`dormitorio_1`, `bano_1`, `pasillo_1`, `sala_comedor`, con los nombres humanos
«habitación 1», «baño», «corredor» y «sala».

## 7. Límites conocidos

- La segmentación de habitaciones es una **sugerencia geométrica** (corte por
  ancho de puerta), no un clasificador semántico: el robot no sabe qué es una
  cocina. El nombre se escribe en `site.yaml`; es el principio de diseño del
  proyecto.
- SLAM puede derivar en casas grandes; la cobertura se mide contra el plano de
  referencia y el desfase de origen se reporta. Si el mapa sale rotado, se
  conserva como evidencia y no se promueve a mapa de AMCL.
- El ejecutor explora con control directo, no con Nav2: es la ruta que no
  necesita un mapa previo. La navegación por nombres sobre el mapa guardado es
  la segunda etapa y sigue usando el ejecutor determinista de `arv_core`.

## 8. Referencias de diseño

- Yamauchi, *A frontier-based approach for autonomous exploration* (1997): la
  base de “ir a la frontera más cercana”.
- *Information Gain Is Not All You Need* (arXiv:2504.01980): en exploración con
  calidad fija conviene filtrar candidatos por ganancia y usar una ventaja de
  distancia/aislamiento; maximizar ganancia por paso produce backtracking.
- Holz et al., *Evaluating the Efficiency of Frontier-Based Exploration
  Strategies* (2010): el coste debe ser la longitud real de la ruta, no la
  distancia euclidiana, y conviene comprometerse con el objetivo elegido y
  revalidar que siga siendo frontera.
- Regla de la mano derecha: se usa solo como desempate; un wall-follower puro
  puede entrar en bucles en espacios abiertos y es más lento que una utilidad
  ganancia/coste con histéresis.
