"""Entradas: reversión en la envolvente (EMA ± ATR), retroceso, tendencia, ruptura falsa e impulso.

La reversión está adaptada de "Reversal Trap Probability Bands" © BigBeluga, licencia CC BY-NC-SA 4.0
(https://creativecommons.org/licenses/by-nc-sa/4.0/). Uso no comercial.
Cambios: portado a Python y añadidos filtros de desviación, RSI, color de vela,
volumen y riesgo/beneficio.
"""
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
DUR = 300_000  # ms de una vela de 5 min (TF fija)


@dataclass
class Config:
    ema_len: int = 55
    multiplicador: float = 4.0       # anchura de las bandas (x ATR)
    desviacion_min: float = 4.0      # la mecha debe alejarse al menos estos ATR de la base
    ventana_trampa: int = 10         # máximo de velas seguidas fuera de la banda
    separacion: int = 10             # velas mínimas entre señales
    rsi_len: int = 20
    rsi_long: float = 30.0
    rsi_short: float = 70.0
    stop_atr: float = 1.0            # margen del stop (x ATR 100)
    filtro_atr: float = 0.5          # margen usado solo para filtrar por B/R
    entrada: str = "reversion"       # reversion | retroceso
    tp_r: float = 1.5                # retroceso: parcial a N veces el riesgo
    stop_min_pct: float = 0.3        # retroceso: stops más cortos se los comen las comisiones
    stop_max_pct: float = 3.0
    velas_retroceso: int = 6         # ventana en la que debe haber tocado la EMA50
    vol_retroceso: float = 0.0       # volumen mínimo vs media 20 (0 = sin filtro)
    adx_min: float = 25.0            # tendencia: solo con ADX por encima
    stop_tend_atr: float = 2.0       # tendencia: stop en ATR(14)
    puntos_min: int = 0              # puntos de volumen exigidos (0-3)
    pendiente_max: float = 0.02      # pendiente máx. de la base en 20 velas (0 = sin filtro)
    seguir_tendencia: bool = False   # solo a favor de la pendiente de la base
    min_rb: float = 1.0              # beneficio/riesgo mínimo hasta la línea base
    vol_min: float = 0.0             # volumen vs media 20 (0 = sin filtro)
    filtro_volumen: str = "ninguno"  # ninguno | pico | patron | pico_o_patron
    pico_volumen: float = 1.5
    velas_patron: int = 3
    mult_super: float = 6.0
    solo_super: bool = False
    sesion_ny: str = ""              # ventana de entradas en hora de Nueva York ("" = 24 h)
    sesion_finde: bool = False       # aplicar la ventana también en sábado y domingo
    tendencia_dia: bool = False      # solo a favor del día (no afecta a reversion)
    trampa_velas: int = 48           # trampa: rango cuyo máximo/mínimo se rompe en falso


def ventana_ny(texto):
    """"06:30-09:30" -> (390, 570), en minutos desde medianoche."""
    ini, fin = (int(h) * 60 + int(m) for h, m in (x.split(":") for x in texto.split("-")))
    if not 0 <= ini < fin <= 1440:
        raise ValueError(texto)
    return ini, fin


def en_sesion(ms, cfg: Config):
    """¿Se puede entrar en el instante ms? El horario de verano de EE. UU. se aplica solo."""
    if not cfg.sesion_ny:
        return True
    t = datetime.fromtimestamp(ms / 1000, NY)
    ini, fin = ventana_ny(cfg.sesion_ny)
    # fuera de lunes a viernes no hay institucionales llegando
    return (cfg.sesion_finde or t.weekday() < 5) and ini <= t.hour * 60 + t.minute < fin


def aperturas_dia(velas):
    """Apertura del día (00:00 UTC) que corresponde a cada vela."""
    out, dia, apertura = [], None, None
    for x in velas:
        if x["time"] // 86_400_000 != dia:
            dia, apertura = x["time"] // 86_400_000, x["open"]
        out.append(apertura)
    return out


