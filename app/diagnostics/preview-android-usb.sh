#!/usr/bin/env bash
# Show a USB-connected Android phone's rear camera in the local TAC-OS window.
set -eu

usage() {
    echo "Usage: bash app/diagnostics/preview-android-usb.sh [/dev/videoN]"
    echo "Defaults: /dev/video42 and TACOS_BUILD_DIR=<repository>/build/platform-check"
}

fail() { echo "$*" >&2; exit 1; }

if [[ $# == 1 && ( $1 == --help || $1 == -h ) ]]; then usage; exit 0; fi
node=${1-/dev/video42}
if [[ $# -gt 1 || ! $node =~ ^/dev/video[0-9]+$ ]]; then usage >&2; exit 2; fi
case ${DISPLAY:-} in
    :*|unix:*|unix/:*) ;;
    *) fail "Open a terminal on the guest's local X11 or XWayland desktop." ;;
esac
repo=$(cd -- "$(dirname -- "$0")/../.." && pwd)
build=${TACOS_BUILD_DIR:-"$repo/build/platform-check"}
vm="$build/vm/tacvm"
wm="$build/wm-server-sdl"
program="$build/app/diagnostics/phone-preview.bc"
for binary in "$vm" "$wm"; do
    [[ -x $binary && -f $binary ]] || fail "Missing executable $binary. See docs/testing/linux-guest-webcam.md."
done
[[ -f $program && -r $program ]] || fail "Missing preview bytecode $program. Build tacos_phone_preview."
for tool in adb scrcpy v4l2-ctl; do
    command -v "$tool" >/dev/null || fail "Missing $tool on PATH. See docs/testing/linux-guest-webcam.md."
done
[[ -c $node ]] || fail "Missing loopback node $node. See docs/testing/linux-guest-webcam.md."
info=$(LC_ALL=C v4l2-ctl -d "$node" --info) || fail "Cannot inspect $node."
grep -Eq '^[[:space:]]*Driver name[[:space:]]*:[[:space:]]*v4l2 loopback[[:space:]]*$' <<<"$info" ||
    fail "Select an output node provided by v4l2loopback."
if ! grep -Eq '^[[:space:]]+Video Output[[:space:]]*$' <<<"$info" ||
    grep -Eq '^[[:space:]]+Video Capture[[:space:]]*$' <<<"$info"; then
    fail "Use an idle loopback node configured with exclusive_caps=1."
fi
state=$(adb -d get-state) || fail "Connect one USB phone to the guest and authorize USB debugging."
[[ ${state%$'\r'} == device ]] || fail "USB device state: $state. Unlock the phone and authorize USB debugging."

umask 077
run_dir=$(mktemp -d /tmp/tac-phone-XXXXXXXX)
vm_pid=''
bridge_pid=''
wm_pid=''
cleanup() {
    for pid in "$vm_pid" "$bridge_pid" "$wm_pid"; do
        if [[ -n $pid ]]; then
            kill "$pid" 2>/dev/null || true
            wait "$pid" 2>/dev/null || true
        fi
    done
    rm -f -- "$run_dir"/{launch.json,status,wm,events}
    rmdir -- "$run_dir"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

scrcpy -d --video-source=camera --camera-facing=back --camera-size=1280x720 \
    --no-audio --no-control --no-window --v4l2-sink="$node" &
bridge_pid=$!
SDL_VIDEODRIVER=x11 "$wm" -backend sdl -socket "$run_dir/wm" -events "$run_dir/events" &
wm_pid=$!
deadline=$((SECONDS + 10))
while true; do
    kill -0 "$bridge_pid" 2>/dev/null || fail "The USB camera bridge exited during startup."
    kill -0 "$wm_pid" 2>/dev/null || fail "The Window Manager exited during startup."
    if [[ -S $run_dir/wm && -S $run_dir/events ]] && v4l2-ctl -d "$node" --get-fmt-video >/dev/null 2>&1; then
        break
    fi
    (( SECONDS < deadline )) || fail "Timed out waiting for the USB camera and Window Manager."
    sleep 0.1
done
printf '{"wmSocket":"%s/wm","wmEventSocket":"%s/events","cameraPreviewSource":"%s"}\n' \
    "$run_dir" "$run_dir" "$node" > "$run_dir/launch.json"
"$vm" "$program" --config "$run_dir/launch.json" > "$run_dir/status" &
vm_pid=$!
vm_exit=0
wait "$vm_pid" || vm_exit=$?
vm_pid=''
cat "$run_dir/status"
(( vm_exit == 0 )) || exit "$vm_exit"
grep -Fxq 'camera.preview status 0' "$run_dir/status" || fail "The TAC-OS camera preview did not finish successfully."
