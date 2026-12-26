"""Abre, protege y cierra posiciones. Guarda el estado en disco para sobrevivir reinicios."""
import asyncio
import json
import logging
import os
import time
from datetime import datetime, timezone

import config as C
import gestion as G
from estrategia import en_sesion, niveles
from exchange import redondear

log = logging.getLogger("trader")


class Trader:
    def __init__(self, ex, avisar):
        self.ex, self.avisar = ex, avisar
        self.lock = asyncio.Lock()
        self.ruta = os.path.join(C.DATA_DIR, f"estado_{'real' if C.REAL else 'papel'}.json")
        self.e = {"pos": {}, "enfriar": {}, "dia": "", "capital_dia": 0.0, "pausado": False,
                  "racha": 0, "pausa_hasta": 0, "ops_dia": 0}
        if os.path.exists(self.ruta):
            with open(self.ruta, encoding="utf-8") as f:
                self.e.update(json.load(f))  # si está corrupto, mejor parar que operar a ciegas
        previa = C.ENTRADAS[0] if len(C.ENTRADAS) == 1 else "reversion"
        for p in self.e["pos"].values():  # posiciones que abrió la versión anterior
            if "tp1_r" not in p:
                p.update(C.reglas({"estrategia": previa, "rb": C.perfil(previa).tp_r}))

    def guardar(self):
        if not C.REAL:
            self.e["saldo_papel"] = self.ex.saldo
        with open(self.ruta + ".tmp", "w", encoding="utf-8") as f:
            json.dump(self.e, f)
        os.replace(self.ruta + ".tmp", self.ruta)

    async def iniciar(self):
        os.makedirs(C.DATA_DIR, exist_ok=True)
        await self.ex.iniciar()
        if not C.REAL:
            self.ex.saldo = self.e.get("saldo_papel", C.PAPEL_CAPITAL)
            for p in self.e["pos"].values():
                if not p["pendiente"]:
                    self.ex.pos[(p["simbolo"], p["lado"])] = {"qty": p["qty"], "entrada": p["entrada"]}
                    p["stop_id"] = await self.ex.poner_stop(p["simbolo"], p["lado"], p["qty"], p["stop"])
        await self.vigilar()

    async def permitido(self, simbolo, lado, posiciones):
        """Motivo por el que NO se puede abrir, o None."""
        abiertas = self.e["pos"].values()
        if self.e["pausado"]:
            return "pausado"
        if not en_sesion(time.time() * 1000, C.CFG):
            return "fuera del horario de Nueva York"
        if time.time() < self.e["pausa_hasta"]:
            return "pausa por racha de pérdidas"
        if any(s == simbolo for s, _ in posiciones) or any(p["simbolo"] == simbolo for p in abiertas):
            return "ya hay posición"
        if len(self.e["pos"]) >= C.MAX_POSICIONES:
            return "máximo de posiciones"
        if sum(p["lado"] == lado for p in abiertas) >= C.MAX_MISMO_LADO:
            return f"máximo de posiciones {lado}"
        if time.time() < self.e["enfriar"].get(simbolo, 0):
            return "enfriamiento"
        equity, _ = await self.ex.capital()
        hoy = datetime.now(timezone.utc).date().isoformat()
        if self.e["dia"] != hoy:
            self.e.update(dia=hoy, capital_dia=equity, ops_dia=0)
            self.guardar()
        if equity <= self.e["capital_dia"] * (1 - C.MAX_PERDIDA_DIA_PCT / 100):
            return "límite de pérdida diaria"
        if C.MAX_OPS_DIA and self.e["ops_dia"] >= C.MAX_OPS_DIA:
            return "máximo de operaciones del día"
        return None

    async def abrir(self, simbolo, x):
        async with self.lock:
            lado = x["lado"]
            motivo = await self.permitido(simbolo, lado, await self.ex.posiciones())
            if motivo:
                log.info("%s %s descartada: %s", simbolo, lado, motivo)
                return
            s, c = G.signo(lado), self.ex.contratos[simbolo]
            precio = await self.ex.precio(simbolo)
            stop = redondear(x["stop"], int(c["pricePrecision"]))
            riesgo = s * (precio - stop)
            if riesgo <= 0 or s * (precio - x["entrada"]) / x["entrada"] * 100 > C.MAX_DESLIZAMIENTO_PCT:
                log.info("%s: el precio se ha ido, no se persigue", simbolo)
                return
            if s * (x["objetivo"] - precio) / (s * (precio - x.get("stop_filtro", stop))) < C.CFG.min_rb:
                log.info("%s: B/R insuficiente al precio actual", simbolo)
                return
            if riesgo / precio > 0.6 / C.APALANCAMIENTO:
                log.info("%s: stop demasiado cerca de la liquidación", simbolo)
                return
            if C.FUNDING_MAX and s * await self.ex.funding(simbolo) > C.FUNDING_MAX:
                log.info("%s: funding en contra", simbolo)
                return
            equity, disponible = await self.ex.capital()
            qty = redondear(G.cantidad(equity, disponible, precio, stop), int(c["quantityPrecision"]), abajo=True)
            if qty <= 0 or qty < float(c.get("tradeMinQuantity") or 0) or qty * precio < float(c.get("tradeMinUSDT") or 2):
                log.info("%s: tamaño por debajo del mínimo (capital o MAX_NOCIONAL bajos)", simbolo)
                return

            await self.ex.preparar(simbolo, lado)
            clave = f"{simbolo}|{lado}"
            self.e["pos"][clave] = dict(
                simbolo=simbolo, lado=lado, entrada=precio, stop=stop, stop_ini=stop, stop_id=None,
                qty=qty, base=x["objetivo"], extremo=precio, parcial=False, toco_banda=False,
                velas=0, vela=x["time"], pnl=0.0, pendiente=True, creada=time.time(), **C.reglas(x))
            self.e["ops_dia"] += 1
            self.guardar()  # antes de enviar: si el bot muere aquí, se recupera al arrancar
            try:
                await self.ex.abrir(simbolo, lado, qty, stop)
            except Exception as e:
                await self.avisar(f"⚠️ {simbolo}: respuesta dudosa al abrir ({e}). Se comprobará en la cuenta.")
                return
            await self._confirmar(clave, await self.ex.posiciones())

    async def _confirmar(self, clave, posiciones):
        p = self.e["pos"][clave]
        real = posiciones.get((p["simbolo"], p["lado"]))
        if not real:
            if time.time() - p["creada"] > 60:
                del self.e["pos"][clave]
                self.guardar()
            return
        p.update(qty=real["qty"], entrada=real["entrada"], extremo=real["entrada"], pendiente=False)
        self.guardar()
        await self._asegurar_stop(clave)
        if clave in self.e["pos"]:
            await self.avisar(
                f"{'🟢' if p['lado'] == 'LONG' else '🔴'} ABIERTA {p['lado']} {p['simbolo']} · {p['estrategia']}\n"
                f"Entrada {p['entrada']:.8g} · Stop {p['stop']:.8g}\n"
                f"Parcial en {G.precio_tp1(p):.8g} · Cantidad {p['qty']:g}")

    async def _asegurar_stop(self, clave):
        """Comprueba que el stop existe en el exchange; si no, lo pone. Si no puede, cierra."""
        p = self.e["pos"][clave]
        vivos = await self.ex.stops(p["simbolo"], p["lado"])
        if any(i == p["stop_id"] for i, _ in vivos):
            return
        if p["stop_id"] is None:
            await asyncio.sleep(2)  # el stop enviado con la entrada puede tardar en aparecer
            vivos = await self.ex.stops(p["simbolo"], p["lado"])
        s = G.signo(p["lado"])
        validos = [(i, precio) for i, precio in vivos if s * (precio - p["stop"]) >= -abs(p["stop"]) * 1e-6]
        if validos:
            p["stop_id"] = validos[0][0]  # el que se creó junto a la entrada
        else:
            try:
                p["stop_id"] = await self.ex.poner_stop(p["simbolo"], p["lado"], p["qty"], p["stop"])
            except Exception as e:
                await self.avisar(f"🚨 {p['simbolo']}: no se pudo poner el stop ({e}). Cierro.")
                await self._cerrar(clave, "sin stop")
                return
        self.guardar()

    async def _mover_stop(self, clave, nuevo):
        p = self.e["pos"][clave]
        nuevo = redondear(nuevo, int(self.ex.contratos[p["simbolo"]]["pricePrecision"]))
        if G.signo(p["lado"]) * (await self.ex.precio(p["simbolo"]) - nuevo) <= 0:
            await self._cerrar(clave, "stop alcanzado")
            return
        viejo_id, viejo = p["stop_id"], p["stop"]
        try:  # primero el nuevo, después se cancela el viejo
            nuevo_id = await self.ex.poner_stop(p["simbolo"], p["lado"], p["qty"], nuevo)
        except Exception as e:
            log.warning("%s: stop nuevo rechazado (%s), cancelo el viejo y repito", p["simbolo"], e)
            await self._cancelar(p["simbolo"], viejo_id)
            p.update(stop=nuevo, stop_id=None)
            try:
                await self._asegurar_stop(clave)
            except Exception:
                p["stop"] = viejo
                await self._asegurar_stop(clave)
            return
        p.update(stop=nuevo, stop_id=nuevo_id)
        self.guardar()
        await self._cancelar(p["simbolo"], viejo_id)

    async def _cancelar(self, simbolo, orden_id):
        try:
            await self.ex.cancelar(simbolo, orden_id)
        except Exception as e:
            log.info("%s: no se canceló %s (%s)", simbolo, orden_id, e)

    async def _cancelar_stops(self, p):
        for i, _ in await self.ex.stops(p["simbolo"], p["lado"]):
            await self._cancelar(p["simbolo"], i)

    async def _cerrar(self, clave, motivo):
        p = self.e["pos"][clave]
        real = (await self.ex.posiciones()).get((p["simbolo"], p["lado"]))
        if real:  # si falla, se lanza el error y la posición sigue con su stop
            await self.ex.cerrar(p["simbolo"], p["lado"], real["qty"])
        await self._finalizar(clave, motivo, await self.ex.precio(p["simbolo"]))

    async def _finalizar(self, clave, motivo, salida):
        p = self.e["pos"].pop(clave)
        pnl = p["pnl"] + G.signo(p["lado"]) * (salida - p["entrada"]) * p["qty"] - salida * p["qty"] * 0.001
        self.e["enfriar"][p["simbolo"]] = time.time() + C.ENFRIAMIENTO_MIN * 60
        self.e["racha"] = self.e["racha"] + 1 if pnl < 0 else 0
        frenar = C.RACHA_MAX and self.e["racha"] >= C.RACHA_MAX
        if frenar:
            self.e.update(racha=0, pausa_hasta=time.time() + C.PAUSA_RACHA_MIN * 60)
        self.guardar()
        try:
            await self._cancelar_stops(p)
        except Exception as e:
            log.warning("%s: revisa órdenes huérfanas (%s)", p["simbolo"], e)
        await self.avisar(f"{'✅' if pnl > 0 else '❌'} CERRADA {p['lado']} {p['simbolo']} · {motivo}\n"
                          f"Salida ~{salida:.8g} · PnL aprox. {pnl:+.2f} USDT")
        if frenar:
            await self.avisar(f"🧯 {C.RACHA_MAX} pérdidas seguidas: sin entradas durante {C.PAUSA_RACHA_MIN:.0f} min.")

    async def vigilar(self):
        """Cada pocos segundos, solo protección: cierres en el exchange y stop presente."""
        async with self.lock:
            if not self.e["pos"]:
                return
            posiciones = await self.ex.posiciones()
            for clave in list(self.e["pos"]):
                try:
                    p = self.e["pos"][clave]
                    if p["pendiente"]:
                        await self._confirmar(clave, posiciones)
                        continue
                    real = posiciones.get((p["simbolo"], p["lado"]))
                    if not real:
                        await self._finalizar(clave, "stop o cierre manual", p["stop"])
                        continue
                    if abs(real["qty"] - p["qty"]) > p["qty"] * 1e-6:
                        p["qty"] = real["qty"]
                        self.guardar()
                    await self._asegurar_stop(clave)
                except Exception:
                    log.exception("Vigilando %s", clave)

    async def _parcial(self, clave):
        p = self.e["pos"][clave]
        precio = await self.ex.precio(p["simbolo"])
        c = self.ex.contratos[p["simbolo"]]
        minimo = float(c.get("tradeMinQuantity") or 0)
        q = redondear(p["qty"] * C.PARCIAL_PCT / 100, int(c["quantityPrecision"]), abajo=True)
        if C.PARCIAL_PCT >= 100:
            await self._cerrar(clave, "objetivo en la base")
            return
        if q > 0 and q >= minimo and p["qty"] - q >= minimo:
            await self.ex.cerrar(p["simbolo"], p["lado"], q)
            p["pnl"] += G.signo(p["lado"]) * (precio - p["entrada"]) * q - precio * q * 0.001
            p["qty"] = redondear(p["qty"] - q, int(c["quantityPrecision"]))
        p.update(parcial=True, extremo=precio)
        self.guardar()
        await self._mover_stop(clave, G.break_even(p))
        await self.avisar(f"💰 {p['simbolo']}: parcial en {precio:.8g}, stop a break even. El resto corre.")

    async def al_cierre(self):
        """Una vez por vela: trailing y salida por agotamiento."""
        for clave in list(self.e["pos"]):
            try:
                p = self.e["pos"].get(clave)
                if not p or p["pendiente"]:
                    continue
                velas = await self.ex.velas(p["simbolo"])
                if not velas or velas[-1]["time"] <= p["vela"]:
                    continue
                niv = niveles(velas, C.CFG)
                async with self.lock:
                    if clave not in self.e["pos"] or not niv:
                        continue
                    p["vela"] = velas[-1]["time"]
                    stop, motivo = G.al_cierre_de_vela(p, velas[-1], niv)
                    self.guardar()
                    if motivo == "parcial":
                        await self._parcial(clave)
                    elif motivo:
                        await self._cerrar(clave, motivo)
                    elif stop != p["stop"]:
                        await self._mover_stop(clave, stop)
            except Exception:
                log.exception("Gestionando %s", clave)

    async def comando(self, texto):
        if texto == "/pausa":
            self.e["pausado"] = True
            self.guardar()
            await self.avisar("⏸ Sin entradas nuevas. Las posiciones abiertas se siguen gestionando.")
        elif texto == "/reanudar":
            self.e.update(pausado=False, racha=0, pausa_hasta=0)
            self.guardar()
            await self.avisar("▶️ Entradas activadas.")
        elif texto == "/estado":
            equity, _ = await self.ex.capital()
            lineas = [f"{'REAL' if C.REAL else 'PAPEL'} · capital {equity:.2f} USDT"
                      + (" · PAUSADO" if self.e["pausado"] else "")]
            hoy = datetime.now(timezone.utc).date().isoformat()
            ops = self.e["ops_dia"] if self.e["dia"] == hoy else 0
            lineas.append(f"Entradas hoy: {ops}" + (f"/{C.MAX_OPS_DIA}" if C.MAX_OPS_DIA else ""))
            if C.CFG.sesion_ny:
                abierto = en_sesion(time.time() * 1000, C.CFG)
                lineas.append(f"Horario NY {C.CFG.sesion_ny}: {'abierto' if abierto else 'cerrado'}")
            lineas += [f"{p['lado']} {p['simbolo']} ({p['estrategia']}) @ {p['entrada']:.8g} · stop {p['stop']:.8g}"
                       + (" · parcial hecha" if p["parcial"] else "") for p in self.e["pos"].values()]
            await self.avisar("\n".join(lineas))
        elif texto == "/cerrar_todo":
            async with self.lock:
                self.e["pausado"] = True
                self.guardar()
                for clave in list(self.e["pos"]):
                    try:
                        await self._cerrar(clave, "cierre manual por Telegram")
                    except Exception as e:
                        await self.avisar(f"🚨 {clave}: no se pudo cerrar ({e}). Revisa BingX.")
            await self.avisar("Hecho. Bot en pausa: /reanudar para volver.")
