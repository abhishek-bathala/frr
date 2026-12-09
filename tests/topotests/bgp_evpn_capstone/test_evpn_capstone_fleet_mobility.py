#!/usr/bin/env python
# SPDX-License-Identifier: ISC

#
# test_evpn_capstone_fleet_mobility.py
# Part of NetDEF Topology Tests
#
# Copyright (c) 2026 by the FRR Capstone Program
#

"""
test_evpn_capstone_fleet_mobility.py: every host on the original Capstone
fabric is a robot that moves between leaf1..leaf4 when the controller tells
it to, make-before-break.

The fabric is the original one from test_evpn_capstone.py: its topology,
dataplane setup and router configs are imported from that module, and its
bring-up checks run first, unchanged. Changes on top of it:

  * Wiring. The 8 VNI 1000 hosts (host11..host42) are the robots. Each keeps
    its original link to its home leaf (eth0) and gets one more link to each
    other robot leaf (eth-leafN on the robot, eth-<robot> on the leaf).
    FLEET_ROBOTS > 8 adds robots rbt009..rbtNNN (45.0.0.(100+NNN), MAC
    00:00:00:00:01:<NNN hex>), homes round-robin over leaf1..leaf4, wired
    the same way; the leaves and the controller stay as they are. Every
    access port on every leaf is bridged into br1000 and stays up for the
    whole run, like an access point (AP) that stays up when a robot leaves.
  * Radio. On the robot's side of each link, tc drop filters (ingress and
    egress, pref 10) stand for the robot being out of range of that AP. At
    the start only the home link's radio is on.
  * The controller (20.0.0.51 behind leaf5, VNI 2000) can't move: only leaf5
    has VNI 2000. It reaches the robots by routing over the L3VNI (VRF500).
  * Duplicate address detection is off by default (FLEET_DAD=off adds
    "no dup-addr-detection" to a copy of each leaf's frr.conf in the log
    directory). FRR's default flags a MAC after 5 moves in 180 s, which
    the robots' move rate exceeds.

The fleet (fleet_agent.py; its docstring lists every message field)

  The controller sends each robot a HOLD ("stay where you are") every
  FLEET_INSTRUCTION_INTERVAL, and a MOVE ("go to leafN's AP") when the
  robot's next move is due. It only sends to a robot whose position it
  knows: nothing before the robot's first POSITION report, and nothing from
  a MOVE until the POSITION report for that move. Robots never move on their
  own. A robot acknowledges every instruction with an ACK. MOVEs are resent
  until acknowledged.

  Moves are round-robin over leaf1 -> leaf2 -> leaf3 -> leaf4 -> leaf1, from
  each robot's home leaf. Each robot moves every FLEET_MOVE_INTERVAL seconds,
  and the robots are staggered evenly across that interval, so the fabric
  sees a steady move rate. A robot also stays at least FLEET_MIN_STAY seconds
  after its POSITION report before its next MOVE, so a robot that was
  unreachable for a while doesn't make its overdue move the moment it is
  reachable again. Before the first move, FLEET_BASELINE seconds of HOLDs
  measure the fabric with nothing moving.

  A move is make-before-break by default: radio on at the new AP, IP and
  default route to the new link, one ping to the gateway, FLEET_OVERLAP
  seconds on both links, radio off at the old AP, then POSITION. With
  FLEET_OLD_TX=off the robot stops transmitting on the old link once its IP
  has moved.

  With FLEET_MOVE_MODE=bbm a move is break-before-make: radio off at the old
  AP, which reports it (DISASSOC to an access-point program on the old leaf
  that deletes the robot's neighbor entry and bridge MAC, as the warehouse
  test's bbm mode does, so zebra withdraws the robot at once), FLEET_BBM_GAP
  seconds off the air (from radio off to radio on), radio on at the new AP,
  IP and default route to the new link, one ping to the gateway, then
  POSITION. Access ports stay up in both modes. Per move it also records the
  gap, when the old leaf dropped the robot, whether the new leaf still held
  zebra's copy of the robot's IP at the break, the race margin (new leaf's
  copy removed -> robot's radio on; negative = the robot arrived first) and
  when leaf5 withdrew the /32. The audit doesn't check the mobility sequence
  in this mode: a move whose withdraw arrived first starts again at 0.

What is measured

  * Per instruction: on time (ACK within FLEET_DEADLINE), late (ACK after
    it), no reply (the robot got it, no ACK came back) or lost (the robot
    never got it). "Missed" means anything but on time. The robot also
    records which link (leaf) each instruction arrived on.
  * Per move: MOVE attempts, time to ACK and to POSITION, then for the HOLDs
    after the controller learned the new position: how many were missed,
    and the time from POSITION to the first one delivered on time.
  * Per move, from kernel monitors on the leaves (ip -ts monitor neigh,
    bridge -timestamp monitor fdb, and ip -ts monitor route nexthop on
    leaf5): when the new leaf learned the MAC, when the old leaf pointed it
    at the new VTEP, whether the old leaf took the MAC back during the
    overlap (flip-flop), whether the new leaf held zebra's NOARP copy of
    the robot's IP when the robot arrived, when (and whether) it learned the
    IP itself, and when leaf5's /32 for the robot was withdrawn and when it
    pointed at the new leaf.
  * Leaf counters: tc flower counters (action continue, count only) for
    instruction packets (UDP 7000) per robot:
      leaf5:        eth-controller ingress (entered the fabric),
                    vni500 egress (sent into the L3VNI),
                    eth-controller egress for replies (UDP 7001) per robot
      leaf1..leaf4: vni500 ingress (arrived routed from leaf5),
                    vni1000 ingress / egress (bridged between leaves),
                    eth-<robot> egress (handed to that AP),
                    eth-<robot> ingress for replies (sent by the robot)
  * Final EVPN state per robot on every robot leaf: local/remote, VTEP,
    MAC-mobility sequence numbers, duplicate flag; leaf5's /32.
  * Where misses start: every instruction's round trip split at the kernel
    receive timestamps (SO_TIMESTAMPNS) into network legs and the time a
    datagram waited in a socket for a program to run; leaf5's /32 for the
    robot at send time against the leaves the robot was on; a one-second
    timeline of misses, moves in flight and machine load; the first miss
    of each kind.
  * Machine load (every FLEET_SAMPLE_INTERVAL): CPU busy/user/system/
    softirq, CPU by process group (robots, controller, zebra/bgpd per node),
    softirq rates, softnet drops; packets per interface and drop counters
    (links, UDP sockets) over the run.

Tests

  1. The bring-up checks from test_evpn_capstone.py.
  2. test_fleet_start_state: every robot is local on its home leaf, remote
     via that VTEP elsewhere, and leaf5 has its /32 via that VTEP.
  3. test_fleet_mobility: runs the fleet and reports the results.
  4. test_fleet_final_state: EVPN state at the end of the run, from a
     snapshot taken right after the controller finished.
  5. test_fleet_audit: anything left wrong after the moves, in the same
     snapshot: kernel neighbor entries and zebra's ARP cache on every robot
     leaf, the MAC and MAC+IP routes in leaf5's EVPN table (one each, from
     the right leaf, mobility sequence = moves made), and FRR error codes in
     the logs. Then again on a fresh snapshot: the robots are silent after
     the run, and once the neighbor table (one for all namespaces on this
     kernel) holds 128 or more entries, the kernel deletes a neighbor entry
     unused for 60 s, so a robot's IP can age out; a post-run neighbor
     monitor shows which robots aged out.

Results are reported, not enforced: the tests fail only when the
measurement itself is invalid. FLEET_ENFORCE=true also fails when any
instruction was missed. Output: printed tables (pytest -s) and, in
<logdir>/fleet/: fleet_results.json, fleet_moves.csv, fleet_load.json
(machine load samples), fleet_state.json (state snapshots), the raw
controller and robot logs, and the monitor output.

Environment variables
  FLEET_ROBOTS                number of robots, 8..154 (default 8)
  FLEET_MOVES                 moves per robot (default 8: two laps)
  FLEET_MOVE_INTERVAL         seconds between one robot's moves (default 10)
  FLEET_MIN_STAY              seconds a robot stays at a leaf after its
                              POSITION report before its next MOVE (default
                              FLEET_MOVE_INTERVAL)
  FLEET_INSTRUCTION_INTERVAL  seconds between HOLDs to one robot (default 0.1)
  FLEET_DEADLINE              max ACK round trip, seconds (default 0.1)
  FLEET_MOVE_MODE             "mbb" (default) or "bbm" (break-before-make)
  FLEET_OVERLAP               make-before-break overlap, seconds (default 0.5)
  FLEET_BBM_GAP               bbm: seconds from radio off at the old AP to
                              radio on at the new one (default 0.05, about a
                              fast Wi-Fi roam)
  FLEET_OLD_TX                "on" (default) or "off": robot transmits on
                              its old link during the overlap or not
  FLEET_DAD                   "off" (default) or "on" (FRR's default config)
  FLEET_BASELINE              seconds of HOLDs before the first move (10)
  FLEET_TAIL                  seconds of HOLDs after the last move (5)
  FLEET_STRAND                extra seconds the controller waits for a
                              robot that stops answering (default 30)
  FLEET_ENFORCE               "true" fails test_fleet_mobility on any miss
  FLEET_NICE                  nice value for the FRR daemons, controller and
                              robots (default -10, 0 = unchanged): the VM's
                              desktop otherwise takes CPU from them
  FLEET_SAMPLE_INTERVAL       seconds between machine load samples (0.5)
  FLEET_ARP_CAPTURE           "on" records every ARP frame on leaf1..leaf4
                              and on every robot (fleet_arp_capture.py) into
                              <logdir>/fleet/arp_<node>.jsonl (default off)

Run (inside frr-dev, from this directory):
  sudo -E python3 -m pytest -s -v test_evpn_capstone_fleet_mobility.py

The visualizer and route sampler from test_evpn_capstone.py are not
started: the sampler's vtysh polling adds load to bgpd while measuring.
"""

import csv
import datetime
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time

import pytest

# Save the Current Working Directory to find configuration files.
CWD = os.path.dirname(os.path.realpath(__file__))
sys.path.append(os.path.join(CWD, "../"))
sys.path.insert(0, CWD)

# pylint: disable=C0413
from lib import topotest  # noqa: E402
from lib.topogen import Topogen, get_topogen  # noqa: E402
from lib.topolog import logger  # noqa: E402

# The original fabric: topology, dataplane and helpers.
import test_evpn_capstone as base  # noqa: E402

# The original bring-up checks, run here unchanged and first.
from test_evpn_capstone import (  # noqa: E402,F401
    test_routers_running,
    test_bgp_underlay_established,
    test_evpn_sessions_established,
    test_evpn_vnis_present,
    test_evpn_type2_host_adjacencies,
    test_evpn_type2_routes_imported,
)

pytestmark = [pytest.mark.bgpd, pytest.mark.evpn]


def _env_float(name, default):
    return float(os.environ.get(name, default))


def _env_choice(name, default, choices):
    value = os.environ.get(name, default).lower()
    assert value in choices, "{}={} (want one of {})".format(
        name, value, choices)
    return value


MOVES = int(os.environ.get("FLEET_MOVES", "8"))
MOVE_INTERVAL = _env_float("FLEET_MOVE_INTERVAL", "10")
MIN_STAY = _env_float("FLEET_MIN_STAY", str(MOVE_INTERVAL))
INTERVAL = _env_float("FLEET_INSTRUCTION_INTERVAL", "0.1")
DEADLINE = _env_float("FLEET_DEADLINE", "0.1")
MOVE_MODE = _env_choice("FLEET_MOVE_MODE", "mbb", ("mbb", "bbm"))
BBM = MOVE_MODE == "bbm"
OVERLAP = _env_float("FLEET_OVERLAP", "0.5")
GAP = _env_float("FLEET_BBM_GAP", "0.05")
OLD_TX = _env_choice("FLEET_OLD_TX", "on", ("on", "off"))
DAD = _env_choice("FLEET_DAD", "off", ("on", "off"))
BASELINE = _env_float("FLEET_BASELINE", "10")
TAIL = _env_float("FLEET_TAIL", "5")
STRAND = _env_float("FLEET_STRAND", "30")
ENFORCE = _env_choice("FLEET_ENFORCE", "false", ("true", "false")) == "true"
ARP_CAPTURE = _env_choice("FLEET_ARP_CAPTURE", "off", ("on", "off")) == "on"
NUM_ROBOTS = int(os.environ.get("FLEET_ROBOTS", "8"))
SAMPLE_INTERVAL = _env_float("FLEET_SAMPLE_INTERVAL", "0.5")
# Scheduling priority (nice) for everything in the experiment: the FRR
# daemons, the controller and the robots. The VM that runs the topotest also
# runs a desktop (VS Code, GNOME Shell) that used 1-2.6 CPUs during runs; at
# the default -10 the experiment gets the CPU first. 0 leaves it alone.
NICE = int(os.environ.get("FLEET_NICE", "-10"))
# The controller stands for a separate machine serving every robot: it gets
# 5 more points of priority than the robots.
CONTROLLER_NICE = NICE - 5 if NICE else 0
TRACE = _env_choice("FLEET_TRACE", "off", ("on", "off")) == "on"

AGENT = os.path.join(CWD, "fleet_agent.py")
ARP_CAPTURE_TOOL = os.path.join(CWD, "fleet_arp_capture.py")
INSTR_PORT = 7000
REPLY_PORT = 7001
RADIO_PREF = 10

ROBOT_VNI = 1000
ROBOT_BR = "br{}".format(ROBOT_VNI)
ROBOT_LEAVES = [leaf for leaf, spec in base.LEAVES.items()
                if spec["l2vni"] == ROBOT_VNI]
CONTROLLER = "controller"
CONTROLLER_LEAF = "leaf5"
CONTROLLER_ADDR = base.LEAVES[CONTROLLER_LEAF]["hosts"][CONTROLLER][0].split(
    "/")[0]
VTEP_LEAF = {spec["lo"]: leaf for leaf, spec in base.LEAVES.items()}


# Extra robots (FLEET_ROBOTS > 8): rbtNNN, NNN = robot number 9..N,
# 45.0.0.(100+NNN), MAC 00:00:00:00:01:<NNN in hex>, homes round-robin over
# leaf1..leaf4. 45.0.0.255 is broadcast, so N <= 154.
EXTRA_PREFIX = "rbt"
MAX_ROBOTS = 154


