"""Variables de entorno."""
import os
from dataclasses import replace

from estrategia import Config


def _cargar_env():
    """Carga .env en local (en Railway se usan las Variables, que tienen prioridad)."""
    if os.path.exists(".env"):
        with open(".env", encoding="utf-8") as f:
            for linea in f:
                k, sep, v = linea.strip().partition("=")
                if sep and not k.startswith("#"):
                    os.environ.setdefault(k.strip(), v.strip())


_cargar_env()


def env(nombre, defecto, tipo=float):
    valor = os.getenv(nombre, "").strip()
    if not valor:
        return defecto
    if tipo is bool:
        return valor.lower() in ("true", "1", "si", "sí")
    return tipo(valor)


TOKEN = env("TELEGRAM_BOT_TOKEN", "", str)
CHAT_ID = env("TELEGRAM_CHAT_ID", "", str)
API_KEY = env("BINGX_API_KEY", "", str)
API_SECRET = env("BINGX_API_SECRET", "", str)
BASE_URL = env("BINGX_URL", "https://open-api.bingx.com", str)

REAL = env("OPERAR_REAL", False, bool)        # false = papel (simulado)
TF = "5m"  # fija: entradas y salidas se deciden al cierre de la vela de 5 min
RPS = env("PETICIONES_POR_SEGUNDO", 5.0)
MIN_VOL_24H = env("MIN_VOLUMEN_24H_USDT", 5_000_000.0)
SOLO_CRIPTO = env("SOLO_CRIPTO", True, bool)
DATA_DIR = env("DATA_DIR", ".", str)
INTERVALO_VIGILANCIA = env("INTERVALO_VIGILANCIA", 10.0)

# Riesgo
APALANCAMIENTO = env("APALANCAMIENTO", 5, int)
RIESGO_PCT = env("RIESGO_PCT", 0.5)                  # % del capital que se pierde si salta el stop
MAX_NOCIONAL = env("MAX_NOCIONAL_USDT", 100.0)
MAX_POSICIONES = env("MAX_POSICIONES", 3, int)
MAX_MISMO_LADO = env("MAX_MISMO_LADO", 2, int)
MAX_PERDIDA_DIA_PCT = env("MAX_PERDIDA_DIA_PCT", 3.0)
MAX_DESLIZAMIENTO_PCT = env("MAX_DESLIZAMIENTO_PCT", 0.3)
ENFRIAMIENTO_MIN = env("ENFRIAMIENTO_MIN", 60.0)     # tras cerrar, por moneda
PAPEL_CAPITAL = env("PAPEL_CAPITAL", 1000.0)

# Salida
PARCIAL_PCT = env("PARCIAL_PCT", 50.0)       # % que se cierra en la línea base
TP1_MIN_R = env("TP1_MIN_R", 1.0)            # la parcial nunca antes de N veces el riesgo
TRAIL_ATR = env("TRAIL_ATR", 3.0)            # trailing del resto
TRAIL_ATR_EXTREMO = env("TRAIL_ATR_EXTREMO", 1.5)  # tras tocar la banda contraria
MAX_VELAS_SIN_TP = env("MAX_VELAS_SIN_TP", 48, int)
SIN_AVANCE_VELAS = env("SIN_AVANCE_VELAS", 12, int)   # 0 = desactivado
SIN_AVANCE_R = env("SIN_AVANCE_R", 0.5)

CFG = Config(
    entrada=env("ENTRADA", "reversion", str).lower(),
    tp_r=env("TP_R", 1.5),
    stop_min_pct=env("STOP_MIN_PCT", 0.3),
    stop_max_pct=env("STOP_MAX_PCT", 3.0),
    velas_retroceso=env("VELAS_RETROCESO", 6, int),
    vol_retroceso=env("VOL_RETROCESO", 0.0),
    adx_min=env("ADX_MIN", 25.0),
    stop_tend_atr=env("STOP_TENDENCIA_ATR", 2.0),
    filtro_atr=env("FILTRO_ATR", 0.5),
    puntos_min=env("PUNTOS_VOLUMEN_MIN", 2, int),
    pendiente_max=env("PENDIENTE_MAX", 0.02),
    seguir_tendencia=env("SEGUIR_TENDENCIA", False, bool),
    ema_len=env("EMA_LEN", 55, int),
    multiplicador=env("MULTIPLICADOR_BANDA", 4.0),
    desviacion_min=env("DESVIACION_MIN", 4.0),
    ventana_trampa=env("VENTANA_TRAMPA", 10, int),
    separacion=env("SEPARACION_SENALES", 10, int),
    rsi_long=env("RSI_LONG", 25.0),
    rsi_short=env("RSI_SHORT", 75.0),
    stop_atr=env("STOP_ATR", 1.0),
    min_rb=env("MIN_RB", 1.2),
    vol_min=env("VOLUMEN_MIN_X", 1.2),
    filtro_volumen=env("FILTRO_VOLUMEN", "ninguno", str).lower(),
    pico_volumen=env("PICO_VOLUMEN_X", 1.5),
    velas_patron=env("VELAS_PATRON", 3, int),
    mult_super=env("MULTIPLICADOR_SUPER", 6.0),
    solo_super=env("SOLO_SUPER", False, bool),
)

# Cortes de seguridad
RACHA_MAX = env("RACHA_MAX", 3, int)              # pérdidas seguidas que pausan (0 = no)
PAUSA_RACHA_MIN = env("PAUSA_RACHA_MIN", 240.0)
FUNDING_MAX = env("FUNDING_MAX_PCT", 0.05)        # no abrir si el funding en contra lo supera (0 = no)

# Cada entrada tiene su salida: (velas de cálculo, parcial en R, sin avance, máx. velas sin parcial)
PERFILES = {"reversion": (500, 1.0, 12, 48), "retroceso": (1440, None, 12, 48), "tendencia": (1440, None, 0, 96)}


def usar(entrada):
    """Activa una estrategia y sus reglas de salida (las variables de entorno mandan)."""
    global CFG, VENTANA, TP1_MIN_R, SIN_AVANCE_VELAS, MAX_VELAS_SIN_TP, RETRO
    if entrada not in PERFILES:
        raise SystemExit(f"ENTRADA no válida: {entrada}. Opciones: {', '.join(PERFILES)}")
    CFG = replace(CFG, entrada=entrada, tp_r=env("TP_R", 2.0 if entrada == "tendencia" else 1.5))
    VENTANA, parcial, sin_avance, max_velas = PERFILES[entrada]
    TP1_MIN_R = env("TP1_MIN_R", parcial or CFG.tp_r) if entrada == "reversion" else CFG.tp_r
    SIN_AVANCE_VELAS = env("SIN_AVANCE_VELAS", sin_avance, int)
    MAX_VELAS_SIN_TP = env("MAX_VELAS_SIN_TP", max_velas, int)
    RETRO = entrada == "retroceso"


usar(CFG.entrada)
