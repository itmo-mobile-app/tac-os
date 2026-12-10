# Start the central node on Linux

Use one computer for the existing Broker, DBMS and Target Service.
Client computers run [Map](session-map.md) and keep their own background
images. The server requires no display, phone or camera.

## Build once

On Ubuntu, `./tools/setup-ubuntu server` installs the required packages and
builds the executables. See [Ubuntu setup](ubuntu-setup.md) for options
or use the manual commands below.

Use Go 1.22 or later and Python 3.10 or later. Run the following in the
repository root. These three Go modules use the standard library only.

```sh
export TACOS_BUILD_DIR="${TACOS_BUILD_DIR:-$PWD/build/platform-check}"
mkdir -p "$TACOS_BUILD_DIR/server/dbms"
go -C broker build -o "$TACOS_BUILD_DIR/broker" .
go -C server/dbms build -o "$TACOS_BUILD_DIR/server/dbms/tacdb-server" ./cmd/tacdb-server
go -C target-service build -o "$TACOS_BUILD_DIR/target-service" .
```

If the full project is already configured with CMake, the equivalent
build command is `cmake --build build/platform-check --target tacos_server`.
Rebuild after changing the Go sources. If using a custom build directory,
use an absolute path and keep `TACOS_BUILD_DIR` set when starting the launcher.

## Start and stop

For a single Linux computer, run `./start-server`. The default Broker
address is `127.0.0.1` on TCP port `8080`. Keep the terminal open.

For separate computers on a trusted LAN, run `ip -br -4 addr show up`
on the server computer. Choose the IPv4 address assigned to the interface
reachable from the clients. For example, if it is `192.168.1.50`, run

```sh
./start-server --host 192.168.1.50 --port 8080
```

Wait for `Server ready. Broker 192.168.1.50:8080`. Use that IPv4 address
and port in each client's Broker settings. The message means all three
processes have started and Target Service has initialized its database
and sent its subscription. A client's transport status only checks Broker
connectivity. Broker uses plain TCP without authentication. Keep the port
on the trusted network and allow incoming connections only from those clients.

Use Ctrl+C to stop the group. If a service exits unexpectedly, the launcher
reports the failure, stops its remaining children and returns a nonzero
status. Fix the reported problem before starting the group again.

The DBMS listens on a private Unix socket that is removed on shutdown.
The snapshot defaults to `${XDG_DATA_HOME:-$HOME/.local/share}/tac-os/server/tacdb.json`.
Use `--data /path/to/other.json` for a different database. Use the same
path to resume it. Leave its lock file in place. See the
[DBMS storage notes](../../server/dbms/README.md#file-storage-and-restart-131).

## Verify the launcher

After building the binaries, run

```sh
python3 -B tests/system-smoke/test_server_launcher.py -v
```

The tests use temporary storage, a loopback port and the three real
executables. They verify readiness, restart, signal handling, child failure,
port conflicts and cleanup without publishing application data.
