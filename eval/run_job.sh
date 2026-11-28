#!/bin/sh
# Entry point of the rahbar-eval image (k8s/eval-job.yaml and friends).
#
#   MODE=suite-gate  run the three-level suite against $API_URL, write the result to
#                    $RESULTS_DIR, then apply the release gate against $BASELINE_FILE with
#                    the thresholds mounted from the ConfigMap; exit 1 when the gate fails
#   MODE=suite       the suite only
#   MODE=gate        the gate only, on the newest $LABEL result or on the result file
#                    named by $CANDIDATE (a ConfigMap edit shows up here without
#                    rebuilding the image or rerunning the suite)
#   MODE=baseline    copy the newest $LABEL result to $BASELINE_FILE
#   MODE=coverage    live-query coverage, threshold from the baseline's module level
set -u
MODE=${MODE:-suite-gate}
API=${API_URL:-http://api:8000}
LABEL=${LABEL:-live}
RESULTS=${RESULTS_DIR:-/results}
BASELINE=${BASELINE_FILE:-$RESULTS/baseline.json}
THRESHOLDS=${THRESHOLDS:-/config/gate.yaml}
SUITE_ARGS=${SUITE_ARGS:-}
COVERAGE_ARGS=${COVERAGE_ARGS:-}
CANDIDATE=${CANDIDATE:-latest:$LABEL}

gate() {
  python gate.py --baseline "$BASELINE" --candidate "$CANDIDATE" \
    --results-dir "$RESULTS" --thresholds "$THRESHOLDS" --out "$RESULTS/gates"
}

echo "rahbar-eval: MODE=$MODE API=$API LABEL=$LABEL RESULTS=$RESULTS"
case "$MODE" in
  suite)
    # shellcheck disable=SC2086
    exec python suite.py --api "$API" --label "$LABEL" --out "$RESULTS" $SUITE_ARGS
    ;;
  suite-gate)
    # shellcheck disable=SC2086
    python suite.py --api "$API" --label "$LABEL" --out "$RESULTS" $SUITE_ARGS || exit $?
    if [ -f "$BASELINE" ]; then
      gate
    else
      echo "no baseline at $BASELINE: gate skipped (run once with MODE=baseline)"
    fi
    ;;
  gate)
    gate
    ;;
  baseline)
    newest=$(ls -1 "$RESULTS"/*-"$LABEL".json 2>/dev/null | sort | tail -n 1)
    [ -n "$newest" ] || { echo "no *-$LABEL.json in $RESULTS"; exit 1; }
    cp "$newest" "$BASELINE" && echo "baseline <- $newest"
    ;;
  coverage)
    # shellcheck disable=SC2086
    exec python query_coverage.py --api "$API" --threshold-from "$BASELINE" \
      --out "$RESULTS" $COVERAGE_ARGS
    ;;
  *)
    echo "unknown MODE=$MODE"; exit 2
    ;;
esac
