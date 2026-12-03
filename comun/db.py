"""Conexión a MariaDB. Las credenciales llegan por variables de entorno desde un Secret."""
import os
from decimal import Decimal

import pymysql
import pymysql.cursors


class BaseDeDatosNoDisponible(Exception):
    pass


def conectar():
    try:
        return pymysql.connect(
            host=os.getenv("DB_HOST", "mariadb"),
            port=int(os.getenv("DB_PORT", "3306")),
            user=os.getenv("DB_USER", "tienda"),
            password=os.getenv("DB_PASSWORD", ""),
            database=os.getenv("DB_NAME", "artesanias"),
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
            connect_timeout=3,
            read_timeout=10,
            write_timeout=10,
            autocommit=False,
        )
    except pymysql.err.OperationalError as e:
        raise BaseDeDatosNoDisponible(str(e)) from e


def limpiar(fila):
    """Convierte Decimal y fechas para que se puedan devolver como JSON."""
    if fila is None:
        return None
    salida = {}
    for clave, valor in fila.items():
        if isinstance(valor, Decimal):
            valor = float(valor)
        elif hasattr(valor, "isoformat"):
            valor = valor.isoformat()
        salida[clave] = valor
    return salida


def registrar_manejador_bd(app, log):
    """Responde 503 (y escribe un log ERROR) cuando la base de datos no responde."""
    from flask import jsonify

    @app.errorhandler(BaseDeDatosNoDisponible)
    def _bd_caida(e):
        log.error("Base de datos no disponible: %s", e)
        return jsonify(error="base de datos no disponible"), 503
