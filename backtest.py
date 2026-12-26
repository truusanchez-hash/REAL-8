"""Compara salida total en la base vs parcial + resto corriendo.
Uso: python backtest.py BTC-USDT ETH-USDT SOL-USDT --velas 12000"""
import argparse
import asyncio

import aiohttp

import config as C
import gestion as G
from estrategia import niveles, senales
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


def simular(velas, lista, correr, cache=None):
    """Devuelve el resultado de cada operación en R. Dentro de una vela, el stop va primero."""
    cache = {} if cache is None else cache
    res, libre = [], 0
    for i, x in lista:
        if i < libre or i + 1 >= len(velas):
            continue
        s, ent = G.signo(x["lado"]), velas[i + 1]["open"]
        riesgo = s * (ent - x["stop"])
        if riesgo <= 0 or s * (ent - x["stop_filtro"]) <= 0 or s * (x["objetivo"] - ent) / (s * (ent - x["stop_filtro"])) < C.CFG.min_rb or riesgo / ent > 0.6 / C.APALANCAMIENTO:
            continue
        p = dict(lado=x["lado"], entrada=ent, stop=x["stop"], stop_ini=x["stop"], base=x["objetivo"],
                 extremo=ent, parcial=False, toco_banda=False, velas=0)
        queda, pnl = 1.0, -ent * COSTE_LADO
        for j in range(i + 1, len(velas)):
            v, salida = velas[j], None
            if s * ((v["low"] if s == 1 else v["high"]) - p["stop"]) <= 0:
                salida = min(p["stop"], v["open"]) if s == 1 else max(p["stop"], v["open"])
            else:
                if j not in cache:
                    cache[j] = niveles(velas[max(j - 499, 0):j + 1], C.CFG)
                niv = cache[j]
                p["stop"], motivo = G.al_cierre_de_vela(p, v, niv)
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
                res.append(pnl / riesgo)
                libre = j + 1
                break
    return res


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


async def main():
    a = argparse.ArgumentParser()
    a.add_argument("simbolos", nargs="+")
    a.add_argument("--velas", type=int, default=12000)
    a = a.parse_args()
    base, corre = [], []
    async with aiohttp.ClientSession() as s:
        ex = BingX(s)
        for sim in a.simbolos:
            velas = await historico(ex, sim, a.velas)
            lista = [(i, x) for i, x in senales(velas, C.CFG) if i >= C.VENTANA - 1]
            b, c = simular(velas, lista, False), simular(velas, lista, True)
            base += b
            corre += c
            print(f"\n{sim} ({len(velas)} velas)\n " + resumen("Todo en la base", b) + "\n " + resumen("Dejar correr ", c))
    print("\nTOTAL\n " + resumen("Todo en la base", base) + "\n " + resumen("Dejar correr ", corre))


if __name__ == "__main__":
    asyncio.run(main())
