#!/usr/bin/env bash
#
# Re-run llm_experiments/main.py once for every active preset defined in
# main.py's PRESETS dict, then print the cross-language comparison once at the
# end (after all result files exist).
#
# Presets are enumerated straight from main.py (LIST_PRESETS=1) so this stays in
# sync automatically -- no hardcoded list to drift. Each preset is selected via
# the ACTIVE_PRESET env var; results are cached (IS_USING_CACHE=True in main.py),
# so already-computed tasks are cheap re-runs.
#
# Usage:
#     bash run_all_presets.sh                              # run every preset
#     bash run_all_presets.sh SHOW_CONTENT=0               # collapse per-task output
#     PYTHON=python bash run_all_presets.sh                # different interpreter
#     bash run_all_presets.sh OPENROUTER_API_KEY=sk-...    # forward an env var
#
# Any KEY=VALUE args are forwarded (via `env`) to every main.py invocation. Of
# the five env vars main.py reads -- ACTIVE_PRESET, RUN_PRESET, RUN_COMPARISON,
# LIST_PRESETS, SHOW_CONTENT -- the first three are loop-control flags set by
# this script and always take precedence, so passing those has no effect;
# forwarding is useful for SHOW_CONTENT=0 (collapse each task's full model output
# to a one-line summary -- recommended for these big runs) and other vars (e.g.
# pipeline.py's OPENROUTER_API_KEY).
#
# To run main.py a single time instead, use run_once.sh (in this directory).
set -euo pipefail

# Run from this script's directory (alongside main.py).
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Mirror this run's stderr to a log file alongside the script, truncated fresh on
# every re-run (so the log always holds just the latest run, not an ever-growing
# history -- "flushed" each time you start the script). Everything is still echoed
# to the terminal in full; only the *file* copy is compacted: if the run's stderr
# exceeds STDERR_MAX characters, the log keeps just a head+tail excerpt with a
# "[N chars collapsed]" marker in the middle, so a noisy run doesn't bury the log.
# Override the path / threshold with STDERR_LOG=... / STDERR_MAX=... .
STDERR_LOG="${STDERR_LOG:-run_all_presets.stderr.log}"
STDERR_MAX="${STDERR_MAX:-300}"
exec 2> >(awk -v max="$STDERR_MAX" -v outfile="$STDERR_LOG" '
    # Buffer the whole stream, echoing each line to the terminal (stderr) live.
    { buf = buf $0 ORS; print $0 > "/dev/stderr"; fflush("/dev/stderr") }
    # At EOF, write the file copy: verbatim when short, head+tail excerpt when the
    # content is longer than max characters.
    END {
        n = length(buf)
        if (n > max) {
            half = int(max / 2)
            printf "%s\n...[%d of %d stderr chars collapsed; see terminal for full output]...\n%s", \
                   substr(buf, 1, half), n - 2 * half, n, substr(buf, n - half + 1) > outfile
        } else {
            printf "%s", buf > outfile
        }
    }
')

# Default to this project's virtualenv interpreter; override with PYTHON=... .
PYTHON="${PYTHON:-../.venv/Scripts/python.exe}"

# Passthrough env flags (KEY=VALUE) applied to every main.py run.
overrides=("$@")

# Enumerate active presets from main.py itself. `tr -d '\r'` strips the CR that
# Windows Python's print appends (\r\n), which would otherwise ride along on each
# preset name and break the PRESETS[...] lookup.
mapfile -t PRESETS < <(LIST_PRESETS=1 "$PYTHON" main.py | tr -d '\r')

if [[ ${#PRESETS[@]} -eq 0 ]]; then
    echo "No presets found in main.py -- aborting." >&2
    exit 1
fi

echo "Found ${#PRESETS[@]} presets: ${PRESETS[*]}"
echo

# Run each preset, suppressing the comparison until every result file exists.
# Script-owned flags come last so they win over any user passthrough.
for preset in "${PRESETS[@]}"; do
    echo "==================================================================="
    echo ">>> Running preset: $preset"
    echo "==================================================================="
    env "${overrides[@]}" ACTIVE_PRESET="$preset" RUN_COMPARISON=0 "$PYTHON" main.py
    echo
done

# Final pass: skip the pipeline, just print the cross-language comparison.
echo "==================================================================="
echo ">>> All presets done -- printing cross-language comparison"
echo "==================================================================="
env "${overrides[@]}" RUN_PRESET=0 RUN_COMPARISON=1 "$PYTHON" main.py
