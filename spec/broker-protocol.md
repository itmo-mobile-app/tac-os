# Broker protocol specification

Status: Approved — reviewed and approved by the Broker and Target Service owner.

This document defines the minimal publish/subscribe protocol between clients (Map, Target Service) and
the Broker (see `docs/ai-context/01-architecture.md` → "Broker").

## Transport

Plain TCP, one connection per client. Chosen for minimal implementation complexity; revisit if a
concrete scenario needs browser clients (WebSocket) or message persistence.

## Framing and encoding

- One command per line (`\n`-terminated), UTF-8 text.
- `SUB` has the format `<VERB> <topic>`.
- `PUB` and `MSG` have the format `<VERB> <topic> <payload>`.
- `payload` is a single-line JSON object.
- `topic` must not contain spaces.
- `payload` is the rest of the line after the second space.

## Commands

| Verb | Direction | Meaning |
| --- | --- | --- |
| `SUB <topic>` | client → broker | Subscribe to `<topic>` |
| `PUB <topic> <payload>` | client → broker | Publish `<payload>` to `<topic>` |
| `MSG <topic> <payload>` | broker → client | Delivered to every subscriber of `<topic>` |

## Topics

- `observations` — clients publish `Observation` (see `spec/data-model.md`); Target Service subscribes.
- `targets.updated` — Target Service publishes `Target` (see `spec/data-model.md`); clients subscribe.
- `health.map.<session>` — optional desktop Map connectivity check. The client
  chooses a fresh random 24-digit lowercase hexadecimal session on each
  connection. It subscribes once, then publishes only `{"seq":N}`, where
  `N` is a positive per-connection sequence number starting at 1. Receipt of
  the same topic and payload confirms a round trip through the Broker. These
  checks use the normal delivery rules and never contain device or map data.
  The topic is ephemeral and offers no authentication or access control.

## Delivery behavior

- At-most-once delivery: no persistence, no acknowledgement, no retry.
- A client that is not connected when a message is published simply does not receive it.

## Open questions

Not decided here; see `docs/ai-context/02-open-questions.md` → "Broker":

- reconnection behavior for application subscriptions (the [desktop health
  check](map-rendering.md#desktop-broker-connection) has its own retry schedule);
- whether message persistence is required for a later scenario.
