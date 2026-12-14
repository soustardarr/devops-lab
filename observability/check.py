"""Exercise the API, read the provisioned dashboard and correlate one POST end to end."""
import json
import math
import os
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

API = "http://127.0.0.1:8080"
GRAFANA = "http://127.0.0.1:3000"
LOKI = "http://127.0.0.1:3100"
PROM = "http://127.0.0.1:9090"
JAEGER = "http://127.0.0.1:16686"
OUT = Path("evidence/observability")


def fetch(url, **params):
    if params:
        url += "?" + urlencode(params)
    with urlopen(url, timeout=5) as response:
        return response.read()


def read(url, **params):
    return json.loads(fetch(url, **params))


def wait_for(description, check, timeout=90):
    deadline = time.monotonic() + timeout
    while True:
        try:
            result = check()
            if result:
                print("OK", description, flush=True)
                return result
            detail = "нет ожидаемых данных"
        except (OSError, ValueError, KeyError, IndexError) as exc:
            detail = str(exc)
        if time.monotonic() >= deadline:
            raise RuntimeError(f"{description}: {detail}")
        time.sleep(2)


def traffic():
    for step in range(12):
        if step % 4 == 0:
            # Inject W3C context so this run can never pass by matching a previous run.
            trace_id = secrets.token_hex(16)
            content = f"Demo {trace_id[:8]}"
            request = Request(API + "/notes", json.dumps({"text": content}).encode(), {
                "Content-Type": "application/json",
                "traceparent": f"00-{trace_id}-{secrets.token_hex(8)}-01",
            })
            with urlopen(request, timeout=5) as response:
                if response.status != 201 or response.headers.get("X-Trace-Id") != trace_id:
                    raise RuntimeError("POST /notes: ожидались 201 и исходный X-Trace-Id")
                note = json.load(response)
                if note["text"] != content:
                    raise RuntimeError("Содержимое созданной заметки изменилось")
        for _ in range(1 + step % 3):
            if note not in read(API + "/notes"):
                raise RuntimeError("Приложение не вернуло созданную заметку")
        time.sleep(1.5)
    return trace_id


def metrics(dashboard):
    values = {}
    for panel in dashboard["panels"]:
        if panel["type"] != "stat":
            continue
        expression = panel["targets"][0]["expr"]
        result = read(PROM + "/api/v1/query", query=expression)["data"]["result"]
        if not result:
            return None
        value = float(result[0]["value"][1])
        if not math.isfinite(value) or value < {1: 27, 4: 3}.get(panel["id"], 0):
            return None
        values[panel["title"]] = value
    return values if len(values) == 4 else None


def main():
    for endpoint in [API + "/readyz", PROM + "/-/ready", LOKI + "/ready",
                     JAEGER + "/api/services", GRAFANA + "/api/health"]:
        wait_for(endpoint, lambda: fetch(endpoint))
    dashboard = wait_for("Grafana: Notes API", lambda: read(
        GRAFANA + "/api/dashboards/uid/notes-overview")["dashboard"])
    trace_id = traffic()
    values = wait_for("Prometheus: четыре показателя дашборда", lambda: metrics(dashboard))

    # Loki maps OTLP resource.service.name to service_name and keeps trace_id as metadata.
    query = '{service_name="notes-api"} |= "/notes" | trace_id="' + trace_id + '"'
    logs = wait_for("Loki: запись с тем же trace_id", lambda: read(
        LOKI + "/loki/api/v1/query_range", query=query, since="5m", limit=3
    )["data"]["result"])
    trace = wait_for("Jaeger: трасса POST", lambda: read(
        JAEGER + "/api/traces/" + trace_id)["data"][0])
    if (trace["traceID"].zfill(32) != trace_id or
            not any(span["operationName"] == "POST /notes" and
                    trace["processes"][span["processID"]]["serviceName"] == "notes-api"
                    for span in trace["spans"])):
        raise RuntimeError("Jaeger не вернул ожидаемый trace_id сервиса notes-api")
    records = [json.loads(line[1]) for stream in logs for line in stream["values"]]
    if not any(record["trace_id"] == trace_id and record["method"] == "POST" and
               record["route"] == "/notes" and record["status"] == 201 for record in records):
        raise RuntimeError("Loki не вернул запись с нужным trace_id и статусом POST /notes")

    OUT.mkdir(parents=True, exist_ok=True)
    for name, data in [("metrics", values), ("logs", logs), ("trace", trace)]:
        (OUT / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2))
    (OUT / "trace-id.txt").write_text(trace_id + "\n")
    summary = [
        "### Наблюдаемость Notes API", "",
        "Созданы три заметки. Все 24 запроса GET вернули ожидаемые данные.", "",
        "| Показатель Grafana | Значение из Prometheus |", "|---|---:|",
        *(f"| {name} | {value:.3g} |" for name, value in values.items()),
        "", "Время ответа p95 дано в миллисекундах.", "",
        f"POST /notes, запись Loki и трасса Jaeger имеют общий идентификатор `{trace_id}`.",
        f"Число интервалов (spans) в трассе — {len(trace['spans'])}.", "",
        f"Запрос LogQL для проверки `{query}`", "",
    ]
    text = "\n".join(summary)
    print(text)
    print(f"{JAEGER}/trace/{trace_id}")
    (OUT / "summary.md").write_text(text)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as out:
            out.write(text)


if __name__ == "__main__":
    main()