def cierres_1h(velas):
    """Cierres de las velas de 1 h YA cerradas y, por cada vela de 5 min, el índice de la última
    disponible a su cierre (-1 si aún no hay). No mira al futuro."""
    horas, idx, bloque, cierre = [], [], None, None
    for x in velas:
        if cierre is not None and x["time"] // 3_600_000 != bloque:  # hueco en los datos
            horas.append(cierre)
        bloque, cierre = x["time"] // 3_600_000, x["close"]
        if (x["time"] + DUR) % 3_600_000 == 0:
            horas.append(cierre)
            cierre = None
        idx.append(len(horas) - 1)
    return horas, idx


def sma(v, n):
    out, suma = [None] * len(v), 0.0
    for i, x in enumerate(v):
        suma += x - (v[i - n] if i >= n else 0.0)
        if i >= n - 1:
            out[i] = suma / n
    return out


def ema(v, n):
    out = [None] * len(v)
    if len(v) < n:
        return out
    prev = sum(v[:n]) / n
    out[n - 1] = prev
    a = 2 / (n + 1)
    for i in range(n, len(v)):
        prev = a * v[i] + (1 - a) * prev
        out[i] = prev
    return out


def rma(v, n):
    out = [None] * len(v)
    if len(v) < n:
        return out
    prev = sum(v[:n]) / n
    out[n - 1] = prev
    for i in range(n, len(v)):
        prev = (prev * (n - 1) + v[i]) / n
        out[i] = prev
    return out


def rsi(c, n):
    sube = [max(c[i] - c[i - 1], 0) for i in range(1, len(c))]
    baja = [max(c[i - 1] - c[i], 0) for i in range(1, len(c))]
    out = [None]
    for u, d in zip(rma(sube, n), rma(baja, n)):
        if u is None:
            out.append(None)
        elif d == 0:
            out.append(100.0 if u > 0 else 50.0)
        else:
            out.append(100 - 100 / (1 + u / d))
    return out


def niveles(velas, cfg: Config):
    """Base, bandas, ATR y RSI de la última vela cerrada (para gestionar la salida)."""
    o, h, l, c = ([x[k] for x in velas] for k in ("open", "high", "low", "close"))
    tr = [h[0] - l[0]] + [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(1, len(c))]
    base, atr, r = ema(c, cfg.ema_len)[-1], rma(tr, cfg.ema_len)[-1], rsi(c, cfg.rsi_len)
    if base is None or atr is None:
        return None
    return dict(base=base, atr=atr, sup=base + cfg.multiplicador * atr, inf=base - cfg.multiplicador * atr,
                rsi_max=max(x for x in r[-3:] if x is not None), rsi_min=min(x for x in r[-3:] if x is not None))


def patron_volumen(o, c, v, i, lado, n):
    """n velas seguidas en contra y giro con menos volumen que la anterior pero más que dos atrás."""
    signo = 1 if lado == "LONG" else -1
    return ((c[i] - o[i]) * signo > 0
            and all((c[j] - o[j]) * signo < 0 for j in range(i - n, i))
            and v[i - 2] < v[i] < v[i - 1])


def puntos_volumen(o, h, l, c, v, i, lado):
    """1 punto cada uno: volumen relativo, clímax de 20 velas y cierre a favor."""
    trampa = (i - 1, i)
    relativo = any(v[j] >= 1.5 * sum(v[j - 20:j]) / 20 > 0 for j in trampa)
    climax = max(v[i - 1], v[i]) >= max(v[i - 19:i + 1])
    delta = (c[i] - o[i]) / max(h[i] - l[i], 1e-12)
    return relativo + climax + (delta * (1 if lado == "LONG" else -1) >= 0.3)


