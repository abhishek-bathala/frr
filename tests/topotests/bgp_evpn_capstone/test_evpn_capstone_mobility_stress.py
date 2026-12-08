#!/usr/bin/env python
# SPDX-License-Identifier: ISC

#
# test_evpn_capstone_mobility_stress.py
# Part of NetDEF Topology Tests
#
# Copyright (c) 2026 by the FRR Capstone Program
#


"""
test_evpn_capstone_mobility_stress.py: Move many robots between the leaves.

Reproduces the warehouse mobility problem from doc/capstone/project_proposal.md
(see doc/capstone/claude/reproduction_next_steps.md). The fabric is the
checked-in topology, unchanged: spine1-2 and leaf1-5 with their frr.conf
files. Only the number of robots varies.

  * Robot leaves ("access points"): leaf1-leaf4, all on L2VNI 1000. leaf5
    hosts the controller on L2VNI 2000.
  * Each robot is cabled to every robot leaf; only one access link is live.
  * A move bridges the robot's port on the new leaf and unplugs it from the
    old one, then the robot pings its anycast gateway so the new leaf learns
    it (unless LEARN=none).

Measured per move and written to <logdir>/stress/:

  * convergence: move start until every leaf has the new location (MAC local
    on the new leaf, remote via the new VTEP on the other robot leaves, /32
    via the new VTEP in VRF500 on leaf5). Timed from `bridge monitor fdb` and
    `ip monitor route` events, not by polling vtysh.
  * reachability gap: move start until the controller's next ping reply.
  * BGP UPDATE messages sent/received per router over the run.
  * final MAC mobility sequence number per leaf, and duplicate (DAD) flags.

events.csv holds every raw monitor line that mentions a robot, interleaved
with move markers, for tracing moves that didn't converge.

The test only fails if the fabric doesn't come up; the metrics are data.

Parameters (environment variables):

  NUM_ROBOTS        robots, 1-150 (default 1)
  MV_COUNT          moves per robot (default 10)
  MV_INT            seconds between moves of one robot (default 20)
  MV_ORDER          roundrobin | random (default roundrobin)
  MV_MODE           bbm (break-before-make) | mbb (make-before-break)
                    (default bbm)
  LEARN             ping | none: robot pings its gateway after a move
                    (default ping)
  DAD               off | on: duplicate address detection (default off,
                    per the customer decision in reproduction_next_steps.md)
  PING_INT          controller ping interval per robot, seconds (default 0.2)
  CONVERGE_TIMEOUT  seconds to wait for the last moves to converge (default 30)
  ATTACH_DELAY      bbm only: seconds the robot stays off the network between
                    leaving the old leaf and joining the new one (default 0,
                    which keeps the original ~70 ms gap). A control for the
                    IP-learning race: a gap longer than the old leaf's
                    withdraw should avoid it. Moves run one at a time, so a
                    delay longer than the gap between scheduled moves
                    (MV_INT / NUM_ROBOTS) makes later moves start late.
  SEED              random seed for MV_ORDER=random (default 1)
  VIS               off | on: publish the topology and every robot move to
                    visualizer_server.py (default off). Posts are sent from a
                    background thread so they don't delay moves.
  VIS_URL           visualizer address (default http://127.0.0.1:5000)
  ROUTE_SAMPLER     off | on: poll EVPN route counts on every leaf, write
                    them to route_samples.csv and, with VIS=on, feed
                    /route-chart (default off). Adds vtysh load on the leaves
                    while moves are being timed.
  ROUTE_SAMPLE_INT_SECONDS  sampler interval, >= 0.5 (default 1.0)
  CTRLER_SUBNET     separate | shared (default separate).
                    separate: the checked-in setup. The controller is
                      20.0.0.51 on L2VNI 2000 behind leaf5, so controller to
                      robot traffic is routed (VRF500 / L3VNI 500), and leaf5's
                      convergence target is the robot /32 in VRF500.
                    shared: leaf5 runs the robots' L2VNI 1000 (same anycast
                      gateway 45.0.0.1) and the controller is 45.0.0.51, so
                      the traffic is bridged by MAC, and leaf5's convergence
                      target is the robot MAC via the new VTEP. leaf5 gets
                      leaf1's config with leaf5's identity (hostname,
                      10.0.0.5, AS 65015); the topology doesn't change.
"""

import csv
import heapq
import json
import os
import queue
import random
import re
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

# Save the Current Working Directory to find configuration files.
CWD = os.path.dirname(os.path.realpath(__file__))
sys.path.append(os.path.join(CWD, "../"))

# pylint: disable=C0413
from lib import topotest
from lib.topogen import Topogen, get_topogen
from lib.topolog import logger

pytestmark = [pytest.mark.bgpd, pytest.mark.evpn]


def _env_int(name, default, lo, hi):
    value = int(os.environ.get(name, default))
    if not lo <= value <= hi:
        raise ValueError("{} must be in {}..{}, got {}".format(name, lo, hi, value))
    return value


def _env_choice(name, default, choices):
    value = os.environ.get(name, default).lower()
    if value not in choices:
        raise ValueError("{} must be one of {}, got {}".format(name, choices, value))
    return value


NUM_ROBOTS = _env_int("NUM_ROBOTS", 1, 1, 150)
MV_COUNT = _env_int("MV_COUNT", 10, 1, 100000)
MV_INT = float(os.environ.get("MV_INT", "20"))
MV_ORDER = _env_choice("MV_ORDER", "roundrobin", ("roundrobin", "random"))
MV_MODE = _env_choice("MV_MODE", "bbm", ("bbm", "mbb"))
LEARN = _env_choice("LEARN", "ping", ("ping", "none"))
DAD = _env_choice("DAD", "off", ("off", "on"))
PING_INT = max(0.01, float(os.environ.get("PING_INT", "0.2")))
CONVERGE_TIMEOUT = float(os.environ.get("CONVERGE_TIMEOUT", "30"))
ATTACH_DELAY = max(0.0, float(os.environ.get("ATTACH_DELAY", "0")))
SEED = int(os.environ.get("SEED", "1"))
VIS = _env_choice("VIS", "off", ("off", "on"))
VIS_URL = os.environ.get("VIS_URL", "http://127.0.0.1:5000")
ROUTE_SAMPLER = _env_choice("ROUTE_SAMPLER", "off", ("off", "on"))
ROUTE_SAMPLE_INT = max(
    0.5, float(os.environ.get("ROUTE_SAMPLE_INT_SECONDS", "1.0"))
)
CTRLER_SUBNET = _env_choice("CTRLER_SUBNET", "separate", ("separate", "shared"))
HOST_CONFIG_CMD = "ip -br addr; ip -br link; ip route"

