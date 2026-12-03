"""frontend: tienda web del marketplace de artesanías.

No toca la base de datos: todo lo pide a los backends por HTTP.
El carrito vive en la cookie de sesión (firmada con FLASK_SECRET_KEY),
así funciona igual con 2 o más réplicas.
"""
import os

os.environ.setdefault("SERVICE_NAME", "frontend")

import requests  # noqa: E402
from flask import Flask, flash, redirect, render_template, request, session, url_for  # noqa: E402
from prometheus_client import Counter  # noqa: E402

from comun.observabilidad import instrumentar  # noqa: E402

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY", "solo-para-desarrollo")
log = instrumentar(app)

PRODUCTOS_URL = os.getenv("PRODUCTOS_URL", "http://svc-productos:8080")
ORDENES_URL = os.getenv("ORDENES_URL", "http://svc-ordenes:8080")
VENDEDORES_URL = os.getenv("VENDEDORES_URL", "http://svc-vendedores:8080")
TIEMPO = float(os.getenv("BACKEND_TIMEOUT", "5"))

CARRITO = Counter(
    "artesanias_carrito_agregados_total",
    "Piezas agregadas al carrito, por artesano",
    ["vendedor"],
)
COMPRAS = Counter(
    "artesanias_compras_frontend_total",
    "Intentos de compra desde la tienda por resultado",
    ["resultado"],
)
for _r in ("ok", "error"):
    COMPRAS.labels(_r)


class BackendCaido(Exception):
    pass


def llamar(metodo, url, **kw):
    try:
        r = requests.request(metodo, url, timeout=TIEMPO, **kw)
    except requests.RequestException as e:
        log.error("No respondió el backend %s: %s", url, e)
        raise BackendCaido(url) from e
    if r.status_code >= 500:
        log.error("El backend %s respondió %s", url, r.status_code)
        raise BackendCaido(url)
    return r


@app.errorhandler(BackendCaido)
def _backend_caido(e):
    return render_template("error.html", servicio=str(e)), 503


@app.context_processor
def _globales():
    return {
        "tienda": os.getenv("TIENDA_NOMBRE", "Manos de México"),
        "banner": os.getenv("TIENDA_BANNER", ""),
        "version": os.getenv("APP_VERSION", "dev"),
        "en_carrito": sum(i["cantidad"] for i in session.get("carrito", [])),
    }


@app.get("/")
def catalogo():
    params = {}
    if request.args.get("vendedor_id"):
        params["vendedor_id"] = request.args["vendedor_id"]
    productos = llamar("GET", f"{PRODUCTOS_URL}/productos", params=params).json()
    return render_template("catalogo.html", productos=productos)


@app.post("/carrito/agregar")
def agregar():
    pid = int(request.form["producto_id"])
    prod = llamar("GET", f"{PRODUCTOS_URL}/productos/{pid}")
    if prod.status_code != 200:
        flash("Ese producto ya no existe.")
        return redirect(url_for("catalogo"))
    prod = prod.json()
    carrito = session.get("carrito", [])
    for item in carrito:
        if item["producto_id"] == pid:
            item["cantidad"] += 1
            break
    else:
        carrito.append(
            {"producto_id": pid, "nombre": prod["nombre"], "precio": prod["precio"],
             "vendedor": prod["vendedor"], "cantidad": 1}
        )
    session["carrito"] = carrito
    CARRITO.labels(prod["vendedor"]).inc()
    flash(f"Agregaste «{prod['nombre']}» al carrito.")
    return redirect(request.referrer or url_for("catalogo"))


@app.get("/carrito")
def ver_carrito():
    carrito = session.get("carrito", [])
    total = sum(i["precio"] * i["cantidad"] for i in carrito)
    return render_template("carrito.html", carrito=carrito, total=total)


@app.post("/carrito/vaciar")
def vaciar():
    session.pop("carrito", None)
    return redirect(url_for("ver_carrito"))


@app.post("/carrito/comprar")
def comprar():
    carrito = session.get("carrito", [])
    if not carrito:
        return redirect(url_for("catalogo"))
    datos = {
        "cliente": request.form.get("cliente", ""),
        "email": request.form.get("email", ""),
        "items": [{"producto_id": i["producto_id"], "cantidad": i["cantidad"]} for i in carrito],
    }
    try:
        r = llamar("POST", f"{ORDENES_URL}/ordenes", json=datos)
    except BackendCaido:
        COMPRAS.labels("error").inc()
        raise
    if r.status_code != 201:
        COMPRAS.labels("error").inc()
        flash(r.json().get("error", "No se pudo completar la compra."))
        return redirect(url_for("ver_carrito"))
    COMPRAS.labels("ok").inc()
    session.pop("carrito", None)
    return redirect(url_for("pedido", oid=r.json()["id"]))


@app.get("/pedido/<int:oid>")
def pedido(oid):
    r = llamar("GET", f"{ORDENES_URL}/ordenes/{oid}")
    if r.status_code != 200:
        flash("No encontramos ese pedido.")
        return redirect(url_for("catalogo"))
    return render_template("pedido.html", orden=r.json())


@app.get("/pedidos")
def pedidos():
    return render_template("pedidos.html", ordenes=llamar("GET", f"{ORDENES_URL}/ordenes").json())


@app.get("/artesanos")
def artesanos():
    return render_template("artesanos.html", vendedores=llamar("GET", f"{VENDEDORES_URL}/vendedores").json())


@app.route("/artesanos/alta", methods=["GET", "POST"])
def alta_artesano():
    if request.method == "GET":
        return render_template("alta.html", datos={})
    datos = {c: request.form.get(c, "") for c in ("nombre", "comunidad", "estado", "especialidad", "email")}
    r = llamar("POST", f"{VENDEDORES_URL}/vendedores", json=datos)
    if r.status_code != 201:
        flash(r.json().get("error", "No se pudo registrar."))
        return render_template("alta.html", datos=datos), r.status_code
    flash(f"¡Bienvenido, {datos['nombre']}! Ya formas parte del marketplace.")
    return redirect(url_for("artesanos"))
