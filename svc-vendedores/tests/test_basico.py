"""Pruebas mínimas que corre el pipeline antes de construir la imagen."""
import app as servicio


def cliente():
    servicio.app.config["TESTING"] = True
    return servicio.app.test_client()


def test_health_responde_ok():
    r = cliente().get("/health")
    assert r.status_code == 200
    assert r.get_json()["status"] == "ok"


def test_metrics_formato_prometheus():
    c = cliente()
    c.get("/health")
    r = c.get("/metrics")
    assert r.status_code == 200
    assert b"http_requests_total" in r.data
    assert b"http_request_duration_seconds_bucket" in r.data
