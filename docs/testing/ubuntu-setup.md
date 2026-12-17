# Build TAC-OS on Ubuntu

Use the [Ubuntu setup script](../../tools/setup-ubuntu) from the checkout
as your normal user. Choose one command for each computer.

| Computer | Command | Result |
| --- | --- | --- |
| Desktop client | `./tools/setup-ubuntu client` | Compiler, Map and Analyzer bytecode, VM with Runtime, SDL window manager, Galaxy S23 camera bridge |
| Central server | `./tools/setup-ubuntu server` | Broker, DBMS and Target Service |
| Single demo computer | `./tools/setup-ubuntu all` | Both sets of executables and the camera bridge |

The script targets Ubuntu 26.04 with the standard Ubuntu repositories,
including Universe. Only the package commands and the camera bridge use
`sudo` when needed. APT installs the listed dependencies without removing
other packages. The script leaves APT sources, the desktop session and
firewall settings alone.

On a client the script also sets up the
[Galaxy S23 camera bridge](linux-guest-webcam.md#galaxy-s23-with-usb-debugging-and-scrcpy).
It installs `scrcpy`, `curl`, `v4l-utils`, `v4l2loopback-dkms` and the headers of the
running kernel. Ubuntu's `scrcpy` package downloads the phone-side
`scrcpy-server` from GitHub during installation; if
`/usr/share/scrcpy/scrcpy-server` is still missing, the script runs that
download again and warns when it fails. It writes `/etc/modules-load.d/tacos-v4l2loopback.conf` and
`/etc/modprobe.d/tacos-v4l2loopback.conf`, so the loopback node
`/dev/video42` appears after every boot. If the node is missing, the script
loads the module at once. A module loaded earlier with other options is left
alone with a warning: reboot to apply the new options. If Secure Boot rejects
the module, the script warns and finishes the build; the camera stays
unavailable until Secure Boot is turned off or the DKMS key is enrolled.

The first build needs internet access for missing packages. The client
also uses the project's Gradle wrapper, Maven and Go dependencies, and
the JSON source archive declared by CMake. Ubuntu supplies Pillow through
`python3-pil`. The client needs JDK 17. Both roles require Go 1.22 or later
and Python 3.10 or later. A server-only build uses the three Go modules
directly and needs no desktop or Java installation.

## Check or repeat the build

Inspect the commands before installing anything. Rebuild with existing
packages after updating the checkout.

```sh
./tools/setup-ubuntu all --dry-run
./tools/setup-ubuntu all --build-only
```

`--build-only` skips APT and the camera bridge. The build tools may still download dependencies
missing from their caches. If a Python environment takes precedence over
Ubuntu's interpreter and lacks Pillow, use `export TACOS_PYTHON=/usr/bin/python3`
for both setup and launch. If another JDK is the default, set `JAVA_HOME`
to your JDK 17 directory in this terminal.

Executables and bytecode go under `build/platform-check` by default.
The Gradle compiler distribution stays in `compiler/build/install/tacc`.
To change the executable directory, export an absolute `TACOS_BUILD_DIR`
before setup and keep the same value when launching.

## Start the application

Setup only builds the selected components. Run [`./start-server`](server-launch.md)
on the server. In a graphical session on each client, run
[`./start-map`](session-map.md) and open the network settings to select
the Broker address. On a single machine, use separate terminals and
`127.0.0.1` with TCP port `8080`. Map also works offline.

The client setup includes ADB, GStreamer and the camera bridge. Assign the
phone to the guest that runs Map and approve USB debugging on it, as
described in the
[camera guide](linux-guest-webcam.md#galaxy-s23-with-usb-debugging-and-scrcpy).

To check the setup script itself without installing packages, run
`python3 -B tools/test_setup_ubuntu.py -v`. The tests use a temporary
directory and substitute commands for package and build tools.
