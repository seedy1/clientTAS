# Ground Station Client

A small terminal client for the satellite ground station mock. It sends PING and
GET_METRIC commands, decodes the satellite's answers, and reports timing and
communication failures in a form that is useful to an operator.

The runtime uses only the Python standard library. `pytest` is needed only for
the tests.

## Requirements

- Linux (the exercise suggests Debian). The code itself is portable.
- Python 3.10 or newer, with only the standard library for the client itself.
- Docker, to run the provided mock.

On Debian, the Python runtime can be installed with:

```bash
sudo apt update
sudo apt install python3
```

The optional test setup below also uses `python3-venv` and `python3-pip`.

## Run the mock

From the directory containing the image:

```bash
docker load -i station-and-sat-mock-1.0.1.tar.gz
docker run --rm --name station-and-sat-mock \
  -p 5001:5001 -p 5002:5002 -p 5003:5003 \
  station-and-sat-mock
```

If a port is already in use, map it to another local port and pass the matching
`--command-port`, `--ack-port` and `--response-port` options to the client.

## Run the client

The client has no external runtime dependencies, so no virtual environment or
package installation is needed (except pytest to run TEST). From this directory (the one containing
`main.py`):

```bash
python3 main.py
```

The connection defaults to `localhost` and ports `5001`, `5002` and `5003`.
They can be changed with:

```bash
python3 main.py --host 127.0.0.1 --command-port 6001 \
  --ack-port 6002 --response-port 6003
```


## Commands

```text
ping                  send PING and wait for PONG
metric                list the metrics known from the ICD
metric <id|name>      send GET_METRIC (for example: metric 2, metric uptime)
stats                 show session counters and timing information
help                  show command help
quit                  leave the client
```

Supported metrics:

| ID | Metric | Wire type | Unit |
|---|---|---|---|
| `0x01` | OBC temperature | float32 | °C |
| `0x02` | Battery voltage | uint16 | mV |
| `0x03` | Uptime | uint32 | s |
| `0x04` | Reset count | uint16 | none |

Example:

```text
gs> ping
OK    PING
      pong received
      seq=0x1F6120CA corr=0x3EC53A09 gsseq=0x00000013 ack=45.0 ms sat=484 ms total=529.0 ms

gs> metric 2
OK    GET_METRIC 0x02
      Battery voltage = 3744 mV
      seq=0x1F6120CB corr=0x3EC53A0A gsseq=0x00000014 ack=58.1 ms sat=376 ms total=434.0 ms

gs> metric 9
FAILED  satellite returned unknown metric (code 1, correlation 0x3EC53A0E)

gs> stats
commands: 3 sent, 2 succeeded, 1 failed
ACKs: 3 received, 0 missing
failures: 0 response timeouts, 1 satellite errors, 0 protocol errors
ignored/dropped: 0 ACKs, 0 responses, 1 beacons/unsolicited, 0 corrupt frames
```

Unknown numeric metric IDs are sent on purpose so the satellite's
`UNKNOWN_METRIC` error path can be exercised. Names and aliases are resolved
locally from the ICD table.

Each successful command ends with one line of operational data:

| Field | Meaning |
|---|---|
| `seq` | Ground station command sequence number |
| `corr` | Satellite correlation ID used to match the response |
| `gsseq` | Ground station response counter (not a command identifier) |
| `ack` | Time from sending the command to receiving its ACK |
| `sat` | Time between the ACK and response timestamps, as reported by the ground station |
| `total` | Wall-clock time for the complete exchange, measured by the client |

`sat=n/a` means the ACK and response timestamps could not be compared.

Typing Ctrl+C while a command is waiting interrupts the client and exits. The
prompt itself also exits cleanly on Ctrl+C or end-of-file.

## Development setup and tests

`pytest` is the only dependency and is needed only for the tests. A virtual
environment keeps it isolated and easy to delete after testing


