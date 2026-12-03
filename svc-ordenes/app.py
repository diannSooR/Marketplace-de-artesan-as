"""svc-ordenes: pedidos de la tienda de artesanías.

Recibe el carrito del frontend, valida existencias, descuenta inventario y
guarda la orden con sus partidas en una sola transacción.

Métricas de negocio:
- artesanias_ventas_piezas_total{vendedor}: piezas vendidas por artesano
- artesanias_ventas_pesos_total{vendedor}: pesos vendidos por artesano
- artesanias_ordenes_total{resultado}: órdenes creadas / rechazadas
"""
import os

os.environ.setdefault("SERVICE_NAME", "svc-ordenes")

from flask import Flask, abort, jsonify, request  # noqa: E402
from prometheus_client import Counter  # noqa: E402

from comun.db import conectar, limpiar, registrar_manejador_bd  # noqa: E402
from comun.observabilidad import instrumentar  # noqa: E402

app = Flask(__name__)
log = instrumentar(app)
registrar_manejador_bd(app, log)

PIEZAS = Counter(
    "artesanias_ventas_piezas_total",
    "Piezas vendidas por artesano",
    ["vendedor"],
)
PESOS = Counter(
    "artesanias_ventas_pesos_total",
    "Pesos vendidos por artesano",
    ["vendedor"],
)
ORDENES = Counter(
    "artesanias_ordenes_total",
    "Órdenes procesadas por resultado",
    ["resultado"],
)
for _r in ("creada", "rechazada"):
    ORDENES.labels(_r)


@app.get("/ordenes")
def listar():
    with conectar() as cn, cn.cursor() as cur:
        cur.execute(
            "SELECT id, cliente, email, total, estado, fecha FROM ordenes ORDER BY id DESC LIMIT 50"
        )
        return jsonify([limpiar(f) for f in cur.fetchall()])


@app.get("/ordenes/<int:oid>")
def detalle(oid):
    with conectar() as cn, cn.cursor() as cur:
        cur.execute("SELECT id, cliente, email, total, estado, fecha FROM ordenes WHERE id = %s", (oid,))
        orden = cur.fetchone()
        if not orden:
            abort(404, "orden no encontrada")
        cur.execute(
            """SELECT oi.producto_id, p.nombre AS producto, v.nombre AS vendedor,
                      oi.cantidad, oi.precio_unitario
               FROM orden_items oi
               JOIN productos p ON p.id = oi.producto_id
               JOIN vendedores v ON v.id = oi.vendedor_id
               WHERE oi.orden_id = %s""",
            (oid,),
        )
        orden = limpiar(orden)
        orden["items"] = [limpiar(f) for f in cur.fetchall()]
    return jsonify(orden)


@app.post("/ordenes")
def crear():
    d = request.get_json(silent=True) or {}
    cliente = str(d.get("cliente", "")).strip()
    email = str(d.get("email", "")).strip()
    items = d.get("items") or []
    if not cliente or not email or not items:
        ORDENES.labels("rechazada").inc()
        abort(400, "se requieren cliente, email e items")

    vendidos = []  # (vendedor, cantidad, importe) para las métricas
    with conectar() as cn, cn.cursor() as cur:
        try:
            total = 0.0
            partidas = []
            for it in items:
                pid, cantidad = int(it.get("producto_id", 0)), int(it.get("cantidad", 0))
                if cantidad <= 0:
                    abort(400, "cantidad no válida")
                cur.execute(
                    """SELECT p.id, p.nombre, p.precio, p.existencia, p.vendedor_id, v.nombre AS vendedor
                       FROM productos p JOIN vendedores v ON v.id = p.vendedor_id
                       WHERE p.id = %s FOR UPDATE""",
                    (pid,),
                )
                prod = cur.fetchone()
                if not prod:
                    abort(404, f"producto {pid} no existe")
                if prod["existencia"] < cantidad:
                    abort(409, f"no hay suficientes piezas de '{prod['nombre']}'")
                precio = float(prod["precio"])
                total += precio * cantidad
                partidas.append((prod, cantidad, precio))

            cur.execute(
                "INSERT INTO ordenes (cliente, email, total, estado) VALUES (%s, %s, %s, 'pagada')",
                (cliente, email, round(total, 2)),
            )
            oid = cur.lastrowid
            for prod, cantidad, precio in partidas:
                cur.execute(
                    "UPDATE productos SET existencia = existencia - %s WHERE id = %s",
                    (cantidad, prod["id"]),
                )
                cur.execute(
                    "INSERT INTO orden_items (orden_id, producto_id, vendedor_id, cantidad, precio_unitario)"
                    " VALUES (%s, %s, %s, %s, %s)",
                    (oid, prod["id"], prod["vendedor_id"], cantidad, precio),
                )
                vendidos.append((prod["vendedor"], cantidad, precio * cantidad))
            cn.commit()
        except Exception:
            cn.rollback()
            ORDENES.labels("rechazada").inc()
            raise

    ORDENES.labels("creada").inc()
    for vendedor, cantidad, importe in vendidos:
        PIEZAS.labels(vendedor).inc(cantidad)
        PESOS.labels(vendedor).inc(importe)
    log.info(
        "Orden creada",
        extra={"datos": {"orden_id": oid, "total": round(total, 2), "piezas": sum(c for _, c, _ in vendidos)}},
    )
    return jsonify(id=oid, total=round(total, 2)), 201


@app.get("/simular-error")
def simular_error():
    """Para la demo de observabilidad: responde 500 y deja un log ERROR con trace_id."""
    raise RuntimeError("Error simulado para la demo de observabilidad")