def _robots():
    """Every VNI 1000 host is a robot, in base.LEAVES order, then the extra
    robots up to FLEET_ROBOTS."""
    robots = []
    for leaf in ROBOT_LEAVES:
        spec = base.LEAVES[leaf]
        for host, (ip, mac) in spec["hosts"].items():
            robots.append({
                "name": host,
                "index": len(robots),
                "ip": ip,
                "addr": ip.split("/")[0],
                "mac": mac,
                "gw": spec["gw"],
                "home": leaf,
                "extra": False,
                "ifaces": {lf: ("eth0" if lf == leaf else "eth-{}".format(lf))
                           for lf in ROBOT_LEAVES},
            })
    assert len(robots) <= NUM_ROBOTS <= MAX_ROBOTS, \
        "FLEET_ROBOTS must be {}..{}".format(len(robots), MAX_ROBOTS)
    while len(robots) < NUM_ROBOTS:
        num = len(robots) + 1
        leaf = ROBOT_LEAVES[(num - 1) % len(ROBOT_LEAVES)]
        spec = base.LEAVES[leaf]
        prefix = spec["svi"].split("/")[1]
        addr = "45.0.0.{}".format(100 + num)
        robots.append({
            "name": "{}{:03d}".format(EXTRA_PREFIX, num),
            "index": len(robots),
            "ip": "{}/{}".format(addr, prefix),
            "addr": addr,
            "mac": "00:00:00:00:01:{:02x}".format(num),
            "gw": spec["gw"],
            "home": leaf,
            "extra": True,
            "ifaces": {lf: ("eth0" if lf == leaf else "eth-{}".format(lf))
                       for lf in ROBOT_LEAVES},
        })
    return robots


ROBOTS = _robots()
ROBOT_BY_NAME = {r["name"]: r for r in ROBOTS}

RESULTS = {}
# Snapshots of the fabric state: "end" (run end), "late" (audit).
STATE = {}


def _announce(msg):
    print("[fleet] {}".format(msg), flush=True)
    logger.info(msg)


def _fleet_dir(tgen):
    path = os.path.join(tgen.logdir, "fleet")
    os.makedirs(path, exist_ok=True)
    return path


# ---------------------------------------------------------------------------
# Topology and setup
# ---------------------------------------------------------------------------


def build_topo(tgen):
    """The original fabric, plus the extra robots, plus a link from every
    robot to every robot leaf."""
    base.build_topo(tgen)
    for r in ROBOTS:
        if r["extra"]:
            tgen.add_host(r["name"], r["ip"], "via {}".format(r["gw"]))
            # eth0 first: the home link, as for the original hosts.
            tgen.add_link(tgen.gears[r["name"]], tgen.gears[r["home"]],
                          "eth0", "eth-{}".format(r["name"]))
        for leaf, iface in r["ifaces"].items():
            if leaf == r["home"]:
                continue  # the eth0 link
            tgen.add_link(
                tgen.gears[r["name"]],
                tgen.gears[leaf],
                iface,
                "eth-{}".format(r["name"]),
            )


def _radio_off_cmd(iface):
    return (
        "tc filter add dev {i} ingress pref {p} matchall action drop && "
        "tc filter add dev {i} egress pref {p} matchall action drop"
    ).format(i=iface, p=RADIO_PREF)


def _setup_robot(tgen, r):
    "Radio off on every link but the home one; IP and MAC as in the original."
    host = tgen.net[r["name"]]
    for leaf, iface in r["ifaces"].items():
        host.cmd_raises("tc qdisc add dev {} clsact".format(iface))
        if leaf != r["home"]:
            host.cmd_raises(_radio_off_cmd(iface))
        host.cmd_raises("ip link set dev {} address {}".format(iface, r["mac"]))
    # topogen puts a host's IP and default route on its alphabetically first
    # interface, and "eth-leafN" sorts before "eth0". Put them on eth0.
    for leaf, iface in r["ifaces"].items():
        if leaf != r["home"]:
            host.cmd_raises("ip addr flush dev {}".format(iface))
    host.cmd_raises("ip addr replace {} dev eth0".format(r["ip"]))
    host.cmd_raises("ip route replace default via {} dev eth0".format(r["gw"]))
    for iface in r["ifaces"].values():
        host.cmd_raises("ip link set {} up".format(iface))


def _frr_config_path(tgen, rname):
    "With FLEET_DAD=off, a copy of the leaf's frr.conf with DAD off."
    path = os.path.join(CWD, "{}/frr.conf".format(rname))
    if DAD == "on" or rname not in base.LEAVES:
        return path
    with open(path) as f:
        config = f.read()
    anchor = "  advertise-all-vni\n"
    assert anchor in config, path
    config = config.replace(anchor, anchor + "  no dup-addr-detection\n", 1)
    out = os.path.join(tgen.logdir, "{}-fleet-frr.conf".format(rname))
    with open(out, "w") as f:
        f.write(config)
    return out


def setup_module(mod):
    "Sets up the pytest environment"
    tgen = Topogen(build_topo, mod.__name__)
    tgen.start_topology()

    # Robots first, so the extra links are silent before the leaves bridge
    # them.
    for r in ROBOTS:
        _setup_robot(tgen, r)

    for leaf, spec in base.LEAVES.items():
        logger.info("Programming EVPN dataplane on %s", leaf)
        base._setup_leaf_dataplane(tgen, leaf, spec)
    for leaf in ROBOT_LEAVES:
        for r in ROBOTS:
            # base bridges only the original hosts' home ports.
            if r["home"] != leaf or r["extra"]:
                tgen.net[leaf].cmd_raises(
                    "ip link set eth-{h} master {br}; ip link set eth-{h} up"
                    .format(h=r["name"], br=ROBOT_BR))

    mac = base.LEAVES[CONTROLLER_LEAF]["hosts"][CONTROLLER][1]
    tgen.net[CONTROLLER].cmd_raises(
        "ip link set dev eth0 address {}".format(mac))

    for rname, router in tgen.routers().items():
        logger.info("Loading router %s", rname)
        router.load_frr_config(_frr_config_path(tgen, rname))

    tgen.start_router()
    _renice_frr(tgen)


FRR_DAEMONS = ("zebra", "bgpd", "staticd", "mgmtd", "watchfrr")


def _daemon_dir(pid):
    """The topotest node directory a daemon belongs to: its working
    directory, or the directory of a file it has open (its log), or None."""
    try:
        paths = [os.readlink("/proc/{}/cwd".format(pid))]
    except OSError:
        return None
    try:
        for fd in os.listdir("/proc/{}/fd".format(pid)):
            try:
                paths.append(os.path.dirname(
                    os.readlink("/proc/{}/fd/{}".format(pid, fd))))
            except OSError:
                pass
    except OSError:
        pass
    for path in paths:
        if path.startswith("/tmp/topotests/"):
            return path
    return None


def _renice_frr(tgen):
    "Give this topology's FRR daemons the FLEET_NICE priority."
    if not NICE:
        return
    done = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open("/proc/{}/comm".format(pid)) as f:
                comm = f.read().strip()
            if comm not in FRR_DAEMONS:
                continue
        except OSError:
            continue
        cwd = _daemon_dir(pid)
        if not cwd or not cwd.startswith(tgen.logdir):
            continue
        os.setpriority(os.PRIO_PROCESS, int(pid), NICE)
        done.append("{}@{}".format(comm, os.path.basename(cwd)))
    logger.info("FRR daemons at nice %d: %s", NICE, " ".join(sorted(done)))
    RESULTS["reniced"] = sorted(done)


def _nice_prefix(value=None):
    value = NICE if value is None else value
    return ["nice", "-n", str(value)] if value else []


def teardown_module(mod):
    "Teardown the pytest environment"
    tgen = get_topogen()
    tgen.stop_topology()


# ---------------------------------------------------------------------------
# EVPN state helpers
# ---------------------------------------------------------------------------


def _mac_info(tgen, leaf, r):
    out = tgen.gears[leaf].vtysh_cmd(
        "show evpn mac vni {} mac {} json".format(ROBOT_VNI, r["mac"]),
        isjson=True)
    info = (out or {}).get(r["mac"], out)
    if not isinstance(info, dict) or "type" not in info:
        return None
    return info


def _leaf5_host_route(tgen, r):
    "Return the VTEP leaf5's BGP /32 for the robot points at, or None."
    prefix = "{}/32".format(r["addr"])
    out = tgen.gears[CONTROLLER_LEAF].vtysh_cmd(
        "show ip route vrf {} {} json".format(base.TENANT_VRF, prefix),
        isjson=True)
    for entry in (out or {}).get(prefix, []):
        if entry.get("protocol") != "bgp":
            continue
        for nh in entry.get("nexthops", []):
            if nh.get("ip"):
                return nh["ip"]
    return None


def _robot_at(tgen, r, leaf):
    "None if EVPN everywhere says the robot is on leaf, else a message."
    vtep = base.LEAVES[leaf]["lo"]
    for lf in ROBOT_LEAVES:
        info = _mac_info(tgen, lf, r)
        if info is None:
            return "{}: no MAC entry for {}".format(lf, r["name"])
        if lf == leaf:
            if info.get("type") != "local":
                return "{}: {} is {} (want local)".format(
                    lf, r["name"], info.get("type"))
        elif info.get("type") != "remote" or info.get("remoteVtep") != vtep:
            return "{}: {} is {} via {} (want remote via {})".format(
                lf, r["name"], info.get("type"), info.get("remoteVtep"), vtep)
    via = _leaf5_host_route(tgen, r)
    if via != vtep:
        return "leaf5: /32 for {} via {} (want {})".format(r["name"], via, vtep)
    return None


def _dad_state(tgen):
    state = {}
    for leaf in base.LEAVES:
        out = tgen.gears[leaf].vtysh_cmd("show evpn json", isjson=True)
        state[leaf] = (out or {}).get("isDuplicateAddrDetection")
    return state


# ---------------------------------------------------------------------------
# Leaf counters
# ---------------------------------------------------------------------------

# (node, dev, direction, match). Match "dst": instructions to the robot (UDP
# 7000); "src": replies from the robot (UDP 7001). On a shared device, one
# flower filter per robot, all at pref COUNTER_PREF with handle = robot index
# + 1: same pref and same keys means one flower table with a hash lookup, so
# the cost per packet doesn't grow with the number of robots.
COUNTER_PREF = 100


def _counter_specs():
    specs = []
    specs.append(("leaf5_in", CONTROLLER_LEAF, "eth-" + CONTROLLER, "ingress",
                  "dst"))
    specs.append(("leaf5_l3vni_out", CONTROLLER_LEAF,
                  "vni{}".format(base.L3VNI), "egress", "dst"))
    specs.append(("leaf5_replies_out", CONTROLLER_LEAF, "eth-" + CONTROLLER,
                  "egress", "src"))
    for leaf in ROBOT_LEAVES:
        specs.append(("l3vni_in", leaf, "vni{}".format(base.L3VNI),
                      "ingress", "dst"))
        specs.append(("l2vni_in", leaf, "vni{}".format(ROBOT_VNI), "ingress",
                      "dst"))
        specs.append(("l2vni_out", leaf, "vni{}".format(ROBOT_VNI), "egress",
                      "dst"))
        specs.append(("ap_out", leaf, "eth-{robot}", "egress", "dst"))
        specs.append(("ap_replies_in", leaf, "eth-{robot}", "ingress", "src"))
    return specs


def _filter_cmd(dev, direction, match, r):
    "One tc batch line (no leading 'tc')."
    if match == "dst":
        key = "dst_ip {} ip_proto udp dst_port {}".format(r["addr"], INSTR_PORT)
    else:
        key = "src_ip {} ip_proto udp dst_port {}".format(r["addr"], REPLY_PORT)
    return ("filter add dev {dev} {dir} pref {pref} handle {h} protocol ip "
            "flower {key} action continue".format(
                dev=dev, dir=direction, pref=COUNTER_PREF, h=r["index"] + 1,
                key=key))


def _install_counters(tgen):
    "All counters, one tc -batch per node."
    batches = {}
    qdiscs = set()
    for _, node, dev, direction, match in _counter_specs():
        lines = batches.setdefault(node, [])
        for r in ROBOTS:
            d = dev.format(robot=r["name"])
            if (node, d) not in qdiscs:
                lines.append("qdisc add dev {} clsact".format(d))
                qdiscs.add((node, d))
            lines.append(_filter_cmd(d, direction, match, r))
    for node, lines in batches.items():
        path = os.path.join(tgen.logdir, "fleet_counters_{}.tc".format(node))
        with open(path, "w") as f:
            f.write("\n".join(lines) + "\n")
        tgen.net[node].cmd_raises("tc -batch {}".format(path))


def _read_filter_packets(tgen, node, dev, direction):
    "Return {handle: packets} for one device and direction."
    out = tgen.net[node].cmd(
        "tc -s -j filter show dev {} {}".format(dev, direction))
    counts = {}
    try:
        entries = json.loads(out)
    except ValueError:
        return None
    for entry in entries:
        if entry.get("pref") != COUNTER_PREF:
            continue
        opts = entry.get("options", {})
        handle = opts.get("handle")
        for action in opts.get("actions", []):
            counts[handle] = counts.get(handle, 0) + \
                action.get("stats", {}).get("packets", 0)
    return counts


def _read_counters(tgen):
    "Return {robot: {name: {node: packets}}}."
    cache = {}
    result = {r["name"]: {} for r in ROBOTS}
    for name, node, dev, direction, _ in _counter_specs():
        for r in ROBOTS:
            d = dev.format(robot=r["name"])
            key = (node, d, direction)
            if key not in cache:
                cache[key] = _read_filter_packets(tgen, node, d, direction)
            counts = cache[key]
            value = None if counts is None else counts.get(
                r["index"] + 1, 0)
            result[r["name"]].setdefault(name, {})[node] = value
    return result


def _counter_delta(before, after):
    delta = {}
    for robot, names in after.items():
        delta[robot] = {}
        for name, nodes in names.items():
            delta[robot][name] = {
                node: (None if v is None or before[robot][name][node] is None
                       else v - before[robot][name][node])
                for node, v in nodes.items()}
    return delta


# ---------------------------------------------------------------------------
# Kernel monitors
# ---------------------------------------------------------------------------

TS_IP = re.compile(r"^\[(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+)\]\s?(.*)$")
TS_BRIDGE = re.compile(r"^Timestamp: (.+?) (\d+) usec$")


