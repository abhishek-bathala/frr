#!/usr/bin/env python3
# SPDX-License-Identifier: ISC

#
# fleet_arp_capture.py
# Part of NetDEF Topology Tests
#
# Copyright (c) 2026 by the FRR Capstone Program
#

"""
fleet_arp_capture.py: record every ARP frame seen in a namespace.

Run inside one topotest node by test_evpn_capstone_fleet_mobility.py
(FLEET_ARP_CAPTURE=on). It opens one AF_PACKET socket for ETH_P_ALL that
isn't bound to any interface and keeps only ARP frames (EtherType 0x0806),
so it sees ARP on every interface of the namespace, in both directions:
received frames and frames the namespace sends (PACKET_OUTGOING). A socket
for ETH_P_ARP alone wouldn't see outgoing frames. On a VXLAN device it
sees the inner frame.

Output: one JSON object per frame, one per line, on stdout:

  {"t": 1796229570.798474, "if": "vni1000", "dir": "out",
   "eth_src": "00:00:5e:00:01:01", "eth_dst": "ff:ff:ff:ff:ff:ff",
   "op": "request", "sha": "00:00:5e:00:01:01", "spa": "45.0.0.1",
   "tha": "00:00:00:00:00:00", "tpa": "45.0.0.12"}

"dir" is "out" for frames the namespace sent, "in" for everything else
(including frames a bridge forwards, which show up once per port they
cross). Times are time.time(), shared by every namespace.

It exits on its own after --duration seconds, so nobody has to signal a
process inside a namespace.
"""

import argparse
import json
import socket
import struct
import sys
import time

ETH_P_ALL = 0x0003
ETHERTYPE_ARP = b"\x08\x06"
PACKET_OUTGOING = 4
ARP = struct.Struct("!HHBBH6s4s6s4s")
OPS = {1: "request", 2: "reply"}


def mac(b):
    return ":".join("{:02x}".format(x) for x in b)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--duration", type=float, required=True)
    args = parser.parse_args()

    sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW,
                         socket.htons(ETH_P_ALL))
    sock.settimeout(0.2)
    end = time.time() + args.duration
    out = sys.stdout
    while time.time() < end:
        try:
            frame, addr = sock.recvfrom(2048)
        except socket.timeout:
            continue
        t = time.time()
        # AF_PACKET address: (ifname, proto, pkttype, hatype, hwaddr)
        ifname, pkttype = addr[0], addr[2]
        if len(frame) < 14 + ARP.size or frame[12:14] != ETHERTYPE_ARP:
            continue
        (_, _, _, _, op, sha, spa, tha, tpa) = ARP.unpack_from(frame, 14)
        out.write(json.dumps({
            "t": t,
            "if": ifname,
            "dir": "out" if pkttype == PACKET_OUTGOING else "in",
            "eth_dst": mac(frame[0:6]),
            "eth_src": mac(frame[6:12]),
            "op": OPS.get(op, str(op)),
            "sha": mac(sha), "spa": socket.inet_ntoa(spa),
            "tha": mac(tha), "tpa": socket.inet_ntoa(tpa),
        }, separators=(",", ":")) + "\n")
        # Flush every frame: the test stops this tool with SIGTERM, which
        # would drop anything still buffered.
        out.flush()
    out.flush()


if __name__ == "__main__":
    main()
