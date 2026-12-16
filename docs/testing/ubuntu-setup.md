# Build TAC-OS on Ubuntu

Use the [Ubuntu setup script](../../tools/setup-ubuntu) from the checkout
as your normal user. Choose one command for each computer.

| Computer | Command | Result |
| --- | --- | --- |
| Desktop client | `./tools/setup-ubuntu client` | Compiler, Map and Analyzer bytecode, VM with Runtime, SDL window manager |
| Central server | `./tools/setup-ubuntu server` | Broker, DBMS and Target Service |
| Single demo computer | `./tools/setup-ubuntu all` | Both sets of executables |

The script targets Ubuntu 26.04 with the standard Ubuntu repositories,
including Universe. Only the package update and install commands use
`sudo` when needed. APT installs the listed dependencies without removing
other packages. The script leaves APT sources, the desktop session, kernel
modules and firewall settings alone.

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

`--build-only` skips APT. The build tools may still download dependencies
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

The client setup includes ADB and GStreamer. The optional
[Galaxy S23 camera bridge](linux-guest-webcam.md#galaxy-s23-with-usb-debugging-and-scrcpy)
needs a suitable scrcpy build and a loopback video device. Configure those
separately on the guest that owns the USB device.

To check the setup script itself without installing packages, run
`python3 -B tools/test_setup_ubuntu.py -v`. The tests use a temporary
directory and substitute commands for package and build tools.
