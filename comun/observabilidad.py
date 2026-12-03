"""Observabilidad común para todos los microservicios.

- Logs en JSON a stdout (nivel, servicio, trace_id, span_id).
- Métricas Prometheus: peticiones por código HTTP y latencia (histograma).
- Trazas con OpenTelemetry (Flask, requests y PyMySQL) exportadas por OTLP/HTTP
  solo si existe OTEL_EXPORTER_OTLP_ENDPOINT. Cambiar de Tempo a Jaeger
  es solo cambiar ese endpoint.
- Endpoints /health y /metrics.
"""
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone

from flask import Response, g, jsonify, request
from opentelemetry import trace
from opentelemetry.instrumentation.flask import FlaskInstrumentor
from opentelemetry.instrumentation.requests import RequestsInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from werkzeug.exceptions import HTTPException

SERVICIO = os.getenv("SERVICE_NAME", "desconocido")
VERSION = os.getenv("APP_VERSION", "dev")

PETICIONES = Counter(
    "http_requests_total",
    "Peticiones HTTP atendidas",
    ["service", "method", "endpoint", "status"],
)
LATENCIA = Histogram(
    "http_request_duration_seconds",
    "Latencia de las peticiones HTTP",
    ["service", "method", "endpoint"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
)

_SIN_REGISTRO = {"/health", "/metrics"}


class FormatoJSON(logging.Formatter):
    def format(self, record):
        ctx = trace.get_current_span().get_span_context()
        datos = {
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": SERVICIO,
            "version": VERSION,
            "logger": record.name,
            "message": record.getMessage(),
            "trace_id": format(ctx.trace_id, "032x") if ctx.trace_id else None,
            "span_id": format(ctx.span_id, "016x") if ctx.span_id else None,
        }
        extra = getattr(record, "datos", None)
        if isinstance(extra, dict):
            datos.update(extra)
        if record.exc_info:
            datos["exception"] = self.formatException(record.exc_info)
        return json.dumps(datos, ensure_ascii=False, default=str)


def configurar_logs():
    manejador = logging.StreamHandler(sys.stdout)
    manejador.setFormatter(FormatoJSON())
    raiz = logging.getLogger()
    raiz.handlers = [manejador]
    raiz.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())
    # Los logs de acceso los escribimos nosotros en JSON.
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    for nombre in ("gunicorn.error", "gunicorn.access"):
        logging.getLogger(nombre).handlers = [manejador]


def configurar_trazas(app):
    proveedor = TracerProvider(
        resource=Resource.create(
            {
                "service.name": SERVICIO,
                "service.namespace": "tienda",
                "service.version": VERSION,
            }
        )
    )
    if os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
        # El exportador lee el endpoint de la variable de entorno y agrega /v1/traces.
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        proveedor.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(proveedor)

    FlaskInstrumentor().instrument_app(app, excluded_urls="health,metrics")
    RequestsInstrumentor().instrument()
    try:
        from opentelemetry.instrumentation.pymysql import PyMySQLInstrumentor

        PyMySQLInstrumentor().instrument()
    except ImportError:
        pass  # el frontend no usa base de datos


def instrumentar(app):
    """Activa logs, métricas, trazas, /health y /metrics en una app Flask."""
    configurar_logs()
    configurar_trazas(app)
    log = logging.getLogger(SERVICIO)

    @app.before_request
    def _inicio():
        g.inicio = time.perf_counter()

    @app.after_request
    def _fin(respuesta):
        ruta = request.url_rule.rule if request.url_rule else "sin_ruta"
        if ruta == "/metrics":
            return respuesta
        duracion = time.perf_counter() - getattr(g, "inicio", time.perf_counter())
        PETICIONES.labels(SERVICIO, request.method, ruta, str(respuesta.status_code)).inc()
        LATENCIA.labels(SERVICIO, request.method, ruta).observe(duracion)
        if ruta not in _SIN_REGISTRO:
            nivel = logging.ERROR if respuesta.status_code >= 500 else (
                logging.WARNING if respuesta.status_code >= 400 else logging.INFO
            )
            log.log(
                nivel,
                f"{request.method} {request.path} {respuesta.status_code}",
                extra={
                    "datos": {
                        "method": request.method,
                        "path": request.path,
                        "status": respuesta.status_code,
                        "duration_ms": round(duracion * 1000, 2),
                    }
                },
            )
        return respuesta

    @app.errorhandler(Exception)
    def _error(e):
        if isinstance(e, HTTPException):
            return jsonify(error=e.description), e.code
        log.exception("Error no controlado: %s", e)
        return jsonify(error="error interno"), 500

    @app.get("/health")
    def health():
        return jsonify(status="ok", service=SERVICIO, version=VERSION)

    @app.get("/metrics")
    def metrics():
        return Response(generate_latest(), mimetype=CONTENT_TYPE_LATEST)

    return log
