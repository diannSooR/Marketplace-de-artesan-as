# equipo6-app · Marketplace de artesanías

Código de los 4 microservicios (Python 3.12 + Flask + Gunicorn).

| Servicio | Qué hace | Métrica de negocio |
|---|---|---|
| frontend | Tienda web: catálogo → carrito → pedido, alta de artesanos | `artesanias_carrito_agregados_total{vendedor}` |
| svc-productos | Catálogo de piezas | `artesanias_vistas_producto_total{vendedor}` |
| svc-ordenes | Pedidos (descuenta existencias) | `artesanias_ventas_piezas_total{vendedor}`, `artesanias_ventas_pesos_total{vendedor}` |
| svc-vendedores | Alta de artesanos (distintivo) | `artesanias_vendedor_ventas_24h{vendedor}` (alerta: vendedor sin ventas en 24 h) |

Todos exponen `/health` (liveness y readiness) y `/metrics` (Prometheus) en el puerto 8080,
con `http_requests_total` por código HTTP y el histograma `http_request_duration_seconds`.

Las imágenes se construyen desde la raíz del repo:

    podman build -f svc-productos/Containerfile -t docker.io/marilesb/artesanias-svc-productos:<sha> .

Pruebas de un servicio:

    cd svc-productos && pip install -r requirements.txt pytest && PYTHONPATH=..:. pytest tests
