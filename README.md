# TRAP 4 · Bot BingX (papel o real)

Arranca en **simulación**. Solo opera con dinero real si pones `OPERAR_REAL=true`.

## Ideas aplicadas

| Idea | Regla en el bot | Variable |
|---|---|---|
| Entrar en la apertura temprana de Nueva York, no en el caos de las 9:30 | Solo abre de 06:30 a 09:30 de Nueva York, lunes a viernes. Lo abierto se gestiona 24 h | `SESION_NY`, `SESION_FIN_DE_SEMANA` |
| Schlossberg: quien compra la ruptura suele comprar el máximo | Entrada `trampa`: se opera contra la ruptura falsa | `TRAMPA_VELAS`, `VOLUMEN_MIN_X` |
| Raschke: la tendencia del día es tu amiga | Largos solo por encima de la apertura del día (00:00 UTC), cortos solo por debajo. No afecta a `reversion` | `TENDENCIA_DIA` |
| Raschke: corrección en el marco superior y pérdida de impulso en el inferior | Entrada `impulso` | `ENTRADA` |
| Raschke: de una a tres operaciones al día | Máximo 3 entradas al día entre todas las monedas (las primeras que salgan) | `MAX_OPERACIONES_DIA` |
| Raschke: varios centros de beneficio | Varias estrategias a la vez | `ENTRADA=trampa,impulso` |

Son ideas sacadas de entrevistas. Convertirlas en reglas exige interpretar, y **ninguna estrategia de este
bot ha demostrado ventaja**. Pruébalas antes de arriesgar dinero.

## Entradas (`ENTRADA`, separadas por comas)

- `trampa` (activa): el precio rompe el máximo o mínimo de 48 velas (4 h) con volumen 1,2x y vuelve a
  cerrar dentro. Stop tras la mecha (+0,25 ATR). Parcial desde 1,5R.
- `impulso` (activa): tendencia en 1 h (EMA20/50), corrección hasta la EMA20 de 1 h y, en 5 min, nuevo
  extremo con menos fuerza en el oscilador 3/10 y vela de giro. Stop tras la corrección. Parcial desde 2R.
- `reversion`, `retroceso`, `tendencia`: las anteriores, disponibles.

Para desactivar las ideas: `ENTRADA=reversion`, `SESION_NY=no`, `TENDENCIA_DIA=false`,
`MAX_OPERACIONES_DIA=0`.

Cortes: 3 pérdidas seguidas pausan 4 h y no se abre si el funding en contra supera el 0,05 %
(el backtest no simula ninguno de los dos).

## Gestión de la operación
1. Entrada a mercado con el stop enviado en la misma orden (según la entrada; en `reversion`, extremo de 2 velas ± 1 ATR100).
Todo se decide al cierre de la vela de 5 min. La única salida dentro de la vela es el stop.
2. El bot comprueba cada 10 s que el stop existe; si no puede ponerlo, cierra.
3. Si la vela de 5 min cierra en la línea base o más allá (mínimo 1R; 1,5R en `trampa` y 2R en `impulso`),
   cierra el 50 % y sube el stop a break even.
4. El resto corre con trailing de 3 ATR desde el máximo favorable.
5. Si toca la banda contraria, el trailing pasa a 1,5 ATR y sale en la primera vela
   en contra que cierre dentro de la banda (agotamiento).
6. Si pasadas 12 velas no avanza ni 0,5R, cierra al cierre de vela. Si en 48 velas no llega a la base, cierra.

## Filtros de `reversion`
EMA55 casi plana (2 % en 20 velas), 2 puntos de volumen, volumen 1,2x, RSI 25/75, B/R 1,2
(medido con 0,5 ATR de margen; el stop real usa 1 ATR, así que el B/R real es menor).

## Riesgo
0,5 % del capital por operación, x5 aislado, 100 USDT de nocional máximo, 3 posiciones
(2 por lado), 3 entradas al día, pausa de entradas al perder un 3 % en el día.
Con `MAX_NOCIONAL_USDT=100` el riesgo real suele ser menor que el 0,5 % en cuentas grandes.

## Telegram
`/estado` · `/pausa` · `/reanudar` · `/cerrar_todo` (cierra y pausa)

## Puesta en marcha
1. Sube los archivos a un repositorio privado y despliega en Railway (región UE o Asia).
2. Añade un **Volume** montado en `/data` y pon `DATA_DIR=/data`. Sin él, un redeploy
   borra el estado y el bot no reconocerá sus posiciones (el stop sigue en BingX).
3. Variables: ver `.env.example`. Si vienes de la versión anterior, cambia `ENTRADA=reversion`
   por `ENTRADA=trampa,impulso`.
4. API key de BingX con permiso de futuros, **sin permiso de retiro**.
5. Ejecuta `python backtest.py BTC-USDT ETH-USDT SOL-USDT XRP-USDT DOGE-USDT --velas 30000` (mejor con
   15-20 monedas: el horario deja pocas operaciones). La última línea muestra el resultado sin horario,
   tendencia del día ni tope. Después, `comparar.py` y `backtest_opt.py` (ninguno aplica el tope diario).
6. Deja la simulación varios días.
7. Real: `OPERAR_REAL=true` y `MAX_NOCIONAL_USDT=20`. Con la primera operación, comprueba
   en BingX que aparece el stop, que la parcial se ejecuta y que no quedan órdenes huérfanas.

Usa una sola réplica. No abras a mano la misma moneda que el bot.
La cuenta puede estar en modo Hedge o One-way (se detecta al arrancar).

## Licencia
Adaptado de "Reversal Trap Probability Bands" © BigBeluga, CC BY-NC-SA 4.0 (uso no
comercial). Patrón de volumen basado en "Volume Reversals" © EagleVSniper, MPL 2.0.