Create the environment and install the development dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -e ".[dev]"
```

The tests are deterministic and do not require Docker:

```bash
pytest -q
```

The tests cover:

- known frames from the ground station ICD;
- incremental reads with fragmented and coalesced TCP data;
- satellite packet checksums and metric value widths;
- response matching and timeouts;
- beacon packets, corrupt frames and unrelated responses;
- missing ACK failing before the response is read;
- shared validation and text helpers;
- session statistics and CLI formatting.

The mock is intentionally unreliable. A manual smoke test is still useful:

```bash
printf 'ping\nmetric 1\nmetric 2\nmetric 3\nmetric 4\nmetric 9\nstats\nquit\n' \
  | python3 main.py
```

Individual commands can fail because the mock injects faults. A failure is not
necessarily a client bug; check the reported failure type.

## Mock behaviour that the client handles

The mock sends unsolicited satellite packets (beacons) on the response port. A
beacon is a valid satellite frame of type `0x90`, but it is not a response to
our command. The session ignores non-response types and keeps waiting for the
correlation ID it expects.

The mock also injects faults: commands can be dropped before forwarding, ACKs
can be lost, satellite responses can be dropped, delayed or duplicated, and a
response frame can arrive with a bad CRC32. The client therefore:

- ignores beacons and unrelated correlation IDs;
- drops complete frames with a bad checksum and keeps reading;
- treats a missing ACK as a failure and does not wait for the response;
- reports the difference between "no ACK within the ACK timeout", "ACK received
  but no response within the response timeout", and a satellite ERROR.



## Design decisions

The client is split into small layers:

| Module | Responsibility |
|---|---|
| `gsframe.py` | Ground station header, CRC32 and buffered stream reader |
| `satellite.py` | Satellite frame, packet types and response decoding |
| `metrics.py` | Metric table, value widths and display units |
| `station.py` | The three TCP connections |
| `session.py` | Command IDs, ACK/response matching, timings and counters |
| `cli.py` | Terminal input and operator-facing output |
| `utils.py` | Small validation and text helpers shared by the other modules |

Some choices worth calling out:

- **Random starting command sequence.** The ground station remembers the last
  ten command sequences across client restarts and ACKs duplicates without
  forwarding them. Starting at a random 32-bit value avoids the confusing
  "ACK but no response" case when the client is restarted.
- **Response correlation.** The response frame's ground station sequence is a
  ground station counter, not a command identifier. Responses are matched with
  the satellite correlation ID inside the payload.
- **Separate frame layers.** The ground station frame is big-endian and has a
  CRC32; the satellite frame is little-endian and has an 8-bit additive
  checksum. Mixing the layers would produce valid-looking but wrong traffic.
- **ACK-gated responses.** The client waits for the ACK first and starts the
  response window only once it arrives. A missing ACK is reported as a failure;
  a response that arrives later is ignored by correlation. This keeps the
  timeout stages clear without adding polling or lost-ACK recovery, which the
  assignment does not require.
- **Corrupt frames are dropped, not fatal.** The frame boundary is known from
  the length field, so an individual bad-CRC frame can be skipped safely. A bad
  magic or length field is treated as a protocol error.
- **Timeouts.** These are two explicit stages. The ACK must arrive within the
  ACK timeout (default 1 s); only then does the response get the response
  timeout (default 2 s). The ICD promises 100 ms for an ACK and 500 ms plus
  100 ms relay for a response, so the defaults leave room for a loaded mock. An
  ACKed command with no response can take the sum of both stages; a missing ACK
  fails after the first.
- **No retries or reconnect logic.** The assignment explicitly excludes
  automatic retries. A failed command is reported and the operator can issue
  the next one.
- **No async or threads.** Commands are handled one at a time; the session is a
  straightforward blocking state machine.

## Limitations

- No authentication or encryption; the mock is intended for local use.
- No persistent client state; the random command sequence is enough for this
  exercise but a production client would persist its sequence.
- A lost ACK is reported as a failure; the client does not attempt to recover a
  response without an ACK.
- The client does not automatically retry or reconnect.
- Timings involving ground station timestamps assume the ground station clock
  is consistent between the ACK and response frames. The total latency uses the
  client's monotonic clock and is not affected by wall-clock changes.
