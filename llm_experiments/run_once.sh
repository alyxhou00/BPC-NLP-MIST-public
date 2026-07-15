#!/usr/bin/env bash
#
# Run llm_experiments/main.py exactly once.
#
# Positional arg (optional): the preset to run, e.g. gpt4o_english. Any argument
# containing '=' is instead passed through as an env var for this run. main.py
# reads five: ACTIVE_PRESET, RUN_PRESET, RUN_COMPARISON, LIST_PRESETS, SHOW_CONTENT
# (and pipeline.py reads OPENROUTER_API_KEY, which can be passed the same way).
#
# SHOW_CONTENT=0 collapses each task's full model output to a one-line summary
# (handy for big runs); default prints it in full.
#
# Examples:
#     bash run_once.sh                                  # main.py's default preset
#     bash run_once.sh gpt4o_english                    # pick a preset
#     bash run_once.sh gpt4o_english SHOW_CONTENT=0     # preset, collapse content
#     bash run_once.sh gpt4o_english RUN_COMPARISON=0   # preset + extra flag
#     bash run_once.sh ACTIVE_PRESET=gemini_english     # flag form of the preset
#
# Results are cached (IS_USING_CACHE=True in main.py), so already-computed tasks
# are cheap re-runs.
set -euo pipefail

# Run from this script's directory (alongside main.py).
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Default to this project's virtualenv interpreter; override with PYTHON=... .
PYTHON="${PYTHON:-../.venv/Scripts/python.exe}"

# A bare word becomes the preset; anything with '=' is a passthrough env flag.
overrides=()
for arg in "$@"; do
    if [[ "$arg" == *=* ]]; then
        overrides+=("$arg")
    else
        overrides+=("ACTIVE_PRESET=$arg")
    fi
done

exec env "${overrides[@]}" "$PYTHON" main.py
