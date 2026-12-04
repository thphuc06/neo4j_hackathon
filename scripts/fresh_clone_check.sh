#!/usr/bin/env bash
set -euo pipefail
source_repo=${1:-https://github.com/thphuc06/neo4j_hackathon}
python=${2:-python3}
temp_root=$(cd "${TMPDIR:-/tmp}" && pwd -P)
tmp=$(mktemp -d "$temp_root/shipset-fresh-XXXXXXXX")
mkdir "$tmp/scratch"
export TMPDIR="$tmp/scratch" TMP="$tmp/scratch" TEMP="$tmp/scratch"
server_pid=
cleanup() {
  if [[ -n $server_pid ]]; then kill "$server_pid" 2>/dev/null || true; wait "$server_pid" 2>/dev/null || true; fi
  cd "$temp_root"
  case "$tmp" in
    "$temp_root"/shipset-fresh-*) ;;
    *) echo "Unsafe cleanup path: $tmp" >&2; return 1 ;;
  esac
  [[ $(dirname "$tmp") == "$temp_root" && ! -L $tmp ]] || { echo "Unsafe cleanup path: $tmp" >&2; return 1; }
  rm -rf -- "$tmp"
}
trap cleanup EXIT
printf '==> clone\n'
git clone --quiet -- "$source_repo" "$tmp/repo"
cd "$tmp/repo"
git log -1 --format='%H %s'
"$python" -m venv .venv
py=.venv/bin/python
if [[ ! -x $py ]]; then py=.venv/Scripts/python.exe; fi
"$py" -m pip install -r requirements.txt
printf '==> query committed store before build\n'
relate -d data/store --read-only --json -c 'MATCH (s:Shipment) RETURN count(s) AS n' | "$py" -c 'import json,sys; assert json.load(sys.stdin)["data"] == [{"n": 6}]'
printf '==> serve committed store before build\n'
port=$("$py" -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')
"$py" -m shipset serve --no-browser --port "$port" >"$tmp/server.out" 2>"$tmp/server.err" &
server_pid=$!
"$py" - "$port" <<'PY'
import json, sys, time, urllib.request
base = 'http://127.0.0.1:' + sys.argv[1]
for _ in range(100):
    try:
        with urllib.request.urlopen(base + '/api/health', timeout=1) as r:
            health = json.load(r)
            assert r.status == 200 and health["status"] == "ok" and health["engine_version"] == "1.5.0"
        break
    except OSError:
        time.sleep(.2)
else:
    raise RuntimeError('Server did not become ready')
with urllib.request.urlopen(base + '/') as r:
    assert r.status == 200 and b'<html' in r.read().lower()
with urllib.request.urlopen(base + '/api/shipments') as r:
    assert len(json.load(r)) == 6
PY
kill "$server_pid"; wait "$server_pid" || true; server_pid=
"$py" -m pip install -r requirements-dev.txt
"$py" -m shipset build
cp data/store/graph.json "$tmp/graph.json"
"$py" -m shipset build
cmp "$tmp/graph.json" data/store/graph.json
set +e
"$py" -m shipset check --json >"$tmp/findings.json"
code=$?
set -e
[[ $code == 1 ]] || { echo "Expected check exit 1, got $code" >&2; exit 1; }
"$py" -c 'import json,sys; assert len(json.load(open(sys.argv[1]))) == 4' "$tmp/findings.json"
"$py" -m shipset evaluate
"$py" -m pytest -q
"$py" -m ruff check .
[[ -z $(git status --porcelain) ]] || { git status --short; exit 1; }
echo 'Fresh clone check passed.'
