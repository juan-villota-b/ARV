# Mapas: tres casas reales

Los tres planos vienen de **Modified Swiss Dwellings (enriched)** de `philippds` en Hugging Face, licencia **CC BY 4.0**. Son geometría vectorial en metros de apartamentos reales suizos, no dibujos inventados. El detalle de la extracción está en [`research/floorplans.json`](../research/floorplans.json).

Para una simulación 2D se tomaron tres decisiones declaradas:

1. **Muros a 0.12 m** de espesor (el dataset trae 0.15–0.50 m).
2. **Aberturas de ventanas/balcones selladas** con un perímetro exterior, para que el mapa de ocupación y el SLAM no se escapen de la casa. Es una decisión de simulación, no del plano.
3. **Habitaciones con caja alineada a los ejes.** Los polígonos reales son irregulares; el waypoint de cada habitación se mueve al **punto libre más cercano** dentro de su caja, con holgura de pared y sin mueble debajo. El centro geométrico cae dentro de la cama/sofá/mesa, y el LiDAR ve esos muebles aunque no estén en el mapa de paredes. El preview 2D marca ese punto con nombre y coordenadas.

## Las tres casas

| Slug | Casa | Huella | Habitaciones | Lugares con nombre | Preview 2D | Gazebo |
|---|---|---|---|---|---|---|
| `msd-040a1411-piso-compacto` | Piso compacto 2 dormitorios | 9.7 × 9.6 m | 6 | 7 (incluye `home`) | [PNG](maps/msd-040a1411-piso-compacto.png) | [PNG](maps/msd-040a1411-piso-compacto_gazebo.png) |
| `msd-0869a4d4-piso-balcones` | Piso 2 dormitorios con balcones | 9.9 × 12.1 m | 6 | 7 | [PNG](maps/msd-0869a4d4-piso-balcones.png) | [PNG](maps/msd-0869a4d4-piso-balcones_gazebo.png) |
| `msd-3b8fe289-piso-5d` | Piso compartido 5 dormitorios | 10.6 × 10.9 m | 8 | 9 | [PNG](maps/msd-3b8fe289-piso-5d.png) | [PNG](maps/msd-3b8fe289-piso-5d_gazebo.png) |

### Rediseño visual (2026-11-29)

Los tres mundos se regeneraron para que Gazebo se vea como una casa y no como una caja de paredes:

- baranda baja en el perímetro (adiós al segundo muro completo);
- marcos de puerta de madera y ventanas azules;
- mobiliario visual mínimo: **un armario por dormitorio** y una **cama solo en
  dormitorios grandes** (≥ 12 m²). Se eliminaron sofás, mesas, mesadas y
  sanitarios que estrechaban pasillos y metas.

El mobiliario es visual, sin colisión, para no invalidar el mapa de paredes de Nav2. Los screenshots de abajo son los nuevos.

### Mapa 2D sin áreas de color (2026-12-02)

Los previews `docs/maps/<casa>.png` ya no pintan rectángulos de colores por
habitación: esos rectángulos son cajas alineadas a los ejes, se salen de los
muros reales y se superponen entre sí, así que no representan la casa. En su
lugar el mapa dibuja:

- los muros reales del plano;
- **un punto por habitación** con su nombre humano (`cocina`, `baño`, `sala`,
  `corredor`, `habitación 1`, `habitación 2`, …);
- la **coordenada `(x, y)`** de ese punto en el frame `map`, el mismo que usan
  `site.yaml`, AMCL y Nav2;
- la pose inicial como punto verde con la flecha de orientación.

Los mundos de Gazebo usan un único suelo neutro: ya no hay parches de color que
se salgan de las paredes. Los nombres y las coordenadas viven en el mapa 2D y
en `sites/site_<casa>.yaml`.

La decoración que no colisiona (muebles, marcos de puerta, ventanas, baranda)
lleva `visibility_flags=2`, y el LiDAR del Burger ignora ese bit con
`visibility_mask=4294967293`: sus rayos coinciden con el mapa de paredes y no
inventan obstáculos donde hay un armario o una cama. Un objeto dinámico real
(caja, silla, persona) conserva la visibilidad normal y se sigue detectando;
verificado con un cilindro de prueba a 0.6 m (el frente pasó de 1.04 m a
0.53 m).

## Casa 1 — `msd-040a1411-piso-compacto`

![Vista 2D](maps/msd-040a1411-piso-compacto.png)

![Vista Gazebo](maps/msd-040a1411-piso-compacto_gazebo.png)

Lugares: `home`, `sala_comedor` (sala), `cocina`, `pasillo_1` (corredor),
`bano_1` (baño), `dormitorio_1` (habitación 1), `dormitorio_2` (habitación 2).

### Casa 2 — `msd-0869a4d4-piso-balcones`

![Vista 2D](maps/msd-0869a4d4-piso-balcones.png)

