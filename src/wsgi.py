"""WSGI entrypoint: low-cardinality metrics and correlated logs and traces."""
import json
import os
import time
from http import HTTPStatus

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.logs import SeverityNumber
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

from .api import ROUTES, handle

service = os.getenv("OTEL_SERVICE_NAME", "notes-api")
resource = Resource.create({"service.name": service})
spans = TracerProvider(resource=resource)
logs = LoggerProvider(resource=resource)
if endpoint := os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
    spans.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint), schedule_delay_millis=1000))
if endpoint := os.getenv("OTEL_EXPORTER_OTLP_LOGS_ENDPOINT"):
    logs.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter(endpoint=endpoint), schedule_delay_millis=1000))
tracer = spans.get_tracer(service)
logger = logs.get_logger(service)
propagator = TraceContextTextMapPropagator()

requests = Counter("http_requests_total", "Requests by method, route and status", ["method", "route", "status"])
duration = Histogram("http_request_duration_seconds", "HTTP processing time", ["method", "route"])
in_flight = Gauge("http_requests_in_progress", "Requests currently being handled")
created = Counter("notes_created_total", "Notes committed to the database")


def app(env, start_response):
    path = env["PATH_INFO"]
    method = env["REQUEST_METHOD"]
    if path == "/metrics" and method == "GET":
        start_response("200 OK", [("Content-Type", CONTENT_TYPE_LATEST)])
        return [generate_latest()]

    route = path if path in ROUTES else "/unknown"
    verb = method if method in {"GET", "POST", "DELETE", "PUT", "HEAD", "OPTIONS"} else "OTHER"
    context = propagator.extract({"traceparent": env["HTTP_TRACEPARENT"]} if env.get("HTTP_TRACEPARENT") else {})
    attrs = {"http.request.method": verb, "http.route": route}
    with in_flight.track_inprogress(), tracer.start_as_current_span(
        f"{verb} {route}", context=context, kind=trace.SpanKind.SERVER, attributes=attrs
    ) as span:
        start = time.perf_counter()
        trace_id = format(span.get_span_context().trace_id, "032x")
        try:
            if route == "/notes" and verb in {"GET", "POST"}:
                operation = "notes.create" if verb == "POST" else "notes.list"
                with tracer.start_as_current_span(operation):
                    status, data = handle(method, path, env)
            else:
                status, data = handle(method, path, env)
        except Exception as exc:
            # Never include SQL strings, note contents or connection strings in telemetry.
            span.set_attribute("error.type", type(exc).__name__)
            status, data = 500, {"error": "Internal server error"}

        elapsed = time.perf_counter() - start
        duration.labels(verb, route).observe(elapsed)
        requests.labels(verb, route, str(status)).inc()
        if status == 201:
            created.inc()
        if status >= 500:
            span.set_status(trace.StatusCode.ERROR)
        span.set_attribute("http.response.status_code", status)
        level = SeverityNumber.ERROR if status >= 500 else SeverityNumber.INFO
        line = json.dumps({
            "level": level.name, "method": verb, "route": route, "status": status,
            "duration_ms": round(elapsed * 1000, 3), "trace_id": trace_id
        })
        print(line, flush=True)
        logger.emit(timestamp=time.time_ns(), body=line, severity_number=level, severity_text=level.name,
                    attributes={**attrs, "http.response.status_code": status})
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        headers = [("Content-Type", "application/json; charset=utf-8"), ("X-Trace-Id", trace_id),
                   ("Content-Length", str(len(payload))), ("Cache-Control", "no-store")]
        if status == 405:
            headers.append(("Allow", "GET, POST" if route == "/notes" else "GET"))
        start_response(f"{status} {HTTPStatus(status).phrase}", headers)
        return [payload]
