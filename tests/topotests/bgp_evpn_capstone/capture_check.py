#!/usr/bin/env python3
# SPDX-License-Identifier: ISC
#
# capture_check.py
# Part of NetDEF Topology Tests
#
# Copyright (c) 2026 by the FRR Capstone Program
#

"""
Follows each lost probe of test_evpn_capstone_ctrlr_mv_init.py through packet
captures taken on leaves (CAPTURE=on), to show where it was lost.

The captures are "tcpdump -i any -y LINUX_SLL2" files, one per leaf, holding
ICMP and VXLAN (UDP 4789) packets. A probe is an ICMP echo request to the
robot whose payload starts with (index, seq) as struct "!HI"; its answer is
the echo reply from the robot carrying the same payload. Each sighting
records the leaf, the interface (from the leaf's "ip -o link" listing taken
when the capture started), whether the packet was going out of that
interface, and for VXLAN packets the outer source and destination VTEPs.

For every lost probe the report says where its request was seen and what
happened to it at the robot's old leaf: whether it arrived there over VXLAN
after the old leaf had re-pointed the robot's MAC, and whether it then left
the old leaf at all (to the robot, or back into VXLAN). As a control, it also
checks every probe that reached the old leaf over VXLAN after that re-point,
lost or not.

Usable on its own:
    python3 capture_check.py <evidence dir>
where the evidence dir holds results.json, capture_<leaf>.pcap and
capture_<leaf>_links.txt.
"""

import json
import os
import re
import struct
import sys

LINKTYPE_LINUX_SLL2 = 276
PACKET_OUTGOING = 4
VXLAN_PORT = 4789


def _links(path):
    "Return {ifindex: name} from an 'ip -o link' listing."
    out = {}
    with open(path) as f:
        for line in f:
            m = re.match(r"(\d+):\s+([^:@\s]+)", line)
            if m:
                out[int(m.group(1))] = m.group(2)
    return out


def _icmp(ip, addrs):
    """Return (kind, robot_addr, seq) for an ICMP echo probe in an IPv4 packet,
    or None. kind is 'req' or 'rep'."""
    if len(ip) < 20 or ip[0] >> 4 != 4 or ip[9] != 1:
        return None
    ihl = (ip[0] & 0x0F) * 4
    icmp = ip[ihl:]
    if len(icmp) < 14 or icmp[0] not in (0, 8):
        return None
    seq = struct.unpack("!I", icmp[10:14])[0]
    if icmp[0] == 8:
        robot = ip[16:20]
        kind = "req"
    else:
        robot = ip[12:16]
        kind = "rep"
    robot = ".".join(str(b) for b in robot)
    if robot not in addrs:
        return None
    return kind, robot, seq


def read_capture(path, links, leaf, addrs, sightings):
    """Add every probe sighting in one capture to sightings:
    {(kind, robot, seq): [(t, leaf, ifname, outgoing, vtep_src, vtep_dst)]}."""
    with open(path, "rb") as f:
        head = f.read(24)
        if len(head) < 24:
            return 0
        magic = struct.unpack("<I", head[:4])[0]
        if magic in (0xA1B2C3D4, 0xA1B23C4D):
            endian = "<"
        else:
            endian = ">"
            magic = struct.unpack(">I", head[:4])[0]
        nano = magic == 0xA1B23C4D
        linktype = struct.unpack(endian + "I", head[20:24])[0]
        if linktype != LINKTYPE_LINUX_SLL2:
            raise ValueError("{}: link type {}, expected LINUX_SLL2 (276)".format(
                path, linktype))
        rec = struct.Struct(endian + "IIII")
        count = 0
        while True:
            hdr = f.read(16)
            if len(hdr) < 16:
                break
            sec, frac, incl, _ = rec.unpack(hdr)
            data = f.read(incl)
            if len(data) < 20:
                continue
            t = sec + frac / (1e9 if nano else 1e6)
            proto, _, ifindex, _, pkttype = struct.unpack("!HHIHB", data[:11])
            if proto != 0x0800:
                continue
            ip = data[20:]
            vtep_src = vtep_dst = None
            found = _icmp(ip, addrs)
            if found is None and len(ip) >= 20 and ip[9] == 17:
                ihl = (ip[0] & 0x0F) * 4
                udp = ip[ihl:]
                if len(udp) >= 8 and struct.unpack("!H", udp[2:4])[0] == VXLAN_PORT:
                    inner = udp[16:]
                    if len(inner) >= 14 and inner[12:14] == b"\x08\x00":
                        found = _icmp(inner[14:], addrs)
                        vtep_src = ".".join(str(b) for b in ip[12:16])
                        vtep_dst = ".".join(str(b) for b in ip[16:20])
            if found is None:
                continue
            sightings.setdefault(found, []).append(
                (t, leaf, links.get(ifindex, str(ifindex)), pkttype == PACKET_OUTGOING,
                 vtep_src, vtep_dst))
            count += 1
    return count


def _repoint(move):
    "When the old leaf's kernel pointed the robot's MAC at the new leaf."
    times = [t for t, leaf, what in move["chain"]
             if leaf == move["old"] and what.startswith("points")]
    return min(times) if times else None