class _Monitors:
    """Timestamped netlink monitors on the leaves.

    They run under "timeout" and are stopped with pkill at the end, so the
    test never depends on a signal reaching a process inside a namespace.
    They write straight to files: a pipe that nobody reads until the end
    fills up (64 KiB) and stalls the monitor.
    """

    def __init__(self, tgen, seconds, outdir):
        self.tgen = tgen
        self.seconds = int(seconds)
        self.outdir = outdir
        self.procs = []
        self.snapshots = {}

    def _raw_path(self, node, label):
        return os.path.join(self.outdir, "{}_{}.raw".format(node, label))

    def _start(self, node, label, cmd):
        with open(self._raw_path(node, label), "w") as f:
            proc = self.tgen.net[node].popen(
                ["timeout", str(self.seconds)] + cmd,
                stdout=f,
                stderr=subprocess.STDOUT,
            )
        self.procs.append((node, label, proc))

    def start(self):
        for leaf in ROBOT_LEAVES:
            self._start(leaf, "neigh", ["ip", "-ts", "monitor", "neigh"])
            # iproute2 5.15's bridge has -timestamp but not -ts.
            self._start(leaf, "fdb", ["bridge", "-timestamp", "monitor", "fdb"])
        self._start(CONTROLLER_LEAF, "route",
                    ["ip", "-ts", "monitor", "route", "nexthop"])
        time.sleep(0.5)  # let them subscribe
        t = time.time()
        for leaf in ROBOT_LEAVES:
            self.snapshots[(leaf, "neigh")] = (
                t, self.tgen.net[leaf].cmd("ip neigh show dev " + ROBOT_BR))
            self.snapshots[(leaf, "fdb")] = (
                t, self.tgen.net[leaf].cmd("bridge fdb show"))
        self.snapshots[(CONTROLLER_LEAF, "route")] = (
            t, self.tgen.net[CONTROLLER_LEAF].cmd(
                "ip nexthop show; ip route show table {}".format(base.L3VNI)))

    def finish(self):
        outdir = self.outdir
        # The [r] keeps pkill from matching the shell that runs it.
        nodes = sorted({node for node, _, _ in self.procs})
        for node in nodes:
            self.tgen.net[node].cmd(
                "pkill -f 'ip -ts monito[r]' ; "
                "pkill -f 'bridge -timestamp monito[r]'")
        events = {}
        for node, label, proc in self.procs:
            try:
                proc.wait(timeout=self.seconds + 10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            raw = self._raw_path(node, label)
            with open(raw, errors="replace") as f:
                out = f.read()
            os.remove(raw)
            t_snap, snap = self.snapshots[(node, label)]
            with open(os.path.join(outdir, "{}_{}.txt".format(node, label)),
                      "w") as f:
                f.write("# snapshot at {:.6f} ({})\n{}\n# monitor\n{}".format(
                    t_snap, time.strftime("%H:%M:%S", time.localtime(t_snap)),
                    snap, out))
            evs = [(t_snap, line.strip()) for line in snap.splitlines()
                   if line.strip()]
            evs += _parse_bridge(out) if label == "fdb" else _parse_ip(out)
            # Stable sort: the snapshot is the truth at its own time.
            events[(node, label)] = sorted(evs, key=lambda e: e[0])
        return events


def _parse_ip(text):
    "Parse ip -ts monitor output into [(t, line)]."
    events = []
    for line in text.splitlines():
        m = TS_IP.match(line)
        if m:
            t = datetime.datetime.strptime(
                m.group(1), "%Y-%m-%dT%H:%M:%S.%f").timestamp()
            events.append((t, m.group(2).strip()))
    return events


def _parse_bridge(text):
    "Parse bridge -timestamp monitor output into [(t, line)]."
    events = []
    t = None
    for line in text.splitlines():
        m = TS_BRIDGE.match(line.strip())
        if m:
            stamp = " ".join(m.group(1).split())
            t = datetime.datetime.strptime(
                stamp, "%a %b %d %H:%M:%S %Y").timestamp() + \
                int(m.group(2)) / 1e6
            continue
        if t is not None and line.strip():
            events.append((t, line.strip()))
    return events


# ---------------------------------------------------------------------------
# System load and drop counters
# ---------------------------------------------------------------------------

CLK_TCK = os.sysconf("SC_CLK_TCK")


class _Sampler:
    """Every SAMPLE_INTERVAL: CPU use of the whole machine and by process
    group, load average, free memory, and softnet backlog drops. /proc/stat,
    /proc/<pid>/stat and /proc/net/softnet_stat are not per namespace, so
    this sees every node. Runs as a thread in the test process."""

    def __init__(self, interval):
        self.interval = interval
        self.samples = []
        self.stop = threading.Event()
        self.groups = {}  # pid -> group name
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _group(self, pid):
        g = self.groups.get(pid)
        if g is not None:
            return g
        try:
            with open("/proc/{}/cmdline".format(pid), "rb") as f:
                cmd = f.read().replace(b"\0", b" ").decode(errors="replace")
            with open("/proc/{}/comm".format(pid)) as f:
                comm = f.read().strip()
        except OSError:
            return None
        if "fleet_agent.py controller" in cmd:
            g = "controller"
        elif "fleet_agent.py robot" in cmd:
            g = "robots"
        elif comm in ("zebra", "bgpd"):
            d = _daemon_dir(pid)
            g = "{}@{}".format(comm, os.path.basename(d) if d else "?")
        elif comm.startswith("ksoftirqd"):
            g = "ksoftirqd"
        elif comm in ("tc", "ip", "ping", "sh", "bash", "timeout"):
            g = "robot_cmds"  # tc/ip/ping during moves, monitors, shells
        else:
            g = "other"
        self.groups[pid] = g
        return g

    def _read(self):
        t = time.time()
        with open("/proc/stat") as f:
            cpu = [int(x) for x in f.readline().split()[1:]]
        per = {}
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                with open("/proc/{}/stat".format(pid)) as f:
                    fields = f.read().rsplit(")", 1)[1].split()
            except (OSError, IndexError):
                continue
            g = self._group(pid)
            if g is None:
                continue
            # utime + stime are fields 14 and 15 (1-based) of stat; after
            # the ")" split, field 3 is index 0.
            per[pid] = (g, int(fields[11]) + int(fields[12]))
        with open("/proc/loadavg") as f:
            load1 = float(f.read().split()[0])
        avail = None
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    avail = int(line.split()[1]) // 1024
        sirq = {}
        with open("/proc/softirqs") as f:
            for line in f.read().splitlines()[1:]:
                cols = line.split()
                sirq[cols[0].rstrip(":")] = sum(int(x) for x in cols[1:])
        drops = squeeze = 0
        with open("/proc/net/softnet_stat") as f:
            for line in f:
                cols = line.split()
                drops += int(cols[1], 16)
                squeeze += int(cols[2], 16)
        return t, cpu, per, load1, avail, drops, squeeze, sirq

    def _run(self):
        prev = self._read()
        while not self.stop.wait(self.interval):
            cur = self._read()
            t0, cpu0, per0, _, _, drops0, sq0, sirq0 = prev
            t1, cpu1, per1, load1, avail, drops1, sq1, sirq1 = cur
            d = [b - a for a, b in zip(cpu0, cpu1)]
            total = sum(d) or 1
            # user nice system idle iowait irq softirq steal ...
            busy = 1.0 - (d[3] + d[4]) / total
            dt = t1 - t0
            groups = {}
            for pid, (g, ticks) in per1.items():
                old = per0.get(pid)
                delta = ticks - (old[1] if old else 0) if old else 0
                if delta > 0:
                    groups[g] = groups.get(g, 0) + delta
            self.samples.append({
                "t": t1,
                "busy": round(busy, 3),
                "user": round(d[0] / total, 3),
                "system": round(d[2] / total, 3),
                "softirq": round(d[6] / total, 3),
                # softirq runs per second, by type, all CPUs.
                "softirqs": {k: round((v - sirq0.get(k, 0)) / dt)
                             for k, v in sirq1.items()
                             if k in ("NET_RX", "NET_TX", "TIMER", "RCU",
                                      "SCHED", "HRTIMER")},
                "steal": round(d[7] / total, 3) if len(d) > 7 else None,
                # CPUs' worth of time used by each group in the interval.
                "groups": {g: round(v / CLK_TCK / dt, 3)
                           for g, v in groups.items()},
                "load1": load1,
                "mem_avail_mb": avail,
                "softnet_drops": drops1 - drops0,
                "softnet_squeeze": sq1 - sq0,
            })
            prev = cur

    def start(self):
        self.thread.start()

    def finish(self):
        self.stop.set()
        self.thread.join(5)
        return self.samples


def _udp_stats(node):
    "The Udp: counters from a node's /proc/net/snmp."
    out = node.cmd("cat /proc/net/snmp")
    rows = [ln.split() for ln in out.splitlines() if ln.startswith("Udp:")]
    if len(rows) < 2:
        return {}
    return {k: int(v) for k, v in zip(rows[0][1:], rows[1][1:])}


def _link_drops(node):
    """{dev: [rx_dropped, tx_dropped, rx_packets, tx_packets]} for a node's
    interfaces."""
    out = node.cmd("ip -s -j link show")
    try:
        links = json.loads(out)
    except ValueError:
        return {}
    res = {}
    for ln in links:
        st = ln.get("stats64") or ln.get("stats") or {}
        res[ln.get("ifname")] = [st.get("rx", {}).get("dropped", 0),
                                 st.get("tx", {}).get("dropped", 0),
                                 st.get("rx", {}).get("packets", 0),
                                 st.get("tx", {}).get("packets", 0)]
    return res


def _arp_cache_stats():
    "Neighbor table counters (one table for every namespace), summed."
    try:
        with open("/proc/net/stat/arp_cache") as f:
            lines = f.read().split("\n")
    except OSError:
        return {}
    keys = lines[0].split()
    tot = {}
    for line in lines[1:]:
        if not line.strip():
            continue
        for k, v in zip(keys, line.split()):
            if k != "entries":
                tot[k] = tot.get(k, 0) + int(v, 16)
            else:
                tot[k] = int(v, 16)
    return tot


def _net_stats(tgen):
    "Drop-related counters, to diff before and after the run."
    nodes = (list(tgen.routers()) + [CONTROLLER]
             + [r["name"] for r in ROBOTS])
    return {
        "t": time.time(),
        "udp": {name: _udp_stats(tgen.net[name])
                for name in [CONTROLLER] + [r["name"] for r in ROBOTS]},
        "links": {n: _link_drops(tgen.net[n]) for n in nodes},
        "arp_cache": _arp_cache_stats(),
    }


def _net_stats_delta(before, after):
    "Only the counters that changed."
    out = {"udp": {}, "links": {}, "arp_cache": {}, "busiest_links": [],
           "packets_per_node": {}}
    dt = max(1e-6, after["t"] - before["t"])
    for name, st in after["udp"].items():
        d = {k: v - before["udp"].get(name, {}).get(k, 0)
             for k, v in st.items()
             if k in ("InErrors", "RcvbufErrors", "SndbufErrors", "NoPorts",
                      "InCsumErrors")}
        d = {k: v for k, v in d.items() if v}
        if d:
            out["udp"][name] = d
    busiest = []
    for node, devs in after["links"].items():
        tot = 0
        for dev, vals in devs.items():
            b = before["links"].get(node, {}).get(dev, [0, 0, 0, 0])
            rx, tx, rxp, txp = vals
            if rx - b[0] or tx - b[1]:
                out["links"].setdefault(node, {})[dev] = [rx - b[0],
                                                          tx - b[1]]
            if dev == "lo":
                continue
            prx, ptx = rxp - b[2], txp - b[3]
            tot += prx + ptx
            busiest.append([node, dev, round(prx / dt), round(ptx / dt)])
        out["packets_per_node"][node] = round(tot / dt)
    busiest.sort(key=lambda x: -(x[2] + x[3]))
    out["busiest_links"] = busiest[:20]  # packets/s rx, tx
    for k, v in after["arp_cache"].items():
        if k == "entries":
            out["arp_cache"][k] = v
        elif v - before["arp_cache"].get(k, 0):
            out["arp_cache"][k] = v - before["arp_cache"].get(k, 0)
    return out


def _load_summary(samples, t_moves_start, t_last, records=None):
    """Mean and max machine load per phase, and the busiest groups.

    controller_ms_per_instr (controller CPU time per instruction sent) is a
    machine-speed check: the controller does the same work per instruction
    at any fleet size, so a much higher value means slow CPUs (the VM's
    host was busy), not more work."""
    phases = {"baseline": [], "moves": []}
    for x in samples:
        if t_moves_start is None or x["t"] < t_moves_start:
            phases["baseline"].append(x)
        elif t_last is None or x["t"] <= t_last:
            phases["moves"].append(x)
    res = {}
    for ph, xs in phases.items():
        if not xs:
            continue
        groups = {}
        for x in xs:
            for g, v in x["groups"].items():
                groups[g] = groups.get(g, 0) + v
        top = sorted(groups.items(), key=lambda kv: -kv[1])[:8]
        res[ph] = {
            "samples": len(xs),
            "busy_mean": round(sum(x["busy"] for x in xs) / len(xs), 3),
            "busy_max": max(x["busy"] for x in xs),
            "load1_max": max(x["load1"] for x in xs),
            "mem_avail_min_mb": min(x["mem_avail_mb"] or 0 for x in xs),
            "softnet_drops": sum(x["softnet_drops"] for x in xs),
            "softnet_squeeze": sum(x["softnet_squeeze"] for x in xs),
            "cpus_by_group_mean": {g: round(v / len(xs), 3) for g, v in top},
        }
        if records:
            lo = xs[0]["t"] - SAMPLE_INTERVAL
            hi = xs[-1]["t"]
            n = sum(1 for x in records if lo <= x["t_sent"] < hi)
            ctl_s = sum(x["groups"].get("controller", 0) * SAMPLE_INTERVAL
                        for x in xs)
            res[ph]["instr_per_s"] = round(n / max(1e-6, hi - lo), 1)
            res[ph]["controller_ms_per_instr"] = (
                round(ctl_s * 1000 / n, 3) if n else None)
    return res


# ---------------------------------------------------------------------------
# Fleet run
# ---------------------------------------------------------------------------


def _start_arp_captures(tgen, seconds, outdir):
    "Record every ARP frame on the robot leaves and the robots."
    procs = {}
    for node in ROBOT_LEAVES + [r["name"] for r in ROBOTS]:
        # Straight to a file: an unread pipe fills up and stalls the tool.
        with open(os.path.join(outdir, "arp_{}.jsonl".format(node)),
                  "w") as f:
            procs[node] = tgen.net[node].popen(
                ["python3", ARP_CAPTURE_TOOL, "--duration",
                 str(int(seconds))],
                stdout=f, stderr=subprocess.DEVNULL)
    time.sleep(0.5)  # let the sockets open
    return procs


def _finish_arp_captures(tgen, procs):
    "Stop the ARP recorders; their output is in arp_<node>.jsonl."
    if not procs:
        return
    # The [e] keeps pkill from matching the shell that runs it.
    for node in procs:
        tgen.net[node].cmd("pkill -f 'fleet_arp_captur[e]'")
    for node, proc in procs.items():
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


TRACE_NODES = [CONTROLLER_LEAF] + ROBOT_LEAVES


def _start_traces(tgen, seconds, outdir):
    """dumpcap on leaf5 and the robot leaves: every instruction datagram
    (UDP to port 7000) on every interface, in and out, plus each node's
    ifindex -> name map."""
    procs = {}
    for node in TRACE_NODES:
        links = json.loads(tgen.net[node].cmd("ip -j link show") or "[]")
        with open(os.path.join(outdir, "trace_{}_links.json".format(node)),
                  "w") as f:
            json.dump({str(ln["ifindex"]): ln["ifname"] for ln in links}, f)
        path = os.path.join(outdir, "trace_{}.pcapng".format(node))
        with open(os.path.join(outdir, "trace_{}.log".format(node)),
                  "w") as f:
            procs[node] = tgen.net[node].popen(
                # LINUX_SLL2 records the interface index of each packet.
                ["timeout", str(int(seconds)), "dumpcap", "-q", "-i", "any",
                 "-y", "LINUX_SLL2",
                 "-f", "udp dst port {}".format(INSTR_PORT), "-s", "256",
                 "-B", "16", "-w", path], stdout=f, stderr=subprocess.STDOUT)
    time.sleep(1.0)  # let dumpcap open the capture
    return procs


def _finish_traces(tgen, procs):
    for node in procs:
        tgen.net[node].cmd("pkill -INT -f 'dumpca[p] -q -i any'")
    for node, proc in procs.items():
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def _read_trace(outdir, node):
    """{seq: [(t, node, ifname, "in"|"out")]} from one node's capture."""
    path = os.path.join(outdir, "trace_{}.pcapng".format(node))
    if not os.path.exists(path):
        return {}
    with open(os.path.join(outdir, "trace_{}_links.json".format(node))) as f:
        names = json.load(f)
    out = subprocess.run(
        ["tshark", "-r", path, "-T", "fields", "-E", "separator=;",
         "-e", "frame.time_epoch", "-e", "sll.ifindex", "-e", "sll.pkttype",
         "-e", "udp.payload"], stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL).stdout.decode(errors="replace")
    hops = {}
    for line in out.splitlines():
        parts = line.split(";")
        if len(parts) < 4 or not parts[3]:
            continue
        try:
            msg = json.loads(bytes.fromhex(parts[3].replace(":", "")))
        except ValueError:
            continue
        seq = msg.get("seq")
        if seq is None:
            continue
        # sll pkttype 4 = PACKET_OUTGOING
        hops.setdefault(seq, []).append((
            float(parts[0]), node, names.get(parts[1], parts[1]),
            "out" if parts[2] == "4" else "in"))
    return hops


def _trace_analysis(outdir, records):
    """Where every instruction was seen, and for the missed ones the last
    place: per instruction the hops (node:interface:direction) in time
    order."""
    hops = {}
    for node in TRACE_NODES:
        for seq, hs in _read_trace(outdir, node).items():
            hops.setdefault(seq, []).extend(hs)
    if not hops:
        return None
    by_seq = {x["seq"]: x for x in records}

    def route(x):
        hs = sorted(hops.get(x["seq"], []))
        return [(round(t - x["t_sent"], 4), "{}:{}:{}".format(n, i, d))
                for t, n, i, d in hs]

    def last_place(hs):
        return hs[-1][1] if hs else "never seen on leaf5"

    lost = [x for x in records if x["status"] == "lost"]
    lost_where = {}
    lost_detail = []
    for x in lost:
        hs = route(x)
        place = last_place(hs)
        lost_where[place] = lost_where.get(place, 0) + 1
        lost_detail.append({"seq": x["seq"], "robot": x["robot"],
                            "t_rel": x.get("t_rel"), "path": x.get("path"),
                            "hops": hs})
    # Leaves each instruction was routed through (vni500 in), to see the
    # old leaf -> new leaf hairpin.
    pattern = {}
    for seq, x in by_seq.items():
        leaves = []
        for t, n, i, d in sorted(hops.get(seq, [])):
            if n != CONTROLLER_LEAF and i == "vni{}".format(base.L3VNI) \
                    and d == "in":
                leaves.append(n)
        key = "{} leaf(s)".format(len(leaves))
        d = pattern.setdefault(key, {"sent": 0, "lost": 0, "late": 0})
        d["sent"] += 1
        if x["status"] in ("lost", "late"):
            d[x["status"]] += 1
    seen = sum(1 for x in records if x["seq"] in hops)
    return {"instructions_seen": seen, "instructions": len(records),
            "routed_into": pattern, "lost_last_seen": lost_where,
            "lost": lost_detail}


POST_MON = {}


def _start_post_monitors(tgen, outdir):
    "Neighbor monitors on the robot leaves from the end of the run on."
    for lf in ROBOT_LEAVES:
        path = os.path.join(outdir, "{}_neigh_post.txt".format(lf))
        # "-timestamp", not "-ts": _Monitors.finish stops "ip -ts monitor"
        # while this one must keep running.
        with open(path, "w") as f:
            proc = tgen.net[lf].popen(
                ["timeout", "1800", "ip", "-timestamp", "monitor", "neigh"],
                stdout=f, stderr=subprocess.STDOUT)
        POST_MON[lf] = (proc, path)


def _stop_post_monitors(tgen):
    "Stop them; return {leaf: output}."
    texts = {}
    for lf, (proc, path) in POST_MON.items():
        tgen.net[lf].cmd("pkill -f 'ip -timestamp monito[r]'")
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        with open(path, errors="replace") as f:
            texts[lf] = f.read()
    POST_MON.clear()
    return texts


def _ap_sock(tgen, leaf):
    "The UNIX socket of leaf's access-point program (bbm)."
    return os.path.join(tgen.logdir, "ap_{}.sock".format(leaf))


def _start_aps(tgen, seconds):
    """bbm: one access-point program per robot leaf, in the leaf's
    namespace. A robot leaving that leaf tells it (DISASSOC) and it drops the
    robot from the leaf, as an AP reporting a disassociation would."""
    procs = {}
    for leaf in ROBOT_LEAVES:
        path = _ap_sock(tgen, leaf)
        procs[leaf] = tgen.net[leaf].popen(
            _nice_prefix() + ["python3", AGENT, "ap", "--leaf", leaf,
                              "--sock", path, "--bridge", ROBOT_BR,
                              "--duration", str(int(seconds))],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    for leaf in ROBOT_LEAVES:
        _, ok = topotest.run_and_expect(
            lambda p=_ap_sock(tgen, leaf): os.path.exists(p), True,
            count=50, wait=0.1)
        assert ok, "{}: access point socket never appeared".format(leaf)
    return procs


def _finish_aps(tgen, procs):
    "Stop the access points; return {leaf: log}."
    if not procs:
        return {}
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    for leaf in procs:
        try:
            sock.sendto(json.dumps({"type": "END"}).encode(),
                        _ap_sock(tgen, leaf))
        except OSError:
            pass
    sock.close()
    return {leaf: _collect(proc, 30, "ap " + leaf)
            for leaf, proc in procs.items()}


def _start_robot(tgen, r, duration):
    cmd = _nice_prefix() + [
           "python3", AGENT, "robot", "--name", r["name"], "--ip", r["ip"],
           "--mac", r["mac"],
           "--gw", r["gw"], "--controller", CONTROLLER_ADDR,
           "--home", r["home"], "--interval", str(INTERVAL),
           "--move-mode", MOVE_MODE,
           "--overlap", str(OVERLAP), "--gap", str(GAP), "--old-tx", OLD_TX,
           "--duration", str(duration)]
    for leaf, iface in r["ifaces"].items():
        cmd += ["--link", "{}={}".format(leaf, iface)]
        if BBM:
            cmd += ["--ap", "{}={}".format(leaf, _ap_sock(tgen, leaf))]
    return tgen.net[r["name"]].popen(cmd, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE)


def _start_controller(tgen):
    cmd = _nice_prefix(CONTROLLER_NICE) + [
           "python3", AGENT, "controller", "--leaves", ",".join(ROBOT_LEAVES),
           "--interval", str(INTERVAL), "--moves", str(MOVES),
           "--move-interval", str(MOVE_INTERVAL), "--min-stay", str(MIN_STAY),
           "--baseline", str(BASELINE),
           "--tail", str(TAIL), "--strand", str(STRAND)]
    for r in ROBOTS:
        cmd += ["--robot", "{}={}".format(r["name"], r["addr"])]
    return tgen.net[CONTROLLER].popen(cmd, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE)


def _collect(proc, timeout, what):
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate()
    if isinstance(out, bytes):
        out = out.decode(errors="replace")
        err = err.decode(errors="replace")
    assert proc.returncode == 0, "{} failed ({}): {}".format(
        what, proc.returncode, err[-2000:])
    return json.loads(out)


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------


def _classify(ctl, robots):
    "Return one record per instruction (HOLD/MOVE) sent."
    received = {}
    for name, log in robots.items():
        for row in log["received"]:
            # Older logs have no t_ack_sent (6th field).
            received[row[0]] = (row[2], row[3],
                                row[5] if len(row) > 5 else None,
                                row[6] if len(row) > 6 else None)
    records = []
    for row in ctl["sent"]:
        seq, name, mtype, t_sent, move_no, to, attempt = row[:7]
        t_due = row[7] if len(row) > 7 else None
        if mtype == "END":
            continue
        ack = ctl["acks"].get(str(seq))
        rx = received.get(seq)
        rtt = None if ack is None else ack[0] - t_sent
        k_rob = None if rx is None else rx[3]
        k_ctl = None if ack is None or len(ack) < 4 else ack[3]
        t_ack_sent = None if rx is None else rx[2]
        fwd_net = None if k_rob is None else k_rob - t_sent
        ret_net = (None if k_ctl is None or t_ack_sent is None
                   else k_ctl - t_ack_sent)
        if ack is not None and rtt <= DEADLINE:
            status = "on_time"
        elif ack is not None:
            status = "late"
        elif rx is not None:
            status = "no_reply"
        else:
            status = "lost"
        records.append({
            "seq": seq, "robot": name, "type": mtype, "t_sent": t_sent,
            "move_no": move_no, "to": to, "attempt": attempt,
            "rtt": rtt, "t_rx": None if rx is None else rx[0],
            "via": None if rx is None else rx[1], "status": status,
            # Where the time went: controller lag (sent after it was due),
            # controller -> robot, robot ACK processing, robot -> controller.
            "lag": None if t_due is None else t_sent - t_due,
            "fwd": None if rx is None else rx[0] - t_sent,
            "proc": (None if rx is None or rx[2] is None
                     else rx[2] - rx[0]),
            "ret": (None if ack is None or rx is None
                    else ack[0] - (rx[2] if rx[2] is not None else rx[0])),
            # The same, split at the kernel receive timestamps: time in the
            # network (fwd_net, ret_net: sender's system call to the
            # receiving socket) and time the datagram waited in a socket
            # for the program to run (robot_wait, ctl_wait).
            "fwd_net": fwd_net,
            "robot_wait": None if k_rob is None else rx[0] - k_rob,
            "ret_net": ret_net,
            "ctl_wait": None if k_ctl is None else ack[0] - k_ctl,
            "net_rtt": (None if fwd_net is None or ret_net is None
                        else fwd_net + ret_net),
            "phase": ("baseline" if ctl["t_moves_start"] is None
                      or t_sent < ctl["t_moves_start"] else "moves"),
        })
    return records


def _tally(records):
    t = {"sent": 0, "on_time": 0, "late": 0, "no_reply": 0, "lost": 0}
    for rec in records:
        t["sent"] += 1
        t[rec["status"]] += 1
    t["missed"] = t["sent"] - t["on_time"]
    return t


_EVENTS_CACHE = {}


def _events(events, node, label, needle):
    "Events on node/label whose line contains needle (cached per events)."
    key = (id(events), node, label, needle)
    hit = _EVENTS_CACHE.get(key)
    if hit is None or hit[0] is not events:
        hit = (events, [(t, line) for t, line in events.get((node, label), [])
                        if needle in line])
        _EVENTS_CACHE[key] = hit
    return hit[1]


def _first(evs, after, pred, before=None):
    for t, line in evs:
        if t >= after and (before is None or t <= before) and pred(line):
            return t, line
    return None


def _neigh_state_before(evs, ip, t):
    "The last neighbor line for ip on a leaf before t (snapshot included)."
    last = None
    for te, line in evs:
        if te > t:
            break
        if re.match(r"^(Deleted )?{} ".format(re.escape(ip)), line):
            last = line
    return last


def _is_zebra_copy(line):
    return (line is not None and not line.startswith("Deleted")
            and "extern_learn" in line and "FAILED" not in line)


def _is_kernel_learned(line):
    return (not line.startswith("Deleted") and "extern_learn" not in line
            and "NOARP" not in line
            and any(s in line for s in ("STALE", "REACHABLE", "DELAY",
                                        "PROBE")))


_NH_CACHE = {}


def _leaf5_nexthops(events):
    """[(t, id, vtep or tuple of vteps)] for leaf5's nexthops and nexthop
    groups, in time order (cached per events)."""
    hit = _NH_CACHE.get(id(events))
    if hit is not None and hit[0] is events:
        return hit[1]
    out = []
    for t, line in sorted(events.get((CONTROLLER_LEAF, "route"), [])):
        m = re.match(r"^(Deleted )?id (\d+) .*via (\S+)", line)
        if m:
            if not m.group(1):
                out.append((t, m.group(2), m.group(3)))
            continue
        m = re.match(r"^(Deleted )?id (\d+) group (\S+)", line)
        if m and not m.group(1):
            out.append((t, m.group(2), m.group(3)))
    _NH_CACHE[id(events)] = (events, out)
    return out


def _leaf5_route_timeline(events, ip):
    """Return [(t, via)] for leaf5's /32 to ip. via is a VTEP address, a
    tuple of VTEP addresses (a nexthop group: the route was spread over
    several leaves), or None (withdrawn)."""
    nh = {}
    timeline = []
    nhs = _leaf5_nexthops(events)
    i = 0

    def resolve(nhid):
        v = nh.get(nhid)
        if v is None or "/" not in v and not v.isdigit():
            return v
        # A group "a/b" (or "a,w/b,w") of nexthop ids.
        vteps = []
        for member in v.split("/"):
            vtep = nh.get(member.split(",")[0])
            vteps.append(vtep if vtep and "/" not in vtep else "?")
        return tuple(sorted(set(vteps))) if len(set(vteps)) > 1 \
            else vteps[0]

    for t, line in sorted(events.get((CONTROLLER_LEAF, "route"), [])):
        while i < len(nhs) and nhs[i][0] <= t:
            nh[nhs[i][1]] = nhs[i][2]
            i += 1
        if line.startswith("id ") or line.startswith("Deleted id "):
            continue
        m = re.match(r"^(Deleted )?{}(/32)? (.*)$".format(re.escape(ip)), line)
        if not m:
            continue
        if m.group(1):
            timeline.append((t, None))
            continue
        rest = m.group(3)
        via = re.search(r"via (\S+)", rest)
        nhid = re.search(r"nhid (\d+)", rest)
        if via:
            timeline.append((t, via.group(1)))
        elif nhid:
            v = resolve(nhid.group(1))
            timeline.append((t, v if v else "nhid " + nhid.group(1)))
    return timeline


def _route_at(timeline, t):
    cur = "unknown"
    for te, via in timeline:
        if te > t:
            break
        cur = via
    return cur


def _ms(t, ref):
    return None if t is None or ref is None else round((t - ref) * 1000, 1)


def _analyze_moves(ctl, robots, records, events, aps=None):
    moves = []
    positions = {}
    for name, move_no, at, t_rx, _, used in ctl["positions"]:
        if used:
            positions[(name, move_no)] = t_rx
    by_robot = {}
    for rec in records:
        by_robot.setdefault(rec["robot"], []).append(rec)

    for r in ROBOTS:
        name = r["name"]
        recs = by_robot.get(name, [])
        log = robots[name]
        timeline = _leaf5_route_timeline(events, r["addr"])
        robot_moves = sorted(log["moves"], key=lambda m: m["t_on"])
        for i, mv in enumerate(robot_moves):
            k = mv["move_no"]
            old, new = mv["from"], mv["to"]
            t_on = mv["t_on"]
            # Fabric events count from the move's first radio change: radio
            # on at the new leaf (mbb) or off at the old one (bbm).
            t_win = min(t_on, mv["t_off"]) - 0.05
            # Fabric events are attributed to this move only until the
            # robot's next move starts.
            # The last move's window ends with the run: after it the robots
            # are silent and their entries age.
            t_next = (min(robot_moves[i + 1]["t_on"],
                          robot_moves[i + 1]["t_off"])
                      if i + 1 < len(robot_moves)
                      else ctl.get("t_end") or float("inf"))
            new_lo = base.LEAVES[new]["lo"]
            move_recs = [x for x in recs if x["type"] == "MOVE"
                         and x["move_no"] == k]
            t_move_sent = min((x["t_sent"] for x in move_recs), default=None)
            acked = [x for x in move_recs if x["rtt"] is not None]
            t_move_ack = min((x["t_sent"] + x["rtt"] for x in acked),
                             default=None)
            t_informed = positions.get((name, k))
            next_move = min((x["t_sent"] for x in recs if x["type"] == "MOVE"
                             and x["move_no"] == k + 1), default=None)
            after = [x for x in recs if x["type"] == "HOLD"
                     and t_informed is not None and x["t_sent"] >= t_informed
                     and (next_move is None or x["t_sent"] < next_move)]
            # Reaching the robot after its POSITION: any instruction counts,
            # including the next MOVE and its resends (a robot that can't be
            # reached gets only those once its next move is due).
            reach = [x for x in recs if t_informed is not None
                     and x["t_sent"] >= t_informed
                     and not (x["type"] == "MOVE" and x["move_no"] != k + 1)]
            first_ok = next((x for x in reach if x["status"] == "on_time"),
                            None)
            # Delivered at all: a leaf that has to resolve the robot first
            # holds the packet, so the first one through may be late.
            first_rx = next((x for x in reach if x["status"] != "lost"), None)
            missed_before_ok = 0
            for x in reach:
                if x is first_ok:
                    break
                missed_before_ok += 1
            vias = {}
            for x in after:
                if x["via"]:
                    vias[x["via"]] = vias.get(x["via"], 0) + 1

            mac = r["mac"]
            fdb_new = _events(events, new, "fdb", mac)
            fdb_old = _events(events, old, "fdb", mac)
            neigh_new = _events(events, new, "neigh", r["addr"] + " ")
            # The leaf side of every robot link is eth-<robot>.
            port = "dev eth-{}".format(name)
            mac_local_new = _first(
                fdb_new, t_win,
                lambda ln: not ln.startswith("Deleted") and port in ln,
                before=t_next)
            old_remote = _first(
                fdb_old, t_win,
                lambda ln: not ln.startswith("Deleted")
                and "dev vni{}".format(ROBOT_VNI) in ln
                and "dst {}".format(new_lo) in ln,
                before=t_next)
            flip = None
            if old_remote is not None:
                flip = _first(
                    fdb_old, old_remote[0],
                    lambda ln: not ln.startswith("Deleted")
                    and "dev eth-{}".format(name) in ln,
                    before=mv["t_off"] + 0.05)
            state_at_on = _neigh_state_before(neigh_new, r["addr"], t_on)
            ip_learned = _first(neigh_new, t_win, _is_kernel_learned,
                                before=t_next)
            copy_removed = _first(
                neigh_new, t_win,
                lambda ln: ln.startswith("Deleted") or "FAILED" in ln,
                before=t_next)
            l5_withdrawn = next((t for t, via in timeline
                                 if t_win <= t < t_next
                                 and via is None), None)
            l5_new = next((t for t, via in timeline
                           if t_win <= t < t_next and via == new_lo),
                          None)
            via_at_informed = _route_at(timeline, t_informed) \
                if t_informed else None
            # leaf5's /32 spread over several leaves (old and new) while
            # the old leaf's route is still there.
            win = [(t, via) for t, via in timeline if t_win <= t < t_next]
            ecmp_start = next((t for t, via in win if isinstance(via, tuple)),
                              None)
            ecmp_end = None if ecmp_start is None else next(
                (t for t, via in win if t > ecmp_start
                 and not isinstance(via, tuple)), None)
            # When each other robot leaf pointed the MAC at the new leaf.
            leaf_points_new = {}
            for lf in ROBOT_LEAVES:
                if lf == new:
                    continue
                hit = _first(
                    _events(events, lf, "fdb", mac), t_win,
                    lambda ln: not ln.startswith("Deleted")
                    and "dev vni{}".format(ROBOT_VNI) in ln
                    and "dst {}".format(new_lo) in ln,
                    before=t_next)
                leaf_points_new[lf] = _ms(hit and hit[0], t_on)
            # ARP resolution failures for the robot's IP on any robot leaf.
            failed = {}
            for lf in ROBOT_LEAVES:
                n_failed = sum(
                    1 for t, ln in _events(events, lf, "neigh",
                                           r["addr"] + " ")
                    if t_win <= t < t_next and "FAILED" in ln
                    and "proto zebra" not in ln)
                if n_failed:
                    failed[lf] = n_failed
            probe = _first(neigh_new, t_win,
                           lambda ln: "PROBE" in ln and "proto zebra" in ln
                           and "extern_learn" not in ln, before=t_next)
            # The state the probe entry went to next (FAILED = no answer).
            probe_result = None
            if probe is not None:
                nxt = _first(neigh_new, probe[0],
                             lambda ln: "PROBE" not in ln, before=t_next)
                if nxt is not None:
                    for st in ("REACHABLE", "STALE", "DELAY", "FAILED",
                               "NOARP"):
                        if st in nxt[1]:
                            probe_result = st
                            break
                    if nxt[1].startswith("Deleted"):
                        probe_result = "Deleted"

            moves.append({
                "robot": name, "move_no": k, "from": old, "to": new,
                "t_move_sent": t_move_sent,
                "move_attempts": len(move_recs),
                "move_ack_ms": _ms(t_move_ack, t_move_sent),
                "robot_rx_move_ms": _ms(mv["t_start"], t_move_sent),
                "radio_on_ms": _ms(t_on, t_move_sent),
                "old_off_ms": _ms(mv["t_off"], t_move_sent),
                "informed_ms": _ms(t_informed, t_move_sent),
                "holds_after": len(after),
                "holds_after_missed": sum(1 for x in after
                                          if x["status"] != "on_time"),
                "holds_after_lost": sum(1 for x in after
                                        if x["status"] == "lost"),
                "first_ok_after_informed_ms": _ms(
                    first_ok["t_sent"] if first_ok else None, t_informed),
                "missed_before_first_ok": missed_before_ok
                if first_ok else len(reach),
                "first_rx_after_informed_ms": _ms(
                    first_rx["t_sent"] if first_rx else None, t_informed),
                "first_rx_status": first_rx["status"] if first_rx else None,
                "holds_after_via": vias,
                # Fabric, relative to the robot's radio coming on at new.
                "new_mac_local_ms": _ms(mac_local_new and mac_local_new[0],
                                        t_on),
                "old_points_new_ms": _ms(old_remote and old_remote[0], t_on),
                "flip_flop_ms": _ms(flip and flip[0], t_on),
                "new_had_zebra_copy": _is_zebra_copy(state_at_on),
                "new_ip_state_at_on": state_at_on,
                "new_copy_removed_ms": _ms(copy_removed and copy_removed[0],
                                           t_on),
                "new_ip_learned_ms": _ms(ip_learned and ip_learned[0], t_on),
                "new_ip_learned_line": ip_learned and ip_learned[1],
                "leaf5_withdrawn_ms": _ms(l5_withdrawn, t_on),
                "leaf5_via_new_ms": _ms(l5_new, t_on),
                "all_leaves_point_new_ms": (
                    None if None in leaf_points_new.values()
                    else max(leaf_points_new.values())),
                "leaf_points_new_ms": leaf_points_new,
                "ip_failed_events": failed,
                "new_probe_ms": _ms(probe and probe[0], t_on),
                "new_probe_result": probe_result,
                "leaf5_ecmp_ms": _ms(ecmp_start, t_on),
                "leaf5_ecmp_end_ms": _ms(ecmp_end, t_on),
                # > 0: leaf5 still sent some flows to the old leaf after the
                # robot's radio there was off.
                "leaf5_ecmp_past_old_off_ms": _ms(ecmp_end, mv["t_off"]),
                "leaf5_via_at_informed": (
                    "withdrawn" if t_informed and via_at_informed is None
                    else "ecmp:" + "+".join(VTEP_LEAF.get(v, v)
                                            for v in via_at_informed)
                    if isinstance(via_at_informed, tuple)
                    else VTEP_LEAF.get(via_at_informed, via_at_informed)),
            })
            if BBM:
                moves[-1].update(_bbm_move_fields(
                    r, mv, old, (aps or {}).get(old), events, neigh_new,
                    fdb_old, copy_removed, l5_withdrawn, t_next))
    moves.sort(key=lambda m: (m["t_move_sent"] or 0))
    return moves


def _bbm_move_fields(r, mv, old, ap_log, events, neigh_new, fdb_old,
                     copy_removed, l5_withdrawn, t_next):
    """bbm only: the break and the race between the old leaf's withdraw and
    the robot reaching the new leaf. Times in ms from the break (radio off
    at the old leaf), except race_margin_ms."""
    t_off, t_on = mv["t_off"], mv["t_on"]
    port = "dev eth-{}".format(r["name"])
    ev = None
    for e in (ap_log or {}).get("events", []):
        if e["robot"] == r["name"] and t_off - 0.01 <= e["t_rx"] < t_next:
            ev = e
            break
    old_mac_del = _first(fdb_old, t_off - 0.05,
                         lambda ln: ln.startswith("Deleted") and port in ln,
                         before=t_next)
    old_ip_del = _first(_events(events, old, "neigh", r["addr"] + " "),
                        t_off - 0.05, lambda ln: ln.startswith("Deleted"),
                        before=t_next)
    copy_at_break = _is_zebra_copy(
        _neigh_state_before(neigh_new, r["addr"], t_off))
    # > 0: the new leaf's copy was gone before the robot arrived (the
    # withdraw won); < 0: the robot arrived first.
    margin = (_ms(t_on, copy_removed[0])
              if copy_at_break and copy_removed else None)
    return {
        "radio_gap_ms": _ms(t_on, t_off),
        "disassoc_rx_ms": _ms(ev and ev["t_rx"], t_off),
        "disassoc_done_ms": _ms(ev and ev["t_fdb_del"], t_off),
        "disassoc_rc": None if ev is None else [ev["neigh"][0],
                                                ev["fdb"][0]],
        "old_mac_deleted_ms": _ms(old_mac_del and old_mac_del[0], t_off),
        "old_ip_deleted_ms": _ms(old_ip_del and old_ip_del[0], t_off),
        "new_had_zebra_copy_at_break": copy_at_break,
        "race_margin_ms": margin,
        "leaf5_withdrawn_after_break_ms": _ms(l5_withdrawn, t_off),
    }


def _radio_on_at(log, home, t):
    "Set of leaves whose radio the robot had on at time t."
    on = {home}
    for mv in sorted(log["moves"], key=lambda m: m["t_on"]):
        if t < min(mv["t_on"], mv["t_off"]):
            break
        if mv["t_on"] <= mv["t_off"]:
            # mbb: on both links until the old one goes off.
            on = {mv["from"], mv["to"]} if t < mv["t_off"] else {mv["to"]}
        else:
            # bbm: off the air until the new link comes on.
            on = set() if t < mv["t_on"] else {mv["to"]}
    return on


def _pct(vals, q):
    if not vals:
        return None
    vals = sorted(vals)
    return vals[min(len(vals) - 1, int(len(vals) * q))]


def _stats(vals, scale=1000.0, nd=1):
    vals = [v * scale for v in vals if v is not None]
    if not vals:
        return None
    return {"n": len(vals), "p50": round(_pct(vals, 0.5), nd),
            "p99": round(_pct(vals, 0.99), nd), "max": round(max(vals), nd)}


MISS_STATUSES = ("late", "no_reply", "lost")
# Round trip = fwd_net + robot_wait + proc + ret_net + ctl_wait.
LEGS = ("fwd_net", "robot_wait", "proc", "ret_net", "ctl_wait")


def _miss_analysis(ctl, robots, records, events, moves, samples):
    """When and where instructions started to be missed.

    Every instruction gets the state of the path to its robot at the
    moment it was sent: leaf5's /32 for the robot (from the route monitor)
    against the leaves whose radio the robot had on (from the robot's
    log). "l5_ok" means leaf5 routed it straight to a leaf the robot was
    on, "l5_stale" to a leaf the robot had left, "l5_withdrawn" over the
    /24 (ECMP to a hashed leaf). A miss with l5_ok is not explained by
    routing. Late instructions are split into controller lag, controller
    -> robot, robot processing and robot -> controller, to show which leg
    was slow. The timeline puts the misses next to the moves in flight
    and the machine load, second by second.
    """
    t0 = ctl["t_moves_start"]
    by_name = {r["name"]: r for r in ROBOTS}
    timelines = {r["name"]: _leaf5_route_timeline(events, r["addr"])
                 for r in ROBOTS}
    # When each robot was "in flight": first MOVE sent -> POSITION received.
    flights = [(m["t_move_sent"], m["t_move_sent"] + m["informed_ms"] / 1000)
               for m in moves if m["t_move_sent"] is not None
               and m["informed_ms"] is not None]
    for x in records:
        r = by_name[x["robot"]]
        via = _route_at(timelines[x["robot"]], x["t_sent"])
        on = _radio_on_at(robots[x["robot"]], r["home"], x["t_sent"])
        if via is None:
            x["path"] = "l5_withdrawn"
        elif isinstance(via, tuple):
            # Spread over several leaves (old and new during a move).
            x["path"] = ("l5_ecmp_ok" if {VTEP_LEAF.get(v) for v in via} <= on
                         else "l5_ecmp_stale")
        elif VTEP_LEAF.get(via) in on:
            x["path"] = "l5_ok"
        elif via in VTEP_LEAF:
            x["path"] = "l5_stale"
        else:
            x["path"] = "l5_unknown"
        x["t_rel"] = None if t0 is None else x["t_sent"] - t0

    missed = [x for x in records if x["status"] != "on_time"]

    def ctx(x):
        if x is None:
            return None
        return {k: (round(x[k], 4) if isinstance(x[k], float) else x[k])
                for k in ("robot", "type", "seq", "attempt", "status",
                          "phase", "t_rel", "path", "rtt", "lag", "fwd",
                          "proc", "ret", "via") + LEGS + ("net_rtt",)}

    first = {"any": ctx(missed[0] if missed else None)}
    for st in MISS_STATUSES:
        first[st] = ctx(next((x for x in missed if x["status"] == st), None))
    for ph in ("baseline", "moves"):
        first["phase_" + ph] = ctx(next(
            (x for x in missed if x["phase"] == ph), None))

    # Misses by path state and status.
    by_path = {}
    for x in records:
        d = by_path.setdefault(x["path"], {"sent": 0, "on_time": 0,
                                           "late": 0, "no_reply": 0,
                                           "lost": 0})
        d["sent"] += 1
        d[x["status"]] += 1

    # Which leg made late ones late (controller lag is before t_sent, so
    # not part of the round trip).
    late = [x for x in records if x["status"] == "late"]
    legs = {}
    for x in late:
        parts = {k: x[k] for k in LEGS if x[k] is not None}
        if parts:
            worst = max(parts, key=parts.get)
            legs[worst] = legs.get(worst, 0) + 1
    # Late because of the network (its two legs alone over the deadline) or
    # because a program waited for CPU.
    late_where = {"network": 0, "programs": 0, "unknown": 0}
    for x in late:
        if x["net_rtt"] is None:
            late_where["unknown"] += 1
        elif x["net_rtt"] > DEADLINE:
            late_where["network"] += 1
        else:
            late_where["programs"] += 1
    delay = {k: _stats([x[k] for x in records if x["rtt"] is not None])
             for k in ("lag",) + LEGS + ("net_rtt",)}
    delay_late = {k: _stats([x[k] for x in late]) for k in
                  ("lag",) + LEGS + ("net_rtt",)}

    # One-second timeline from the first instruction.
    if records:
        start = min(x["t_sent"] for x in records)
        end = max(x["t_sent"] for x in records)
    else:
        start = end = 0
    nbins = int(end - start) + 1
    bins = [{"sec": i, "t_rel": None if t0 is None else round(
        start + i - t0, 1), "sent": 0, "missed": 0, "late": 0,
        "no_reply": 0, "lost": 0, "late_net": 0, "rtt_max_ms": 0.0, "lag_max_ms": 0.0,
        "in_flight": 0, "moves_started": 0, "busy": None,
        "softnet_drops": 0} for i in range(nbins)]
    for x in records:
        b = bins[int(x["t_sent"] - start)]
        b["sent"] += 1
        if x["status"] != "on_time":
            b["missed"] += 1
            b[x["status"]] += 1
            if x["status"] == "late" and x["net_rtt"] is not None \
                    and x["net_rtt"] > DEADLINE:
                b["late_net"] += 1
        if x["rtt"] is not None:
            b["rtt_max_ms"] = max(b["rtt_max_ms"], round(x["rtt"] * 1000, 1))
        if x["lag"] is not None:
            b["lag_max_ms"] = max(b["lag_max_ms"], round(x["lag"] * 1000, 1))
    for b in bins:
        mid = start + b["sec"] + 0.5
        b["in_flight"] = sum(1 for a, z in flights if a <= mid < z)
    for a, _ in flights:
        i = int(a - start)
        if 0 <= i < nbins:
            bins[i]["moves_started"] += 1
    for smp in samples:
        i = int(smp["t"] - start)
        if 0 <= i < nbins:
            b = bins[i]
            b["busy"] = max(b["busy"] or 0, smp["busy"])
            b["softnet_drops"] += smp["softnet_drops"]

    def onset(threshold, key="missed"):
        for b in bins:
            if b["sent"] and b[key] / b["sent"] > threshold:
                return b
        return None

    # Robots whose first miss came while the path was fine.
    per_robot_first = {}
    for x in missed:
        per_robot_first.setdefault(x["robot"], ctx(x))

    # Misses against machine load, for the seconds with load data.
    load_split = {}
    for b in bins:
        if b["busy"] is None or not b["sent"]:
            continue
        band = ("busy<50%" if b["busy"] < 0.5 else
                "busy50-80%" if b["busy"] < 0.8 else "busy>=80%")
        d = load_split.setdefault(band, {"seconds": 0, "sent": 0,
                                         "missed": 0})
        d["seconds"] += 1
        d["sent"] += b["sent"]
        d["missed"] += b["missed"]

    return {
        "missed_total": len(missed),
        "first": first,
        "onset_any": onset(0.0),
        "onset_1pct": onset(0.01),
        "onset_10pct": onset(0.10),
        "onset_network_any": onset(0.0, "late_net"),
        "by_path": by_path,
        "late_worst_leg": legs,
        "late_where": late_where,
        "delay_all_ms": delay,
        "delay_late_ms": delay_late,
        "per_robot_first_miss": per_robot_first,
        "by_load": load_split,
        "controller_stalls": ctl.get("stalls", []),
        "timeline": bins,
    }


def _print_misses(mis, load):
    _announce("Where instructions started to be missed")
    if not mis["missed_total"]:
        print("  No instruction was missed.")
    for key, x in mis["first"].items():
        if x:
            print("  first {:<15} t={:>7}s {:<8} {:<4} {:<8} path={:<12} "
                  "rtt={} lag={} net fwd={} net ret={}".format(
                      key, "-" if x["t_rel"] is None else
                      "{:.2f}".format(x["t_rel"]),
                      x["robot"], x["type"], x["status"], x["path"],
                      *(None if x[k] is None else round(x[k] * 1000, 1)
                        for k in ("rtt", "lag", "fwd_net", "ret_net"))))
    for key in ("onset_any", "onset_1pct", "onset_10pct",
                "onset_network_any"):
        b = mis[key]
        if b:
            print("  {:<12} at t={}s: {} of {} missed, {} moves in flight, "
                  "machine busy {}".format(key, b["t_rel"], b["missed"],
                                           b["sent"], b["in_flight"],
                                           b["busy"]))
    print("  By path state at send time (l5_ok = leaf5 /32 pointed at a leaf "
          "the robot was on):")
    for path, d in sorted(mis["by_path"].items()):
        print("    {:<13} sent {:>7} on time {:>7} late {:>5} no reply {:>4} "
              "lost {:>5}".format(path, d["sent"], d["on_time"], d["late"],
                                  d["no_reply"], d["lost"]))
    print("  Delay legs, all ACKed (ms): {}".format(
        json.dumps(mis["delay_all_ms"])))
    if mis["late_worst_leg"]:
        print("  Late ones: {} (network = network legs alone over the "
              "deadline; programs = a program waited for CPU)".format(
                  json.dumps(mis["late_where"])))
        print("  Late ones, slowest leg: {}  legs (ms): {}".format(
            json.dumps(mis["late_worst_leg"]),
            json.dumps(mis["delay_late_ms"])))
    print("  Misses by machine load (per second): {}".format(
        json.dumps(mis["by_load"])))
    print("  Controller loop stalls > {:.0f} ms: {}{}".format(
        20, len(mis["controller_stalls"]),
        "" if not mis["controller_stalls"] else ", longest {:.0f} ms".format(
            max(g for _, g in mis["controller_stalls"]) * 1000)))
    print("  Machine load: {}".format(json.dumps(load)))
    worst = sorted((b for b in mis["timeline"] if b["missed"]),
                   key=lambda b: -b["missed"])[:10]
    if worst:
        print("  Seconds with the most misses:")
        for b in sorted(worst, key=lambda b: b["sec"]):
            print("    t={:>6}s sent {:>4} missed {:>4} (late {} of which "
                  "network {}, no reply {} lost {}) in flight {} busy {} rtt "
                  "max {} ms lag max {} ms".format(
                      b["t_rel"], b["sent"], b["missed"], b["late"],
                      b["late_net"], b["no_reply"], b["lost"], b["in_flight"],
                              b["busy"], b["rtt_max_ms"], b["lag_max_ms"]))


MOVE_STATS = ("move_ack_ms", "informed_ms", "first_rx_after_informed_ms",
              "new_mac_local_ms", "old_points_new_ms",
              "all_leaves_point_new_ms", "new_probe_ms", "new_ip_learned_ms",
              "leaf5_ecmp_ms", "leaf5_ecmp_end_ms",
              "leaf5_ecmp_past_old_off_ms", "leaf5_via_new_ms")


BBM_MOVE_STATS = ("radio_gap_ms", "disassoc_rx_ms", "disassoc_done_ms",
                  "old_mac_deleted_ms", "old_ip_deleted_ms", "race_margin_ms",
                  "leaf5_withdrawn_after_break_ms")


def _move_stats(moves):
    "Distribution of each per-move time, and how often it is missing."
    res = {}
    for k in MOVE_STATS + (BBM_MOVE_STATS if BBM else ()):
        vals = [m[k] for m in moves if m[k] is not None]
        res[k] = {"n": len(vals), "missing": len(moves) - len(vals),
                  "min": min(vals) if vals else None,
                  "p50": _pct(vals, 0.5), "p95": _pct(vals, 0.95),
                  "max": max(vals) if vals else None}
    res["counts"] = {
        "moves": len(moves),
        "move_resent": sum(1 for m in moves if m["move_attempts"] > 1),
        "holds_after_missed": sum(m["holds_after_missed"] for m in moves),
        "first_rx_over_100ms": sum(
            1 for m in moves if m["first_rx_after_informed_ms"] is None
            or m["first_rx_after_informed_ms"] > 100),
        "flip_flops": sum(1 for m in moves if m["flip_flop_ms"] is not None),
        "leaf5_withdrawn": sum(1 for m in moves
                               if m["leaf5_withdrawn_ms"] is not None),
        "ip_failed_moves": sum(1 for m in moves if m["ip_failed_events"]),
        "new_had_zebra_copy": sum(1 for m in moves
                                  if m["new_had_zebra_copy"]),
        "leaf5_ecmp": sum(1 for m in moves if m["leaf5_ecmp_ms"] is not None),
        "leaf5_ecmp_past_old_off": sum(
            1 for m in moves if m["leaf5_ecmp_past_old_off_ms"] is not None
            and m["leaf5_ecmp_past_old_off_ms"] > 0),
        "probe_results": {},
        "leaf5_at_position": {},
    }
    if BBM:
        res["counts"].update({
            "copy_at_break": sum(1 for m in moves
                                 if m["new_had_zebra_copy_at_break"]),
            # The robot reached the new leaf while it still held the copy.
            "race_lost": sum(1 for m in moves if m["new_had_zebra_copy"]),
            "race_margin_negative": sum(
                1 for m in moves if m["race_margin_ms"] is not None
                and m["race_margin_ms"] < 0),
            "ip_not_learned": sum(1 for m in moves
                                  if m["new_ip_learned_ms"] is None),
            "disassoc_failed": sum(
                1 for m in moves if m["disassoc_rc"] is None
                or any(m["disassoc_rc"])),
        })
    for m in moves:
        pr = str(m["new_probe_result"])
        res["counts"]["probe_results"][pr] = \
            res["counts"]["probe_results"].get(pr, 0) + 1
        at = str(m["leaf5_via_at_informed"] == m["to"])
        res["counts"]["leaf5_at_position"][at] = \
            res["counts"]["leaf5_at_position"].get(at, 0) + 1
    return res


def _move_anomalous(m):
    return (m["move_attempts"] > 1 or m["holds_after_missed"]
            or m["first_rx_after_informed_ms"] is None
            or m["first_rx_after_informed_ms"] > 100
            or m["new_ip_learned_ms"] is None
            or m["leaf5_withdrawn_ms"] is not None
            or m["leaf5_via_new_ms"] is None
            or m["flip_flop_ms"] is not None or m["ip_failed_events"]
            or (m["new_probe_result"] not in (None, "REACHABLE")))


def _fmt(v, width):
    s = "-" if v is None else (str(v) if not isinstance(v, float)
                               else "{:.0f}".format(v))
    return s.rjust(width)


def _print_tables(summary, per_robot, moves, counters, ctl):
    _announce("Instruction delivery (missed = not ACKed within {:.0f} ms)"
              .format(DEADLINE * 1000))
    print("  {:<18} {:>6} {:>8} {:>5} {:>8} {:>5} {:>7}".format(
        "phase/type", "sent", "on time", "late", "no reply", "lost",
        "missed"))
    for key, t in summary.items():
        print("  {:<18} {:>6} {:>8} {:>5} {:>8} {:>5} {:>7}".format(
            key, t["sent"], t["on_time"], t["late"], t["no_reply"],
            t["lost"], t["missed"]))

    _announce("Per robot (moves phase)")
    print("  {:<8} {:>5} {:>6} {:>7} {:>6} {:>6}".format(
        "robot", "moves", "sent", "missed", "lost", "final"))
    for name, t in per_robot.items():
        print("  {:<8} {:>5} {:>6} {:>7} {:>6} {:>6}".format(
            name, ctl["robots"][name]["moves_done"], t["sent"], t["missed"],
            t["lost"], str(ctl["robots"][name]["pos"])))

    _announce("Per move (times in ms; MOVE/ACK/POSITION from the controller's "
              "MOVE, fabric from the robot's radio-on at the new leaf)")
    hdr = ("  {:<7} {:>2} {:<13} {:>3} {:>5} {:>6} | {:>5} {:>6} {:>7} {:>7} | "
           "{:>6} {:>6} {:>5} {:>5} {:>6} {:>6} {:>6} {:>5}")
    print(hdr.format("robot", "k", "move", "att", "ack", "pos", "holds",
                     "missed", "1st rx", "1st ok", "macNew", "oldUpd", "flip",
                     "copy", "ipNew", "l5wd", "l5new", "l5@p"))
    shown = moves
    if len(moves) > 64:
        shown = [m for m in moves if _move_anomalous(m)]
        print("  ({} moves; only the {} with a resend, a miss, a late first "
              "delivery, a withdrawn /32, a flip-flop, an ARP failure or no "
              "IP learned are listed; all are in fleet_moves.csv)".format(
                  len(moves), len(shown)))
    for m in shown:
        print(hdr.format(
            m["robot"], m["move_no"],
            "{}>{}".format(m["from"], m["to"]),
            m["move_attempts"], _fmt(m["move_ack_ms"], 5),
            _fmt(m["informed_ms"], 6),
            m["holds_after"], m["holds_after_missed"],
            _fmt(m["first_rx_after_informed_ms"], 7),
            _fmt(m["first_ok_after_informed_ms"], 7),
            _fmt(m["new_mac_local_ms"], 6), _fmt(m["old_points_new_ms"], 6),
            _fmt(m["flip_flop_ms"], 5),
            "yes" if m["new_had_zebra_copy"] else "no",
            _fmt(m["new_ip_learned_ms"], 6), _fmt(m["leaf5_withdrawn_ms"], 6),
            _fmt(m["leaf5_via_new_ms"], 6),
            {"withdrawn": "wd"}.get(m["leaf5_via_at_informed"],
                                    str(m["leaf5_via_at_informed"]))))
    print("  att=MOVE attempts, ack=MOVE ACKed, pos=POSITION received, "
          "holds/missed=HOLDs after POSITION and how many missed, 1st rx / 1st "
          "ok=first instruction (HOLD or next MOVE) sent after POSITION that "
          "the robot received / that was ACKed on time, macNew=new leaf learned the MAC, "
          "oldUpd=old leaf pointed it at the new VTEP, flip=old leaf took the "
          "MAC back, copy=new leaf held zebra's NOARP copy of the IP at "
          "radio-on, ipNew=new leaf learned the IP itself, l5wd/l5new=leaf5 "
          "/32 withdrawn / via new leaf, l5@p=leaf5 /32 at POSITION (wd = "
          "withdrawn). Fabric events count only until the robot's next move.")

    _announce("Leaf counters, instruction datagrams per robot over the whole "
              "run (END included)")
    leaves = ROBOT_LEAVES
    print("  {:<7} {:>5} {:>5} {:>5} | {} | {} | {} | {}".format(
        "robot", "sent", "l5in", "l5out",
        " ".join("{:>5}".format("in@" + lf[-1]) for lf in leaves),
        " ".join("{:>5}".format("AP@" + lf[-1]) for lf in leaves),
        " ".join("{:>5}".format("nf@" + lf[-1]) for lf in leaves),
        "robot rx via leaf"))
    for r in ROBOTS:
        c = counters[r["name"]]
        print("  {:<7} {:>5} {:>5} {:>5} | {} | {} | {} | {}".format(
            r["name"], c["controller_sent"],
            _fmt(c["leaf5_in"][CONTROLLER_LEAF], 5),
            _fmt(c["leaf5_l3vni_out"][CONTROLLER_LEAF], 5),
            " ".join(_fmt(c["l3vni_in"][lf], 5) for lf in leaves),
            " ".join(_fmt(c["ap_out"][lf], 5) for lf in leaves),
            " ".join(_fmt(c["not_forwarded"][lf], 5) for lf in leaves),
            " ".join("{}:{}".format(lf[-1], c["robot_rx_via"].get(lf, 0))
                     for lf in leaves)))
    print("  l5in/l5out = entered leaf5 from the controller / left it into "
          "the L3VNI; in@N = arrived routed at leafN (vni500 ingress); AP@N = "
          "handed to the robot's link at leafN; nf@N = not forwarded by leafN "
          "(routed in + bridged in - bridged out - AP out); robot rx = "
          "received by the robot, by the leaf whose link it came in on "
          "(END not included)")


def _write_moves_csv(path, moves):
    if not moves:
        return
    dict_keys = [k for k, v in moves[0].items() if isinstance(v, dict)]
    keys = [k for k in moves[0].keys() if k not in dict_keys]
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(keys + dict_keys)
        for m in moves:
            w.writerow([m[k] for k in keys]
                       + [json.dumps(m[k]) for k in dict_keys])


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def _announce_robots(tgen):
    """Every robot pings its gateway once, all at once, so every leaf has a
    fresh neighbor entry for it."""
    pings = [tgen.net[r["name"]].popen(
        ["ping", "-c", "1", "-W", "1", r["gw"]], stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL) for r in ROBOTS]
    for proc in pings:
        proc.wait(timeout=10)


def test_fleet_start_state():
    "Every robot is on its home leaf, in EVPN and on leaf5, before any move."
    tgen = get_topogen()
    if tgen.routers_have_failure():
        pytest.skip(tgen.errors)

    # Re-announce, in case the bring-up checks' pings were long ago.
    _announce_robots(tgen)

    def check(r):
        msg = _robot_at(tgen, r, r["home"])
        if msg:
            # A robot that has been silent for 60 s can have aged out (see
            # test_fleet_audit): announce it again before the next look.
            tgen.net[r["name"]].cmd("ping -c 1 -W 1 {}".format(r["gw"]))
        return msg

    for r in ROBOTS:
        _, result = topotest.run_and_expect(
            lambda r=r: check(r), None, count=60, wait=1)
        assert result is None, result

    for r in ROBOTS:
        out = tgen.net[r["name"]].cmd(
            "tc filter show dev eth0 ingress; ip -br addr")
        assert "matchall" not in out, "{}: radio off at home".format(r["name"])

    dad = _dad_state(tgen)
    RESULTS["dad"] = dad
    want = DAD == "on"
    wrong = {leaf: v for leaf, v in dad.items() if v is not want}
    assert not wrong, "duplicate address detection is not {}: {}".format(
        DAD, wrong)
    _announce("{} robots on their home leaves; DAD {} on every leaf".format(
        len(ROBOTS), DAD))


def test_fleet_mobility():
    "Run the fleet: controller-driven moves (FLEET_MOVE_MODE)."
    tgen = get_topogen()
    if tgen.routers_have_failure():
        pytest.skip(tgen.errors)

    outdir = _fleet_dir(tgen)
    n = len(ROBOTS)
    run_s = BASELINE + (MOVES + 1) * MOVE_INTERVAL + TAIL + STRAND + 30
    _announce(
        "{} robots, {} moves each every {} s (staggered, {:.2f} moves/s "
        "fabric-wide, min stay {} s), HOLD every {} s, deadline {} s, {}, "
        "DAD {}".format(
            n, MOVES, MOVE_INTERVAL, n / MOVE_INTERVAL, MIN_STAY, INTERVAL,
            DEADLINE,
            "bbm gap {} s".format(GAP) if BBM else
            "mbb overlap {} s, old-link tx {}".format(OVERLAP, OLD_TX), DAD))

    _install_counters(tgen)
    before = _read_counters(tgen)
    net_before = _net_stats(tgen)
    sampler = _Sampler(SAMPLE_INTERVAL)
    sampler.start()
    monitors = _Monitors(tgen, run_s + 30, outdir)
    monitors.start()
    captures = (_start_arp_captures(tgen, run_s + 30, outdir)
                if ARP_CAPTURE else {})
    traces = _start_traces(tgen, run_s + 30, outdir) if TRACE else {}
    aps = _start_aps(tgen, run_s + 60) if BBM else {}

    # The robots have been silent since the start-state check: announce
    # them so no robot starts the run with an aged-out entry.
    _announce_robots(tgen)
    t_robots = time.time()
    robot_procs = {r["name"]: _start_robot(tgen, r, run_s) for r in ROBOTS}
    time.sleep(1.0)  # robots bind before the controller starts
    t0 = time.time()
    ctl_proc = _start_controller(tgen)
    _announce("Fleet running; expected about {:.0f} s".format(
        BASELINE + MOVES * MOVE_INTERVAL + MOVE_INTERVAL + TAIL))
    ctl = _collect(ctl_proc, run_s + 60, "controller")
    # From now on the robots are silent: record their neighbor entries
    # aging (test_fleet_audit).
    _start_post_monitors(tgen, outdir)
    _announce("Controller finished after {:.1f} s ({})".format(
        time.time() - t0, ctl["ended_by"]))
    # Robots exit on END, or after run_s if END never reached them.
    robots = {name: _collect(
        proc, max(10, t_robots + run_s + 15 - time.time()), name)
        for name, proc in robot_procs.items()}
    ap_logs = _finish_aps(tgen, aps)
    # The fabric state now, before the idle robots' entries can age.
    STATE["end"] = _snapshot(tgen)
    RESULTS["t_ctl_end"] = ctl["t_end"]
    _announce("End-of-run state snapshot taken {:.1f} s after the controller "
              "finished, in {:.1f} s".format(
                  STATE["end"]["t"] - ctl["t_end"],
                  STATE["end"]["t_done"] - STATE["end"]["t"]))
    samples = sampler.finish()
    after = _read_counters(tgen)
    net_delta = _net_stats_delta(net_before, _net_stats(tgen))
    events = monitors.finish()
    _finish_traces(tgen, traces)
    _finish_arp_captures(tgen, captures)

    with open(os.path.join(outdir, "controller.json"), "w") as f:
        json.dump(ctl, f)
    for name, log in robots.items():
        with open(os.path.join(outdir, "robot_{}.json".format(name)), "w") as f:
            json.dump(log, f)
    for leaf, log in ap_logs.items():
        with open(os.path.join(outdir, "ap_{}.json".format(leaf)), "w") as f:
            json.dump(log, f)

    records = _classify(ctl, robots)
    summary = {}
    for phase in ("baseline", "moves"):
        sel = [x for x in records if x["phase"] == phase
               and x["type"] == "HOLD"]
        if sel:
            summary["{}/HOLD".format(phase)] = _tally(sel)
    moves_sel = [x for x in records if x["type"] == "MOVE"]
    summary["moves/MOVE 1st"] = _tally(
        [x for x in moves_sel if x["attempt"] == 1])
    summary["moves/MOVE resend"] = _tally(
        [x for x in moves_sel if x["attempt"] != 1])
    summary["all"] = _tally(records)
    rtt = {}
    for phase in ("baseline", "moves"):
        vals = sorted(x["rtt"] * 1000 for x in records
                      if x["phase"] == phase and x["rtt"] is not None)
        if vals:
            rtt[phase] = {
                "n": len(vals),
                "p50_ms": round(vals[len(vals) // 2], 2),
                "p99_ms": round(vals[min(len(vals) - 1,
                                         int(len(vals) * 0.99))], 2),
                "p999_ms": round(vals[min(len(vals) - 1,
                                          int(len(vals) * 0.999))], 2),
                "max_ms": round(vals[-1], 2),
                "over_5ms": sum(1 for v in vals if v > 5),
                "over_50ms": sum(1 for v in vals if v > 50),
            }
    _announce("Instruction round trip (ACKed ones): {}".format(
        json.dumps(rtt)))
    per_robot = {r["name"]: _tally([x for x in records
                                    if x["robot"] == r["name"]
                                    and x["phase"] == "moves"])
                 for r in ROBOTS}

    counters = _counter_delta(before, after)
    for r in ROBOTS:
        c = counters[r["name"]]
        # Every datagram to the robot, END included, to compare with leaf5.
        c["controller_sent"] = sum(1 for x in ctl["sent"] if x[1] == r["name"])
        c["not_forwarded"] = {}
        for lf in ROBOT_LEAVES:
            vals = (c["l3vni_in"][lf], c["l2vni_in"][lf], c["l2vni_out"][lf],
                    c["ap_out"][lf])
            c["not_forwarded"][lf] = (None if None in vals else
                                      vals[0] + vals[1] - vals[2] - vals[3])
        c["robot_rx_via"] = {}
        for x in records:
            if x["robot"] == r["name"] and x["via"]:
                c["robot_rx_via"][x["via"]] = \
                    c["robot_rx_via"].get(x["via"], 0) + 1

    moves = _analyze_moves(ctl, robots, records, events, ap_logs)
    _print_tables(summary, per_robot, moves, counters, ctl)
    move_stats = _move_stats(moves)
    _announce("Per-move times over all {} moves (ms): {}".format(
        len(moves), json.dumps({k: v for k, v in move_stats.items()
                                if k != "counts"})))
    _announce("Per-move counts: {}".format(json.dumps(move_stats["counts"])))
    t_last = max((m["t_move_sent"] + m["informed_ms"] / 1000 for m in moves
                  if m["informed_ms"] is not None), default=None)
    load = _load_summary(samples, ctl["t_moves_start"], t_last, records)
    misses = _miss_analysis(ctl, robots, records, events, moves, samples)
    _print_misses(misses, load)
    trace = _trace_analysis(outdir, records) if TRACE else None
    if trace:
        _announce("Packet trace: {} of {} instructions seen; leaves each was "
                  "routed into (vni{} in): {}; lost ones last seen at: "
                  "{}".format(trace["instructions_seen"],
                              trace["instructions"], base.L3VNI,
                              json.dumps(trace["routed_into"]),
                              json.dumps(trace["lost_last_seen"])))
        for x in trace["lost"][:20]:
            print("  lost seq {} {} t={} path={}: {}".format(
                x["seq"], x["robot"], x["t_rel"] and round(x["t_rel"], 2),
                x["path"], " ".join("{}@{:+.1f}ms".format(h, dt * 1000)
                                    for dt, h in x["hops"])))
    _announce("Drop counters that changed during the run: {}".format(
        json.dumps({k: net_delta[k] for k in ("udp", "links", "arp_cache")})))
    _announce("Busiest links (node, dev, rx pkt/s, tx pkt/s): {}".format(
        json.dumps(net_delta["busiest_links"][:10])))
    _announce("Busiest nodes (pkt/s, all interfaces): {}".format(json.dumps(
        sorted(net_delta["packets_per_node"].items(),
               key=lambda kv: -kv[1])[:10])))
    with open(os.path.join(outdir, "fleet_load.json"), "w") as f:
        json.dump(samples, f)

    robot_problems = {name: {"cmd_errors": log["cmd_errors"],
                             "send_errors": log["send_errors"]}
                      for name, log in robots.items()
                      if log["cmd_errors"] or log["send_errors"]}
    RESULTS.update({
        "settings": {
            "robots": [r["name"] for r in ROBOTS], "moves": MOVES,
            "move_interval": MOVE_INTERVAL, "min_stay": MIN_STAY,
            "instruction_interval": INTERVAL,
            "deadline": DEADLINE, "overlap": OVERLAP, "old_tx": OLD_TX,
            "bbm_gap": GAP if BBM else None,
            "dad": DAD, "baseline": BASELINE, "tail": TAIL, "strand": STRAND,
            "arp_capture": ARP_CAPTURE,
            "move_mode": MOVE_MODE,
            "num_robots": len(ROBOTS),
            "nice": NICE,
            "controller_nice": CONTROLLER_NICE,
            "trace": TRACE,
            "reniced": RESULTS.get("reniced"),
        },
        "ended_by": ctl["ended_by"],
        "summary": summary,
        "rtt": rtt,
        "per_robot": per_robot,
        "moves": moves,
        "move_stats": move_stats,
        "misses": misses,
        "trace": trace,
        "load": load,
        "net_drops": net_delta,
        "controller_stalls": len(ctl.get("stalls", [])),
        "counters": counters,
        "robot_duplicates": {n_: log["duplicates"]
                             for n_, log in robots.items()},
        "robot_problems": robot_problems,
        "controller_send_errors": ctl["send_errors"],
        "final_positions": {n_: ctl["robots"][n_]["pos"] for n_ in robots},
        "moves_done": {n_: ctl["robots"][n_]["moves_done"] for n_ in robots},
    })
    with open(os.path.join(outdir, "fleet_results.json"), "w") as f:
        json.dump(RESULTS, f, indent=1)
    _write_moves_csv(os.path.join(outdir, "fleet_moves.csv"), moves)
    _announce("Results in {}".format(outdir))
    if robot_problems:
        _announce("Robot-side command or send errors: {}".format(
            json.dumps(robot_problems)[:2000]))

    # Validity of the measurement, not its outcome.
    unknown = [n_ for n_, r in ctl["robots"].items() if r["state"] == "unknown"]
    assert not unknown, "never reported a position: {}".format(unknown)
    base_t = summary.get("baseline/HOLD")
    assert base_t and base_t["sent"] > 0, "no baseline instructions were sent"
    assert any(robots[n_]["received"] for n_ in robots), \
        "no robot received anything"
    if ENFORCE:
        assert summary["all"]["missed"] == 0, \
            "{} instructions missed".format(summary["all"]["missed"])


def test_fleet_final_state():
    """EVPN state at the end of the run: where every leaf thinks each robot
    is. Read from the snapshot taken as soon as the controller finished
    (STATE["end"]), before the robots have been idle long enough for their
    neighbor entries to age."""
    tgen = get_topogen()
    if tgen.routers_have_failure():
        pytest.skip(tgen.errors)
    final = RESULTS.get("final_positions")
    snap = STATE.get("end")
    if not final or not snap:
        pytest.skip("test_fleet_mobility did not run")

    state = {}
    problems = []
    _announce("Final EVPN state, {:.1f} s after the controller finished "
              "(type/seq per leaf; seq = local for the local leaf, remote "
              "elsewhere)".format(snap["t"] - RESULTS["t_ctl_end"]))
    print("  {:<8} {:<6} {} | {:>6} {:<6}".format(
        "robot", "at", " ".join("{:>14}".format(lf) for lf in ROBOT_LEAVES),
        "dup", "leaf5"))
    for r in ROBOTS:
        at = final.get(r["name"])
        row = {}
        dup = False
        for lf in ROBOT_LEAVES:
            info = snap["leaves"][lf]["macs"].get(r["mac"]) or {}
            row[lf] = {k: info.get(k) for k in (
                "type", "remoteVtep", "localSequence", "remoteSequence",
                "isDuplicate")}
            dup = dup or bool(info.get("isDuplicate"))
        l5 = _snap_l5_route(snap, r)
        state[r["name"]] = {"at": at, "leaves": row, "leaf5_via": l5}
        msg = _snap_robot_at(snap, r, at) if at else "position unknown"
        if msg:
            problems.append("{}: {}".format(r["name"], msg))
        cells = []
        for lf in ROBOT_LEAVES:
            e = row[lf]
            if e["type"] == "local":
                cells.append("local s{}".format(e["localSequence"]))
            elif e["type"] == "remote":
                cells.append("{} s{}".format(
                    VTEP_LEAF.get(e["remoteVtep"], e["remoteVtep"]),
                    e["remoteSequence"]))
            else:
                cells.append("none")
        print("  {:<8} {:<6} {} | {:>6} {:<6}".format(
            r["name"], str(at), " ".join("{:>14}".format(c) for c in cells),
            "yes" if dup else "no", str(VTEP_LEAF.get(l5, l5))))
    RESULTS["final_state"] = state
    RESULTS["final_state_problems"] = problems
    with open(os.path.join(_fleet_dir(tgen), "fleet_results.json"), "w") as f:
        json.dump(RESULTS, f, indent=1)
    for p in problems:
        _announce("Final state: " + p)
    _announce("Final state: {} problem(s) across {} robots".format(
        len(problems), len(ROBOTS)))
    if ENFORCE:
        assert not problems, problems


MACIP_KEY = re.compile(
    r"\[2\]:\[0\]:\[48\]:\[([0-9a-f:]+)\](?::\[32\]:\[([0-9.]+)\])?$")




def _snapshot(tgen):
    """The whole EVPN state for the robots in a few bulk commands, so it is
    taken within seconds: per robot leaf the kernel neighbors on br1000,
    zebra's MAC table and ARP cache for VNI 1000; on leaf5 the EVPN MAC/IP
    routes and the VRF routes."""
    snap = {"t": time.time(), "leaves": {}}
    for lf in ROBOT_LEAVES:
        g = tgen.gears[lf]
        macs = g.vtysh_cmd("show evpn mac vni {} json".format(ROBOT_VNI),
                           isjson=True) or {}
        arp = g.vtysh_cmd("show evpn arp-cache vni {} json".format(
            ROBOT_VNI), isjson=True) or {}
        kern = {}
        for line in tgen.net[lf].cmd(
                "ip -d neigh show dev {}".format(ROBOT_BR)).splitlines():
            if line.strip():
                kern[line.split()[0]] = line.strip()
        snap["leaves"][lf] = {"macs": macs.get("macs", {}), "arp": arp,
                              "kernel": kern}
    l5 = tgen.gears[CONTROLLER_LEAF]
    snap["bgp_macip"] = l5.vtysh_cmd(
        "show bgp l2vpn evpn route type macip json", isjson=True) or {}
    snap["routes"] = l5.vtysh_cmd("show ip route vrf {} json".format(
        base.TENANT_VRF), isjson=True) or {}
    snap["t_done"] = time.time()
    return snap


def _snap_l5_route(snap, r):
    "VTEP of leaf5's BGP /32 for the robot in a snapshot, or None."
    for entry in snap["routes"].get("{}/32".format(r["addr"]), []):
        if entry.get("protocol") != "bgp":
            continue
        for nh in entry.get("nexthops", []):
            if nh.get("ip"):
                return nh["ip"]
    return None


def _snap_robot_at(snap, r, leaf):
    "None if the snapshot says the robot is on leaf everywhere, else why."
    vtep = base.LEAVES[leaf]["lo"]
    for lf in ROBOT_LEAVES:
        info = snap["leaves"][lf]["macs"].get(r["mac"])
        if info is None:
            return "{}: no MAC entry for {}".format(lf, r["name"])
        if lf == leaf:
            if info.get("type") != "local":
                return "{}: {} is {} (want local)".format(
                    lf, r["name"], info.get("type"))
        elif info.get("type") != "remote" or info.get("remoteVtep") != vtep:
            return "{}: {} is {} via {} (want remote via {})".format(
                lf, r["name"], info.get("type"), info.get("remoteVtep"), vtep)
    via = _snap_l5_route(snap, r)
    if via != vtep:
        return "leaf5: /32 for {} via {} (want {})".format(r["name"], via, vtep)
    return None


def _audit_kernel(snap, r, at):
    "Kernel neighbor entry for the robot's IP on every robot leaf."
    problems, rows = [], {}
    for lf in ROBOT_LEAVES:
        out = snap["leaves"][lf]["kernel"].get(r["addr"], "")
        rows[lf] = out
        if not out:
            problems.append("{}: no kernel entry".format(lf))
            continue
        if r["mac"] not in out:
            problems.append("{}: wrong MAC: {}".format(lf, out))
        if any(st in out for st in ("FAILED", "INCOMPLETE")):
            problems.append("{}: unresolved: {}".format(lf, out))
        own = "extern_learn" in out and "NOARP" in out
        if lf == at and own:
            problems.append("{}: robot is here but entry is zebra's remote "
                            "copy: {}".format(lf, out))
        if lf != at and not own:
            problems.append("{}: robot is elsewhere but entry is not zebra's "
                            "remote copy: {}".format(lf, out))
    return problems, rows


def _audit_zebra(snap, r, at):
    "zebra's ARP cache entry for the robot's IP on every robot leaf."
    problems, rows = [], {}
    vtep = base.LEAVES[at]["lo"]
    for lf in ROBOT_LEAVES:
        e = snap["leaves"][lf]["arp"].get(r["addr"])
        rows[lf] = e if isinstance(e, dict) else {}
        if not isinstance(e, dict) or "type" not in e:
            problems.append("{}: no zebra entry".format(lf))
            continue
        if e.get("mac") != r["mac"]:
            problems.append("{}: zebra MAC {}".format(lf, e.get("mac")))
        if lf == at and e.get("type") != "local":
            problems.append("{}: zebra type {} (want local)".format(
                lf, e.get("type")))
        if lf != at and (e.get("type") != "remote"
                         or e.get("remoteVtep") != vtep):
            problems.append("{}: zebra {} via {} (want remote via {})".format(
                lf, e.get("type"), e.get("remoteVtep"), vtep))
    return problems, rows


def _audit_bgp(snap):
    "Every robot MAC and MAC+IP route in leaf5's EVPN table, by RD."
    out = snap["bgp_macip"]
    routes = {}
    for rd, block in out.items():
        if not isinstance(block, dict):
            continue
        for key, val in block.items():
            m = MACIP_KEY.match(key)
            if not m:
                continue
            seq = re.findall(r"MM:(\d+)", json.dumps(val))
            routes.setdefault(m.group(1), []).append({
                "rd": rd, "ip": m.group(2),
                "mm": int(seq[0]) if seq else 0})
    return routes


def _log_errors(tgen):
    "FRR error-code (EC) lines and crash markers in every router's logs."
    found = {}
    for rname in tgen.routers():
        for daemon in ("zebra", "bgpd"):
            path = os.path.join(tgen.logdir, rname, daemon + ".log")
            try:
                lines = open(path, errors="replace").read().splitlines()
            except OSError:
                continue
            for ln in lines:
                if ("[EC " in ln or "Received signal" in ln
                        or "Backtrace" in ln or "assert" in ln.lower()):
                    msg = re.sub(r"^\S+ \S+ ", "", ln)
                    key = "{} {}: {}".format(rname, daemon, msg[:160])
                    found[key] = found.get(key, 0) + 1
    return found


def _audit_snapshot(snap, final, moves_done):
    "Audit every robot in one snapshot; returns {robot: {...}}, total."
    routes = _audit_bgp(snap)
    res, total = {}, 0
    for r in ROBOTS:
        at = final.get(r["name"])
        moves = moves_done.get(r["name"])
        problems = []
        k_probs, k_rows = _audit_kernel(snap, r, at)
        z_probs, z_rows = _audit_zebra(snap, r, at)
        problems += ["kernel " + p for p in k_probs]
        problems += ["zebra " + p for p in z_probs]
        rd_want = "{}:{}".format(base.LEAVES[at]["lo"], ROBOT_VNI)
        mine = routes.get(r["mac"], [])
        mac_only = [x for x in mine if not x["ip"]]
        mac_ip = [x for x in mine if x["ip"]]
        if len(mac_only) != 1 or mac_only[0]["rd"] != rd_want:
            problems.append("bgp MAC routes {} (want one from {})".format(
                [x["rd"] for x in mac_only], rd_want))
        if (len(mac_ip) != 1 or mac_ip[0]["rd"] != rd_want
                or mac_ip[0]["ip"] != r["addr"]):
            problems.append("bgp MAC+IP routes {} (want one for {} from "
                            "{})".format([(x["rd"], x["ip"]) for x in mac_ip],
                                         r["addr"], rd_want))
        seqs = sorted({x["mm"] for x in mine})
        # bbm: a move whose withdraw arrived first starts again at sequence
        # 0, so the sequence doesn't count moves; it is reported only.
        if not BBM and moves is not None and seqs != [moves]:
            problems.append("bgp mobility sequence {} (want {} = moves "
                            "made)".format(seqs, moves))
        res[r["name"]] = {"at": at, "moves": moves, "problems": problems,
                          "kernel": k_rows, "zebra": z_rows, "bgp": mine,
                          "seqs": seqs}
        total += len(problems)
    return res, total


def _post_neigh_deletes(text, t_ref):
    """Kernel deletions of robot IPs after the run, from the post-run
    neighbor monitor: {ip: [(seconds after t_ref, line)]}."""
    out = {}
    for t, line in _parse_bridge(text):
        if not line.startswith("Deleted "):
            continue
        ip = line.split()[1]
        out.setdefault(ip, []).append((round(t - t_ref, 1), line))
    return out


def test_fleet_audit():
    """Look for anything left wrong after the moves.

    Per robot: the kernel neighbor entry and zebra's ARP cache on every
    robot leaf, the MAC and MAC+IP routes in leaf5's EVPN table (exactly
    one of each, from the robot's current leaf, with a mobility sequence
    equal to the number of moves it made), and the error codes in every
    router's zebra and bgpd logs.

    The audit is made on the snapshot from the end of the run, and again
    on a fresh one taken now. The robots stop sending when the run ends, so
    by now their neighbor entries may have aged: the kernel deletes an
    unused one after gc_stale_time once the neighbor table holds
    gc_thresh1 or more entries (one table for all namespaces on this
    kernel). The post-run neighbor monitor shows when that happened.
    """
    tgen = get_topogen()
    if tgen.routers_have_failure():
        pytest.skip(tgen.errors)
    final = RESULTS.get("final_positions")
    end = STATE.get("end")
    if not final or not end:
        pytest.skip("test_fleet_mobility did not run")

    late = _snapshot(tgen)
    STATE["late"] = late
    post_text = _stop_post_monitors(tgen)
    t_end = RESULTS["t_ctl_end"]
    deletes = {}
    for lf, text in post_text.items():
        for ip, evs in _post_neigh_deletes(text, t_end).items():
            deletes.setdefault(ip, {})[lf] = evs
    moves_done = RESULTS.get("moves_done", {})
    at_end, total_end = _audit_snapshot(end, final, moves_done)
    at_late, total_late = _audit_snapshot(late, final, moves_done)
    audit = {"t_end_snapshot": round(end["t"] - t_end, 1),
             "t_late_snapshot": round(late["t"] - t_end, 1),
             "robots": at_end, "late": {}, "log_errors": _log_errors(tgen)}
    _announce("Audit of the state {:.1f} s after the controller finished"
              .format(end["t"] - t_end))
    for r in ROBOTS:
        x = at_end[r["name"]]
        print("  {:<8} at {:<6} moves {:<2} bgp seq {:<8} {}".format(
            r["name"], str(x["at"]), str(x["moves"]), str(x["seqs"]),
            "ok" if not x["problems"] else "; ".join(x["problems"])))
    changed = {}
    for r in ROBOTS:
        y = at_late[r["name"]]
        if y["problems"] == at_end[r["name"]]["problems"]:
            continue
        local = y["at"]
        dl = deletes.get(r["addr"], {})
        changed[r["name"]] = {
            "problems": y["problems"],
            "kernel_deleted_on": {lf: evs[0] for lf, evs in dl.items()},
            # Aged out: deleted first on its own leaf as a STALE entry
            # (kernel GC), then everywhere else (zebra, after the withdraw).
            "aged_out": bool(dl.get(local))
            and "STALE" in dl[local][0][1],
        }
    audit["late"] = changed
    _announce("Audit again {:.1f} s after the controller finished: {} "
              "robot(s) changed since the end-of-run snapshot, {} of them "
              "aged out (own leaf deleted the idle STALE entry)".format(
                  late["t"] - t_end, len(changed),
                  sum(1 for c in changed.values() if c["aged_out"])))
    for name, c in sorted(changed.items()):
        own = c["kernel_deleted_on"].get(at_late[name]["at"])
        print("  {:<8} {} {}".format(
            name, "aged out" if c["aged_out"] else "CHANGED",
            "own leaf deleted it {} s after the run: {}".format(*own)
            if own else "; ".join(c["problems"])))
    print("  FRR error codes in logs: {}".format(
        "none" if not audit["log_errors"] else ""))
    for key, cnt in sorted(audit["log_errors"].items()):
        print("    {} x{}".format(key, cnt))
    RESULTS["audit"] = audit
    with open(os.path.join(_fleet_dir(tgen), "fleet_results.json"), "w") as f:
        json.dump(RESULTS, f, indent=1)
    with open(os.path.join(_fleet_dir(tgen), "fleet_state.json"), "w") as f:
        json.dump(STATE, f)
    not_aged = [n for n, c in changed.items() if not c["aged_out"]]
    _announce("Audit: {} problem(s) across {} robots at the end of the run; "
              "{} problem(s) at the second look ({} robots aged out, {} "
              "changed otherwise); {} distinct log error line(s)".format(
                  total_end, len(ROBOTS), total_late,
                  len(changed) - len(not_aged), len(not_aged),
                  len(audit["log_errors"])))
    if ENFORCE:
        assert total_end == 0, "audit found {} problems".format(total_end)
        assert not not_aged, "state changed after the run: {}".format(
            not_aged)


if __name__ == "__main__":
    args = ["-s"] + sys.argv[1:]
    sys.exit(pytest.main(args))
