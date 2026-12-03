# Exploración — msd-040a1411-piso-compacto

Mapa de la corrida: `maps/msd-040a1411-piso-compacto_explored.yaml` (generado en
cada corrida; no se versiona).<br>
Referencia: `maps/msd-040a1411-piso-compacto_gt.yaml`.<br>
Desfase de origen: [-16, -21] celdas.

| Métrica | Valor |
|---|---|
| Celdas libres de referencia | 31251 |
| Cobertura conocida | 68.4 % |
| Libres observadas | 64.2 % |
| Ocupadas observadas | 4.2 % |
| Desconocidas | 29.6 % |
| Fuera del mapa SLAM | 2.0 % |
| Cobertura mínima por cuarto | 11.5 % |

| Cuarto | Libres | Cobertura |
|---|---|---|
| habitación 1 | 3645 | 96.5 % |
| sala | 7028 | 11.5 % |
| corredor | 8640 | 89.3 % |
| cocina | 2568 | 98.1 % |
| habitación 2 | 5856 | 66.7 % |
| baño | 1421 | 93.5 % |

Trayectoria: 1704 muestras, 188.53 m.

La sala quedó parcial porque la meta de frontera se eligió en una esquina del
marco de la puerta y el robot se trabó. La ley se corrigió después: la meta es la
celda de frontera con más holgura (el centro del hueco) y la distancia solo
desempata. El mapa de navegación de la casa 1 es el plano de referencia.
