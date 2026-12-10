#!/bin/sh
# Display a UVC source in the guest's X11 session.
set -eu

if [ "$#" -ne 1 ]; then
    echo "Usage: sh $0 /dev/videoN | --test-pattern" >&2
    exit 2
fi

if [ "$1" = "--test-pattern" ]; then
    echo "TEST MODE: generated moving ball, 90 frames." >&2
    set -- videotestsrc is-live=true num-buffers=90 pattern=ball
else
    if ! device=$(realpath -e -- "$1") || [ ! -c "$device" ]; then
        echo "Expected a V4L2 character device: $1" >&2
        exit 1
    fi
    case "${device#/dev/video}" in
        ''|*[!0-9]*) echo "Expected a /dev/videoN capture node: $device" >&2; exit 1 ;;
    esac
    set -- v4l2src "device=$device"
fi

if ! command -v gst-launch-1.0 >/dev/null 2>&1; then
    echo "Install gstreamer1.0-tools and the video plugins listed in the webcam runbook." >&2
    exit 1
fi
if [ -z "${DISPLAY:-}" ]; then
    echo "Open a terminal in the guest's X11 or XWayland desktop session (DISPLAY is unset)." >&2
    exit 1
fi
exec gst-launch-1.0 -q -e "$@" '!' decodebin '!' videoconvert '!' ximagesink