def senales_retroceso(velas, cfg: Config):
    """Tendencia (EMA200 vs EMA600, ~EMA50 de 1h), retroceso a la EMA50 y recuperación de la EMA20."""
    n = len(velas)
    if n < 700:
        return []
    o, h, l, c, v = ([x[k] for x in velas] for k in ("open", "high", "low", "close", "volume"))
    tr = [h[0] - l[0]] + [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(1, n)]
    e20, e50, e200, e600 = (ema(c, k) for k in (20, 50, 200, 600))
    atr, r = rma(tr, 14), rsi(c, 14)
    halladas, ultima, m = [], -10**9, cfg.velas_retroceso
    for i in range(660, n):
        if i - ultima < cfg.separacion:
            continue
        for lado, s in (("LONG", 1), ("SHORT", -1)):
            if not (s * (e200[i] - e600[i]) > 0 and s * (e600[i] - e600[i - 60]) > 0):
                continue  # sin tendencia a favor
            if not (s * (c[i] - e20[i]) > 0 >= s * (c[i - 1] - e20[i - 1]) and s * (c[i] - o[i]) > 0):
                continue  # sin vela de recuperación
            extremos = l if s == 1 else h
            if not any(s * (extremos[j] - e50[j]) <= 0 for j in range(i - m + 1, i + 1)):
                continue  # no hubo retroceso
            if not 40 <= (r[i] if s == 1 else 100 - r[i]) <= 65:
                continue
            media = sum(v[i - 20:i]) / 20
            vol_x = v[i] / media if media > 0 else 0.0
            if vol_x < cfg.vol_retroceso:
                continue
            tramo = extremos[i - m + 1:i + 1]
            stop = (min(tramo) if s == 1 else max(tramo)) - s * 0.25 * atr[i]
            riesgo = s * (c[i] - stop)
            if not cfg.stop_min_pct <= riesgo / c[i] * 100 <= cfg.stop_max_pct:
                continue
            ultima = i
            halladas.append((i, dict(
                lado=lado, entrada=c[i], stop=stop, stop_filtro=stop, objetivo=c[i] + s * cfg.tp_r * riesgo,
                rb=cfg.tp_r, desviacion=0.0, rsi=r[i], puntos=0, vol_x=vol_x, es_super=False,
                patron=False, time=velas[i]["time"])))
            break
    return halladas


def adx(h, l, c, n=14):
    """ADX de Wilder, alineado con las velas."""
    tr, mas, menos = [], [], []
    for i in range(1, len(c)):
        sube, baja = h[i] - h[i - 1], l[i - 1] - l[i]
        tr.append(max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])))
        mas.append(sube if sube > baja and sube > 0 else 0.0)
        menos.append(baja if baja > sube and baja > 0 else 0.0)
    dx = []
    for t, p, m in zip(rma(tr, n), rma(mas, n), rma(menos, n)):
        if t is not None:
            dx.append(100 * abs(p - m) / (p + m) if p + m else 0.0)
    out = rma(dx, n)
    return [None] * (len(c) - len(out)) + out


def senales_tendencia(velas, cfg: Config):
    """Cruce EMA20/50 con ADX alto y a favor de la EMA200."""
    n = len(velas)
    if n < 600:
        return []
    h, l, c, v = ([x[k] for x in velas] for k in ("high", "low", "close", "volume"))
    tr = [h[0] - l[0]] + [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(1, n)]
    rapida, lenta, larga = ema(c, 20), ema(c, 50), ema(c, 200)
    atr, r, fuerza = rma(tr, 14), rsi(c, 14), adx(h, l, c)
    halladas, ultima = [], -10**9
    for i in range(400, n):
        if i - ultima < cfg.separacion or fuerza[i] < cfg.adx_min:
            continue
        for lado, s in (("LONG", 1), ("SHORT", -1)):
            cruce = s * (rapida[i] - lenta[i]) > 0 >= s * (rapida[i - 1] - lenta[i - 1])
            if not (cruce and s * (c[i] - larga[i]) > 0):
                continue
            riesgo = cfg.stop_tend_atr * atr[i]
            if not cfg.stop_min_pct <= riesgo / c[i] * 100 <= cfg.stop_max_pct:
                continue
            media = sum(v[i - 20:i]) / 20
            ultima = i
            halladas.append((i, dict(
                lado=lado, entrada=c[i], stop=c[i] - s * riesgo, stop_filtro=c[i] - s * riesgo,
                objetivo=c[i] + s * cfg.tp_r * riesgo, rb=cfg.tp_r, desviacion=0.0, rsi=r[i], puntos=0,
                vol_x=v[i] / media if media > 0 else 0.0, es_super=False, patron=False, time=velas[i]["time"])))
    return halladas


