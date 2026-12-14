import os
import re
import subprocess
import sys
import tempfile
import threading
import json
from pathlib import Path
from textwrap import dedent
from wsgiref.simple_server import make_server

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
defaults = dict(PATH=os.environ["PATH"], GITHUB_REPOSITORY="owner/notes",
                GITHUB_REF="refs/heads/main", GITHUB_SHA="abc", GITHUB_RUN_ID="99",
                GITHUB_RUN_ATTEMPT="1", GITHUB_EVENT_NAME="push", PRIVATE_REPO="true",
                SELF_HOSTED="false", LATEST="abc", PIPELINE="ci",
                RESULTS='{"workflow_runs":[{"head_sha":"abc","conclusion":"success"}]}')


def check(script, name, allowed, **env):
    outcome = subprocess.run(["bash", "-c", script], cwd=root,
                             env={**defaults, **env}, capture_output=True, text=True)
    if outcome.returncode != (0 if allowed else 1):
        raise RuntimeError(f"{name}: {outcome.stdout} {outcome.stderr}")
    print(f"OK  {name}")


def test_gate():
    workflow = (root / ".github/workflows/dokku.yml").read_text()
    snippet = re.search(r"^        run: \|\n((?:          .*\n)+)", workflow, re.M)
    if not snippet:
        raise RuntimeError("Не найден шаг проверки в dokku.yml")
    gate = """
    gh() {
      case "$2" in
        */git/ref/heads/main) echo "$LATEST" ;;
        */actions/runs/99) echo ".github/workflows/$PIPELINE.yml" ;;
        */actions/workflows/ci.yml/runs*) echo "$RESULTS" ;;
        *) exit 2 ;;
      esac
    }
    """ + dedent(snippet.group(1))
    manual = dict(GITHUB_EVENT_NAME="workflow_dispatch", PIPELINE="dokku")
    check(gate, "main, временная ВМ", True)
    check(gate, "main, постоянная ВМ", True, SELF_HOSTED="true")
    check(gate, "Ручной запуск после CI", True, **manual)
    check(gate, "Отказ для публичного репозитория и личной ВМ", False,
          SELF_HOSTED="true", PRIVATE_REPO="false")
    check(gate, "Отказ для устаревшего SHA", False, LATEST="def")
    check(gate, "Отказ для pull request", False, GITHUB_EVENT_NAME="pull_request")
    check(gate, "Отказ для другой ветки", False, GITHUB_REF="refs/heads/dev")
    check(gate, "Отказ для другого workflow", False, PIPELINE="unknown")
    check(gate, "Отказ без успешного CI", False, **manual, RESULTS='{"workflow_runs":[]}')
    check(gate, "Отказ при успешном CI другого коммита", False, **manual,
          RESULTS=defaults["RESULTS"].replace("abc", "def"))


def test_http(tmp):
    os.environ.update(SQLITE_PATH=str(tmp / "notes.db"), DATABASE_URL="")
    from src.api import handle
    visits = []

    def app(env, start_response):
        assert env["HTTP_HOST"] == "notes.lab.test"
        method, path = env["REQUEST_METHOD"], env["PATH_INFO"]
        code, result = handle(method, path, env)
        visits.append((method, path, code))
        start_response(f"{code} Test", [("Content-Type", "application/json")])
        return [json.dumps(result).encode()]

    deploy = """
    git() {
      case "$*" in
        "rev-parse HEAD") echo "$GITHUB_SHA" ;;
        "push dokku@127.0.0.1:notes HEAD:refs/heads/main") [[ "$GIT_SSH_COMMAND" == *StrictHostKeyChecking=yes* ]] ;;
        *) exit 2 ;;
      esac
    }
    ssh() {
      [[ "$*" == *"dokku@127.0.0.1 config:get notes GIT_REV" ]] || exit 2
      echo "$DEPLOYED"
    }
    """ + (root / "dokku/deploy.sh").read_text()
    (tmp / ".ssh").mkdir()
    for name in ("dokku_ed25519", "dokku_known_hosts"):
        (tmp / ".ssh" / name).touch()
    key = tmp / ".ssh" / "dokku_ed25519"
    key.chmod(0o644)
    summary = tmp / "summary.md"
    env = dict(HOME=str(tmp), TMPDIR=str(tmp), VM_TYPE="github-hosted",
               GITHUB_STEP_SUMMARY=str(summary))
    with make_server("127.0.0.1", 18080, app) as httpd:
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            check(deploy, "Отказ до HTTP при несовпадении GIT_REV", False, DEPLOYED="def", **env)
            assert not visits
            assert key.stat().st_mode & 0o777 == 0o600
            check(deploy, "Запись и чтение по HTTP", True, DEPLOYED="abc", **env)
            assert visits == [("GET", "/healthz", 200), ("GET", "/readyz", 200),
                              ("POST", "/notes", 201), ("GET", "/notes", 200)]
            assert "id = 1" in summary.read_text()
        finally:
            httpd.shutdown()
            thread.join()
    print("Ответы Git, SSH и GitHub заменены тестовыми. HTTP и SQLite настоящие.")


if __name__ == "__main__":
    test_gate()
    with tempfile.TemporaryDirectory() as work:
        test_http(Path(work))
