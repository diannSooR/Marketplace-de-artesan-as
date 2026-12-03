"""svc-productos: catálogo de artesanías."""
import os

os.environ.setdefault("SERVICE_NAME", "svc-productos")

from flask import Flask, abort, jsonify, request  # noqa: E402
from prometheus_client import Counter  # noqa: E402

from comun.db import conectar, limpiar, registrar_manejador_bd  # noqa: E402
from comun.observabilidad import instrumentar  # noqa: E402

app = Flask(__name__)
log = instrumentar(app)
registrar_manejador_bd(app, log)

# Métrica de negocio: cuántas veces se consultan los productos de cada artesano.
VISTAS = Counter(
    "artesanias_vistas_producto_total",
    "Consultas al detalle de un producto, por artesano",
    ["vendedor"],
)

CONSULTA_BASE = """
    SELECT p.id, p.nombre, p.descripcion, p.categoria, p.precio, p.existencia,
           p.vendedor_id, v.nombre AS vendedor, v.comunidad, v.estado
    FROM productos p JOIN vendedores v ON v.id = p.vendedor_id
"""


@app.get("/productos")
def listar():
    sql, params = CONSULTA_BASE, []
    if request.args.get("vendedor_id"):
        sql += " WHERE p.vendedor_id = %s"
        params.append(request.args["vendedor_id"])
    sql += " ORDER BY p.id"
    with conectar() as cn, cn.cursor() as cur:
        cur.execute(sql, params)
        return jsonify([limpiar(f) for f in cur.fetchall()])


@app.get("/productos/<int:pid>")
def detalle(pid):
    with conectar() as cn, cn.cursor() as cur:
        cur.execute(CONSULTA_BASE + " WHERE p.id = %s", (pid,))
        fila = cur.fetchone()
    if not fila:
        abort(404, "producto no encontrado")
    VISTAS.labels(fila["vendedor"]).inc()
    return jsonify(limpiar(fila))


@app.post("/productos")
def crear():
    d = request.get_json(silent=True) or {}
    faltan = [c for c in ("vendedor_id", "nombre", "precio") if not d.get(c)]
    if faltan:
        abort(400, f"faltan campos: {', '.join(faltan)}")
    with conectar() as cn, cn.cursor() as cur:
        cur.execute(
            "INSERT INTO productos (vendedor_id, nombre, descripcion, categoria, precio, existencia)"
            " VALUES (%s, %s, %s, %s, %s, %s)",
            (
                d["vendedor_id"],
                d["nombre"],
                d.get("descripcion", ""),
                d.get("categoria", "otros"),
                d["precio"],
                int(d.get("existencia", 1)),
            ),
        )
        cn.commit()
        nuevo = cur.lastrowid
    log.info("Producto creado", extra={"datos": {"producto_id": nuevo}})
    return jsonify(id=nuevo), 201