def _senal(vela, lado, stop, tp_r, rsi_v, vol_x):
    """Señal con el objetivo a tp_r veces el riesgo."""
    c = vela["close"]
    return dict(lado=lado, entrada=c, stop=stop, stop_filtro=stop, objetivo=c + tp_r * (c - stop), rb=tp_r,
                desviacion=0.0, rsi=rsi_v, puntos=0, vol_x=vol_x, es_super=False, patron=False, time=vela["time"])


def senales_trampa(velas, cfg: Config):
    """Ruptura falsa: se barre el máximo o mínimo de las últimas N velas con volumen y el precio
    vuelve dentro. Se entra contra los que han comprado (o vendido) la ruptura."""
    n, m = len(velas), cfg.trampa_velas
    if n < m + 60:
        return []
    o, h, l, c, v = ([x[k] for x in velas] for k in ("open", "high", "low", "close", "volume"))
    tr = [h[0] - l[0]] + [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(1, n)]
    atr, r = rma(tr, 14), rsi(c, 14)
    halladas, ultima = [], -10**9
    for i in range(m + 59, n):
        if i - ultima < cfg.separacion:
            continue
        for lado, s in (("LONG", 1), ("SHORT", -1)):
            ext = l if s == 1 else h
            j = min(range(i - m - 1, i - 1), key=lambda k: s * ext[k])  # nivel previo a las 2 últimas velas
            nivel = ext[j]
            barrida = s * min(s * ext[i - 1], s * ext[i])
            # el nivel debe ser antiguo: si no, es la misma caída (o subida) que sigue
            if j > i - 4 or not s * (barrida - nivel) < 0 < s * (c[i] - nivel):
                continue
            if not (s * (c[i - 2] - nivel) > 0 and s * (c[i] - o[i]) > 0):
                continue
            media = sum(v[i - 21:i - 1]) / 20
            vol_x = max(v[i - 1], v[i]) / media if media > 0 else 0.0
            stop = barrida - s * 0.25 * atr[i]
            if vol_x < cfg.vol_min or not cfg.stop_min_pct <= s * (c[i] - stop) / c[i] * 100 <= cfg.stop_max_pct:
                continue
            ultima = i
            halladas.append((i, _senal(velas[i], lado, stop, cfg.tp_r, r[i], vol_x)))
            break
    return halladas