def _fate_at(sight, leaf, vtep_of):
    """Summarise one leaf's sightings of a request: arrived over VXLAN (time),
    left to a robot port, left into VXLAN (to which leaf)."""
    arrived = [s[0] for s in sight if s[1] == leaf and s[2].startswith("vni") and not s[3]]
    to_robot = [s[2] for s in sight if s[1] == leaf and s[3] and s[2].startswith("eth-robot")]
    to_vxlan = sorted({vtep_of.get(s[5], s[5]) for s in sight
                       if s[1] == leaf and s[3] and s[4] is not None})
    return (min(arrived) if arrived else None), to_robot, to_vxlan


def analyze(evidence, leaves, vtep_of):
    """Return (report text, summary dict). leaves: the captured leaves;
    vtep_of: {vtep ip: leaf}."""
    with open(os.path.join(evidence, "results.json")) as f:
        results = json.load(f)
    robots = {r["name"]: r["addr"] for r in results["robots"]}
    addrs = set(robots.values())
    sightings = {}
    counts = {}
    for leaf in leaves:
        pcap = os.path.join(evidence, "capture_{}.pcap".format(leaf))
        links = _links(os.path.join(evidence, "capture_{}_links.txt".format(leaf)))
        counts[leaf] = read_capture(pcap, links, leaf, addrs, sightings)

    lines = ["Lost probes followed through the captures on {} ({})".format(
        ", ".join(leaves), ", ".join("{} {} sightings".format(l, n) for l, n in counts.items())),
        "Times are relative to the old leaf re-pointing the robot's MAC at the new leaf.", ""]
    verdicts = {}
    rows = []
    for move in results["moves"]:
        seqs = move.get("failed_seqs") or []
        if not seqs:
            continue
        addr = robots[move["robot"]]
        repoint = _repoint(move)
        for seq in seqs:
            req = sorted(sightings.get(("req", addr, seq), []))
            rep = sightings.get(("rep", addr, seq), [])
            sent = [s for s in req if s[1] == "leaf5" and s[3] and s[4] is not None]
            sent_to = sorted({vtep_of.get(s[5], s[5]) for s in sent})
            arr_old, robot_old, vx_old = _fate_at(req, move["old"], vtep_of)
            arr_new, robot_new, _ = _fate_at(req, move["new"], vtep_of)
            if not req:
                verdict = "not captured at all"
            elif robot_old or robot_new:
                verdict = "request reached the robot; reply {}".format(
                    "seen" if rep else "never seen")
            elif arr_old is not None and not vx_old:
                verdict = ("dropped at the old leaf (arrived over VXLAN, left by no "
                           "interface)")
            elif arr_old is not None and vx_old:
                verdict = "old leaf sent it back into VXLAN to {}".format(",".join(vx_old))
            elif sent and arr_old is None and arr_new is None:
                verdict = "left leaf5 but not seen arriving at the old or new leaf"
            else:
                verdict = "other"
            verdicts[verdict] = verdicts.get(verdict, 0) + 1
            rel = ("{:+.1f} ms".format((arr_old - repoint) * 1000)
                   if arr_old is not None and repoint else "-")
            rows.append("  {:9} move {:3} {}->{} seq {:7}  leaf5 sent it to {:12} "
                        "arrived at old leaf {:>10}  {}".format(
                            move["robot"], move["no"], move["old"], move["new"], seq,
                            ",".join(sent_to) or "-", rel, verdict))
    lines.append("Lost probes by verdict:")
    for verdict, n in sorted(verdicts.items(), key=lambda kv: -kv[1]):
        lines.append("  {:5}  {}".format(n, verdict))
    lines += ["", "Each lost probe:"] + rows

    # Control: every probe that reached the old leaf over VXLAN after the
    # re-point, during the 1 s after it.
    control = {"after_repoint": 0, "delivered": 0, "resent_vxlan": 0, "vanished": 0}
    by_robot = {}
    for move in results["moves"]:
        repoint = _repoint(move)
        if repoint is not None:
            by_robot.setdefault(robots[move["robot"]], []).append((repoint, move["old"]))
    for (kind, addr, seq), sight in sightings.items():
        if kind != "req":
            continue
        for repoint, old in by_robot.get(addr, []):
            arr, to_robot, to_vx = _fate_at(sight, old, vtep_of)
            if arr is None or not repoint <= arr < repoint + 1.0:
                continue
            control["after_repoint"] += 1
            if to_robot:
                control["delivered"] += 1
            elif to_vx:
                control["resent_vxlan"] += 1
            else:
                control["vanished"] += 1
    lines += ["", "Control: every probe that reached the old leaf over VXLAN within 1 s "
              "after it re-pointed the robot's MAC",
              "  {after_repoint} such probes: {delivered} sent on to a robot port, "
              "{resent_vxlan} sent back into VXLAN, {vanished} left by no interface".format(
                  **control)]
    return "\n".join(lines), {"verdicts": verdicts, "control": control,
                              "sightings": counts}


def main():
    evidence = sys.argv[1]
    with open(os.path.join(evidence, "capture_info.json")) as f:
        info = json.load(f)
    text, _ = analyze(evidence, info["leaves"], info["vtep_of"])
    print(text)


if __name__ == "__main__":
    main()
