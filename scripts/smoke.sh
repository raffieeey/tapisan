#!/usr/bin/env bash
# End-to-end smoke test: library, corpora, proxy, dashboard.
set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PY:-.venv/bin/python}"
[ -x "$PY" ] || PY=python3

echo "== tests =="
"$PY" -m pytest -q

echo "== seed corpus =="
"$PY" bench/run.py --min-f1 0.95

echo "== holdout corpus =="
"$PY" bench/run.py --corpus tests/corpus/holdout.jsonl --min-f1 0.95

echo "== library =="
"$PY" - <<'PY'
from tapisan import Pipeline, Policy
p = Pipeline(policy=Policy(countries=["MY"]))
text = "Encik Ahmad, NRIC 900101-14-5567, phone +60 12-345 6789."
r = p.redact(text)
assert "900101-14-5567" not in r.text
assert "[[MY_NRIC_" in r.text
assert p.restore(r.text) == text
print("redact + restore OK:", r.stats.spans, "spans")
PY

echo "== structured =="
"$PY" - <<'PY'
import io
from tapisan import Pipeline, Policy
from tapisan.structured import redact_csv
out, stats = redact_csv(io.StringIO("name,nric\nAhmad bin Ali,900101-14-5567\n"), pipeline=Pipeline(policy=Policy(countries=["MY"])))
assert "900101-14-5567" not in out
assert out.startswith("name,nric")
print("CSV redaction OK:", stats.spans, "spans")
PY

echo "== proxy =="
PORT="${TAPISAN_SMOKE_PORT:-8899}"
DB="$(mktemp -d)/tapisan.db"
"$PY" -m tapisan.cli serve --port "$PORT" --db "$DB" >/dev/null 2>&1 &
PID=$!
trap 'kill $PID 2>/dev/null || true' EXIT
for _ in $(seq 1 30); do
  curl -sf "http://127.0.0.1:${PORT}/healthz" >/dev/null && break
  sleep 0.2
done
curl -sf "http://127.0.0.1:${PORT}/healthz" >/dev/null
curl -sf "http://127.0.0.1:${PORT}/api/scan" \
  -H 'Content-Type: application/json' \
  -d '{"text":"NRIC 900101-14-5567"}' | "$PY" -c 'import json,sys; d=json.load(sys.stdin); assert d["count"]>=1; print("scan API OK:", d["count"], "finding(s)")'
curl -sf "http://127.0.0.1:${PORT}/api/stats?hours=24" >/dev/null
curl -sf "http://127.0.0.1:${PORT}/" >/dev/null
echo "proxy + dashboard OK on :${PORT}"

echo "== all smoke checks passed =="
