#!/usr/bin/env python3
# SPDX-License-Identifier: ISC
#
# arp_flood_tool.py
# Part of NetDEF Topology Tests
#
# Copyright (c) 2026 by the FRR Capstone Program
#

"""
arp_flood_tool.py: send a known number of ARP frames from a host.

Used by the ARP flooding topotests (through arp_flood_meter.py), which run
it inside a host's namespace. It sends broadcast ARP frames on a raw
AF_PACKET socket and does not wait for replies (the tests count replies
themselves with tc), so the number of frames sent is exact and does not
depend on the kernel's ARP retry logic.

It uses only the standard library (no scapy): a scapy import costs about
2.5 s of CPU and 69 MB per process, which is too much when 50 hosts send
at the same time in the scaled test.

Modes:

  request     one "who-has <target>" per target, per round
  gratuitous  one gratuitous ARP (sender IP == target IP == own IP) per round

Rounds are sent --rounds times. With --rate > 0, frames are paced at that
many frames per second; with --rate 0 they are sent as fast as possible.

Prints one JSON line: {"sent": <frames>, "elapsed": <seconds>}.
"""

import argparse
import json
import socket
import struct
import sys
import time

BROADCAST = b"\xff" * 6
ZERO_MAC = b"\x00" * 6
ETH_P_ARP = 0x0806
ARP_HDR = struct.pack("!HHBBH", 1, 0x0800, 6, 4, 1)  # Ethernet/IPv4, request


def _mac(text):
    return bytes(int(part, 16) for part in text.split(":"))


def build_frames(args):
    "Return the list of frames (bytes) for one round."
    if args.mode == "gratuitous":
        targets = [args.ip]
    else:
        targets = [t for t in args.targets.split(",") if t]
    src = _mac(args.mac)
    sip = socket.inet_aton(args.ip)
    eth = BROADCAST + src + struct.pack("!H", ETH_P_ARP)
    return [
        eth + ARP_HDR + src + sip + ZERO_MAC + socket.inet_aton(target)
        for target in targets
    ]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--iface", required=True)
    parser.add_argument("--mac", required=True, help="sender MAC")
    parser.add_argument("--ip", required=True, help="sender IPv4 address")
    parser.add_argument("--mode", choices=("request", "gratuitous"),
                        default="request")
    parser.add_argument("--targets", default="",
                        help="comma-separated target IPs (request mode)")
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--rate", type=float, default=0.0,
                        help="frames per second, 0 = unpaced")
    args = parser.parse_args()

    frames = build_frames(args)
    if not frames:
        print(json.dumps({"sent": 0, "elapsed": 0.0}))
        return 0

    sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW)
    sock.bind((args.iface, 0))
    interval = 1.0 / args.rate if args.rate > 0 else 0.0
    sent = 0
    start = time.monotonic()
    try:
        for _ in range(args.rounds):
            for frame in frames:
                if interval:
                    due = start + sent * interval
                    delay = due - time.monotonic()
                    if delay > 0:
                        time.sleep(delay)
                sock.send(frame)
                sent += 1
    finally:
        sock.close()
    print(json.dumps({"sent": sent,
                      "elapsed": round(time.monotonic() - start, 3)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
