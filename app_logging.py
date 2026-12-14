"""
Logging de la app: consola (en desarrollo) y archivo rotativo en %APPDATA%\\LoLCompanion\\logs.

En el .exe compilado con --windowed no hay consola, así que el archivo es la única forma de ver
qué falló en el equipo de un usuario. Todas las líneas se sanean para no escribir API keys ni
tokens de autorización en los logs, y se instalan hooks globales para excepciones no controladas.
"""
import os
import re
import sys
import logging
import threading
from logging.handlers import RotatingFileHandler

from config import user_data_dir

LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"

# Patrones de credenciales que nunca deben quedar en disco ni en consola
_SECRET_PATTERNS = (
    (re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}"), "sk-ant-[REDACTED]"),
    (re.compile(r"RGAPI-[0-9a-fA-F-]{8,}"), "RGAPI-[REDACTED]"),
    (re.compile(r"AIza[0-9A-Za-z_-]{15,}"), "AIza[REDACTED]"),
    (re.compile(r"AQ\.[0-9A-Za-z_.-]{15,}"), "AQ.[REDACTED]"),
    (re.compile(r"(?i)(Basic\s+)[A-Za-z0-9+/=]{12,}"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(X-Riot-Token['\":\s=]+)[A-Za-z0-9_-]{8,}"), r"\1[REDACTED]"),
    (re.compile(r"(?i)([?&](?:api_key|key)=)[^&\s'\"\)]+"), r"\1[REDACTED]"),
    (re.compile(r"dpapi:[A-Za-z0-9+/=]{16,}"), "dpapi:[REDACTED]"),
)

_hooks_installed = False


def redact_secrets(text: str) -> str:
    """Enmascara API keys, cabeceras Basic Auth y parámetros de clave antes de emitir el log."""
    if not text:
        return text
    for pattern, repl in _SECRET_PATTERNS:
        text = pattern.sub(repl, text)
    return text


class RedactingFormatter(logging.Formatter):
    """Formatter que redacta secretos en el mensaje ya formateado y en cualquier traceback adjunto."""
    def format(self, record: logging.LogRecord) -> str:
        return redact_secrets(super().format(record))


def install_exception_hooks() -> None:
    """Registra sys.excepthook y threading.excepthook para capturar fallos en modo --windowed."""
    global _hooks_installed
    if _hooks_installed:
        return
    _hooks_installed = True
    crash_log = logging.getLogger("app.crash")
    orig_sys_hook = sys.excepthook
    orig_thread_hook = getattr(threading, "excepthook", None)

    def _sys_hook(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            orig_sys_hook(exc_type, exc_value, exc_tb)
            return
        crash_log.critical("Excepción no controlada", exc_info=(exc_type, exc_value, exc_tb))
        if sys.stderr is not None:
            orig_sys_hook(exc_type, exc_value, exc_tb)

    def _thread_hook(args):
        if issubclass(args.exc_type, SystemExit):
            return
        name = getattr(args.thread, "name", "desconocido")
        crash_log.error("Excepción no controlada en hilo '%s'", name,
                        exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
        if orig_thread_hook is not None and sys.stderr is not None:
            orig_thread_hook(args)

    sys.excepthook = _sys_hook
    if hasattr(threading, "excepthook"):
        threading.excepthook = _thread_hook


def setup_logging(level: int = logging.INFO) -> str:
    """Configura el logger raíz una sola vez y devuelve la ruta del archivo de log."""
    log_path = os.path.join(user_data_dir("logs"), "lolcompanion.log")
    root = logging.getLogger()
    if getattr(root, "_lolcompanion_configured", False):
        return log_path

    root.setLevel(level)
    formatter = RedactingFormatter(LOG_FORMAT)

    file_handler = RotatingFileHandler(log_path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    if sys.stderr is not None:
        # La consola de Windows (cp1252) no puede mostrar todos los caracteres: reemplazarlos en vez de fallar
        try:
            sys.stderr.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
        console = logging.StreamHandler()
        console.setFormatter(formatter)
        root.addHandler(console)

    # Silenciar el ruido de librerías de terceros
    for noisy in ("urllib3", "websocket", "pywebview"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    install_exception_hooks()
    root._lolcompanion_configured = True  # type: ignore[attr-defined]
    return log_path
