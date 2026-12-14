"""Interactive terminal front end."""

from __future__ import annotations

import argparse
import shlex
import sys

from . import metrics, satellite
from .errors import (
    ClientError,
    ConnectionFailed,
    ConnectionLost,
)
from .session import CommandResult, Session
from .station import TcpLink
from .utils import normalize_label, positive_float

HELP = """\
Commands:
  ping                  send PING and wait for PONG
  metric                list the metrics known from the ICD
  metric <id|name>      send GET_METRIC (for example: metric 2, metric uptime)
  stats                 show session counters and timing information
  help                  show this text
  quit                  leave the client
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Send commands to the satellite through the ground station mock."
    )
    parser.add_argument("--host", default="127.0.0.1", help="ground station host")
    parser.add_argument("--command-port", type=int, default=5001)
    parser.add_argument("--ack-port", type=int, default=5002)
    parser.add_argument("--response-port", type=int, default=5003)
    parser.add_argument(
        "--ack-timeout",
        type=positive_float,
        default=1.0,
        help="seconds to wait for an ACK (default: 1.0)",
    )
    parser.add_argument(
        "--response-timeout",
        type=positive_float,
        default=2.0,
        help="seconds to wait for the satellite response (default: 2.0)",
    )
    return parser


def parse_metric_selector(selector: str) -> int | None:
    """Resolve an ID, hex ID or metric name to a metric ID, unknown
    numeric IDs are allowed on purpose for testing
    """
    text = normalize_label(selector)
    if not text:
        return None

    try:
        value = int(text, 0)
    except ValueError:
        metric = metrics.find_metric(text)
        return metric.id if metric is not None else None

    if 0 <= value <= 0xFF:
        return value
    return None


def format_result(result: CommandResult) -> str:
    lines = [f"OK    {result.label}"]

    if isinstance(result.response, satellite.Pong):
        lines.append("      pong received")
    elif isinstance(result.response, satellite.MetricResponse):
        metric = metrics.get_metric(result.response.metric_id)
        if metric is None:
            name = f"metric 0x{result.response.metric_id:02X}"
        else:
            name = metric.name
        value = metrics.format_value(
            result.response.metric_id, result.response.value)
        lines.append(f"      {name} = {value}")

    ack = f"{result.ack_latency_ms:.1f} ms"
    sat_latency = (
        "n/a"
        if result.satellite_latency_ms is None
        else f"{result.satellite_latency_ms} ms"
    )
    lines.append(
        f"      seq=0x{result.sequence:08X} "
        f"corr=0x{result.correlation_id:08X} "
        f"gsseq=0x{result.gs_response_sequence:08X} "
        f"ack={ack} sat={sat_latency} total={result.total_latency_ms:.1f} ms"
    )
    return "\n".join(lines)


def print_failure(exc: ClientError) -> None:
    print(f"FAILED  {exc}")


def print_banner(args: argparse.Namespace) -> None:
    print("Ground station client")
    print(f"  command  {args.host}:{args.command_port}")
    print(f"  ack      {args.host}:{args.ack_port}")
    print(f"  response {args.host}:{args.response_port}")
    print("Type 'help' for commands, 'quit' to exit.")


def run_repl(session: Session) -> int:
    while True:
        try:
            line = input("gs> ")
        except (EOFError, KeyboardInterrupt):
            print()
            return 0

        try:
            words = shlex.split(line)
        except ValueError as exc:
            print(f"could not parse input: {exc}")
            continue

        if not words:
            continue

        command = words[0].lower()
        if command in {"quit", "exit", "q"}:
            return 0
        if command == "help":
            print(HELP, end="")
            continue
        if command == "stats":
            print(session.stats.summary())
            continue

        if command == "ping":
            if len(words) != 1:
                print("usage: ping")
                continue
            try:
                print(format_result(session.ping()))
            except ConnectionLost:
                raise
            except ClientError as exc:
                print_failure(exc)
            continue

        if command == "metric":
            if len(words) == 1:
                print(metrics.table())
                continue

            selector = " ".join(words[1:])
            metric_id = parse_metric_selector(selector)
            if metric_id is None:
                print(f"unknown metric: {selector!r}")
                print(metrics.table())
                continue

            try:
                print(format_result(session.get_metric(metric_id)))
            except ConnectionLost:
                raise
            except ClientError as exc:
                print_failure(exc)
            continue

        print(f"unknown command: {command!r}; type 'help'")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        link = TcpLink.connect(
            host=args.host, command_port=args.command_port,
            ack_port=args.ack_port, response_port=args.response_port)
    except ConnectionFailed as exc:
        print(f"FAILED  {exc}", file=sys.stderr)
        return 1

    with link:
        session = Session(
            link, ack_timeout=args.ack_timeout, 
            response_timeout=args.response_timeout)
        print_banner(args)
        try:
            return run_repl(session)
        except KeyboardInterrupt:
            print("\nInterrupted", file=sys.stderr)
            return 130
        except ConnectionLost as exc:
            print(f"\nFAILED  {exc}", file=sys.stderr)
            return 1