![Vista Gazebo](maps/msd-0869a4d4-piso-balcones_gazebo.png)

### Casa 3 — `msd-3b8fe289-piso-5d`

![Vista 2D](maps/msd-3b8fe289-piso-5d.png)

![Vista Gazebo](maps/msd-3b8fe289-piso-5d_gazebo.png)

Lugares: `home`, `pasillo_1` (corredor), `cocina`, `bano_1` (baño),
`dormitorio_1`…`dormitorio_5` (habitación 1…5).

## Archivos por casa

| Archivo | Qué es |
|---|---|
| `maps/plans/<slug>.json` | plano editable: muros, puertas, habitaciones, inicio |
| `src/arv_bringup/worlds/<slug>.sdf` | mundo Gazebo generado |
| `sites/site_<slug>.yaml` | nombres → poses en el frame `map` |
| `maps/<slug>_gt.yaml/.pgm` | mapa de ocupación de referencia (ground truth) |
| `maps/<slug>.yaml/.pgm` | mapa usado por AMCL/Nav2 |
| `docs/maps/<slug>.png` | mapa 2D: un punto por habitación con nombre y coordenadas |
| `docs/maps/<slug>_gazebo.png` | screenshot del mundo en Gazebo |

## Generar o regenerar

```bash
cd ARV
python3 tools/research_to_plans.py          # research/floorplans.json -> maps/plans/*.json
cortex/.venv/bin/python tools/plan2world.py maps/plans/*.json
# opcional: mapa de referencia y screenshots
for h in msd-040a1411-piso-compacto msd-0869a4d4-piso-balcones msd-3b8fe289-piso-5d; do
  /usr/bin/python3 tools/map_info.py maps/${h}_gt.yaml --render docs/maps/${h}_gt.png
  bash scripts/arv_preview.sh "$h"
done
```

El mapa de referencia se valida con `tools/map_info.py` (ocupado / libre / desconocido). Los tres dan `ok=True`. El mapeo SLAM se guarda como `maps/<casa>_slam.*` y pasa por `tools/map_quality.py`; solo reemplaza el mapa de AMCL si las paredes quedan alineadas con los ejes (desviación ≤ 8°).

## Mapa de navegación de la casa 1

Tras el rediseño visual de los mundos, la casa 1 navega con el **mapa de referencia**:

```text
maps/msd-040a1411-piso-compacto.yaml: 216x224 (10.8x11.2 m)
occupied=4827 free=31251 unknown=12306, ok=True
```

![Mapa de navegación casa 1](maps/msd-040a1411-piso-compacto_gt.png)

La ruta SLAM histórica (6 lugares, 186x188) se conserva como `*_slam_old.*` y su imagen sigue en
[`maps/msd-040a1411-piso-compacto_slam.png`](maps/msd-040a1411-piso-compacto_slam.png). El rediseño de paredes/baranda hizo que el mapa viejo dejara de coincidir con el mundo; el mapa de referencia sí coincide y es el que usa AMCL/Nav2.

## Casas 2 y 3: estado

La ruta de mapeo se ejecutó también en las casas 2 y 3 con el modo odometría + A*:

- Casa 2: **5/5 lugares**. Mapa SLAM 12.05 × 13.45 m, rotado/ruidoso; el gate de calidad lo rechaza (desviación > 8°) y no reemplaza el mapa de AMCL. Evidencia: `docs/maps/msd-0869a4d4-piso-balcones_slam.png`.
- Casa 3: **7/7 lugares** (una pasada por habitación con el controlador robusto). Mapa SLAM 13.3 × 11.8 m, desviación 44.72°; rechazado por el mismo gate. Evidencia: `docs/maps/msd-3b8fe289-piso-5d_slam.png`.

Para navegar con el mismo código y el mismo `site.yaml`, el repositorio deja:

- `maps/<slug>.yaml` = **mapa de referencia** para AMCL/Nav2 en las tres casas.
- `maps/<slug>_gt.yaml` = mapa de paredes, idéntico al de referencia.
- `maps/msd-040a1411-piso-compacto_slam_old.*` = SLAM histórico de la casa 1.

El cambio de casa no toca código: solo `house:=<slug>` y `site:=sites/site_<slug>.yaml`.
La navegación de la casa 2 sobre su mapa de referencia se verificó con
`GOTO cocina` (`docs/evidence/house2_goto.log`).

## Revisión visual (2026-12-02)

Los tres mapas 2D y sus screenshots de Gazebo se regeneraron sin áreas de color:
muros con espesor, marcos de puerta, mobiliario en contorno y un punto etiquetado
por habitación con su coordenada en el frame `map`. Si un plano necesita un
ajuste, se edita `maps/plans/<slug>.json` y se regenera con
`tools/plan2world.py`; el resto del stack no cambia.
