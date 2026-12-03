#!/usr/bin/env bash
set -euo pipefail

if [[ $(uname -s) != Linux ]]; then
    echo 'The Tactical App E2E requires Linux.' >&2
    exit 2
fi

cd -- "$(dirname -- "$0")/../.."
build_dir=${TACOS_BUILD_DIR:-build}
(cd compiler && bash ./gradlew --no-daemon installDist)
cmake -S . -B "$build_dir" -DCMAKE_BUILD_TYPE=Debug
cmake --build "$build_dir" --parallel "${TACOS_BUILD_JOBS:-4}"
exec ctest --test-dir "$build_dir" --output-on-failure --verbose --no-tests=error -R '^tactical_system_e2e$'