def senales_impulso(velas, cfg: Config):
    """Corrección en 1 h a favor de su tendencia y pérdida de impulso en 5 min (oscilador 3/10
    de Raschke: media de 3 menos media de 10)."""
    n = len(velas)
    if n < 600:
        return []
    o, h, l, c, v = ([x[k] for x in velas] for k in ("open", "high", "low", "close", "volume"))
    tr = [h[0] - l[0]] + [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(1, n)]
    atr, r = rma(tr, 14), rsi(c, 14)
    osc = [a - b if b is not None else 0.0 for a, b in zip(sma(c, 3), sma(c, 10))]
    horas, idx = cierres_1h(velas)
    e20, e50 = ema(horas, 20), ema(horas, 50)
    halladas, ultima = [], -10**9
    for i in range(30, n):
        k = idx[i]
        if k < 55 or i - ultima < cfg.separacion:  # hace falta la EMA50 de 1 h y su pendiente en 6 h
            continue
        for lado, s in (("LONG", 1), ("SHORT", -1)):
            if not (s * (e20[k] - e50[k]) > 0 and s * (e50[k] - e50[k - 6]) > 0):
                continue  # sin tendencia en 1 h
            ext = l if s == 1 else h
            ahora, antes = range(i - 5, i + 1), range(i - 23, i - 5)  # 30 min y los 90 anteriores
            nuevo = s * min(s * ext[t] for t in ahora)
            viejo = s * min(s * ext[t] for t in antes)
            if not s * (nuevo - e20[k]) <= 0 < s * (c[i] - e50[k]):
                continue  # la corrección no llegó a la EMA20 de 1 h, o rompió la tendencia
            if s * (nuevo - viejo) > 0:
                continue  # la corrección no ha marcado un nuevo extremo
            fuerza = min(s * osc[t] for t in antes)
            if not (fuerza < 0 and min(s * osc[t] for t in ahora) > fuerza):
                continue  # el empuje en contra no se ha debilitado
            if not (s * (c[i] - o[i]) > 0 and s * (osc[i] - osc[i - 1]) > 0):
                continue  # todavía no gira
            stop = nuevo - s * 0.25 * atr[i]
            if not cfg.stop_min_pct <= s * (c[i] - stop) / c[i] * 100 <= cfg.stop_max_pct:
                continue
            media = sum(v[i - 20:i]) / 20
            ultima = i
            halladas.append((i, _senal(velas[i], lado, stop, cfg.tp_r, r[i], v[i] / media if media > 0 else 0.0)))
            break
    return halladas


def niveles_serie(velas, cfg: Config):
    """Como niveles(), pero para todo el histórico en una pasada (comparador)."""
    h, l, c = ([x[k] for x in velas] for k in ("high", "low", "close"))
    tr = [h[0] - l[0]] + [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(1, len(c))]
    base, atr = ema(c, cfg.ema_len), rma(tr, cfg.ema_len)
    return {i: dict(base=base[i], atr=atr[i], sup=base[i] + cfg.multiplicador * atr[i],
                    inf=base[i] - cfg.multiplicador * atr[i])
            for i in range(len(c)) if base[i] is not None and atr[i] is not None}


