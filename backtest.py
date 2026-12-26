"""Simula el bot sobre el histórico: estrategias activas, filtros y límites de cartera.
Compara salida total en la base vs dejar correr, y con vs sin los filtros (horario, tendencia del día, tope).
Uso: python backtest.py BTC-USDT ETH-USDT SOL-USDT --velas 30000"""
import argparse
import asyncio
from dataclasses import replace

import aiohttp

import config as C
import gestion as G
from estrategia import DUR, niveles, niveles_serie, senales
from exchange import BingX

COSTE_LADO = 0.0007  # comisión taker + deslizamiento


async def historico(ex, simbolo, total):
    fin, todo = None, {}
    while len(todo) < total:
        k = await ex.velas(simbolo, 1000, fin)
        antes = len(todo)
        todo.update({x["time"]: x for x in k})
        if not k or len(todo) == antes:
            break
        fin = k[0]["time"] - 1
    return [todo[t] for t in sorted(todo)][-total:]


def operacion(velas, i, x, correr, cache):
    """Una señal -> (vela de salida, resultado en R), o None si no se llega a entrar o a salir.
    Dentro de una vela, el stop va primero."""
    if i + 1 >= len(velas):
        return None
    s, ent = G.signo(x["lado"]), velas[i + 1]["open"]
    riesgo = s * (ent - x["stop"])
    if (riesgo <= 0 or s * (ent - x["stop_filtro"]) <= 0
            or s * (x["objetivo"] - ent) / (s * (ent - x["stop_filtro"])) < C.CFG.min_rb
            or riesgo / ent > 0.6 / C.APALANCAMIENTO):
        return None
    p = dict(C.reglas(x), lado=x["lado"], entrada=ent, stop=x["stop"], stop_ini=x["stop"], base=x["objetivo"],
             extremo=ent, parcial=False, toco_banda=False, velas=0)
    queda, pnl = 1.0, -ent * COSTE_LADO
    for j in range(i + 1, len(velas)):
        v, salida = velas[j], None
        if s * ((v["low"] if s == 1 else v["high"]) - p["stop"]) <= 0:
            salida = min(p["stop"], v["open"]) if s == 1 else max(p["stop"], v["open"])
        else:
            if j not in cache:
                cache[j] = niveles(velas[max(j - 499, 0):j + 1], C.CFG)
            p["stop"], motivo = G.al_cierre_de_vela(p, v, cache[j])
            if motivo == "parcial" and correr:
                c, q = v["close"], C.PARCIAL_PCT / 100
                pnl += q * (s * (c - ent) - c * COSTE_LADO)
                queda -= q
                p.update(parcial=True, extremo=c)
                p["stop"] = G.break_even(p)
            elif motivo:
                salida = v["close"]
        if salida is not None:
            pnl += queda * (s * (salida - ent) - salida * COSTE_LADO)
            return j, pnl / riesgo
    return None


def simular(velas, lista, correr, cache=None):
    """Resultado en R de cada operación de una estrategia, una posición a la vez por moneda."""
    cache = {} if cache is None else cache
    res, libre = [], 0
    for i, x in lista:
        if i < libre:
            continue
        op = operacion(velas, i, x, correr, cache)
        if op:
            libre = op[0] + 1
            res.append(op[1])
    return res


def candidatas(velas, simbolo, cfgs, correr, cache):
    """Operaciones posibles de una moneda: (t entrada, t salida, moneda, lado, R, estrategia)."""
    ops = []
    for cfg in cfgs:
        for i, x in senales(velas, cfg):
            if i >= C.VENTANA - 1 and (op := operacion(velas, i, x, correr, cache)):
                ops.append((velas[i + 1]["time"], velas[op[0]]["time"] + DUR, simbolo, x["lado"], op[1],
                            x["estrategia"]))
    return ops


def cartera(ops, tope_dia):
    """Aplica los límites del bot a las operaciones de todas las monedas, en orden temporal."""
    abiertas, hechas, por_dia, enfria = [], [], {}, {}
    for op in sorted(ops, key=lambda o: o[0]):
        entrada, salida, sim, lado = op[:4]
        abiertas = [a for a in abiertas if a[1] > entrada]
        dia = entrada // 86_400_000
        if (len(abiertas) >= C.MAX_POSICIONES or sum(a[3] == lado for a in abiertas) >= C.MAX_MISMO_LADO
                or any(a[2] == sim for a in abiertas) or entrada < enfria.get(sim, 0)
                or (tope_dia and por_dia.get(dia, 0) >= tope_dia)):
            continue
        abiertas.append(op)
        hechas.append(op)
        por_dia[dia] = por_dia.get(dia, 0) + 1
        enfria[sim] = salida + C.ENFRIAMIENTO_MIN * 60_000
    return hechas


def resumen(nombre, r):
    if not r:
        return f"{nombre}: sin operaciones"
    gana, pierde = sum(x for x in r if x > 0), -sum(x for x in r if x < 0)
    acum = pico = caida = 0.0
    for x in r:
        acum += x
        pico = max(pico, acum)
        caida = max(caida, pico - acum)
    return (f"{nombre}: {len(r)} ops · acierto {100 * sum(x > 0 for x in r) / len(r):.0f}% · total {sum(r):+.1f}R · "
            f"media {sum(r) / len(r):+.2f}R · PF {gana / pierde if pierde else float('inf'):.2f} · caída máx {caida:.1f}R")


def informe(base, corre, sin):
    def r(ops, estrategia=None, moneda=None):
        return [o[4] for o in sorted(ops, key=lambda o: o[1])
                if estrategia in (None, o[5]) and moneda in (None, o[2])]

    hechas = cartera(corre, C.MAX_OPS_DIA)
    print("\nPOR ESTRATEGIA (dejando correr)")
    for e in C.ENTRADAS:
        print(" " + resumen(f"{e:<10}", r(hechas, estrategia=e)))
    print("\nPOR MONEDA (dejando correr)")
    for m in sorted({o[2] for o in hechas}):
        print(" " + resumen(f"{m:<10}", r(hechas, moneda=m)))
    print("\nTOTAL, con los límites del bot")
    print(" " + resumen("Todo en la base         ", r(cartera(base, C.MAX_OPS_DIA))))
    print(" " + resumen("Dejar correr (así opera)", r(hechas)))
    print(" " + resumen("Sin horario, día ni tope", r(cartera(sin, 0))))


async def main():
    a = argparse.ArgumentParser()
    a.add_argument("simbolos", nargs="+")
    a.add_argument("--velas", type=int, default=30000)
    a = a.parse_args()
    con = [C.perfil(e) for e in C.ENTRADAS]
    libres = [replace(c, sesion_ny="", tendencia_dia=False) for c in con]
    base, corre, sin = [], [], []
    async with aiohttp.ClientSession() as s:
        ex = BingX(s)
        for sim in a.simbolos:
            velas = await historico(ex, sim, a.velas)
            print(f"{sim}: {len(velas)} velas")
            if len(velas) <= C.VENTANA:
                continue
            cache = niveles_serie(velas, C.CFG)
            base += candidatas(velas, sim, con, False, cache)
            corre += candidatas(velas, sim, con, True, cache)
            sin += candidatas(velas, sim, libres, True, cache)
    informe(base, corre, sin)


if __name__ == "__main__":
    asyncio.run(main())