ANYCAST_MAC = "00:00:5e:00:01:01"
L3VNI = 500
L3BR = "br500"
TENANT_VRF = "VRF500"

ROBOT_L2VNI = 1000
ROBOT_BR = "br1000"
ROBOT_GW = "45.0.0.1"

# The checked-in fabric (see project_topology.pdf). Don't change the number
# of spines or leaves; only the robot count is a parameter.
SPINES = ["spine1", "spine2"]


def _leaf_spec(index, l2vni, svi, gw):
    return {
        "lo": "10.0.0.{}".format(index),
        "l2vni": l2vni,
        "l2br": "br{}".format(l2vni),
        "svi": svi,
        "gw": gw,
    }


ROBOT_LEAVES = ["leaf1", "leaf2", "leaf3", "leaf4"]
CONTROLLER_LEAF = "leaf5"

LEAVES = {}
for _i, _leaf in enumerate(ROBOT_LEAVES, start=1):
    LEAVES[_leaf] = _leaf_spec(_i, ROBOT_L2VNI, "45.0.0.1/24", ROBOT_GW)
if CTRLER_SUBNET == "shared":
    LEAVES[CONTROLLER_LEAF] = _leaf_spec(5, ROBOT_L2VNI, "45.0.0.1/24", ROBOT_GW)
    CONTROLLER = {
        "name": "controller",
        "ip": "45.0.0.51/24",
        "mac": "00:00:00:00:00:51",
    }
else:
    LEAVES[CONTROLLER_LEAF] = _leaf_spec(5, 2000, "20.0.0.1/24", "20.0.0.1")
    CONTROLLER = {
        "name": "controller",
        "ip": "20.0.0.51/24",
        "mac": "00:00:00:00:00:51",
    }
# Leaves that carry the robot VNI and so hold robot MAC entries.
MAC_LEAVES = ROBOT_LEAVES + ([CONTROLLER_LEAF] if CTRLER_SUBNET == "shared" else [])

ROBOTS = [
    {
        "name": "robot{}".format(k),
        "addr": "45.0.0.{}".format(100 + k),
        "ip": "45.0.0.{}/24".format(100 + k),
        "mac": "00:00:00:00:02:{:02x}".format(k),
        "start_leaf": ROBOT_LEAVES[(k - 1) % len(ROBOT_LEAVES)],
    }
    for k in range(1, NUM_ROBOTS + 1)
]
ROBOT_BY_MAC = {r["mac"]: r for r in ROBOTS}
ROBOT_BY_ADDR = {r["addr"]: r for r in ROBOTS}


def _announce(msg):
    """Print a timestamped status line to the pytest console (needs pytest -s)."""
    line = "[stress] {}".format(msg)
    print(line, flush=True)
    logger.info(msg)


