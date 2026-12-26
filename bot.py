"""Bot para futuros perpetuos de BingX (papel o real)."""
import asyncio
import logging
import time

import aiohttp

import config as C
from estrategia import analizar, en_sesion
from exchange import MINUTOS, BingX, Papel
from trader import Trader

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("bot")
TG = f"https://api.telegram.org/bot{C.TOKEN}"


async def telegram(s, metodo, cuerpo):
    for _ in range(3):
        try:
            async with s.post(f"{TG}/{metodo}", json=cuerpo) as resp:
                d = await resp.json(content_type=None)
            if d.get("ok"):
                return d["result"]
            log.error("Telegram: %s", d.get("description"))
            await asyncio.sleep(d.get("parameters", {}).get("retry_after", 3))
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
            log.error("Telegram: %s", type(e).__name__)  # sin URL: contiene el token
            await asyncio.sleep(3)
    return None


async def escanear(ex, trader):
    lista = await ex.simbolos()
    dur = MINUTOS[C.TF] * 60_000
    sem = asyncio.Semaphore(10)
    errores = []
    activas = [C.perfil(e) for e in C.ENTRADAS]

    async def revisar(simbolo):
        async with sem:
            try:
                k = await ex.velas(simbolo)
                if not k or time.time() * 1000 - k[-1]["time"] > 2 * dur + 30_000:
                    return
                for cfg in activas:
                    x = analizar(k, cfg)
                    if x:
                        await trader.abrir(simbolo, x)  # al momento, para no perder el precio
            except Exception as e:
                errores.append(f"{simbolo}: {e}")

    inicio = time.time()
    await asyncio.gather(*(revisar(x) for x in lista))
    log.info("Revisadas %d monedas en %.0fs · errores %d", len(lista), time.time() - inicio, len(errores))
    if errores:
        log.warning("Ejemplo de error: %s", errores[0])


async def bucle_velas(ex, trader):
    while True:
        try:
            await trader.al_cierre()
            if en_sesion(time.time() * 1000, C.CFG):
                await escanear(ex, trader)
            else:
                log.info("Fuera del horario de entradas: solo gestiono posiciones")
        except Exception:
            log.exception("Fallo en el ciclo")
        dur = MINUTOS[C.TF] * 60
        await asyncio.sleep(dur - time.time() % dur + 3)


async def bucle_vigilancia(trader):
    while True:
        try:
            await trader.vigilar()
        except Exception:
            log.exception("Fallo vigilando")
        await asyncio.sleep(C.INTERVALO_VIGILANCIA)


async def bucle_comandos(s, trader):
    # se descartan los mensajes antiguos para no repetir un /cerrar_todo tras reiniciar
    ultimos = await telegram(s, "getUpdates", {"offset": -1, "timeout": 0})
    offset = ultimos[-1]["update_id"] + 1 if ultimos else 0
    while True:
        try:
            for u in await telegram(s, "getUpdates", {"offset": offset, "timeout": 10}) or []:
                offset = u["update_id"] + 1
                m = u.get("message") or {}
                if str(m.get("chat", {}).get("id")) == C.CHAT_ID and m.get("text", "").startswith("/"):
                    await trader.comando(m["text"].split()[0].split("@")[0])
        except Exception:
            log.exception("Fallo en comandos")
        await asyncio.sleep(1)


async def main():
    if not C.TOKEN or not C.CHAT_ID:
        raise SystemExit("Faltan TELEGRAM_BOT_TOKEN y TELEGRAM_CHAT_ID")
    if C.TF not in MINUTOS:
        raise SystemExit(f"TIMEFRAME no válido: {C.TF}")
    if C.REAL and not (C.API_KEY and C.API_SECRET):
        raise SystemExit("OPERAR_REAL=true necesita BINGX_API_KEY y BINGX_API_SECRET")
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as s:
        async def avisar(texto):
            log.info(texto.replace("\n", " | "))
            await telegram(s, "sendMessage", {"chat_id": C.CHAT_ID, "text": ("" if C.REAL else "[PAPEL] ") + texto})

        ex = (BingX if C.REAL else Papel)(s)
        await ex.simbolos()  # carga precisiones antes de recuperar posiciones
        trader = Trader(ex, avisar)
        await trader.iniciar()
        horario = "24 h"
        if C.CFG.sesion_ny:
            horario = f"{C.CFG.sesion_ny} Nueva York" + ("" if C.CFG.sesion_finde else " (lun-vie)")
        await avisar(f"🤖 Bot activo · {'DINERO REAL' if C.REAL else 'simulación'} · {C.TF} · "
                     f"riesgo {C.RIESGO_PCT}% · x{C.APALANCAMIENTO}\n"
                     f"{' + '.join(C.ENTRADAS)} · entradas {horario} · máx. al día: {C.MAX_OPS_DIA or 'sin tope'}\n"
                     "/estado /pausa /reanudar /cerrar_todo")
        await asyncio.gather(bucle_velas(ex, trader), bucle_vigilancia(trader), bucle_comandos(s, trader))


if __name__ == "__main__":
    asyncio.run(main())
