"""svc-vendedores: alta y consulta de artesanos (microservicio distintivo del proyecto 6).

También publica las métricas de negocio calculadas desde la base de datos:
- artesanias_vendedor_ventas_24h{vendedor}: piezas vendidas en las últimas 24 h
- artesanias_vendedor_ventas_total{vendedor}: piezas vendidas desde el alta
- artesanias_vendedor_monto_pesos{vendedor}: monto vendido desde el alta
- artesanias_vendedor_antiguedad_horas{vendedor}: horas desde el alta
Se calculan al momento del scrape, así no se pierden si el pod se reinicia.
"""
import logging
import os
import re

os.environ.setdefault("SERVICE_NAME", "svc-vendedores")

from flask import Flask, abort, jsonify, request  # noqa: E402
from prometheus_client import REGISTRY, Counter  # noqa: E402
from prometheus_client.core import GaugeMetricFamily  # noqa: E402

from comun.db import conectar, limpiar, registrar_manejador_bd  # noqa: E402
from comun.observabilidad import instrumentar  # noqa: E402

app = Flask(__name__)
log = instrumentar(app)
registrar_manejador_bd(app, log)

ALTAS = Counter("artesanias_vendedores_alta_total", "Artesanos dados de alta")

RESUMEN_SQL = """
    SELECT v.id, v.nombre, v.comunidad, v.estado, v.especialidad, v.email, v.fecha_alta,
           TIMESTAMPDIFF(HOUR, v.fecha_alta, NOW()) AS antiguedad_horas,
           COALESCE(SUM(oi.cantidad), 0) AS piezas_vendidas,
           COALESCE(SUM(oi.cantidad * oi.precio_unitario), 0) AS monto_vendido,
           COALESCE(SUM(CASE WHEN o.fecha >= NOW() - INTERVAL 24 HOUR
                             THEN oi.cantidad ELSE 0 END), 0) AS piezas_24h,
           MAX(o.fecha) AS ultima_venta
    FROM vendedores v
    LEFT JOIN orden_items oi ON oi.vendedor_id = v.id
    LEFT JOIN ordenes o ON o.id = oi.orden_id
"""


class MetricasDeNegocio:
    """Collector de Prometheus que consulta la BD en cada scrape."""

    def collect(self):
        ventas_24h = GaugeMetricFamily(
            "artesanias_vendedor_ventas_24h",
            "Piezas vendidas por artesano en las últimas 24 horas",
            labels=["vendedor"],
        )
        ventas_total = GaugeMetricFamily(
            "artesanias_vendedor_ventas_total",
            "Piezas vendidas por artesano desde su alta",
            labels=["vendedor"],
        )
        monto = GaugeMetricFamily(
            "artesanias_vendedor_monto_pesos",
            "Monto vendido por artesano en pesos",
            labels=["vendedor"],
        )
        antiguedad = GaugeMetricFamily(
            "artesanias_vendedor_antiguedad_horas",
            "Horas desde el alta del artesano",
            labels=["vendedor"],
        )
        bd_ok = GaugeMetricFamily("artesanias_bd_disponible", "1 si la BD respondió al scrape")
        try:
            with conectar() as cn, cn.cursor() as cur:
                cur.execute(RESUMEN_SQL + " GROUP BY v.id")
                for f in cur.fetchall():
                    ventas_24h.add_metric([f["nombre"]], float(f["piezas_24h"]))
                    ventas_total.add_metric([f["nombre"]], float(f["piezas_vendidas"]))
                    monto.add_metric([f["nombre"]], float(f["monto_vendido"]))
                    antiguedad.add_metric([f["nombre"]], float(f["antiguedad_horas"] or 0))
            bd_ok.add_metric([], 1)
        except Exception as e:  # el scrape no debe fallar si la BD está caída
            logging.getLogger("metricas").warning("No se pudieron calcular métricas de negocio: %s", e)
            bd_ok.add_metric([], 0)
        yield from (ventas_24h, ventas_total, monto, antiguedad, bd_ok)

    def describe(self):
        return []  # evita que se consulte la BD al registrar el collector


REGISTRY.register(MetricasDeNegocio())


@app.get("/vendedores")
def listar():
    with conectar() as cn, cn.cursor() as cur:
        cur.execute(RESUMEN_SQL + " GROUP BY v.id ORDER BY v.nombre")
        return jsonify([limpiar(f) for f in cur.fetchall()])


@app.get("/vendedores/<int:vid>")
def detalle(vid):
    with conectar() as cn, cn.cursor() as cur:
        cur.execute(RESUMEN_SQL + " WHERE v.id = %s GROUP BY v.id", (vid,))
        fila = cur.fetchone()
    if not fila:
        abort(404, "artesano no encontrado")
    return jsonify(limpiar(fila))


@app.post("/vendedores")
def alta():
    d = request.get_json(silent=True) or {}
    faltan = [c for c in ("nombre", "comunidad", "estado", "email") if not str(d.get(c, "")).strip()]
    if faltan:
        abort(400, f"faltan campos: {', '.join(faltan)}")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", d["email"]):
        abort(400, "email no válido")
    with conectar() as cn, cn.cursor() as cur:
        cur.execute("SELECT id FROM vendedores WHERE email = %s", (d["email"],))
        if cur.fetchone():
            abort(409, "ya existe un artesano con ese email")
        cur.execute(
            "INSERT INTO vendedores (nombre, comunidad, estado, especialidad, email)"
            " VALUES (%s, %s, %s, %s, %s)",
            (d["nombre"].strip(), d["comunidad"].strip(), d["estado"].strip(),
             d.get("especialidad", "").strip(), d["email"].strip()),
        )
        cn.commit()
        nuevo = cur.lastrowid
    ALTAS.inc()
    log.info("Alta de artesano", extra={"datos": {"vendedor_id": nuevo, "vendedor": d["nombre"]}})
    return jsonify(id=nuevo), 201