class Visualizer:
    """Send events to visualizer_server.py from a background thread.

    Same events as test_evpn_capstone_mobility.py (ADD_NODE, ADD_LINK,
    DEL_LINK, NODE_CONFIG, ROUTE_SAMPLE). post() never blocks the caller, so
    publishing moves doesn't change their timing.
    """

    def __init__(self):
        self.enabled = False
        self.queue = queue.Queue()
        self.thread = None

    def _send(self, event):
        req = urllib.request.Request(
            VIS_URL + "/event",
            data=json.dumps(event).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            urllib.request.urlopen(req, timeout=1).close()
            return True
        except (urllib.error.URLError, OSError):
            return False

    def start(self):
        "Reset the visualizer; stay disabled if it isn't reachable."
        if VIS != "on":
            return False
        if not self._send({"action": "RESET"}):
            _announce("Visualizer not reachable at {}, skipping".format(VIS_URL))
            return False
        self.enabled = True
        self.thread = threading.Thread(target=self._worker, daemon=True)
        self.thread.start()
        return True

    def _worker(self):
        while True:
            event = self.queue.get()
            if event is None:
                return
            self._send(event)

    def post(self, event):
        if self.enabled:
            self.queue.put(event)

    def stop(self):
        if self.thread is not None:
            self.queue.put(None)
            self.thread.join(timeout=10)
        self.enabled = False


VIZ = Visualizer()


def _viz_publish(tgen):
    "Send nodes, links (each robot at its start leaf) and configs."
    for spine in SPINES:
        VIZ.post({"action": "ADD_NODE", "id": spine, "type": "spine"})
    for leaf in LEAVES:
        VIZ.post({"action": "ADD_NODE", "id": leaf, "type": "vtep"})
    hosts = [CONTROLLER["name"]] + [robot["name"] for robot in ROBOTS]
    for host in hosts:
        VIZ.post({"action": "ADD_NODE", "id": host, "type": "host"})

    for spine in SPINES:
        for leaf in LEAVES:
            VIZ.post({"action": "ADD_LINK", "source": spine, "target": leaf})
    VIZ.post(
        {"action": "ADD_LINK", "source": CONTROLLER_LEAF, "target": CONTROLLER["name"]}
    )
    for robot in ROBOTS:
        VIZ.post(
            {"action": "ADD_LINK", "source": robot["start_leaf"], "target": robot["name"]}
        )

    for rname, router in tgen.routers().items():
        VIZ.post(
            {
                "action": "NODE_CONFIG",
                "id": rname,
                "config": router.vtysh_cmd("show running-config"),
            }
        )
    for host in hosts:
        VIZ.post(
            {
                "action": "NODE_CONFIG",
                "id": host,
                "config": tgen.net[host].cmd(HOST_CONFIG_CMD),
            }
        )


def _leaf_route_counts(router):
    "Return RT-2, all-EVPN and received-prefix counts for one leaf."
    macip = router.vtysh_cmd("show bgp l2vpn evpn route type macip json", isjson=True)
    evpn = router.vtysh_cmd("show bgp l2vpn evpn route json", isjson=True)
    summary = router.vtysh_cmd("show bgp l2vpn evpn summary json", isjson=True)
    pfx_rcvd = sum(
        int(peer.get("pfxRcd", 0)) for peer in summary.get("peers", {}).values()
    )
    return {
        "macip": int(macip.get("numPrefix", 0)),
        "evpn": int(evpn.get("numPrefix", 0)),
        "pfx_rcvd": pfx_rcvd,
    }


class RouteSampler:
    "Poll EVPN route counts on every leaf; keep them and feed /route-chart."

    METRICS = ("macip", "evpn", "pfx_rcvd")

    def __init__(self):
        self.rows = []
        self.stop_event = threading.Event()
        self.thread = None

    def start(self, tgen):
        if ROUTE_SAMPLER != "on":
            return
        VIZ.post({"action": "ROUTE_SAMPLE_RESET"})
        self.thread = threading.Thread(target=self._run, args=(tgen,), daemon=True)
        self.thread.start()
        _announce(
            "Route sampler polling every {}s".format(ROUTE_SAMPLE_INT)
        )

    def _run(self, tgen):
        while not self.stop_event.wait(ROUTE_SAMPLE_INT):
            now = time.time()
            sample = {m: {"total": 0, "per_router": {}} for m in self.METRICS}
            for leaf in LEAVES:
                try:
                    counts = _leaf_route_counts(tgen.gears[leaf])
                except Exception:  # pylint: disable=broad-except
                    # Router may be starting or stopping; skip it this round.
                    continue
                self.rows.append(dict(t="{:.6f}".format(now), leaf=leaf, **counts))
                for m in self.METRICS:
                    sample[m]["per_router"][leaf] = counts[m]
                    sample[m]["total"] += counts[m]
            VIZ.post(
                {
                    "action": "ROUTE_SAMPLE",
                    "ts": time.strftime("%H:%M:%S", time.localtime(now)),
                    "metrics": sample,
                }
            )

    def stop(self, path):
        "Stop polling and write the samples to path (if any were taken)."
        if self.thread is None:
            return
        self.stop_event.set()
        self.thread.join(timeout=10)
        if self.rows:
            _write_csv(path, self.rows, ["t", "leaf"] + list(self.METRICS))


SAMPLER = RouteSampler()


def _write_frr_configs(confdir):
    """Copy each router's checked-in frr.conf; return router -> path.

    The only change is DAD=off, which adds `no dup-addr-detection` to each
    leaf's EVPN address family (right after `advertise-all-vni`).
    """
    os.makedirs(confdir, exist_ok=True)
    paths = {}
    for rname in SPINES + list(LEAVES):
        if CTRLER_SUBNET == "shared" and rname == CONTROLLER_LEAF:
            # Configure leaf5 like a robot leaf: leaf1's config with leaf5's
            # identity (hostname, loopback/router-id/RDs, ASN).
            with open(os.path.join(CWD, "leaf1", "frr.conf")) as f:
                text = f.read()
            text = text.replace("hostname leaf1\n", "hostname leaf5\n")
            text = re.sub(r"\b10\.0\.0\.1\b", "10.0.0.5", text)
            text = re.sub(r"\b65011\b", "65015", text)
        else:
            with open(os.path.join(CWD, rname, "frr.conf")) as f:
                text = f.read()
        if DAD == "off" and rname in LEAVES:
            marker = "  advertise-all-vni\n"
            assert text.count(marker) == 1, "{}: no advertise-all-vni".format(rname)
            text = text.replace(marker, marker + "  no dup-addr-detection\n")
        paths[rname] = os.path.join(confdir, "{}.conf".format(rname))
        with open(paths[rname], "w") as f:
            f.write(text)
    return paths


def build_topo(tgen):
    "Build spines, leaves, the controller, and robots cabled to every robot leaf."
    for spine in SPINES:
        tgen.add_router(spine)
    for leaf in LEAVES:
        tgen.add_router(leaf)

    for spine in SPINES:
        for leaf in LEAVES:
            tgen.add_link(
                tgen.gears[spine],
                tgen.gears[leaf],
                "eth-{}".format(leaf),
                "eth-{}".format(spine),
            )

    tgen.add_host(
        CONTROLLER["name"],
        CONTROLLER["ip"],
        "via {}".format(LEAVES[CONTROLLER_LEAF]["gw"]),
    )
    tgen.add_link(
        tgen.gears[CONTROLLER["name"]],
        tgen.gears[CONTROLLER_LEAF],
        "eth0",
        "eth-{}".format(CONTROLLER["name"]),
    )

    for robot in ROBOTS:
        # _setup_access_ports moves the IP and default route onto the start
        # leaf's interface, whichever one topogen configured.
        tgen.add_host(robot["name"], robot["ip"], "via {}".format(ROBOT_GW))
        for leaf in ROBOT_LEAVES:
            tgen.add_link(
                tgen.gears[robot["name"]],
                tgen.gears[leaf],
                "eth-{}".format(leaf),
                "eth-{}".format(robot["name"]),
            )


def _setup_leaf_dataplane(tgen, leaf, spec):
    "Create VRF, L3VNI, L2VNI and SVI on a leaf."
    tgen.net[leaf].cmd_raises(
        """
ip link add {vrf} type vrf table {l3vni}
ip link set {vrf} up

ip link add {l3br} type bridge stp_state 0
ip link set {l3br} master {vrf}
ip link set {l3br} up
ip link add vni{l3vni} type vxlan id {l3vni} dstport 4789 local {lo} nolearning
ip link set vni{l3vni} master {l3br}
ip link set vni{l3vni} up

ip link add {l2br} type bridge stp_state 0
ip link set {l2br} address {mac}
ip link set {l2br} master {vrf}
ip address add {svi} dev {l2br}
ip link set {l2br} up
ip link add vni{l2vni} type vxlan id {l2vni} dstport 4789 local {lo} nolearning
ip link set vni{l2vni} master {l2br}
ip link set vni{l2vni} up
""".format(
            vrf=TENANT_VRF,
            l3vni=L3VNI,
            l3br=L3BR,
            l2vni=spec["l2vni"],
            l2br=spec["l2br"],
            lo=spec["lo"],
            svi=spec["svi"],
            mac=ANYCAST_MAC,
        )
    )


def _setup_access_ports(tgen):
    "Bridge each robot's port on its start leaf only; keep the rest down."
    leaf = CONTROLLER_LEAF
    tgen.net[leaf].cmd_raises(
        "ip link set eth-{h} master {br}; ip link set eth-{h} up".format(
            h=CONTROLLER["name"], br=LEAVES[leaf]["l2br"]
        )
    )
    tgen.net[CONTROLLER["name"]].cmd_raises(
        "ip link set dev eth0 address {}".format(CONTROLLER["mac"])
    )

    for leaf in ROBOT_LEAVES:
        cmds = []
        for robot in ROBOTS:
            port = "eth-{}".format(robot["name"])
            if robot["start_leaf"] == leaf:
                cmds.append("ip link set {} master {}".format(port, ROBOT_BR))
                cmds.append("ip link set {} up".format(port))
            else:
                cmds.append("ip link set {} down".format(port))
        tgen.net[leaf].cmd_raises("\n".join(cmds))

    for robot in ROBOTS:
        cmds = []
        # Don't rely on which interface topogen put the host IP on; put it on
        # the start leaf's interface explicitly.
        for leaf in ROBOT_LEAVES:
            intf = "eth-{}".format(leaf)
            cmds.append("ip link set {} down".format(intf))
            cmds.append("ip addr flush dev {}".format(intf))
            cmds.append("ip link set {} address {}".format(intf, robot["mac"]))
        start = "eth-{}".format(robot["start_leaf"])
        cmds.append("ip addr add {} dev {}".format(robot["ip"], start))
        cmds.append("ip link set {} up".format(start))
        cmds.append("ip route replace default via {} dev {}".format(ROBOT_GW, start))
        tgen.net[robot["name"]].cmd_raises("\n".join(cmds))


def setup_module(mod):
    "Sets up the pytest environment"
    tgen = Topogen(build_topo, mod.__name__)
    _announce(
        "Building topology: {} robots, DAD {}".format(NUM_ROBOTS, DAD)
    )
    tgen.start_topology()
    _announce("Topology namespaces are up; logdir={}".format(tgen.logdir))

    for leaf, spec in LEAVES.items():
        _setup_leaf_dataplane(tgen, leaf, spec)
    _setup_access_ports(tgen)

    paths = _write_frr_configs(os.path.join(tgen.logdir, "stress", "configs"))
    for rname, router in tgen.routers().items():
        router.load_frr_config(paths[rname])
    tgen.start_router()
    _announce("FRR started on all routers")

    if VIZ.start():
        _viz_publish(tgen)
        _announce("Topology published to visualizer at {}".format(VIS_URL))
    SAMPLER.start(tgen)


def teardown_module(mod):
    "Teardown the pytest environment"
    tgen = get_topogen()
    outdir = os.path.join(tgen.logdir, "stress")
    os.makedirs(outdir, exist_ok=True)
    SAMPLER.stop(os.path.join(outdir, "route_samples.csv"))
    VIZ.stop()
    tgen.stop_topology()


def _peers_established(router, afi, expected_peers):
    "Return None when all expected peers are Established, else a message."
    output = router.vtysh_cmd("show bgp {} summary json".format(afi), isjson=True)
    peers = output.get("peers", {})
    for peer in expected_peers:
        state = peers.get(peer, {}).get("state")
        if state != "Established":
            return "{} {} peer {} state {}".format(router.name, afi, peer, state)
    return None


def _wait_for_evpn_fabric(tgen):
    "Block until underlay, EVPN sessions, and VNIs are present."
    expected = {}
    for spine in SPINES:
        expected[spine] = ["eth-{}".format(leaf) for leaf in LEAVES]
    for leaf in LEAVES:
        expected[leaf] = ["eth-{}".format(spine) for spine in SPINES]

    for rname, peers in expected.items():
        router = tgen.gears[rname]
        for afi in ("ipv4 unicast", "l2vpn evpn"):
            _, result = topotest.run_and_expect(
                lambda r=router, p=peers, a=afi: _peers_established(r, a, p),
                None,
                count=120,
                wait=1,
            )
            assert result is None, "BGP did not converge: {}".format(result)

    for leaf, spec in LEAVES.items():
        router = tgen.gears[leaf]
        wanted = {str(L3VNI), str(spec["l2vni"])}

        def _check(router=router, wanted=wanted):
            output = router.vtysh_cmd("show evpn vni json", isjson=True)
            missing = wanted - set(output.keys())
            if missing:
                return "{} missing VNIs {}".format(router.name, sorted(missing))
            return None

        _, result = topotest.run_and_expect(_check, None, count=60, wait=1)
        assert result is None, result

    _announce("Underlay BGP, EVPN sessions, and VNIs are up")


def _ping_gateway(tgen, host, gw, background=False):
    cmd = "ping -c 2 -i 0.2 -W 1 {} >/dev/null 2>&1".format(gw)
    tgen.net[host].cmd(cmd + (" &" if background else ""))


def _robots_placed(router):
    """Return None when the controller leaf knows every robot at its start leaf.

    separate: the robot /32 in VRF500 via the start VTEP. shared: the robot
    MAC in VNI 1000 as remote via the start VTEP.
    """
    if CTRLER_SUBNET == "shared":
        macs = _evpn_macs(router)
        for robot in ROBOTS:
            vtep = LEAVES[robot["start_leaf"]]["lo"]
            info = macs.get(robot["mac"], {})
            if info.get("type") != "remote" or info.get("remoteVtep") != vtep:
                return "{} has no MAC {} via {}".format(router.name, robot["mac"], vtep)
        return None
    output = router.vtysh_cmd(
        "show ip route vrf {} json".format(TENANT_VRF), isjson=True
    )
    for robot in ROBOTS:
        prefix = "{}/32".format(robot["addr"])
        vtep = LEAVES[robot["start_leaf"]]["lo"]
        nexthops = [
            nh.get("ip")
            for entry in output.get(prefix, [])
            if entry.get("protocol") == "bgp"
            for nh in entry.get("nexthops", [])
        ]
        if vtep not in nexthops:
            return "{} has no {} via {}".format(router.name, prefix, vtep)
    return None


class EventTracker:
    """Track each robot's location on every leaf from kernel monitor streams.

    Robot leaves report FDB changes (`bridge monitor fdb`): the robot MAC on
    eth-robotK is "local", on vni1000 with "dst X" it is remote via VTEP X.
    The controller leaf reports VRF500 route changes (`ip monitor route`): the
    robot /32 "via X" is remote via VTEP X. With CTRLER_SUBNET=shared it
    reports FDB changes like the robot leaves instead, and its route changes
    are only logged.

    ARP changes on the robot leaves (`ip monitor neigh`) don't affect
    convergence; they record when a leaf learns a robot IP locally, which is
    what fails when the new leaf still holds zebra's remote NOARP entry.
    """

    FDB_RE = re.compile(r"^(Deleted )?([0-9a-f]{2}(?::[0-9a-f]{2}){5}) dev (\S+)(.*)$")
    DST_RE = re.compile(r"\bdst (\S+)")
    ROUTE_RE = re.compile(r"^(Deleted )?(\d+\.\d+\.\d+\.\d+)(?:/32)?\s(.*)$")
    VIA_RE = re.compile(r"\bvia (?:inet )?(\d+\.\d+\.\d+\.\d+)")
    NEIGH_RE = re.compile(r"^(Deleted )?(\d+\.\d+\.\d+\.\d+) dev (\S+) (.*)$")

    def __init__(self):
        self.lock = threading.Lock()
        # (leaf, robot name) -> (value, time); value is "local", a VTEP, or None
        self.state = {}
        # robot name -> pending move dict
        self.pending = {}
        self.procs = []
        self.threads = []
        self.events = 0
        # raw monitor lines that mention a robot: (time, leaf, line)
        self.log = []
        # (leaf, robot name) -> times the kernel learned the robot IP locally
        self.ip_learns = {}

    def start(self, tgen):
        for leaf in MAC_LEAVES:
            self._spawn(tgen, leaf, ["bridge", "monitor", "fdb"], self._fdb_line)
        for leaf in ROBOT_LEAVES:
            self._spawn(tgen, leaf, ["ip", "-4", "monitor", "neigh"], self._neigh_line)
        route_handler = (
            self._ignore_line if CTRLER_SUBNET == "shared" else self._route_line
        )
        self._spawn(tgen, CONTROLLER_LEAF, ["ip", "-4", "monitor", "route"], route_handler)

    def _ignore_line(self, leaf, line, now):
        pass

    def _neigh_line(self, leaf, line, now):
        "Record kernel-learned (not zebra-installed) ARP entries for robots."
        m = self.NEIGH_RE.match(line)
        if not m:
            return
        deleted, addr, dev, rest = m.groups()
        robot = ROBOT_BY_ADDR.get(addr)
        if robot is None or deleted or dev != ROBOT_BR:
            return
        if "lladdr" not in rest or "proto zebra" in rest or "NOARP" in rest:
            return
        with self.lock:
            self.ip_learns.setdefault((leaf, robot["name"]), []).append(now)

    def first_ip_learn(self, leaf, name, t0, t_end):
        "Seconds from t0 to the first local IP learn on leaf in [t0, t_end)."
        for when in self.ip_learns.get((leaf, name), []):
            if t0 <= when < t_end:
                return when - t0
        return None

    def _spawn(self, tgen, leaf, cmd, handler):
        proc = tgen.net[leaf].popen(cmd, stderr=subprocess.DEVNULL)
        thread = threading.Thread(
            target=self._reader, args=(leaf, proc, handler), daemon=True
        )
        thread.start()
        self.procs.append((leaf, cmd, proc))
        self.threads.append(thread)

    def _reader(self, leaf, proc, handler):
        for line in iter(proc.stdout.readline, ""):
            now = time.time()
            line = line.strip()
            # Keep every robot-related line, parsed or not, for events.csv.
            if any(mac in line for mac in ROBOT_BY_MAC) or any(
                addr + " " in line or addr + "/" in line for addr in ROBOT_BY_ADDR
            ):
                with self.lock:
                    self.log.append((now, leaf, line))
            try:
                handler(leaf, line, now)
            except Exception as error:  # pylint: disable=broad-except
                logger.info("tracker: bad line on %s %r: %s", leaf, line, error)

    def _fdb_line(self, leaf, line, now):
        m = self.FDB_RE.match(line)
        if not m:
            return
        deleted, mac, dev, rest = m.groups()
        robot = ROBOT_BY_MAC.get(mac)
        if robot is None:
            return
        if dev == "eth-{}".format(robot["name"]):
            if "master" not in rest:
                return
            value = "local"
        elif dev == "vni{}".format(ROBOT_L2VNI):
            dst = self.DST_RE.search(rest)
            if not dst:
                return  # bridge-level twin of the VTEP entry
            value = dst.group(1)
        else:
            return
        self._update(leaf, robot, value, bool(deleted), now)

    def _route_line(self, leaf, line, now):
        m = self.ROUTE_RE.match(line)
        if not m:
            return
        deleted, addr, rest = m.groups()
        robot = ROBOT_BY_ADDR.get(addr)
        if robot is None:
            return
        via = self.VIA_RE.search(rest)
        if not via:
            return
        self._update(leaf, robot, via.group(1), bool(deleted), now)

    def _update(self, leaf, robot, value, deleted, now):
        key = (leaf, robot["name"])
        with self.lock:
            self.events += 1
            current = self.state.get(key, (None, 0))[0]
            if deleted:
                if current != value:
                    return  # deleting an entry we already replaced
                value = None
            self.state[key] = (value, now)
            self._check(robot["name"])

    def expect(self, move):
        "Start tracking a move; supersede any unconverged move of the same robot."
        with self.lock:
            old = self.pending.pop(move["robot"], None)
            if old is not None:
                old["result"] = "superseded"
                old["unconverged"] = self._unconverged(old)
            self.pending[move["robot"]] = move

    def _unconverged(self, move):
        "Describe the leaves that never reached a move's target state."
        out = []
        for leaf, want in move["targets"].items():
            value, when = self.state.get((leaf, move["robot"]), (None, 0))
            if value != want or when < move["t0"]:
                out.append(
                    "{}={}{} want {}".format(
                        leaf, value, "" if when >= move["t0"] else "(stale)", want
                    )
                )
        return "; ".join(out)

    def _check(self, name):
        move = self.pending.get(name)
        if move is None:
            return
        last = 0
        for leaf, want in move["targets"].items():
            value, when = self.state.get((leaf, name), (None, 0))
            if value != want or when < move["t0"]:
                return
            last = max(last, when)
        move["t_converged"] = last
        move["slowest_leaf"] = max(
            move["targets"], key=lambda l: self.state[(l, name)][1]
        )
        move["result"] = "converged"
        del self.pending[name]

    def wait_idle(self, timeout):
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self.lock:
                if not self.pending:
                    return True
            time.sleep(0.2)
        with self.lock:
            for move in self.pending.values():
                move["result"] = "timeout"
                move["unconverged"] = self._unconverged(move)
            self.pending.clear()
        return False

    def stop(self, tgen):
        for leaf, cmd, proc in self.procs:
            tgen.net[leaf].cmd("pkill -INT -x -f '{}'".format(" ".join(cmd)))
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        for thread in self.threads:
            thread.join(timeout=5)


class Pinger:
    "Ping every robot from the controller and keep reply timestamps (ping -D)."

    REPLY_RE = re.compile(r"^\[(\d+\.\d+)\] \d+ bytes from (\d+\.\d+\.\d+\.\d+)")

    def __init__(self):
        self.replies = {robot["name"]: [] for robot in ROBOTS}
        self.procs = []
        self.threads = []

    def start(self, tgen):
        node = tgen.net[CONTROLLER["name"]]
        for robot in ROBOTS:
            proc = node.popen(
                [
                    "ping",
                    "-D",
                    "-n",
                    "-i",
                    str(PING_INT),
                    "-W",
                    "1",
                    robot["addr"],
                ],
                stderr=subprocess.DEVNULL,
            )
            thread = threading.Thread(
                target=self._reader, args=(robot["name"], proc), daemon=True
            )
            thread.start()
            self.procs.append(proc)
            self.threads.append(thread)

    def _reader(self, name, proc):
        stamps = self.replies[name]
        for line in iter(proc.stdout.readline, ""):
            m = self.REPLY_RE.match(line)
            if m:
                stamps.append(float(m.group(1)))

    def stop(self, tgen):
        # SIGINT makes ping flush its buffered output and exit cleanly. Match
        # only this test's pings, not the robots' gateway pings or any others.
        tgen.net[CONTROLLER["name"]].cmd(
            "pkill -INT -f '^ping -D -n -i {} '".format(PING_INT)
        )
        for proc in self.procs:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        for thread in self.threads:
            thread.join(timeout=5)

    def gap_after(self, name, t0):
        "Seconds from t0 until the next ping reply from robot `name`, or None."
        for stamp in self.replies[name]:
            if stamp > t0:
                return stamp - t0
        return None

    def window_stats(self, name, t0, t_end):
        """Return (loss fraction, longest silence in s) for replies in [t0, t_end).

        Covers the robot's whole stay at the new leaf, so it catches loss that
        starts after the first reply, which gap_after does not.
        """
        stamps = [s for s in self.replies[name] if t0 <= s < t_end]
        expected = (t_end - t0) / PING_INT
        loss = max(0.0, 1.0 - len(stamps) / expected) if expected > 0 else None
        points = [t0] + stamps + [t_end]
        silence = max(b - a for a, b in zip(points, points[1:]))
        return loss, silence


def _move_targets(robot, new_leaf):
    "What every leaf should show once a move to new_leaf has converged."
    vtep = LEAVES[new_leaf]["lo"]
    targets = {
        leaf: ("local" if leaf == new_leaf else vtep) for leaf in ROBOT_LEAVES
    }
    targets[CONTROLLER_LEAF] = vtep
    return targets


def _move_robot(tgen, robot, old_leaf, new_leaf):
    "Move the robot from old_leaf to new_leaf; return (t_detach, t_attach)."
    name = robot["name"]
    port = "eth-{}".format(name)
    old_if = "eth-{}".format(old_leaf)
    new_if = "eth-{}".format(new_leaf)

    detach_leaf = "ip link set {p} nomaster; ip link set {p} down".format(p=port)
    attach_leaf = "ip link set {p} master {br}; ip link set {p} up".format(
        p=port, br=ROBOT_BR
    )
    robot_old_down = "ip addr flush dev {o}; ip link set {o} down".format(o=old_if)
    robot_new_up = (
        "ip link set {n} up; ip addr add {ip} dev {n}; "
        "ip route replace default via {gw} dev {n}".format(
            n=new_if, ip=robot["ip"], gw=ROBOT_GW
        )
    )
    learn = ""
    if LEARN == "ping":
        # -I: in mbb both interfaces briefly hold the robot IP, and without it
        # the ping can leave via the old link so the new leaf never learns it.
        learn = "; ping -c 1 -W 1 -I {} {} >/dev/null 2>&1 &".format(new_if, ROBOT_GW)

    if MV_MODE == "bbm" and ATTACH_DELAY > 0:
        # Robot leaves the old link, stays off the network for ATTACH_DELAY,
        # then joins the new one.
        tgen.net[old_leaf].cmd(detach_leaf)
        tgen.net[name].cmd(robot_old_down)
        t_detach = time.time()
        time.sleep(ATTACH_DELAY)
        tgen.net[new_leaf].cmd(attach_leaf)
        tgen.net[name].cmd(robot_new_up + learn)
        t_attach = time.time()
    elif MV_MODE == "bbm":
        tgen.net[old_leaf].cmd(detach_leaf)
        t_detach = time.time()
        tgen.net[new_leaf].cmd(attach_leaf)
        tgen.net[name].cmd(robot_old_down + "; " + robot_new_up + learn)
        t_attach = time.time()
    else:
        tgen.net[new_leaf].cmd(attach_leaf)
        tgen.net[name].cmd(robot_new_up + learn)
        t_attach = time.time()
        tgen.net[old_leaf].cmd(detach_leaf)
        tgen.net[name].cmd(robot_old_down)
        t_detach = time.time()
    return t_detach, t_attach


def _move_schedule(start):
    "Yield (time, robot index) for every move, staggered across robots."
    heap = []
    for i in range(NUM_ROBOTS):
        first = start + MV_INT * i / NUM_ROBOTS
        heapq.heappush(heap, (first, i, 0))
    while heap:
        when, i, n = heapq.heappop(heap)
        yield when, i
        if n + 1 < MV_COUNT:
            heapq.heappush(heap, (when + MV_INT, i, n + 1))


def _next_leaf(current, rng):
    if MV_ORDER == "roundrobin":
        return ROBOT_LEAVES[(ROBOT_LEAVES.index(current) + 1) % len(ROBOT_LEAVES)]
    return rng.choice([leaf for leaf in ROBOT_LEAVES if leaf != current])


def _bgp_update_counts(tgen):
    "Return router -> {'sent': n, 'recv': n} summed over all BGP neighbors."
    counts = {}
    for rname, router in tgen.routers().items():
        output = router.vtysh_cmd("show bgp neighbors json", isjson=True)
        sent = recv = 0
        for peer in output.values():
            if not isinstance(peer, dict):
                continue
            stats = peer.get("messageStats", {})
            sent += int(stats.get("updatesSent", 0))
            recv += int(stats.get("updatesRecv", 0))
        counts[rname] = {"sent": sent, "recv": recv}
    return counts


def _evpn_macs(router):
    "Return MAC -> EVPN MAC JSON for the robot VNI on one leaf."
    output = router.vtysh_cmd(
        "show evpn mac vni {} json".format(ROBOT_L2VNI), isjson=True
    )
    macs = output.get("macs", output)
    return {mac: info for mac, info in macs.items() if isinstance(info, dict)}


def _final_sequence_check(tgen, location, moves_done):
    """Compare every leaf's MAC mobility state with each robot's final leaf.

    "ok" means the leaf agrees with the final leaf: local there, remote via
    the final VTEP elsewhere, with the same sequence number as the final
    leaf's localSequence. The sequence is not expected to equal the number of
    moves: zebra only bumps it when the new leaf still holds the MAC as remote
    at learn time (zebra_evpn_add_update_local_mac), which break-before-make
    moves usually avoid. "counts_moves" records whether it did anyway.
    """
    macs = {leaf: _evpn_macs(tgen.gears[leaf]) for leaf in MAC_LEAVES}
    rows = []
    for robot in ROBOTS:
        name = robot["name"]
        final = location[name]
        vtep = LEAVES[final]["lo"]
        final_info = macs[final].get(robot["mac"]) or {}
        final_seq = final_info.get("localSequence")
        for leaf in MAC_LEAVES:
            info = macs[leaf].get(robot["mac"])
            row = {
                "robot": name,
                "leaf": leaf,
                "final_leaf": final,
                "moves": moves_done[name],
                "final_seq": final_seq,
                "counts_moves": final_seq == moves_done[name],
                "type": None,
                "remote_vtep": None,
                "local_seq": None,
                "remote_seq": None,
                "duplicate": None,
                "ok": False,
            }
            if info is not None:
                row.update(
                    type=info.get("type"),
                    remote_vtep=info.get("remoteVtep"),
                    local_seq=info.get("localSequence"),
                    remote_seq=info.get("remoteSequence"),
                    duplicate=bool(info.get("isDuplicate")),
                )
                if leaf == final:
                    row["ok"] = row["type"] == "local"
                else:
                    row["ok"] = (
                        row["type"] == "remote"
                        and row["remote_vtep"] == vtep
                        and row["remote_seq"] == final_seq
                    )
            rows.append(row)
    return rows


def _dad_log_count(tgen):
    "Count 'detected as duplicate' warnings in each robot leaf's logs."
    counts = {}
    for leaf in ROBOT_LEAVES:
        logdir = os.path.join(tgen.logdir, leaf)
        total = 0
        if os.path.isdir(logdir):
            for fname in os.listdir(logdir):
                if not fname.endswith(".log"):
                    continue
                with open(os.path.join(logdir, fname), errors="ignore") as f:
                    total += sum(1 for line in f if "detected as duplicate" in line)
        counts[leaf] = total
    return counts


def _write_final_state(tgen, path):
    "Dump each leaf's view of the robots (MAC, ARP, Type-2 routes, VRF routes)."
    cmds = {
        leaf: [
            "show evpn mac vni {}".format(ROBOT_L2VNI),
            "show evpn arp-cache vni {}".format(ROBOT_L2VNI),
        ]
        for leaf in ROBOT_LEAVES
    }
    cmds[CONTROLLER_LEAF] = [
        "show evpn mac vni {}".format(LEAVES[CONTROLLER_LEAF]["l2vni"]),
        "show bgp l2vpn evpn route type macip",
        "show ip route vrf {}".format(TENANT_VRF),
    ]
    with open(path, "w") as f:
        for leaf, leaf_cmds in cmds.items():
            for cmd in leaf_cmds:
                f.write("===== {}: {}\n".format(leaf, cmd))
                f.write(tgen.gears[leaf].vtysh_cmd(cmd))
                f.write("\n")
        for leaf in ROBOT_LEAVES:
            f.write("===== {}: ip neigh show dev {}\n".format(leaf, ROBOT_BR))
            f.write(tgen.net[leaf].cmd("ip -d neigh show dev {}".format(ROBOT_BR)))
            f.write("\n")


def _stats(values):
    values = sorted(v for v in values if v is not None)
    if not values:
        return {"n": 0}
    p95 = values[min(len(values) - 1, int(round(0.95 * (len(values) - 1))))]
    return {
        "n": len(values),
        "median": round(statistics.median(values), 4),
        "p95": round(p95, 4),
        "max": round(values[-1], 4),
    }


def _write_csv(path, rows, fields):
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def test_mobility_stress():
    "Move robots on a schedule and record convergence, reachability and churn."
    tgen = get_topogen()
    if tgen.routers_have_failure():
        pytest.skip(tgen.errors)

    _wait_for_evpn_fabric(tgen)

    _ping_gateway(tgen, CONTROLLER["name"], LEAVES[CONTROLLER_LEAF]["gw"])
    for robot in ROBOTS:
        _ping_gateway(tgen, robot["name"], ROBOT_GW, background=True)
    _, result = topotest.run_and_expect(
        lambda: _robots_placed(tgen.gears[CONTROLLER_LEAF]), None, count=120, wait=1
    )
    assert result is None, "Robots not learned at start: {}".format(result)
    _announce("All {} robots learned at their start leaves".format(NUM_ROBOTS))

    outdir = os.path.join(tgen.logdir, "stress")
    os.makedirs(outdir, exist_ok=True)

    tracker = EventTracker()
    tracker.start(tgen)
    pinger = Pinger()
    pinger.start(tgen)
    time.sleep(2)  # let monitors attach and pings settle

    updates_before = _bgp_update_counts(tgen)
    rng = random.Random(SEED)
    location = {robot["name"]: robot["start_leaf"] for robot in ROBOTS}
    moves_done = {robot["name"]: 0 for robot in ROBOTS}
    moves = []

    total = NUM_ROBOTS * MV_COUNT
    _announce(
        "Starting {} moves: interval {}s per robot, order {}, mode {}, learn {}, "
        "fabric rate {:.2f} moves/s".format(
            total,
            MV_INT,
            MV_ORDER,
            MV_MODE,
            LEARN,
            NUM_ROBOTS / MV_INT,
        )
    )
    if ATTACH_DELAY > 0 and MV_MODE != "bbm":
        _announce("ATTACH_DELAY={}s ignored: it only applies to MV_MODE=bbm".format(ATTACH_DELAY))
    elif ATTACH_DELAY > 0:
        _announce("Robots stay off the network {}s between leaves".format(ATTACH_DELAY))
        if ATTACH_DELAY >= MV_INT / NUM_ROBOTS:
            _announce(
                "Warning: ATTACH_DELAY >= {:.2f}s between scheduled moves; "
                "later moves will start late (see schedule_lag_s)".format(
                    MV_INT / NUM_ROBOTS
                )
            )
    run_start = time.time()
    for scheduled, i in _move_schedule(run_start + 1):
        delay = scheduled - time.time()
        if delay > 0:
            time.sleep(delay)
        robot = ROBOTS[i]
        name = robot["name"]
        old_leaf = location[name]
        new_leaf = _next_leaf(old_leaf, rng)
        move = {
            "id": len(moves) + 1,
            "robot": name,
            "from": old_leaf,
            "to": new_leaf,
            "scheduled": scheduled,
            "targets": _move_targets(robot, new_leaf),
            "result": "pending",
            "t0": time.time(),
        }
        # Register before acting so no event from this move is missed.
        tracker.expect(move)
        move["t_detach"], move["t_attach"] = _move_robot(
            tgen, robot, old_leaf, new_leaf
        )
        VIZ.post({"action": "ADD_LINK", "source": new_leaf, "target": name})
        VIZ.post({"action": "DEL_LINK", "source": old_leaf, "target": name})
        location[name] = new_leaf
        moves_done[name] += 1
        moves.append(move)
        if move["id"] % max(1, total // 10) == 0:
            _announce("  {}/{} moves done".format(move["id"], total))

    converged_all = tracker.wait_idle(CONVERGE_TIMEOUT)
    time.sleep(2)  # collect trailing ping replies
    updates_after = _bgp_update_counts(tgen)
    t_ping_stop = time.time()
    pinger.stop(tgen)
    tracker.stop(tgen)
    run_seconds = time.time() - run_start

    # Each move's ping window ends at the robot's next move, or for its last
    # move one interval later (bounded by when the pings stopped).
    window_end = {}
    last_t0 = {}
    for move in reversed(moves):
        window_end[move["id"]] = last_t0.get(
            move["robot"], min(move["t0"] + MV_INT, t_ping_stop)
        )
        last_t0[move["robot"]] = move["t0"]

    rows = []
    for move in moves:
        t0 = move["t0"]
        conv = move.get("t_converged")
        gap = pinger.gap_after(move["robot"], t0)
        loss, silence = pinger.window_stats(move["robot"], t0, window_end[move["id"]])
        ip_learn = tracker.first_ip_learn(
            move["to"], move["robot"], t0, window_end[move["id"]]
        )
        rows.append(
            {
                "id": move["id"],
                "robot": move["robot"],
                "from": move["from"],
                "to": move["to"],
                "t0": "{:.6f}".format(t0),
                "schedule_lag_s": round(t0 - move["scheduled"], 4),
                "detach_s": round(move["t_detach"] - t0, 4),
                "attach_s": round(move["t_attach"] - t0, 4),
                "result": move["result"],
                "convergence_s": round(conv - t0, 4) if conv else None,
                "slowest_leaf": move.get("slowest_leaf"),
                "reach_gap_s": round(gap, 4) if gap is not None else None,
                "ping_loss": round(loss, 4) if loss is not None else None,
                "max_silence_s": round(silence, 4),
                "ip_learn_s": round(ip_learn, 4) if ip_learn is not None else None,
                "unconverged": move.get("unconverged", ""),
            }
        )
    _write_csv(os.path.join(outdir, "moves.csv"), rows, list(rows[0].keys()))

    # Raw robot-related monitor lines, with each move's start as a marker, so
    # unconverged moves can be traced by hand.
    timeline = [
        {"t": now, "leaf": leaf, "line": line} for now, leaf, line in tracker.log
    ] + [
        {
            "t": move["t0"],
            "leaf": "-",
            "line": "MOVE {} {} {} -> {} ({})".format(
                move["id"], move["robot"], move["from"], move["to"], move["result"]
            ),
        }
        for move in moves
    ]
    timeline.sort(key=lambda e: e["t"])
    for event in timeline:
        event["t_rel"] = round(event["t"] - run_start, 4)
        event["t"] = "{:.6f}".format(event["t"])
    _write_csv(
        os.path.join(outdir, "events.csv"), timeline, ["t", "t_rel", "leaf", "line"]
    )
    _write_final_state(tgen, os.path.join(outdir, "final_state.txt"))

    seq_rows = _final_sequence_check(tgen, location, moves_done)
    _write_csv(os.path.join(outdir, "sequence.csv"), seq_rows, list(seq_rows[0].keys()))

    updates = {
        rname: {
            "sent": updates_after[rname]["sent"] - updates_before[rname]["sent"],
            "recv": updates_after[rname]["recv"] - updates_before[rname]["recv"],
        }
        for rname in updates_after
    }
    results = [row["result"] for row in rows]
    summary = {
        "params": {
            "num_robots": NUM_ROBOTS,
            "move_count": MV_COUNT,
            "move_interval_s": MV_INT,
            "move_order": MV_ORDER,
            "move_mode": MV_MODE,
            "learn": LEARN,
            "dad": DAD,
            "ping_interval_s": PING_INT,
            "seed": SEED,
            "visualizer": VIZ.enabled,
            "route_sampler": ROUTE_SAMPLER,
            "route_sample_interval_s": ROUTE_SAMPLE_INT,
            "controller_subnet": CTRLER_SUBNET,
            "attach_delay_s": ATTACH_DELAY,
        },
        "run_seconds": round(run_seconds, 1),
        "moves": len(rows),
        # Over the move window only, not the trailing convergence wait.
        "fabric_moves_per_s": round(
            (len(moves) - 1) / max(moves[-1]["t0"] - moves[0]["t0"], 1e-9), 3
        )
        if len(moves) > 1
        else None,
        "results": {r: results.count(r) for r in sorted(set(results))},
        "convergence_s": _stats(row["convergence_s"] for row in rows),
        "reach_gap_s": _stats(row["reach_gap_s"] for row in rows),
        "ping_loss": _stats(row["ping_loss"] for row in rows),
        "max_silence_s": _stats(row["max_silence_s"] for row in rows),
        "schedule_lag_s": _stats(row["schedule_lag_s"] for row in rows),
        "bgp_updates": updates,
        "bgp_updates_sent_per_move": round(
            sum(u["sent"] for u in updates.values()) / max(len(rows), 1), 2
        ),
        "monitor_events": tracker.events,
        "ip_not_learned": sum(1 for row in rows if row["ip_learn_s"] is None),
        "ip_learn_s": _stats(row["ip_learn_s"] for row in rows),
        "sequence_mismatches": sum(1 for row in seq_rows if not row["ok"]),
        "robots_seq_counts_moves": sum(
            1 for row in seq_rows if row["leaf"] == row["final_leaf"] and row["counts_moves"]
        ),
        "duplicate_flags": sum(1 for row in seq_rows if row["duplicate"]),
        "dad_log_warnings": _dad_log_count(tgen),
    }
    with open(os.path.join(outdir, "summary.json"), "w") as f:
        json.dump(summary, f, indent=2)

    _announce("Results in {}".format(outdir))
    _announce(json.dumps({k: v for k, v in summary.items() if k != "bgp_updates"}, indent=2))
    if not converged_all:
        _announce("Some moves did not converge within {}s".format(CONVERGE_TIMEOUT))


if __name__ == "__main__":
    args = ["-s"] + sys.argv[1:]
    sys.exit(pytest.main(args))
