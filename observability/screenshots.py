"""Optional CI evidence from Chrome and ChromeDriver on the Ubuntu runner."""
import base64
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from urllib.request import Request, urlopen

from check import GRAFANA, JAEGER, OUT, wait_for


def driver(path, payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    request = Request("http://127.0.0.1:9515" + path, data, {"Content-Type": "application/json"})
    with urlopen(request, timeout=30) as response:
        return json.load(response)["value"]


def capture(session, name, url, marker):
    driver(session + "/url", {"url": url})

    def loaded():
        element = driver(session + "/element", {"using": "css selector", "value": "body"})
        body = driver(session + "/element/" + next(iter(element.values())) + "/text")
        return marker in body

    wait_for(name, loaded, timeout=30)
    time.sleep(3)  # allow asynchronous chart rendering after the first visible data
    (OUT / f"{name}.png").write_bytes(base64.b64decode(driver(session + "/screenshot")))


def main():
    binary = shutil.which("chromedriver") or str(Path(os.getenv("CHROMEWEBDRIVER", "")) / "chromedriver")
    process = subprocess.Popen([binary, "--port=9515"])
    try:
        wait_for("ChromeDriver", lambda: driver("/status").get("ready"), timeout=10)
        caps = {"browserName": "chrome", "goog:chromeOptions": {
            "args": ["--headless", "--window-size=1600,1250", "--disable-dev-shm-usage"]
        }}
        result = driver("/session", {"capabilities": {"alwaysMatch": caps}})
        session = "/session/" + result["sessionId"]
        trace_id = (OUT / "trace-id.txt").read_text().strip()
        capture(session, "grafana", GRAFANA + "/d/notes-overview/notes-api?from=now-1m&to=now&kiosk", "Запросы к /notes")
        capture(session, "jaeger", JAEGER + "/trace/" + trace_id, "notes-api")
    finally:
        process.terminate()
        process.wait(timeout=10)


if __name__ == "__main__":
    main()
