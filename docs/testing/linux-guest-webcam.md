# Linux guest USB webcam check

This bench test for #182 checks whether a Linux guest can capture frames from a phone acting as a standard USB Video Class (UVC) webcam. Place a printed test chart on a desk and point the camera at it.

## Equipment

- A laptop running a hypervisor with USB device passthrough and a Linux guest. The example uses a Linux host with QEMU/KVM and virt-manager.
- A USB data cable. On phones with USB webcam support, select **Webcam** under USB preferences. Check the preview to frame the test chart. For a Galaxy S23 whose USB menu lacks this option, use the scrcpy procedure below. [Android webcam support](https://source.android.com/docs/core/camera/webcam)
- The guest needs the `lsusb` and `v4l2-ctl` commands (Ubuntu packages `usbutils` and `v4l-utils`), GNU `timeout`, and a user with access to the video device.

## Run the native USB webcam test

1. Before attaching the phone, run `lsusb` and `v4l2-ctl --list-devices` in the guest. Record the existing devices so that a built-in webcam or a virtual capture node cannot be mistaken for the phone.
2. Enable webcam mode on the phone and confirm its USB entry on the host with `lsusb`. Close any host application using the webcam. In virt-manager, open the guest hardware details and select **Add Hardware → USB Host Device**. Select the phone by its USB identity and attach it. Other hypervisors require their equivalent USB assignment operation. [libvirt USB device assignment](https://libvirt.org/formatdomain.html#usb-pci-scsi-devices)
3. Run the following in the guest and identify the newly attached phone and its associated video nodes.

   ```sh
   uname -srm
   systemd-detect-virt --vm
   lsusb
   v4l2-ctl --list-devices
   ```

4. In a guest Bash shell, set `camera_node` interactively to a node listed for the phone. Inspect **Device Caps** for video capture and streaming support and check that at least one image format is listed. A phone can expose an additional metadata-only node.

   ```bash
   read -r -p 'Phone video capture node (absolute path): ' camera_node
   v4l2-ctl --device="$camera_node" --all
   v4l2-ctl --device="$camera_node" --list-formats-ext
   ```

5. With the same shell and node, run the bounded capture below. It uses the current format and a private temporary file, then removes the sample. Record the output and exit status. A timeout, an error or an empty sample fails the check. [v4l2-ctl capture options](https://manpages.debian.org/bookworm/v4l-utils/v4l2-ctl.1.en.html)

   ```bash
   (
     set -eu
     sample=$(mktemp)
     trap 'rm -f -- "$sample"' EXIT
     timeout 15s v4l2-ctl --device="$camera_node" \
       --stream-mmap=3 --stream-count=1 --stream-to="$sample"
     test -s "$sample"
     printf 'Captured one frame, %s bytes\n' "$(wc -c < "$sample")"
   )
   ```

6. Release the phone from the guest and repeat the device listing. Confirm that the phone's node disappears. Record the phone model, guest OS, hypervisor, selected node, capture byte count and the detach result. The bench check passes when attach, capture and detach all succeed for the same phone.

## Galaxy S23 with USB debugging and scrcpy

Use this route when the Samsung USB menu has no **Webcam** option. On the
unlocked phone, open **Settings → About phone → Software information**. Tap
**Build number** seven times, enter your PIN if asked, then open **Settings →
Developer options → USB debugging**. Attach the Samsung USB device to the
guest in the hypervisor. With UTM's QEMU backend on macOS, click the USB
button in the running VM's toolbar and select the Samsung device. Approve the debugging prompt for your own computer
when it appears. [UTM USB sharing](https://docs.getutm.app/guest-support/sharing/usb/) · [Samsung developer options](https://developer.samsung.com/health/data/guide/phone-developer-options.html) · [Android USB device setup](https://developer.android.com/studio/run/device)

### Prepare the guest

Build the [TAC-OS preview application](#build-the-preview-application) once.
On Ubuntu, [`./tools/setup-ubuntu client`](ubuntu-setup.md) installs and configures
everything below, including the loopback module at boot. To set up the bridge by hand,
install ADB, a camera-capable scrcpy with V4L2 output, the V4L2 utilities and
the loopback module in the guest. Ubuntu 26.04 ships a suitable scrcpy 3.3.4 in Universe:

```sh
sudo apt install adb scrcpy v4l-utils v4l2loopback-dkms "linux-headers-$(uname -r)"
adb -d get-state
v4l2-ctl --list-devices
```

`adb -d get-state` should print `device`. If it reports `unauthorized`, unlock
the phone and approve the debugging prompt. If no USB device is found, check
the cable and guest USB assignment. The launcher uses `adb`, `scrcpy` and
`v4l2-ctl` from `PATH`. Check `scrcpy --help` for `--video-source`, `--no-window` and
`--v4l2-sink`. [scrcpy camera capture](https://github.com/Genymobile/scrcpy/blob/master/doc/camera.md) · [scrcpy V4L2 output](https://github.com/Genymobile/scrcpy/blob/master/doc/v4l2.md)

If the loopback module is already loaded, choose an unused loopback node from
the device listing. Otherwise, if video number 42 is free, load the module:

```sh
sudo modprobe v4l2loopback devices=1 video_nr=42 card_label=TAC-OS-phone exclusive_caps=1
```

To load the same device after every reboot, add the module and its options to the boot configuration:

```sh
echo v4l2loopback | sudo tee /etc/modules-load.d/tacos-v4l2loopback.conf
echo "options v4l2loopback devices=1 video_nr=42 card_label=TAC-OS-phone exclusive_caps=1" \
    | sudo tee /etc/modprobe.d/tacos-v4l2loopback.conf
```

If `modprobe` reports `Key was rejected by service`, Secure Boot is on in the guest: turn it off in
the VM settings or enroll the DKMS signing key.

### Open and close the phone preview

Run this from the repository root in a terminal on the guest's X11 or XWayland
desktop. The default loopback device is `/dev/video42`:

```sh
bash app/diagnostics/preview-android-usb.sh
```

For a different loopback node, append its path as the only argument, for
example `bash app/diagnostics/preview-android-usb.sh /dev/video7`. To use a
different build, set `TACOS_BUILD_DIR` to its directory. The default is
`build/platform-check`. The launcher checks the selected loopback device, starts
scrcpy with the rear camera at 1280×720, starts the Window Manager and runs
the compiled preview in the VM. Move a printed chart in view and close the
window when finished. The application prints `camera.preview status 0` after
a normal close. The launcher exits with code 0 and releases its bridge and
Window Manager. A preview failure returns a nonzero exit code.

For a disconnect check, unplug the phone while the chart is visible. The
loopback node can remain present even after frames stop arriving. Look for
the disconnect diagnostic and the application's `camera.preview status -1`
line in the terminal. Reconnect the cable, assign the phone to the guest
again in UTM if needed, then rerun the same launcher and move the chart
to confirm recovery. Turn off USB debugging when the demonstration is over.

The S23 test guest used for the reports could not reach APT at first, so it runs unpacked copies of
the same Ubuntu packages from `build/s23-tools` with a local convenience command,
`bash build/s23-tools/preview.sh`. That directory is not created by the setup script; a new guest
installs the packages with APT as above.

The portable launcher was checked with a generated moving pattern on an
idle loopback node, using the TAC-OS VM and SDL Window Manager on Xvfb.
Three distinct frames were observed in the preview window. Closing it
returned shell status 0. Stopping the generator returned status 1 after
5.12 seconds. Sending SIGTERM to the launcher returned status 143.
Each run released the node for the next launch.

### Earlier hardware results on the UTM guest

These observations were recorded on the demonstration setup before the
portable command above was added.

On the UTM demonstration guest, ADB reported an authorized Galaxy S23
(SM-S911B, Android 16). scrcpy 3.3.4 selected rear camera 0. The V4L2 node
reported 1280×720 planar YUV. Ten samples taken from the application's own
640×480 SDL window on the Ubuntu desktop all differed. Closing the window
returned status `0`. Reopening it produced ten distinct frame samples again.
The check retained only the count. The demo used USB debugging, scrcpy and
v4l2loopback 0.15.3. In a separate test with a generated video signal, pausing
the producer while the loopback device stayed present returned status `-1`
after 5.12 seconds. That test exercised a stalled stream in software.

When the operator unplugged the S23 during live playback, scrcpy reported
`Device disconnected`. The phone disappeared from USB and ADB while
`/dev/video42` remained present. Runtime reported five seconds without
frames, the application printed `camera.preview status -1`, and the VM
exited with process status zero.

After reconnecting the cable, the operator selected the Samsung device again
in the running Ubuntu VM's USB menu in UTM. ADB recognized the same model.
Relaunching the bridge and TAC-OS preview restored the 1280×720 feed from
rear camera 0. All ten samples from the application's window differed.
Closing the window stopped the bridge and returned preview status `0`.

## Preview in the guest desktop

### Build the preview application

Install `pkg-config`, `libsdl2-dev`, `libgstreamer-plugins-base1.0-dev`,
`gstreamer1.0-plugins-base`, `gstreamer1.0-plugins-good` and `gstreamer1.0-x` in the guest. Reconfigure
the CMake build and confirm it prints `Local camera preview: GStreamer`.
From the repository root:

```sh
(cd compiler && ./gradlew --no-daemon installDist)
cmake -S . -B build/platform-check
cmake --build build/platform-check --target tacvm tacos_phone_preview --parallel
(cd window-manager && go build -tags sdl -o ../build/platform-check/wm-server-sdl ./cmd/wm-server)
```

### Open a test pattern or a native USB webcam

From the repository root in the guest's graphical X11 or XWayland session,
start the Window Manager:

```sh
SDL_VIDEODRIVER=x11 build/platform-check/wm-server-sdl -backend sdl
```

Leave WM running and open a second terminal in the same guest desktop. From the
repository root, launch the compiled application:

```sh
printf '%s\n' '{"cameraPreviewSource":"test-pattern"}' > build/platform-check/preview.json
build/platform-check/vm/tacvm build/platform-check/app/diagnostics/phone-preview.bc --config build/platform-check/preview.json
```

This first run displays 90 generated frames and prints `camera.preview status 0`.
For a phone, set `cameraPreviewSource` to its actual capture node from step 4
(for example `/dev/video2`) and rerun the same VM command. Move a printed chart
in the camera view, then close the preview window. The caller resumes with
status `0`. Repeat with a mid-preview unplug. A device or desktop error returns
`-1` to the application and prints a diagnostic on stderr. Inspect the
application's status line when recording acceptance. The Linux process owns
the capture device while this blocking call runs.

The Window Manager owns the displayed window. Runtime releases the camera when
the call returns or the VM process exits. To stop the separate WM process
after the demonstration, close the preview first and then press Ctrl+C in the
WM terminal. Forcibly terminating WM or the X server during capture can
terminate the preview process as its native drawing surface disappears.

To exercise the compiled application automatically, install `xvfb`, `xauth`,
`x11-utils` and `gstreamer1.0-tools`. Use the SDL-enabled WM built above:

```sh
cmake -S . -B build/platform-check -DTACOS_PREVIEW_WM="$PWD/build/platform-check/wm-server-sdl"
ctest --test-dir build/platform-check --output-on-failure -R '^camera_preview_'
```

Under Xvfb, the application returned status `0` after the test pattern and
after an X11 `WM_DELETE_WINDOW` request during playback. In a separate run
with JWM desktop decorations, six frames read directly from the SDL window
were distinct. An X11 pointer click on its title-bar close button dismissed
the window in 82 ms and returned status `0`.
SIGINT and SIGTERM terminated the VM during playback and WM accepted the
next launch. The missing-device check returned `-1`.

### Check the desktop independently

This standalone diagnostic opens a local GStreamer window. Use an X11 or XWayland
terminal in the guest, with the Ubuntu packages `gstreamer1.0-tools`,
`gstreamer1.0-plugins-base`, `gstreamer1.0-plugins-good` and `gstreamer1.0-x`.
Control of the video device belongs to the preview process until it exits.

From the repository root, exercise the display first. Test mode shows a moving
ball for 90 frames and exits. Then select the phone's capture node identified in
step 4 above, with the phone attached, and start the live preview.

```sh
sh app/diagnostics/preview.sh --test-pattern
sh app/diagnostics/preview.sh "$camera_node"
```

Move the printed chart in front of the phone and confirm that the window follows
its movement. Stop the live preview with Ctrl+C in its terminal. If the phone is
disconnected during live preview, check the terminal for the V4L2 error, reconnect
the phone, identify its current node and restart the command. The test pattern
only exercises the display. Physical camera acceptance requires the live run.

The display check ran on an isolated Xvfb screen. Sampling that screen during
the test pattern found 24 different rendered frames and the preview exited with
status zero. The guest had no V4L2 camera node during this check.

## Environment observed during preparation

For a quick inventory of laptop-side receiver and compass candidates, run
`python3 app/diagnostics/laptop-receiver.py` in the guest. A USB serial
adapter by itself does not establish the presence of a GNSS receiver.
If a known receiver is managed by local gpsd, add `--gpsd-device /dev/DEVICE`
to check its reported fix status. The diagnostic prints availability only.

To reproduce the hardware inventory, run this in the guest before connecting the phone. It counts visible device nodes and sysfs entries without reading any samples.

```bash
(
  shopt -s nullglob
  video=(/dev/video*)
  gnss=(/sys/class/gnss/gnss*)
  serial=(/dev/ttyUSB* /dev/ttyACM*)
  iio=(/sys/bus/iio/devices/iio:device*)
  printf 'Video nodes: %s\nGNSS class devices: %s\nUSB serial nodes: %s\nIIO devices: %s\n' \
    "${#video[@]}" "${#gnss[@]}" "${#serial[@]}" "${#iio[@]}"
)
```

USB serial and IIO counts indicate candidates. Establishing which instrument each entry represents requires its hardware identity. A zero count describes only the interfaces visible to this guest.

| Check | Result |
| --- | --- |
| OS | Ubuntu 26.04.1 LTS, aarch64, kernel 7.0.0-43-generic |
| Virtualization | `systemd-detect-virt` reported `container-other`. Its `--vm` mode reported an underlying QEMU guest. The container had no `/dev/kvm` or `/dev/bus/usb`. |
| Webcam | The preparation container saw no `/dev/video*` nodes or Video4Linux class devices. The later S23 hardware run above used USB debugging and a guest loopback device. Native UVC attach, capture and detach still require a phone with webcam mode. |
| Laptop sensor inventory | The initial check saw no GNSS, USB serial or IIO interfaces. A later check with the S23 attached found `/dev/ttyACM0`, identified in sysfs as the Samsung Android USB interface. The guest still exposed no GNSS node or IIO magnetometer. Physical laptop position and heading remain unverified. |
| Build and test tools | CMake and CTest 4.2.3, GCC 15.2.0 and Go 1.27.3 were available. The initial shell had no Java launcher, `pkg-config` or `v4l2-ctl` in PATH. |

Record runs with synthetic frames or fixed sensor fixtures as **test mode**. Physical device acceptance requires a run on the attached equipment.