def senales_reversion(velas, cfg: Config):
    """Extremos de la envolvente."""
    n = len(velas)
    if n < max(cfg.ema_len * 3, 150):
        return []
    o, h, l, c, v = ([x[k] for x in velas] for k in ("open", "high", "low", "close", "volume"))
    tr = [h[0] - l[0]] + [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(1, n)]
    base, atr, atr100, r = ema(c, cfg.ema_len), rma(tr, cfg.ema_len), rma(tr, 100), rsi(c, cfg.rsi_len)

    arriba = abajo = 0
    ultima = -10**9
    halladas = []
    for i in range(1, n):
        if base[i] is None or atr[i] is None or not atr[i]:
            continue
        sup = base[i] + cfg.multiplicador * atr[i]
        inf = base[i] - cfg.multiplicador * atr[i]
        prev_arriba, prev_abajo = arriba, abajo
        arriba = arriba + 1 if h[i] > sup else 0
        abajo = abajo + 1 if l[i] < inf else 0

        if atr100[i] is None or r[i - 2] is None or i - ultima < cfg.separacion:
            continue

        short = (c[i] < sup and c[i] < o[i] and prev_arriba <= cfg.ventana_trampa
                 and ((h[i] > sup and c[i - 1] < sup) or c[i - 1] > sup))
        long = (c[i] > inf and c[i] > o[i] and prev_abajo <= cfg.ventana_trampa
                and ((l[i] < inf and c[i - 1] > inf) or c[i - 1] < inf))

        pendiente = 0.0
        if i >= 20 and base[i - 20]:
            pendiente = (base[i] - base[i - 20]) / base[i - 20]
        if cfg.pendiente_max > 0 and abs(pendiente) > cfg.pendiente_max:
            continue
        if cfg.seguir_tendencia:
            long, short = long and pendiente > 0, short and pendiente < 0

        for lado, activo, fuera in (("SHORT", short, prev_arriba), ("LONG", long, prev_abajo)):
            if not activo:
                continue
            tramo = range(max(i - max(fuera, 1), 0), i + 1)
            if lado == "SHORT":
                desv = max((h[j] - base[j]) / atr[j] for j in tramo if atr[j])
                rsi_ext = max(r[i - 2:i + 1])
                rsi_ok = rsi_ext >= cfg.rsi_short
                stop = max(h[i - 1], h[i]) + cfg.stop_atr * atr100[i]
                stop_filtro = max(h[i - 1], h[i]) + cfg.filtro_atr * atr100[i]
                riesgo, premio = stop_filtro - c[i], c[i] - base[i]
            else:
                desv = max((base[j] - l[j]) / atr[j] for j in tramo if atr[j])
                rsi_ext = min(r[i - 2:i + 1])
                rsi_ok = rsi_ext <= cfg.rsi_long
                stop = min(l[i - 1], l[i]) - cfg.stop_atr * atr100[i]
                stop_filtro = min(l[i - 1], l[i]) - cfg.filtro_atr * atr100[i]
                riesgo, premio = c[i] - stop_filtro, base[i] - c[i]

            media_vol = sum(v[i - 20:i]) / 20
            vol_x = max(v[i - 1], v[i]) / media_vol if media_vol > 0 else 0.0
            if desv < cfg.desviacion_min or not rsi_ok or vol_x < cfg.vol_min:
                continue
            es_super = desv >= cfg.mult_super
            pico = vol_x >= cfg.pico_volumen
            patron = patron_volumen(o, c, v, i, lado, cfg.velas_patron)
            vol_ok = {"pico": pico, "patron": patron, "pico_o_patron": pico or patron}.get(cfg.filtro_volumen, True)
            if not vol_ok or (cfg.solo_super and not es_super):
                continue
            if riesgo <= 0 or stop <= 0 or premio / riesgo < cfg.min_rb:
                continue
            puntos = puntos_volumen(o, h, l, c, v, i, lado)
            if puntos < cfg.puntos_min:
                continue
            ultima = i
            halladas.append((i, dict(
                lado=lado, entrada=c[i], stop=stop, stop_filtro=stop_filtro, objetivo=base[i],
                rb=premio / abs(c[i] - stop), desviacion=desv, rsi=rsi_ext, puntos=puntos,
                vol_x=vol_x, es_super=es_super, patron=patron, time=velas[i]["time"])))
    return halladas


def senales(velas, cfg: Config):
    """Señales [(índice, señal)] de cfg.entrada que además pasan el horario y la tendencia del día.
    velas: velas CERRADAS [{time, open, high, low, close, volume}], antiguas primero."""
    generar = {"retroceso": senales_retroceso, "tendencia": senales_tendencia,
               "trampa": senales_trampa, "impulso": senales_impulso}.get(cfg.entrada, senales_reversion)
    # la entrada se ejecuta al cierre de la vela de la señal
    halladas = [(i, x) for i, x in generar(velas, cfg) if en_sesion(velas[i]["time"] + DUR, cfg)]
    # la reversión va contra el movimiento por definición: con este filtro casi no daría señales
    if cfg.tendencia_dia and cfg.entrada != "reversion" and halladas:
        apertura = aperturas_dia(velas)
        halladas = [(i, x) for i, x in halladas
                    if (velas[i]["close"] - apertura[i]) * (1 if x["lado"] == "LONG" else -1) > 0]
    for _, x in halladas:
        x["estrategia"] = cfg.entrada
    return halladas


def analizar(velas, cfg: Config):
    """Señal de la última vela cerrada o None."""
    s = senales(velas, cfg)
    return s[-1][1] if s and s[-1][0] == len(velas) - 1 else None
