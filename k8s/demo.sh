#!/usr/bin/env bash
# Для чистой учебной VM. Существующий kubectl-контекст не используется.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ "$(uname -sm)" == "Linux x86_64" ]] || {
    echo "Нужна отдельная Linux VM x86_64. На Mac используйте GitHub Actions." >&2
    exit 1
}
for tool in helm docker curl sha256sum jq sudo systemctl; do command -v "$tool" >/dev/null; done
docker info >/dev/null
work=$(mktemp -d)
export KUBECONFIG="$work/k3s.yaml"
kube() { /usr/local/bin/k3s kubectl --kubeconfig="$KUBECONFIG" "$@"; }
lab() { kube -n notes "$@"; }
cleanup() {
    if [[ $? != 0 && -s "$KUBECONFIG" ]]; then
        kube get pods -A -o wide || true
        lab get events --sort-by=.lastTimestamp | tail -40 || true
        if [[ -n "${job:-}" ]]; then lab logs "job/$job" --tail=80 || true; fi
    fi
    rm -rf "$work"
}
trap cleanup EXIT

download() {
    curl --fail --silent --show-error --location --retry 3 "$1" -o "$work/$2"
    echo "$3  $work/$2" | sha256sum --check -
}

if ! sudo test -e /etc/rancher/k3s/k3s.yaml; then
    download 'https://github.com/k3s-io/k3s/releases/download/v1.37.3%2Bk3s1/k3s' k3s \
        08ff1663d3e1aa392785c3d8928a33b296ccb6753037e00b490ce35a9810ec3c
    download 'https://raw.githubusercontent.com/k3s-io/k3s/v1.37.3%2Bk3s1/install.sh' install.sh \
        ed01f89fd977bf20ac1516bbebf8370bf3ddbaa55dac8aba610956a4c78cc00b
    sudo install -m 755 "$work/k3s" /usr/local/bin/k3s
    # Отдельные диапазоны для pod и сервисов. CoreDNS не должен обращаться
    # к loopback-резолверу Ubuntu из собственного сетевого пространства.
    dns=()
    if [[ -s /run/systemd/resolve/resolv.conf ]]; then
        dns+=(--resolv-conf=/run/systemd/resolve/resolv.conf)
    fi
    sudo env INSTALL_K3S_SKIP_DOWNLOAD=true sh "$work/install.sh" server \
        --disable=traefik,servicelb,metrics-server --flannel-backend=host-gw \
        --cluster-cidr=10.242.0.0/16 --service-cidr=10.243.0.0/16 \
        --cluster-dns=10.243.0.10 "${dns[@]}"
    sudo touch /etc/rancher/k3s/notes-lab
elif ! sudo test -e /etc/rancher/k3s/notes-lab; then
    echo "Обнаружена чужая установка k3s. Выберите пустую учебную VM." >&2
    exit 1
fi

sudo install -o "$(id -u)" -g "$(id -g)" -m 600 /etc/rancher/k3s/k3s.yaml "$KUBECONFIG"
for attempt in {1..60}; do
    if kube get nodes -o name | grep -q '^node/'; then break; fi
    sleep 2
done
kube wait node --all --for=condition=Ready --timeout=180s
for deployment in coredns local-path-provisioner; do
    kube -n kube-system rollout status "deployment/$deployment" --timeout=180s
done

download 'https://raw.githubusercontent.com/cloudnative-pg/cloudnative-pg/v1.31.0/releases/cnpg-1.31.0.yaml' cnpg.yaml \
    8c21ba315125dc9b32f7c7e91dd25afd417b13865d5d4b1fd924b3387a404520
kube apply --server-side -f "$work/cnpg.yaml"
kube -n cnpg-system rollout status deployment/cnpg-controller-manager --timeout=240s

run="$(date +%s)-$RANDOM"
image="docker.io/library/notes-lab:$run"
docker build -t "$image" .
docker save "$image" | sudo /usr/local/bin/k3s ctr images import -
# local-path создаст отдельный том для копий при первом запуске задания.
# Поэтому готовность API и БД проверяем отдельно от PVC.
helm upgrade --install notes k8s/chart --namespace notes --create-namespace --set-string image="$image"
lab wait cluster.postgresql.cnpg.io/notes-db --for=condition=Ready --timeout=420s
lab wait cluster.postgresql.cnpg.io/notes-db --for=jsonpath='{.status.readyInstances}'=2 --timeout=180s
lab rollout status deployment/notes-api --timeout=240s
lab get pods -L cnpg.io/instanceRole

mapfile -t pods < <(lab get pods -l app=notes-api -o json | jq -r '
    .items[] | select(.metadata.deletionTimestamp==null and .status.containerStatuses[0].ready)
    | .metadata.name')
[[ ${#pods[@]} -ge 2 ]]
marker="test-$run"
lab exec "${pods[0]}" -- python -c '
import json, sys, urllib.request as http
r = http.Request("http://127.0.0.1:8080/notes",
                 json.dumps({"text": sys.argv[1]}).encode(),
                 {"Content-Type": "application/json"})
with http.urlopen(r, timeout=10) as response:
    assert response.status == 201 and json.load(response)["text"] == sys.argv[1]
' "$marker"
lab exec "${pods[1]}" -- python -c '
import json, sys, urllib.request as http
for host in ("127.0.0.1", "notes-api"):
    with http.urlopen(f"http://{host}:8080/notes", timeout=10) as response:
        assert any(row["text"] == sys.argv[1] for row in json.load(response))
' "$marker"
echo "Запись через ${pods[0]} прочитана через ${pods[1]} и Service."

job="verify-$run"
lab create job "$job" --from=cronjob/notes-backup --dry-run=client -o json |
    jq --arg value "$marker" '.spec.template.spec.containers[0].env += [{name:"EXPECTED_NOTE",value:$value}]' |
    lab create -f -
lab wait "job/$job" --for=condition=Complete --timeout=330s
lab logs "job/$job" | tee "$work/backup.log"
grep -q -E '^[0-9a-f]{64}  /backups/notes-.*\.dump$' "$work/backup.log"
{
    echo "## k3s и CloudNativePG"
    echo "Запись $marker создана через ${pods[0]}, прочитана через ${pods[1]} и через Service."
    echo
    echo '```text'
    kube get nodes
    helm list -n notes
    lab get clusters.postgresql.cnpg.io,pods,pvc,cronjobs,jobs -L cnpg.io/instanceRole
    cat "$work/backup.log"
    echo '```'
} | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
