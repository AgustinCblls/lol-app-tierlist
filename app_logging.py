"""
Logging de la app: consola (en desarrollo) y archivo rotativo en %APPDATA%\\LoLCompanion\\logs.

En el .exe compilado con --windowed no hay consola, así que el archivo es la única forma de ver
qué falló en el equipo de un usuario.
"""
import os
import sys
import logging
from logging.handlers import RotatingFileHandler

from config import user_data_dir

LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"


def setup_logging(level: int = logging.INFO) -> str:
    """Configura el logger raíz una sola vez y devuelve la ruta del archivo de log."""
    log_path = os.path.join(user_data_dir("logs"), "lolcompanion.log")
    root = logging.getLogger()
    if getattr(root, "_lolcompanion_configured", False):
        return log_path

    root.setLevel(level)
    formatter = logging.Formatter(LOG_FORMAT)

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

    root._lolcompanion_configured = True  # type: ignore[attr-defined]
    return log_path
