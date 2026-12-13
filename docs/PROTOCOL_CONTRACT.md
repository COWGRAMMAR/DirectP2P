# Protocol Contract

Wire format for DirectP2P TCP connections. Implemented in `src/network/protocol.py`.

## Frame

1. Length prefix: 4 bytes, big-endian unsigned integer, counts JSON header bytes only.
2. JSON header: at most 32 KiB, UTF-8, must be an object.
3. Binary payload: at most 1 MiB, present only for `CHUNK`.

`recv_exact` must be used for all three parts. One `recv()` is not one message.

## Common fields

Every header carries `protocol_version` as integer `1` and `type` as a known string. Unknown extra fields are ignored. Mismatched version closes the connection. Required fields are listed below.

| Type | Required fields |
|------|-----------------|
| `OFFER` | `transfer_id`, `sender_device_id`, `receiver_device_id`, `files` |
| `ACCEPT` | `transfer_id` |
| `REJECT` | `transfer_id`, `reason` |
| `CHUNK` | `transfer_id`, `file_id`, `offset`, `payload_size` |
| `ACK` | `transfer_id`, `file_id`, `offset` |
| `PAUSE` | `transfer_id` |
| `PAUSE_ACK` | `transfer_id`, `file_id`, `offset` |
| `RESUME` | `sender_device_id`, `receiver_device_id`, `transfer_id`, `file_id`, `receiver_offset`, `expected_sha256` |
| `RESUME_ACCEPT` | `transfer_id`, `file_id`, `offset` |
| `RESUME_REJECT` | `transfer_id`, `file_id`, `reason` |
| `FILE_FAILED` | `transfer_id`, `file_id`, `reason` |
| `SKIP` | `transfer_id`, `file_id` |
| `CANCEL` | `transfer_id` |
| `COMPLETE` | `transfer_id`, `file_id` |
| `COMPLETE_ACK` | `transfer_id`, `file_id` |

`files` is a non-empty list of objects with `file_id`, `name`, `size`, and `sha256`. The hash is 64 hex characters.

`offset` and `receiver_offset` are non-negative byte integers. `payload_size` is a byte integer from 0 to 1 MiB and must equal the payload length.

`RESUME_REJECT` reason is one of `SOURCE_MISSING`, `SOURCE_CHANGED`, `SESSION_MISMATCH`.

`FILE_FAILED` reason is one of `HASH_MISMATCH`, `SOURCE_INVALID`, `FILE_ERROR`.

## Version and message-type compatibility

`protocol_version` stays `1` when message types are added. The spec fixes the value at 1: there is no version negotiation and no backward compatibility. A new message type is a wire-contract change that only works between identical builds. An older peer rejects `FILE_FAILED` or `SKIP` in `validate` and closes the connection.

`RESUME`, `RESUME_ACCEPT`, and `RESUME_REJECT` are also used for an in-session retry after a file fails, not only for cross-restart resume. `RESUME_TIMEOUT` is 20 seconds, defined once in `src/network/protocol.py` and imported by both engines.

`CANCEL` is sent by the receiver only. The sender never initiates it; it receives and processes it while waiting for an `ACK`, a `COMPLETE_ACK`, or a file decision.

## Rules for other engineers

- Validate before changing state or writing to disk. Invalid messages touch nothing.
- UUID fields are identities, not authentication.
- The receiver controls the lifecycle. A new `OFFER` during an active session gets `REJECT` with reason `BUSY`.
- `offset` is the byte position in the file. Chunk sequence numbers are not used.
