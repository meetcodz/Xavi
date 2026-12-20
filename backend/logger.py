"""Xavi structured rotating logger writing to the user data directory."""

import logging
import os
from logging.handlers import RotatingFileHandler


def get_data_dir() -> str:
    env_dir = os.getenv("XAVI_DATA_DIR", "").strip()
    if env_dir:
        os.makedirs(env_dir, exist_ok=True)
        return env_dir
    appdata = os.getenv("APPDATA", "")
    if appdata:
        path = os.path.join(appdata, "Xavi")
    else:
        path = os.path.join(os.path.expanduser("~"), ".xavi")
    os.makedirs(path, exist_ok=True)
    return path


def setup_logger(name: str = "xavi") -> logging.Logger:
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    log_dir = os.path.join(get_data_dir(), "logs")
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, "xavi-sidecar.log")
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    file_handler = RotatingFileHandler(
        log_path, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    logger.addHandler(file_handler)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(fmt)
    logger.addHandler(stream_handler)
    return logger
