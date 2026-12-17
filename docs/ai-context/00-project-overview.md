# Project overview

Status: draft

## Project

`tac-os` is an educational project that implements a simplified Android-like platform on top of Linux.

The concrete target scenario for the mobile application is a tool that simplifies opponent detection
during an airsoft game: the application recognizes a player through the camera, takes their team from
the color of their bracelet and shows their position on a shared tactical map in real time, for the
whole team to see.

Stakeholders, the problem domain, and functional and non-functional requirements are described in
`docs/requirements.md`.

## Main goal

The project is intended to demonstrate and study the core ideas behind a mobile software platform:

- a custom programming language;
- a compiler;
- custom bytecode;
- a virtual machine;
- a runtime layer;
- threads;
- IPC;
- window management;
- Activity-like lifecycle;
- a SQL DBMS;
- a message broker;
- backend logic for target aggregation.

## Application scenario

A client device should be able to:

1. receive a camera frame;
2. recognize a visible player, their image box and the color of their team bracelet with an AI
   vision model;
3. estimate target direction and distance from the image box;
4. calculate target coordinates using the device position and orientation;
5. create an observation;
6. send the observation to the central system;
7. receive aggregated target updates;
8. display targets on a simple 2D map.

Each local `Observation` has a `confidence` assigned by Analyzer, whereas an
aggregated `Target` has a separate `probability` calculated by Target Service.
The vision model itself does not return `confidence` (`spec/analyzer-observation.md`).

Fresh independent observations from multiple clients increase confidence in the aggregated target state.
Old observations lose weight over time.

## Application execution model

Source files use the `.tc` extension.

The compiler transforms `.tc` source code into `.bc` bytecode:

```text
source.tc
   ↓
compiler
   ↓
program.bc
```

The bytecode is executed by the custom VM:

```text
program.bc
   ↓
VM
   ↓
Runtime
   ↓
Linux
```

The VM executes the custom bytecode.

The Runtime provides high-level APIs over Linux facilities such as threads, IPC,
camera access, location, networking, windowing, and other system functionality.

## Client-side structure

The user sees one Tactical App.

Internally, the application uses at least two processes:

```text
Tactical App
├── Analyzer process
└── Map process
```

### Analyzer

Responsible for:

- calling the Runtime vision API for the presence, image box and bracelet color of a player in the
  latest frame of the USB phone camera;
- reading device position and orientation;
- deriving observation confidence (policy in `spec/analyzer-observation.md`);
- calculating target coordinates from the image box and device pose;
- creating observations with the team the operator tagged with the camera's team button (#199),
  or else with the team of the bracelet color.

### Map

Responsible for:

- displaying the 2D tactical map;
- displaying targets;
- displaying target probability;
- receiving local observations through IPC;
- receiving aggregated updates from the central system.

The ArUco marker detector and `camera.detectMarkers()` were removed in #187; the
bracelet gives the team, not the identity of a player. Because the model rarely reads a bracelet
on a camera frame, the desktop operator tags the team with a sticky red or blue button, and frames
are analyzed only while one is pressed (#199). The desktop launcher
supplies the latest frame of the USB phone camera as the still image of
`vision.recognize() -> String` (`spec/runtime-api.md`). Runtime passes it to the
separate `openrouter-vision` helper executable, which does not execute `.tc`
application logic and is not a third Tactical App process. The model reports
only presence, the image box and the bracelet color; Analyzer calculates the
angle, distance and coordinates.

The coordinator approved OpenRouter for the demonstration under the NFR-1/C-8 exception.
The December sprint acceptance criteria are recorded in `docs/requirements.md` (FR-2, FR-6).

Analyzer sends completed coordinate-bearing `Observation` messages to Map over the
Unix-domain socket defined in `spec/ipc.md`. Map forwards the six domain
fields to the TCP Broker, where Target Service assigns observations to targets
and computes `Target.probability` (`spec/broker-protocol.md`).

Each process runs in its own VM instance.

## Central node

The distributed deployment runs the central services on a separate Linux device
in the same local network. Special-sprint acceptance requires a single Linux guest.

It contains:

```text
Broker
   ↓
Target Service
   ↓
DBMS
   ↓
Database
```

### Broker

Responsible for publish/subscribe message delivery.

The Broker does not contain target-related business logic.

### Target Service

Responsible for:

- receiving observations;
- assigning each observation to a target of the same team (`targetId`);
- aggregating observations from multiple clients;
- updating target state;
- calculating probability and time decay;
- reading and writing data through the DBMS;
- publishing target updates.

### DBMS

A custom minimal SQL database management system implemented in Go.

Responsible for:

- parsing the supported SQL subset;
- executing queries;
- storing and retrieving data.

The approved Target Service ↔ DBMS contract is a Unix-domain stream socket
with a four-byte little-endian length header, raw UTF-8 SQL requests and
length-prefixed JSON responses (`spec/dbms-protocol.md`). `tacdb-server` (#96)
can restore and save its tables on disk when started with `-data` (#131).

### Database

Persistent data managed by the DBMS.

The database itself is data, not a separate business service.

## UI model

The project uses a Window Manager as a separate system component.

Activity lifecycle belongs to the Runtime/framework layer.

Concrete application activities belong to application code.

A WebView may be used as the rendering layer for the application UI if this simplifies
development. The WebView is accessed through Runtime APIs and a bridge between the custom
language and JavaScript.

## Project constraints

- Linux is the base operating system.
- The project does not implement its own kernel, drivers, or TCP/IP stack.
- Required platform components should be implemented by the team instead of replaced by
  ready-made equivalents.
- The custom language should remain minimal and include only features required by the
  application.
- The VM should remain minimal and include only features required to execute the application.
- The SQL DBMS should implement only the SQL subset required by the Target Service.
- Architecture and public interfaces should be documented before dependent components diverge.

## Repository model

The project is developed as a monorepo.

Main architectural areas are expected to include:

```text
compiler/
vm/
runtime/
system/
server/
app/
spec/
docs/
tests/
```

Component boundaries should follow architecture, not team ownership.

A single developer may own multiple related components without merging them into one module.
