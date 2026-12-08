#!/usr/bin/env python
# SPDX-License-Identifier: ISC

#
# test_evpn_capstone_move_counts.py
# Part of NetDEF Topology Tests
#
# Copyright (c) 2026 by the FRR Capstone Program
#

"""
test_evpn_capstone_move_counts.py: Count what each robot move costs the fabric
(table changes, BGP UPDATEs, ARP packets) and which moves lose traffic.

A copy of test_evpn_capstone_move_outage.py with names that fit what it now
measures: settings have no prefix (MOVES, ROBOTS, LEAVES, ...), results go to
move_counts/, and the tests are test_moves and test_move_summary. Behavior is
the same. The
original's description follows: it was written to show that every robot move
costs an outage, lasting until the EVPN control plane catches up. Timing is no
longer used as evidence; the outage figures are still recorded.

The fabric is the Capstone topology from test_evpn_capstone_mobility.py. The
robot is cabled to leaf1 and leaf2, and both access ports stay up and bridged
for the whole run, the way Wi-Fi access points stay up when a robot drives
away. A move ("roam") turns the robot's radio off on one link and on at the
other. The radio is a tc drop filter on the robot's side, so the old leaf
never sees its port go down: it keeps sending the robot's traffic to the old
port until EVPN tells it the robot has moved (RFC 7432 section 15). A roam
agent already running on the robot does the switch, so the robot itself adds
only a few milliseconds; the outage after its radio is back on is the
fabric's.

By default the leaves' bridges do not learn MACs from frames that arrive over
VXLAN, so only EVPN can move the robot, as in a typical EVPN deployment. The
Capstone fabric as configured does learn them: the old leaf then picks the
robot up from its flooded ARP and floods its traffic to it within tens of
milliseconds, before EVPN catches up. VXLAN_LEARNING=on shows that.

What the test records:

  * Instructions: the controller sends a numbered UDP probe to the robot every
    10 ms and the robot echoes it back. Every 10th probe is an instruction
    (one per 100 ms). An instruction is missed if its round trip is lost or
    takes longer than the budget (100 ms by default).

  * The update chain: "ip -ts monitor" and "bridge -timestamp monitor" run on
    every leaf for the whole test, so each leaf's change of mind about the
    robot (MAC, IP, /32 route) is timestamped by the kernel to the
    microsecond. No vtysh polling runs during a move, so the measurement does
    not slow the fabric down.

  * Evidence per move, written to <logdir>/move_counts/:
      move<N>_timeline.txt   the update chain, every instruction in the move
                             window, the raw kernel events, and EVPN state
      <leaf>_ip.log          raw ip monitor output for the whole run
      <leaf>_fdb.log         raw bridge monitor output for the whole run
      results.json           all measurements

In break-before-make (the default), the tests pass when the problem is
reproduced: no instructions are lost while
the robot stands still, every move loses instructions, the outage does not end
until the control plane has moved the robot's path, and the worst fabric
outage is over the budget. A move is not counted if leaf5 had already lost the
robot's /32 when it started (the separate IP-relearn problem), because its
traffic then never depended on EVPN. With MODE=mbb the test
measures and reports the outage but doesn't require one.

With the visualizer running (python3 visualizer_server.py), each leaf shows
where it thinks the robot is (orange = stale, pointing at the old leaf),
green and red dots show delivered and missed instructions, and the log panel
prints each move's timeline. Two seconds after each move, the visualizer
replays it 10 times slower from the recorded events, with yellow dots for the
EVPN update travelling through the spines.

Environment variables (no prefix, so one left set in the shell for another
test applies here too; the stress test's DAD means the same thing):
  MOVES                      number of moves per robot (default 4, below the
                             DAD limit of 5 moves in 180 s; with
                             DAD=off any number)
  DAD                        "on" (default): FRR's duplicate address detection
                             as configured. "off": each leaf also gets
                             "no dup-addr-detection", so a robot can move more
                             than 5 times in 180 s without being flagged.
  LEAVES                     number of leaves, leaf5 (the controller's)
                             included (default 5, the checked-in fabric;
                             3-64). Fewer drops leaf4, then leaf3; more adds
                             leaf6, leaf7, ... with configs generated from
                             leaf3's. Robots still roam between leaf1 and
                             leaf2; every other leaf with the robot VNI is
                             one the robots aren't attached to.
  ROBOTS                     number of robots (default 1, max 150). Robot k is
                             45.0.0.(99+k), starts on leaf1 or leaf2 in turn
                             (as the stress test spreads robots), and moves
                             every GAP seconds; robots' moves are
                             staggered evenly across the gap. Each robot has
                             its own probe stream. The visualizer's leaf
                             colours follow robot1, and the slow-motion
                             replay only runs with one robot.
  GAP                        seconds between one robot's moves (default 12,
                             the realistic rate: one move every 12 s)
  BUDGET_MS                  instruction deadline in ms (default 100)
  BASELINE                   seconds of instructions with no moves (default 10)
  REARP_COUNT                ARPs the robot sends after its first one, so the
                             new leaf relearns its IP and the IP-relearn
                             problem does not spill into the next move
                             (default 30)
  REARP_INTERVAL             seconds between those ARPs (default 0.1)
  VXLAN_LEARNING             "off" (default): EVPN only. "on": the Capstone
                             fabric as configured, with data-plane learning
                             on the VXLAN ports.
  MODE                       "bbm" (default): break-before-make, the radio goes
                             off on the old link before it comes on at the new
                             one. "mbb": make-before-break, the radio comes on
                             at the new link (IP, default route and ARP move
                             there), and only goes off on the old link
                             MBB_OVERLAP seconds later. In mbb the
                             test measures the outage instead of requiring one.
  MBB_OVERLAP                mbb only: seconds the robot stays on both links
                             (default 0.5)
  MBB_OLD_TX                 mbb only: "on" (default): during the overlap the
                             robot can still send on the old link, so it
                             answers ARP there (the old leaf may take its MAC
                             back). "off": once its IP, default route and
                             first ARP are on the new link, the robot sends
                             nothing on the old link but still receives
                             there, like an active-backup bond that only
                             transmits on the new link.
  REPLAY_SLOWDOWN            how many times slower the visualizer replays
                             each move, 2 s after it (default 10; 1 = off).
                             The replay fits in the gap between moves.
  VISUALIZER_URL             default http://127.0.0.1:5000

Counts (no timing): each run also writes move_counts/counts.txt and a
"counters" entry in results.json, from move_counters.py: table changes per
move on each leaf, with routing-table changes against the 25,000/s router
limit (it applies to the routing table only), moves that lost traffic, never
recovered or started without leaf5's /32, BGP UPDATE messages per
router, and ARP packets on the robot ports and into the fabric.
"""

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime

import pytest

from lib.checkping import check_ping

# Save the Current Working Directory to find configuration files.
CWD = os.path.dirname(os.path.realpath(__file__))
sys.path.append(os.path.join(CWD, "../"))

# pylint: disable=C0413
from lib import topotest
from lib.topogen import Topogen, get_topogen
from lib.topolog import logger

sys.path.append(CWD)
import move_counters  # pylint: disable=C0413,E0401

pytestmark = [pytest.mark.bgpd, pytest.mark.evpn]

ANYCAST_MAC = "00:00:5e:00:01:01"

SPINES = {
    "spine1": "10.0.0.101",
    "spine2": "10.0.0.102",
}

CONTROLLER_LEAF = "leaf5"
# Leaves in the fabric, the controller's leaf5 included. The checked-in
# fabric has 5. Fewer drops leaf4, then leaf3; more adds leaf6, leaf7, ...,
# configured like leaf3 (generated from leaf3/frr.conf). leaf1 and leaf2, the
# robots' access points, and leaf5 are always there.
NUM_LEAVES = int(os.environ.get("LEAVES", "5"))
assert 3 <= NUM_LEAVES <= 64, "LEAVES must be 3-64"
CHECKED_IN_LEAVES = ("leaf1", "leaf2", "leaf3", "leaf4", "leaf5")
# The checked-in leaf whose config the added leaves copy.
TEMPLATE_LEAF = "leaf3"


def _robot_vni_leaf(n):
    "Return the spec of leafN carrying the robot VNI."
    return {"lo": "10.0.0.{}".format(n), "l2vni": 1000, "l2br": "br1000",
            "svi": "45.0.0.1/24", "hosts": {}, "gw": "45.0.0.1"}


def _leaf_names(count):
    "Return the leaf names for a fabric of count leaves, in order."
    names = ["leaf1", "leaf2", "leaf3", "leaf4"][:max(2, count - 1)]
    names.append(CONTROLLER_LEAF)
    names += ["leaf{}".format(n) for n in range(6, count + 1)]
    return names


LEAVES = {}
for _name in _leaf_names(NUM_LEAVES):
    if _name == CONTROLLER_LEAF:
        LEAVES[_name] = {"lo": "10.0.0.5", "l2vni": 2000, "l2br": "br2000",
                         "svi": "20.0.0.1/24",
                         "hosts": {"controller": ("20.0.0.51/24", "00:00:00:00:00:51")},
                         "gw": "20.0.0.1"}
    else:
        LEAVES[_name] = _robot_vni_leaf(int(_name[len("leaf"):]))
VTEP_TO_LEAF = {spec["lo"]: leaf for leaf, spec in LEAVES.items()}

L3VNI = 500
L3BR = "br500"
TENANT_VRF = "VRF500"
ROBOT_L2VNI = 1000
# Leaves that carry the robot's L2VNI; leaf5 only reaches it over the L3VNI.
L2_LEAVES = [leaf for leaf, spec in LEAVES.items() if spec["l2vni"] == ROBOT_L2VNI]

# The leaves the robots roam between ("access points").
ROBOT_LEAVES = ("leaf1", "leaf2")
CONTROLLER = "controller"
CONTROLLER_ADDR = "20.0.0.51"


def _env_float(name, default):
    return float(os.environ.get(name, default))


MOVES = int(os.environ.get("MOVES", "4"))
NUM_ROBOTS = int(os.environ.get("ROBOTS", "1"))
# Robot k is 45.0.0.(99+k), so addresses run out after 155 robots; 150 leaves
# a margin. The VM, not the test, is the practical limit.
assert 1 <= NUM_ROBOTS <= 150, "ROBOTS must be 1-150"
DAD = os.environ.get("DAD", "on").lower()
assert DAD in ("on", "off"), "DAD must be on or off"
# One move per robot every 12 s is the realistic rate.
GAP = _env_float("GAP", "12")
BUDGET = _env_float("BUDGET_MS", "100") / 1000.0
BASELINE = _env_float("BASELINE", "10")
REARP_COUNT = int(os.environ.get("REARP_COUNT", "30"))
REARP_INTERVAL = _env_float("REARP_INTERVAL", "0.1")
VXLAN_LEARNING = os.environ.get("VXLAN_LEARNING", "off").lower() == "on"
MODE = os.environ.get("MODE", "bbm").lower()
assert MODE in ("bbm", "mbb"), "MODE must be bbm or mbb"
MBB_OVERLAP = max(0.0, _env_float("MBB_OVERLAP", "0.5"))
MBB_OLD_TX = os.environ.get("MBB_OLD_TX", "on").lower()
assert MBB_OLD_TX in ("on", "off"), "MBB_OLD_TX must be on or off"


def _robot(k):
    "Robot k (1-based). robot1 keeps the original name, IP and MAC."
    return {
        "name": "robot{}".format(k),
        "ip": "45.0.0.{}/24".format(99 + k),
        "addr": "45.0.0.{}".format(99 + k),
        "mac": "00:00:00:00:01:{:02x}".format(k - 1),
        "gw": "45.0.0.1",
        "leaves": ROBOT_LEAVES,
        # Spread the robots over the access points, as the stress test does.
        "home": ROBOT_LEAVES[(k - 1) % len(ROBOT_LEAVES)],
    }


ROBOTS = [_robot(k) for k in range(1, NUM_ROBOTS + 1)]
ROBOT_BY_NAME = {r["name"]: r for r in ROBOTS}
# The visualizer's leaf colours and slow-motion replay follow this robot.
VIZ_ROBOT = ROBOTS[0]
REPLAY_SLOWDOWN = _env_float("REPLAY_SLOWDOWN", "10")
# Seconds of move time replayed at most (10 s of replay at 10x), and how long
# after a move the replay starts, once its events have been recorded.
REPLAY_WINDOW = 1.0
REPLAY_AFTER = 2.0

PROBE_INTERVAL = 0.01
INSTRUCTION_EVERY = 10
TRAFFIC_PORT = 5555
TRAFFIC_SCRIPT = os.path.join(CWD, "move_outage_traffic.py")
# Helpers run under "timeout" so they exit on their own inside the namespace if
# the test dies; teardown kills them otherwise. Moves take longer than GAP (the
# per-move snapshot and analysis) and the counter snapshots add more, so this
# is a generous upper bound, not the run length.
RUN_SECONDS = int(BASELINE + (MOVES + 1) * GAP * 2 + 600)
# tc filter priority used for the robot's "radio off" drop filters.
RADIO_PREF = 10

VISUALIZER_URL = os.environ.get("VISUALIZER_URL", "http://127.0.0.1:5000")

# Shared between the tests in this module.
STATE = {"moves": [], "robot_at": {}}


def _announce(msg):
    "Print a status line to the pytest console (needs pytest -s)."
    print("[counts] {}".format(msg), flush=True)
    logger.info(msg)


def _iface(leaf):
    "The robot's interface toward leaf."
    return "eth-{}".format(leaf)


def _text(raw):
    "topotest popen may return bytes or str lines."
    return raw.decode(errors="replace") if isinstance(raw, bytes) else raw


def _evidence_dir():
    path = os.path.join(get_topogen().logdir, "move_counts")
    os.makedirs(path, exist_ok=True)
    return path


#
# Visualizer
#


class _Viz:
    "Best-effort visualizer client; posts from a background thread."

    def __init__(self):
        self.enabled = False
        self.events = queue.Queue()
        self.thread = None

    def _post(self, event):
        req = urllib.request.Request(
            VISUALIZER_URL + "/event",
            data=json.dumps(event).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            urllib.request.urlopen(req, timeout=1).close()
            return True
        except (urllib.error.URLError, OSError):
            return False

    def _run(self):
        while True:
            event = self.events.get()
            if event is None:
                return
            self._post(event)

    def start(self):
        if not self._post({"action": "RESET"}):
            logger.info("Visualizer not reachable at %s, skipping", VISUALIZER_URL)
            return False
        self.enabled = True
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        return True

    def send(self, event):
        if self.enabled:
            self.events.put(event)

    def log(self, text, level="info"):
        self.send({"action": "LOG", "text": text, "level": level})

    def stop(self):
        if self.thread:
            self.events.put(None)
            self.thread.join(timeout=10)


VIZ = _Viz()


def _viz_publish_topology(tgen):
    "Send the fabric nodes, links and configs to the visualizer."
    for spine in SPINES:
        VIZ.send({"action": "ADD_NODE", "id": spine, "type": "spine"})
    for leaf, spec in LEAVES.items():
        VIZ.send({"action": "ADD_NODE", "id": leaf, "type": "vtep"})
        for host in spec["hosts"]:
            VIZ.send({"action": "ADD_NODE", "id": host, "type": "host"})
    for robot in ROBOTS:
        VIZ.send({"action": "ADD_NODE", "id": robot["name"], "type": "host"})
    for spine in SPINES:
        for leaf in LEAVES:
            VIZ.send({"action": "ADD_LINK", "source": spine, "target": leaf})
    for leaf, spec in LEAVES.items():
        for host in spec["hosts"]:
            VIZ.send({"action": "ADD_LINK", "source": leaf, "target": host})
    for robot in ROBOTS:
        VIZ.send({"action": "ADD_LINK", "source": robot["home"], "target": robot["name"]})
    for rname, router in tgen.routers().items():
        VIZ.send({"action": "NODE_CONFIG", "id": rname,
                  "config": router.vtysh_cmd("show running-config")})


#
# Kernel event monitors
#

IP_TS = re.compile(r"^\[(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+)\] (.*)$")
BRIDGE_TS = re.compile(r"^Timestamp: \w+ (\w+ +\d+ \d\d:\d\d:\d\d \d{4}) (\d+) usec")
VIA = re.compile(r"via (\d+\.\d+\.\d+\.\d+)")
DST = re.compile(r" dst (\d+\.\d+\.\d+\.\d+)")


class _RobotView:
    """Every leaf's view of one robot, from the kernel events _LeafWatch reads.

    view[leaf] is "local", the name of the leaf it points at, or None. For
    leaf1-4 it comes from the bridge FDB entry for the robot's MAC; for leaf5
    it comes from the robot's /32 route in the tenant VRF.
    """

    def __init__(self, tgen, robot, on_change):
        self.tgen = tgen
        self.robot = robot
        self.on_change = on_change
        self.lock = threading.Lock()
        self.events = []
        self.view = {leaf: None for leaf in LEAVES}
        self.fdb = {leaf: {"port": None, "dst": None} for leaf in L2_LEAVES}
        self.addr_re = re.compile(r"(^|\s){}(/32)?\s".format(re.escape(robot["addr"])))

    # -- parsing --

    def _fdb_line(self, leaf, line):
        "Return an event dict for an FDB line about the robot's MAC, or None."
        if self.robot["mac"] not in line.lower():
            return None
        deleted = line.startswith("Deleted ")
        state = self.fdb[leaf]
        robot_port = "dev eth-{} ".format(self.robot["name"])
        if robot_port in line + " " and "master" in line:
            what = "MAC on robot port (local)"
            state["port"] = None if deleted else "local"
        elif "dev vni" in line and DST.search(line):
            vtep = DST.search(line).group(1)
            what = "MAC via VTEP {} ({})".format(vtep, VTEP_TO_LEAF.get(vtep, "?"))
            if deleted:
                if state["dst"] == vtep:
                    state["dst"] = None
            else:
                state["dst"] = vtep
        elif "dev vni" in line and "master" in line:
            if "extern_learn" in line:
                what = "MAC on VXLAN port (installed by zebra)"
                port = "vxlan"
            else:
                # The bridge learned the MAC from a frame that arrived over
                # VXLAN (the robot's flooded ARP): flood-and-learn, not EVPN.
                what = "MAC learned from flooded traffic over VXLAN (data plane, not EVPN)"
                port = "flood"
            if deleted:
                if state["port"] == port:
                    state["port"] = None
            else:
                state["port"] = port
        else:
            return None
        if state["port"] == "local":
            view = "local"
        elif state["port"] == "flood":
            view = "flood"
        elif state["dst"]:
            view = VTEP_TO_LEAF.get(state["dst"], state["dst"])
        else:
            view = None
        return {"kind": "fdb", "deleted": deleted, "what": what, "view": view}

    def _ip_line(self, leaf, line):
        "Return an event dict for a neigh/route line about the robot's IP."
        if not self.addr_re.search(line + " "):
            return None
        deleted = line.startswith("Deleted ")
        if " lladdr " in line or "FAILED" in line or "INCOMPLETE" in line:
            remote = "extern_learn" in line
            what = "IP neighbor {}{}".format(
                "remote (installed by zebra)" if remote else "LOCAL (learned by ARP)",
                " deleted" if deleted else "",
            )
            if "FAILED" in line or "INCOMPLETE" in line:
                what = "IP neighbor unresolved (leaf is ARPing for the robot)"
            return {"kind": "neigh", "deleted": deleted, "remote": remote,
                    "what": what, "view": None}
        if leaf != "leaf5":
            return {"kind": "route", "deleted": deleted, "what": "host route" +
                    (" deleted" if deleted else ""), "view": None}
        via = VIA.search(line)
        if deleted:
            view = None
            what = "/32 route withdrawn (falls back to the 45.0.0.0/24 subnet route)"
        elif via:
            vtep = via.group(1)
            view = VTEP_TO_LEAF.get(vtep, vtep)
            what = "/32 route via VTEP {} ({})".format(vtep, view)
        else:
            return None
        return {"kind": "route", "deleted": deleted, "what": what, "view": view,
                "via": via.group(1) if via else None}

    def _record(self, leaf, t, raw, event):
        if event is None:
            return
        event.update({"t": t, "leaf": leaf, "raw": raw})
        changed = False
        with self.lock:
            self.events.append(event)
            sets_view = event["kind"] == "fdb" or (
                leaf == "leaf5" and event["kind"] == "route")
            if sets_view and self.view[leaf] != event["view"]:
                self.view[leaf] = event["view"]
                changed = True
        if changed:
            self.on_change(self.robot, leaf, event["view"])

    def line(self, leaf, kind, t, raw):
        "Record one monitor line if it is about this robot."
        parse = self._ip_line if kind == "ip" else self._fdb_line
        self._record(leaf, t, raw, parse(leaf, raw))

    def seed(self):
        "Read each leaf's current view of the robot before monitoring starts."
        now = time.time()
        for leaf in L2_LEAVES:
            out = self.tgen.net[leaf].cmd(
                "bridge fdb show | grep -i {}".format(self.robot["mac"]))
            for line in out.splitlines():
                self._record(leaf, now, line, self._fdb_line(leaf, line))
        out = self.tgen.net["leaf5"].cmd(
            "ip route show table {} {}".format(L3VNI, self.robot["addr"])
        )
        for line in out.splitlines():
            self._record("leaf5", now, line, self._ip_line("leaf5", line))

    def between(self, t_from, t_to):
        with self.lock:
            return [e for e in self.events if t_from <= e["t"] < t_to]


class _LeafWatch:
    """Run one ip/bridge monitor per leaf and hand every line to each robot's
    view, so the number of monitors doesn't grow with the robots."""

    def __init__(self, tgen, on_change):
        self.tgen = tgen
        self.views = {r["name"]: _RobotView(tgen, r, on_change) for r in ROBOTS}
        self.procs = []

    # -- readers --

    def _reader(self, leaf, kind, proc, path):
        last_ts = None
        with open(path, "w") as log:
            for raw in proc.stdout:
                line = _text(raw).rstrip("\n")
                log.write(line + "\n")
                log.flush()
                if kind == "nh":
                    # Only counted afterwards, from the log.
                    continue
                if kind == "ip":
                    m = IP_TS.match(line)
                    if not m:
                        continue
                    t = datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S.%f").timestamp()
                    for view in self.views.values():
                        view.line(leaf, "ip", t, m.group(2))
                else:
                    m = BRIDGE_TS.match(line)
                    if m:
                        last_ts = time.mktime(
                            time.strptime(m.group(1), "%b %d %H:%M:%S %Y")
                        ) + int(m.group(2)) / 1e6
                        continue
                    if last_ts is not None and line.strip():
                        for view in self.views.values():
                            view.line(leaf, "fdb", last_ts, line)

    def _spawn(self, leaf, kind, cmd):
        proc = self.tgen.net[leaf].popen(
            ["timeout", str(RUN_SECONDS)] + cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        path = os.path.join(_evidence_dir(), "{}_{}.log".format(leaf, kind))
        thread = threading.Thread(
            target=self._reader, args=(leaf, kind, proc, path), daemon=True
        )
        thread.start()
        self.procs.append(proc)

    def start(self):
        for view in self.views.values():
            view.seed()
        for leaf in LEAVES:
            self._spawn(leaf, "ip", ["ip", "-ts", "monitor", "neigh", "route"])
            self._spawn(leaf, "nh", ["ip", "-ts", "monitor", "nexthop"])
            if leaf in L2_LEAVES:
                # iproute2 5.15's bridge has -timestamp but not -ts.
                self._spawn(leaf, "fdb", ["bridge", "-timestamp", "monitor", "fdb"])
        # Give the monitors time to subscribe.
        time.sleep(0.5)

    def stop(self):
        for proc in self.procs:
            if proc.poll() is None:
                proc.kill()


#
# Instruction stream
#


class _Stream:
    "Read the controller's probe log live and judge each instruction."

    def __init__(self, tgen, robot, watch):
        self.tgen = tgen
        self.robot = robot
        self.watch = watch
        # Only one robot's instructions are drawn in the visualizer.
        self.draw = robot is VIZ_ROBOT
        self.lock = threading.Lock()
        self.sent = {}
        self.recv = {}
        self.pending = []
        self.delivered = 0
        self.missed = 0
        self.proc = None
        self.thread = None

    def _judge(self, now):
        "Decide instructions whose deadline has passed, and show them."
        while self.pending and now > self.sent[self.pending[0]] + BUDGET:
            seq = self.pending.pop(0)
            rtt = self.recv.get(seq, float("inf")) - self.sent[seq]
            # A replay draws its own recorded instructions meanwhile.
            show = self.draw and not STATE.get("replaying")
            if rtt <= BUDGET:
                self.delivered += 1
                if show:
                    VIZ.send({"action": "PACKET_FLOW", "packet_type": "REACH",
                              "source": CONTROLLER, "target": self.robot["name"],
                              "vm": self.robot["name"]})
            else:
                self.missed += 1
                # Show where leaf5 is sending the instruction instead.
                target = self.watch.view["leaf5"] or "leaf5"
                if show:
                    VIZ.send({"action": "PACKET_FLOW", "packet_type": "UNREACH",
                              "source": CONTROLLER, "target": target,
                              "vm": self.robot["name"]})
            if self.draw:
                VIZ.send({"action": "STREAM_STATS", "delivered": self.delivered,
                          "missed": self.missed})

    def _reader(self):
        for raw in self.proc.stdout:
            parts = _text(raw).split()
            if len(parts) != 3:
                continue
            seq, t = int(parts[1]), float(parts[2])
            with self.lock:
                if parts[0] == "S":
                    self.sent[seq] = t
                    if seq % INSTRUCTION_EVERY == 0:
                        self.pending.append(seq)
                elif parts[0] == "R":
                    self.recv.setdefault(seq, t)
                self._judge(time.time())

    def start(self, duration):
        self.proc = self.tgen.net[CONTROLLER].popen(
            ["timeout", str(RUN_SECONDS), "python3", "-u", TRAFFIC_SCRIPT, "stream",
             "--target", self.robot["addr"], "--port", str(TRAFFIC_PORT),
             "--interval", str(PROBE_INTERVAL), "--duration", str(duration)],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        self.thread = threading.Thread(target=self._reader, daemon=True)
        self.thread.start()

    def probes(self, t_from, t_to):
        "Return [(seq, t_send, rtt or None)] for probes sent in [t_from, t_to)."
        with self.lock:
            out = []
            for seq, t in sorted(self.sent.items()):
                if t_from <= t < t_to:
                    rtt = self.recv[seq] - t if seq in self.recv else None
                    out.append((seq, t, rtt))
            return out

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.kill()


def _ok(rtt):
    return rtt is not None and rtt <= BUDGET


#
# Topology
#


def build_topo(tgen):
    "Build the Capstone EVPN fabric plus robots cabled to leaf1 and leaf2."
    for spine in SPINES:
        tgen.add_router(spine)
    for leaf in LEAVES:
        tgen.add_router(leaf)

    for spine in SPINES:
        for leaf in LEAVES:
            tgen.add_link(tgen.gears[spine], tgen.gears[leaf],
                          "eth-{}".format(leaf), "eth-{}".format(spine))

    for leaf, spec in LEAVES.items():
        for host in spec["hosts"]:
            tgen.add_host(host, spec["hosts"][host][0], "via {}".format(spec["gw"]))
            tgen.add_link(tgen.gears[host], tgen.gears[leaf],
                          "eth0", "eth-{}".format(host))

    for robot in ROBOTS:
        tgen.add_host(robot["name"], robot["ip"], "via {}".format(robot["gw"]))
        for leaf in robot["leaves"]:
            tgen.add_link(tgen.gears[robot["name"]], tgen.gears[leaf],
                          _iface(leaf), "eth-{}".format(robot["name"]))


def _setup_leaf_dataplane(tgen, leaf, spec):
    "Create VRF, L3VNI, L2VNI, SVI and enslave access ports on a leaf."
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
""".format(vrf=TENANT_VRF, l3vni=L3VNI, l3br=L3BR, l2vni=spec["l2vni"],
           l2br=spec["l2br"], lo=spec["lo"], svi=spec["svi"], mac=ANYCAST_MAC)
    )
    for host in spec["hosts"]:
        tgen.net[leaf].cmd_raises(
            "ip link set eth-{host} master {l2br}; "
            "ip link set eth-{host} up".format(host=host, l2br=spec["l2br"])
        )


def _radio_cmd(iface, on):
    "Return the shell command that turns the robot's radio on iface on or off."
    if on:
        return ("tc filter del dev {i} ingress pref {p} && "
                "tc filter del dev {i} egress pref {p}").format(i=iface, p=RADIO_PREF)
    return ("tc filter add dev {i} ingress pref {p} matchall action drop && "
            "tc filter add dev {i} egress pref {p} matchall action drop"
            ).format(i=iface, p=RADIO_PREF)


def _setup_robot(tgen, robot):
    "Bridge both robot links; radio on toward the robot's home leaf only."
    home = robot["home"]
    other = [leaf for leaf in robot["leaves"] if leaf != home][0]
    host = tgen.net[robot["name"]]
    for leaf in robot["leaves"]:
        host.cmd_raises("ip link set {} address {}".format(_iface(leaf), robot["mac"]))
        host.cmd_raises("tc qdisc add dev {} clsact".format(_iface(leaf)))
    # Radio off on the other link before anything is sent on it.
    host.cmd_raises(_radio_cmd(_iface(other), False))
    host.cmd_raises("ip addr flush dev {}".format(_iface(other)))
    host.cmd_raises("ip addr replace {} dev {}".format(robot["ip"], _iface(home)))
    host.cmd_raises("ip route replace default via {} dev {}".format(robot["gw"], _iface(home)))
    for leaf in robot["leaves"]:
        host.cmd_raises("ip link set {} up".format(_iface(leaf)))
        # Both "access point" ports are always up and bridged.
        tgen.net[leaf].cmd_raises(
            "ip link set eth-{} master {}; ip link set eth-{} up".format(
                robot["name"], LEAVES[leaf]["l2br"], robot["name"])
        )


def _added_leaf_config(rname):
    "Return leaf3's config rewritten for an added leaf rname."
    n = int(rname[len("leaf"):])
    with open(os.path.join(CWD, TEMPLATE_LEAF, "frr.conf")) as f:
        text = f.read()
    replacements = (("hostname {}\n".format(TEMPLATE_LEAF), "hostname {}\n".format(rname)),
                    ("router bgp 65013", "router bgp {}".format(65010 + n)),
                    ("10.0.0.3", "10.0.0.{}".format(n)))
    for old, new in replacements:
        assert old in text, "{}: no '{}' to rewrite".format(TEMPLATE_LEAF, old)
        text = text.replace(old, new)
    return text


def _spine_config(rname):
    "Return a spine's config with one fabric neighbor per leaf in this run."
    with open(os.path.join(CWD, rname, "frr.conf")) as f:
        lines = f.read().splitlines(True)
    peer = re.compile(r"^ neighbor eth-leaf\d+ interface peer-group fabric\n$")
    first = next(i for i, line in enumerate(lines) if peer.match(line))
    lines = [line for line in lines if not peer.match(line)]
    lines[first:first] = [" neighbor eth-{} interface peer-group fabric\n".format(leaf)
                          for leaf in LEAVES]
    return "".join(lines)


def _frr_config(tgen, rname):
    """Return the config file to load for rname: the checked-in frr.conf, or a
    generated copy when the run changes it: added leaves (LEAVES,
    from leaf3's config), spines peering with this run's leaves, and leaves with
    "no dup-addr-detection" (DAD=off)."""
    src = os.path.join(CWD, rname, "frr.conf")
    if rname in SPINES:
        if list(LEAVES) == list(CHECKED_IN_LEAVES):
            return src
        text = _spine_config(rname)
    elif rname not in LEAVES:
        return src
    elif rname not in CHECKED_IN_LEAVES:
        text = _added_leaf_config(rname)
    elif DAD == "on":
        return src
    else:
        with open(src) as f:
            text = f.read()
    if rname in LEAVES and DAD == "off":
        marker = "  advertise-all-vni\n"
        assert text.count(marker) == 1, "{}: no advertise-all-vni".format(rname)
        text = text.replace(marker, marker + "  no dup-addr-detection\n")
    confdir = os.path.join(tgen.logdir, "move_counts_configs")
    os.makedirs(confdir, exist_ok=True)
    path = os.path.join(confdir, "{}.conf".format(rname))
    with open(path, "w") as f:
        f.write(text)
    return path


def setup_module(mod):
    "Sets up the pytest environment"
    tgen = Topogen(build_topo, mod.__name__)
    tgen.start_topology()

    for leaf, spec in LEAVES.items():
        logger.info("Programming EVPN dataplane on %s", leaf)
        _setup_leaf_dataplane(tgen, leaf, spec)
    for spec in LEAVES.values():
        for host in spec["hosts"]:
            tgen.net[host].cmd_raises(
                "ip link set dev eth0 address {}".format(spec["hosts"][host][1])
            )
    for robot in ROBOTS:
        _setup_robot(tgen, robot)
    if not VXLAN_LEARNING:
        # EVPN only: the bridges stop learning MACs from frames that arrive
        # over VXLAN, so only BGP can move the robot.
        for leaf in L2_LEAVES:
            tgen.net[leaf].cmd_raises(
                "bridge link set dev vni{} learning off".format(LEAVES[leaf]["l2vni"])
            )

    for rname, router in tgen.routers().items():
        logger.info("Loading router %s", rname)
        router.load_frr_config(_frr_config(tgen, rname))
    tgen.start_router()
    _announce("Topology up; logdir={}; {} leaves ({}); {} robot(s); VXLAN data-plane "
              "learning {}; duplicate address detection {}".format(
                  tgen.logdir, NUM_LEAVES, ", ".join(LEAVES), NUM_ROBOTS,
                  "on" if VXLAN_LEARNING else "off (EVPN only)", DAD))


def teardown_module(mod):
    "Teardown the pytest environment"
    for stream in STATE.get("streams", {}).values():
        stream.stop()
    if "watch" in STATE:
        STATE["watch"].stop()
    for name in ("echoes", "agents"):
        for proc in STATE.get(name, {}).values():
            if proc.poll() is None:
                proc.kill()
    VIZ.stop()
    get_topogen().stop_topology()


#
# EVPN state helpers
#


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
    expected = {spine: ["eth-{}".format(leaf) for leaf in LEAVES] for spine in SPINES}
    expected.update({leaf: ["eth-{}".format(s) for s in SPINES] for leaf in LEAVES})
    for rname, peers in expected.items():
        router = tgen.gears[rname]
        for afi in ("ipv4 unicast", "l2vpn evpn"):
            _, result = topotest.run_and_expect(
                lambda r=router, a=afi, p=peers: _peers_established(r, a, p),
                None, count=90, wait=1,
            )
            assert result is None, "BGP did not converge: {}".format(result)

    for leaf, spec in LEAVES.items():
        router = tgen.gears[leaf]
        wanted = {str(L3VNI), str(spec["l2vni"])}

        def _check(router=router, wanted=wanted):
            missing = wanted - set(router.vtysh_cmd("show evpn vni json", isjson=True))
            return "{} missing VNIs {}".format(router.name, sorted(missing)) if missing else None

        _, result = topotest.run_and_expect(_check, None, count=60, wait=1)
        assert result is None, result


#
# Counters (no timing)
#

# tc priority of the counting filters on the leaves. They use "action
# continue", not "ok": "ok" ends classification, so a second counting filter
# on the same port and direction would never see the packet.
COUNTER_PREF = 100
# Offsets from the outer IPv4 header of a VXLAN packet: UDP destination port,
# and the inner frame's EtherType (20 IP + 8 UDP + 8 VXLAN + 12 MACs).
VXLAN_PORT_AT = 22
VXLAN_INNER_TYPE_AT = 48
# Who answers a leaf's own ARP? Every leaf's SVI uses the anycast gateway MAC,
# so these filters count ARP sent from it and replies addressed to it. They sit
# on the VXLAN device, before encapsulation: an ARP frame is too short for u32
# to read its target IP inside the VXLAN packet.
GW_REPLY_PREF = 101
# Robot k's "leaf asked for this robot" filter uses this priority + k.
GW_REQUEST_PREF = 110


def _access_ports(leaf):
    return ["eth-{}".format(r["name"]) for r in ROBOTS if leaf in r["leaves"]]


def _fabric_ports():
    return ["eth-{}".format(spine) for spine in SPINES]


def _setup_gateway_arp_counters(tgen):
    "Count leaves' own ARP requests per robot, and the replies coming back."
    for leaf in L2_LEAVES:
        node = tgen.net[leaf]
        vni = "vni{}".format(LEAVES[leaf]["l2vni"])
        node.cmd_raises("tc qdisc add dev {} clsact".format(vni))
        # An ARP reply to the gateway MAC arriving over VXLAN.
        node.cmd_raises(
            "tc filter add dev {} ingress pref {} protocol arp flower "
            "dst_mac {} arp_op reply action continue".format(vni, GW_REPLY_PREF, ANYCAST_MAC))
        for k, robot in enumerate(ROBOTS):
            # This leaf's SVI asking who has this robot's IP.
            node.cmd_raises(
                "tc filter add dev {} egress pref {} protocol arp flower src_mac {} "
                "arp_op request arp_tip {} action continue".format(
                    vni, GW_REQUEST_PREF + k, ANYCAST_MAC, robot["addr"]))
        for port in _access_ports(leaf):
            # A robot's ARP reply addressed to the anycast gateway MAC.
            node.cmd_raises(
                "tc filter add dev {} ingress pref {} protocol arp flower "
                "dst_mac {} arp_op reply action continue".format(port, GW_REPLY_PREF, ANYCAST_MAC))


def _setup_packet_counters(tgen):
    "Add pass-through tc filters that count ARP on each leaf."
    for leaf in LEAVES:
        node = tgen.net[leaf]
        for port in _access_ports(leaf):
            node.cmd_raises("tc qdisc add dev {} clsact".format(port))
            for direction in ("ingress", "egress"):
                node.cmd_raises(
                    "tc filter add dev {} {} pref {} protocol arp matchall action continue".format(
                        port, direction, COUNTER_PREF))
        for port in _fabric_ports():
            node.cmd_raises("tc qdisc add dev {} clsact".format(port))
            node.cmd_raises(
                "tc filter add dev {} egress pref {} protocol ip u32 "
                "match u16 4789 0xffff at {} match u16 0x0806 0xffff at {} "
                "action continue".format(port, COUNTER_PREF, VXLAN_PORT_AT, VXLAN_INNER_TYPE_AT))
    _setup_gateway_arp_counters(tgen)


def _tc_packets(node, port, direction, pref=COUNTER_PREF):
    "Return the packets counted by one tc filter priority on one side of a port."
    output = node.cmd_raises("tc -s filter show dev {} {} pref {}".format(port, direction, pref))
    return sum(int(n) for n in re.findall(r"Sent \d+ bytes (\d+) pkt", output))


def _count_snapshot(tgen):
    "Return the running BGP UPDATE and ARP packet counters."
    bgp = {}
    for router in list(SPINES) + list(LEAVES):
        peers = tgen.gears[router].vtysh_cmd("show bgp neighbors json", isjson=True)
        stats = [p["messageStats"] for p in peers.values()
                 if isinstance(p, dict) and "messageStats" in p]
        bgp[router] = {"sent": sum(s["updatesSent"] for s in stats),
                       "recv": sum(s["updatesRecv"] for s in stats)}
    arp = {}
    for leaf in LEAVES:
        node = tgen.net[leaf]
        ports = _access_ports(leaf)
        arp[leaf] = {
            "from_robots": sum(_tc_packets(node, p, "ingress") for p in ports),
            "to_robots": sum(_tc_packets(node, p, "egress") for p in ports),
            "vxlan_out": sum(_tc_packets(node, p, "egress") for p in _fabric_ports()),
        }
    gateway = {"requests_sent": {}, "replies_over_vxlan": {}, "robot_replies_at_port": {}}
    for leaf in L2_LEAVES:
        node = tgen.net[leaf]
        vni = "vni{}".format(LEAVES[leaf]["l2vni"])
        gateway["requests_sent"][leaf] = {
            robot["name"]: _tc_packets(node, vni, "egress", GW_REQUEST_PREF + k)
            for k, robot in enumerate(ROBOTS)}
        gateway["replies_over_vxlan"][leaf] = _tc_packets(node, vni, "ingress", GW_REPLY_PREF)
        gateway["robot_replies_at_port"][leaf] = sum(
            _tc_packets(node, p, "ingress", GW_REPLY_PREF) for p in _access_ports(leaf))
    return {"bgp": bgp, "arp": arp, "gateway_arp": gateway}


def _finish_counters(tgen):
    "Work out the run's counts; a problem here must not lose the move results."
    try:
        # Let the monitors write out the last move's events.
        time.sleep(1)
        t_end = time.time()
        end = _count_snapshot(tgen)
        tables = move_counters.count_tables(
            _evidence_dir(),
            [{k: r[k] for k in ("name", "addr", "mac")} for r in ROBOTS],
            STATE["moves"], t_end,
            l2br=LEAVES["leaf1"]["l2br"], l3br=L3BR, l3table=L3VNI)
        counters = {
            "moves": len(STATE["moves"]),
            "robots": NUM_ROBOTS,
            "tables": tables,
            "limit": move_counters.limit_rows(tables),
            "moves_summary": move_counters.move_summary(STATE["moves"]),
            "during_moves": move_counters.snapshot_delta(STATE["counts_moves_start"], end),
            "leaf5_nexthops": tgen.net["leaf5"].cmd("ip nexthop show"),
            "background": move_counters.snapshot_delta(
                STATE["counts_baseline_start"], STATE["counts_moves_start"]),
        }
        STATE["counters"] = counters
        text = move_counters.report(counters)
        with open(os.path.join(_evidence_dir(), "counts.txt"), "w") as f:
            f.write(text + "\n")
        _announce(text)
    except Exception:  # pylint: disable=W0703
        logger.exception("Could not work out the counters")
        _announce("Counters failed; see the log. Move results are still saved.")


def _robot_mac_info(router, robot):
    "Return the EVPN MAC JSON object for the robot, or None if missing."
    output = router.vtysh_cmd(
        "show evpn mac vni {} mac {} json".format(ROBOT_L2VNI, robot["mac"]), isjson=True
    )
    info = (output or {}).get(robot["mac"], output)
    if not isinstance(info, dict) or "type" not in info:
        return None
    return info


def _robot_at(tgen, leaf, robot):
    "Return None when leaf owns the robot and leaf5 routes to it, else a message."
    info = _robot_mac_info(tgen.gears[leaf], robot)
    if not info or info.get("type") != "local":
        return "{} does not have {}'s MAC as local: {}".format(leaf, robot["name"], info)
    vtep = LEAVES[leaf]["lo"]
    route = tgen.gears["leaf5"].vtysh_cmd(
        "show ip route vrf {} {}/32 json".format(TENANT_VRF, robot["addr"]), isjson=True
    )
    if vtep not in json.dumps(route):
        return "leaf5 has no /32 for {} via {}".format(robot["name"], vtep)
    return None


def _evpn_snapshot(tgen, robot):
    "Return text and a dict of every leaf's EVPN state for the robot."
    lines, state = [], {}
    for leaf in L2_LEAVES:
        info = _robot_mac_info(tgen.gears[leaf], robot) or {}
        state[leaf] = {
            "type": info.get("type"),
            "remoteVtep": info.get("remoteVtep"),
            "localSequence": info.get("localSequence"),
            "remoteSequence": info.get("remoteSequence"),
            "isDuplicate": info.get("isDuplicate"),
        }
        lines.append("{}: {}".format(leaf, state[leaf]))
    route = tgen.gears["leaf5"].vtysh_cmd(
        "show ip route vrf {} {}".format(TENANT_VRF, robot["addr"])
    )
    lines.append("leaf5: show ip route vrf {} {}\n{}".format(TENANT_VRF, robot["addr"], route))
    for leaf in robot["leaves"]:
        lines.append("{}: {}".format(
            leaf, tgen.gears[leaf].vtysh_cmd("show bgp l2vpn evpn route type macip")
            .count(robot["mac"])) + " RT-2 paths for the robot MAC in BGP")
    return "\n".join(lines), state


#
# Moves and analysis
#


def _show_leaf(leaf, view, where):
    "Colour a leaf in the visualizer by whether it knows where the robot is."
    if view is None:
        status, note = "none", "no entry"
    elif view == "local":
        status = "ok" if leaf == where else "stale"
        note = "local"
    elif view == "flood":
        status, note = "flood", "flooding (data plane)"
    else:
        status = "ok" if view == where else "stale"
        note = "-> {}".format(view)
    VIZ.send({"action": "NODE_STATUS", "id": leaf, "status": status, "note": note})


def _on_view_change(robot, leaf, view):
    """Live view changes of the robot the visualizer follows; held back while
    a replay owns the leaf colours."""
    if robot is VIZ_ROBOT and not STATE.get("replaying"):
        _show_leaf(leaf, view, STATE["robot_at"].get(robot["name"]))


def _refresh_views():
    for leaf, view in STATE["watch"].views[VIZ_ROBOT["name"]].view.items():
        _on_view_change(VIZ_ROBOT, leaf, view)


def _replay(no, old_leaf, new_leaf, t_move, t_on, leaf5_before, events, probes):
    """Replay one move in the visualizer, REPLAY_SLOWDOWN times slower.

    The move itself ran at full speed; this re-plays the recorded kernel
    events and instruction results so the ~100 ms stale window is visible.
    Yellow dots are EVPN updates leaving the new leaf through the spines.
    """
    if not VIZ.enabled or REPLAY_SLOWDOWN <= 1 or NUM_ROBOTS > 1:
        return
    spines = list(SPINES)
    actions = [(t_on - t_move, "radio", None)]
    for e in events:
        rel = e["t"] - t_move
        if e["kind"] == "fdb":
            actions.append((rel, "view", (e["leaf"], e["view"])))
            if e["leaf"] == new_leaf and e["view"] == "local":
                for spine in spines:
                    actions.append((rel, "update", (new_leaf, spine)))
            elif e["view"] == new_leaf:
                actions.append((rel, "update", (spines[0], e["leaf"])))
        elif e["kind"] == "route" and e["leaf"] == "leaf5":
            actions.append((rel, "view", ("leaf5", e["view"])))
            actions.append((rel, "update", (spines[1], "leaf5")))
    for t, leaf, what in _chain(events, old_leaf, new_leaf):
        actions.append((t - t_move, "log", "   {:+.0f} ms  {} {}".format(
            (t - t_move) * 1000, leaf, what)))
    for seq, t, rtt in probes:
        if seq % INSTRUCTION_EVERY == 0:
            actions.append((t - t_move, "instr", _ok(rtt)))
    actions.sort(key=lambda a: a[0])

    # Replay until the last leaf has moved, but never more than REPLAY_WINDOW.
    last = max([a[0] for a in actions if a[1] in ("view", "radio")] or [0.0])
    end = min(last + 0.15, REPLAY_WINDOW)

    STATE["replaying"] = True
    view = {leaf: old_leaf for leaf in LEAVES}
    view[old_leaf] = "local"
    view["leaf5"] = leaf5_before
    for leaf in LEAVES:
        _show_leaf(leaf, view[leaf], new_leaf)
    VIZ.send({"action": "ADD_LINK", "source": old_leaf, "target": VIZ_ROBOT["name"]})
    VIZ.send({"action": "DEL_LINK", "source": new_leaf, "target": VIZ_ROBOT["name"]})
    VIZ.log("Slow-motion replay of move {} ({:.0f}x slower):".format(no, REPLAY_SLOWDOWN), "warn")

    tick, t, i = 0.01, -0.05, 0
    start = time.time()
    while t <= end:
        while i < len(actions) and actions[i][0] <= t:
            _, kind, arg = actions[i]
            i += 1
            if kind == "radio":
                VIZ.send({"action": "DEL_LINK", "source": old_leaf, "target": VIZ_ROBOT["name"]})
                VIZ.send({"action": "ADD_LINK", "source": new_leaf, "target": VIZ_ROBOT["name"]})
            elif kind == "view":
                view[arg[0]] = arg[1]
                _show_leaf(arg[0], arg[1], new_leaf)
            elif kind == "update":
                VIZ.send({"action": "PACKET_FLOW", "packet_type": "UPDATE",
                          "source": arg[0], "target": arg[1], "vm": "EVPN update"})
            elif kind == "log":
                VIZ.log(arg)
            elif arg:
                VIZ.send({"action": "PACKET_FLOW", "packet_type": "REACH",
                          "source": CONTROLLER, "target": VIZ_ROBOT["name"],
                          "vm": VIZ_ROBOT["name"]})
            else:
                VIZ.send({"action": "PACKET_FLOW", "packet_type": "UNREACH",
                          "source": CONTROLLER, "target": view["leaf5"] or "leaf5",
                          "vm": VIZ_ROBOT["name"]})
        VIZ.send({"action": "REPLAY_CLOCK",
                  "text": "Slow motion {:.0f}x - move {} {} -> {}: {:+.0f} ms".format(
                      REPLAY_SLOWDOWN, no, old_leaf, new_leaf, t * 1000)})
        t += tick
        time.sleep(max(0.0, start + (t + 0.05) * REPLAY_SLOWDOWN - time.time()))

    VIZ.send({"action": "REPLAY_CLOCK", "text": ""})
    STATE["replaying"] = False
    VIZ.send({"action": "DEL_LINK", "source": old_leaf, "target": VIZ_ROBOT["name"]})
    VIZ.send({"action": "ADD_LINK", "source": new_leaf, "target": VIZ_ROBOT["name"]})
    _refresh_views()


def _start_agent(tgen, robot):
    "Start the robot-side roam agent (see move_outage_traffic.py)."
    return tgen.net[robot["name"]].popen(
        ["timeout", str(RUN_SECONDS), "python3", "-u", TRAFFIC_SCRIPT, "agent",
         "--radio-pref", str(RADIO_PREF)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )


def _roam(tgen, robot, old_leaf, new_leaf):
    """Move the robot's radio from old_leaf to new_leaf.

    Return (t_move, t_on, t_arp, t_old_off): when the switch started, when
    the robot could send and receive on the new link, when it sent its first
    ARP there, and (mbb only, else None) when its radio went off on the old
    link. In bbm the old link goes first, so everything after t_on is the
    fabric's doing.
    """
    agent = STATE["agents"][robot["name"]]
    line = "roam {} {} {} {} {} {} {} {} {}\n".format(
        _iface(old_leaf), _iface(new_leaf), robot["ip"], robot["gw"],
        REARP_COUNT, REARP_INTERVAL, MODE, MBB_OVERLAP, MBB_OLD_TX)
    try:
        agent.stdin.write(line)
    except TypeError:
        agent.stdin.write(line.encode())
    agent.stdin.flush()
    while True:
        reply = _text(agent.stdout.readline())
        assert reply, "{} roam agent exited".format(robot["name"])
        if reply.startswith("T "):
            times = [float(v) for v in reply.split()[1:]]
            return times[0], times[1], times[2], times[3] if len(times) > 3 else None
        logger.info("%s roam agent: %s", robot["name"], reply.rstrip())


def _first(events, leaf, test):
    for e in events:
        if e["leaf"] == leaf and test(e):
            return e
    return None


def _chain(events, old_leaf, new_leaf):
    "Return [(t, leaf, what)] for the key steps of one move, in time order."
    new_vtep = LEAVES[new_leaf]["lo"]
    rules = [
        (new_leaf, "learned the robot MAC on its access port",
         lambda e: e["kind"] == "fdb" and e["view"] == "local"),
        (new_leaf, "learned the robot IP from ARP (local neighbor)",
         lambda e: e["kind"] == "neigh" and not e["remote"] and not e["deleted"]
         and " lladdr " in e["raw"]),
        (old_leaf, "points the robot MAC at {}".format(new_leaf),
         lambda e: e["kind"] == "fdb" and e["view"] == new_leaf),
        (old_leaf, "floods the robot's traffic over VXLAN (learned from the robot's "
                   "ARP broadcast, not from EVPN)",
         lambda e: e["kind"] == "fdb" and e["view"] == "flood"),
        (old_leaf, "replaced its local IP neighbor with zebra's remote copy",
         lambda e: e["kind"] == "neigh" and e["remote"] and not e["deleted"]),
    ]
    for leaf in L2_LEAVES:
        if leaf not in (old_leaf, new_leaf):
            rules.append((leaf, "points the robot MAC at {}".format(new_leaf),
                          lambda e: e["kind"] == "fdb" and e["view"] == new_leaf))
    rules += [
        ("leaf5", "withdrew the robot /32 (falls back to the subnet route)",
         lambda e: e["kind"] == "route" and e["deleted"]),
        ("leaf5", "routes the robot /32 to {}".format(new_leaf),
         lambda e: e["kind"] == "route" and not e["deleted"] and e.get("via") == new_vtep),
    ]
    steps = []
    for leaf, what, test in rules:
        e = _first(events, leaf, test)
        if e:
            steps.append((e["t"], leaf, what))
    return sorted(steps)


def _path_fixes(move):
    """Return [(t, how)] for each step that put the controller's traffic back
    on a path to the robot: leaf5's /32 moving to the new leaf, or the old
    leaf sending the robot's traffic on to it (by EVPN or by flooding)."""
    fixes = []
    for t, leaf, what in move["chain"]:
        if leaf == "leaf5" and what.startswith("routes"):
            fixes.append((t, "leaf5 route"))
        elif leaf == move["old"] and what.startswith("points"):
            fixes.append((t, "{} EVPN".format(leaf)))
        elif leaf == move["old"] and what.startswith("floods"):
            fixes.append((t, "{} flooding".format(leaf)))
    return fixes


def _analyze(probes, t_move):
    "Return the outage numbers for one move window."
    failed = [(seq, t) for seq, t, rtt in probes if not _ok(rtt)]
    instr = [(seq, t, rtt) for seq, t, rtt in probes if seq % INSTRUCTION_EVERY == 0]
    result = {
        "probes": len(probes),
        "failed_probes": len(failed),
        "instructions": len(instr),
        "missed_instructions": sum(1 for _, _, rtt in instr if not _ok(rtt)),
        "outage_start": None,
        "recovered_at": None,
        "outage_ms": None,
        "recovered": True,
    }
    if not failed:
        result["outage_ms"] = 0.0
        return result
    t_fail = failed[0][1]
    result["outage_start"] = t_fail
    for _, t, rtt in probes:
        if t > t_fail and _ok(rtt):
            result["recovered_at"] = t
            result["outage_ms"] = (t - t_fail) * 1000
            return result
    result["recovered"] = False
    result["outage_ms"] = (probes[-1][1] - t_fail) * 1000 if probes else None
    return result


def _ms(t, t0):
    return "{:+8.1f} ms".format((t - t0) * 1000)


def _write_timeline(tgen, move, events, probes, snapshot_text):
    "Write one move's evidence file and return its path."
    t0 = move["t_move"]
    lines = [
        "Move {no}: {robot} {old} -> {new}".format(**move),
        "Radio switched at {} ({:.6f}); times below are relative to it.".format(
            datetime.fromtimestamp(t0).strftime("%H:%M:%S.%f"), t0),
        "Instruction budget {:.0f} ms, one instruction every {:.0f} ms.".format(
            BUDGET * 1000, PROBE_INTERVAL * INSTRUCTION_EVERY * 1000),
        "",
        "== Update chain",
    ]
    steps = list(move["chain"])
    steps.append((move["t_on"], move["robot"], "radio on at the new link (robot finished switching)"))
    if move.get("t_old_off"):
        steps.append((move["t_old_off"], move["robot"],
                      "radio off at the old link (end of the make-before-break overlap)"))
    steps.append((move["t_arp"], move["robot"], "sent ARP for its gateway (announces itself)"))
    if move["recovered_at"]:
        steps.append((move["recovered_at"], CONTROLLER, "first probe delivered again"))
    for t, leaf, what in sorted(steps):
        lines.append("  {}  {:10} {}".format(_ms(t, t0), leaf, what))
    lines += [
        "",
        "== Result",
        "  outage {} ms ({} ms of it after the robot was back on air), "
        "{} of {} instructions missed, {} of {} probes failed{}".format(
            "{:.1f}".format(move["outage_ms"]) if move["outage_ms"] is not None else "-",
            "{:.1f}".format(move["fabric_outage_ms"])
            if move["fabric_outage_ms"] is not None else "-",
            move["missed_instructions"], move["instructions"],
            move["failed_probes"], move["probes"],
            "" if move["recovered"] else " -- NEVER RECOVERED before the next move"),
        "  " + ("leaf5 routed the robot's /32 to {} when the move started.".format(move["old"])
                if move["measures_evpn"] else
                "leaf5 had no /32 to {} when the move started (it was {}), so traffic "
                "already used the subnet route: this move does not measure EVPN.".format(
                    move["old"], move["leaf5_before"])),
        "",
        "== Instructions (every {}th probe)".format(INSTRUCTION_EVERY),
    ]
    for seq, t, rtt in probes:
        if seq % INSTRUCTION_EVERY:
            continue
        if t - t0 > 3 and _ok(rtt) and move["recovered"]:
            continue
        lines.append("  {}  #{:<6} {}".format(
            _ms(t, t0), seq,
            "delivered, rtt {:.1f} ms".format(rtt * 1000) if _ok(rtt) else
            ("LATE, rtt {:.1f} ms".format(rtt * 1000) if rtt is not None else "MISSED")))
    lines += ["", "== Kernel events about the robot (ip/bridge monitor)"]
    for e in events:
        lines.append("  {}  {:6} {:28} | {}".format(_ms(e["t"], t0), e["leaf"], e["what"][:28], e["raw"]))
    lines += ["", "== EVPN state at the end of the move window", snapshot_text]
    # One robot keeps the original file names.
    name = "move{}_timeline.txt".format(move["no"])
    if NUM_ROBOTS > 1:
        name = "{}_{}".format(move["robot"], name)
    path = os.path.join(_evidence_dir(), name)
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")
    return path


def _viz_move_summary(move):
    t0 = move["t_move"]
    head = ("Move {no} {old} -> {new}: " if NUM_ROBOTS == 1
            else "{robot} move {no} {old} -> {new}: ").format(**move)
    if not move["recovered"]:
        VIZ.log(head + "robot NEVER reachable again ({} instructions missed)".format(
            move["missed_instructions"]), "bad")
    else:
        VIZ.log(head + "outage {:.0f} ms after the robot was back on air, {} instructions "
                "missed".format(move["fabric_outage_ms"], move["missed_instructions"]),
                "bad" if move["fabric_outage_ms"] > BUDGET * 1000 else "good")
    if REPLAY_SLOWDOWN <= 1 or NUM_ROBOTS > 1:
        # Otherwise the replay has already logged the chain.
        for t, leaf, what in move["chain"]:
            VIZ.log("   {:+.0f} ms  {} {}".format((t - t0) * 1000, leaf, what))
    if move["recovered_at"]:
        VIZ.log("   {:+.0f} ms  instructions delivered again".format(
            (move["recovered_at"] - t0) * 1000), "good")


#
# Tests
#


def test_fabric_converged():
    "The fabric is up, every robot is on its home leaf, and the monitors run."
    tgen = get_topogen()
    if tgen.routers_have_failure():
        pytest.skip(tgen.errors)

    _wait_for_evpn_fabric(tgen)
    tgen.net[CONTROLLER].cmd("ping -c 2 -W 1 {}".format(LEAVES["leaf5"]["gw"]))
    for robot in ROBOTS:
        home = robot["home"]
        _, result = topotest.run_and_expect(
            lambda robot=robot, home=home: (
                tgen.net[robot["name"]].cmd("ping -c 1 -W 1 {}".format(robot["gw"]))
                and _robot_at(tgen, home, robot)),
            None, count=60, wait=1,
        )
        assert result is None, result
        check_ping(CONTROLLER, robot["addr"], True, count=30, wait=1)
        STATE["robot_at"][robot["name"]] = home
    _announce("Fabric up; {}".format(", ".join(
        "{} on {}".format(r["name"], r["home"]) for r in ROBOTS)))

    if VIZ.start():
        _viz_publish_topology(tgen)
        VIZ.log("{} on {}. Leaves show where they think {} is: "
                "blue = correct, orange = stale (old leaf).".format(
                    VIZ_ROBOT["name"], VIZ_ROBOT["home"], VIZ_ROBOT["name"]))
        _announce("Publishing to visualizer at {}".format(VISUALIZER_URL))

    STATE["watch"] = _LeafWatch(tgen, _on_view_change)
    STATE["watch"].start()
    _refresh_views()

    STATE["echoes"], STATE["agents"] = {}, {}
    for robot in ROBOTS:
        STATE["echoes"][robot["name"]] = tgen.net[robot["name"]].popen(
            ["timeout", str(RUN_SECONDS), "python3", TRAFFIC_SCRIPT, "echo",
             "--port", str(TRAFFIC_PORT)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        STATE["agents"][robot["name"]] = _start_agent(tgen, robot)
    time.sleep(0.5)
    _setup_packet_counters(tgen)


def test_baseline_no_moves():
    "With the robots standing still, no instruction is missed."
    tgen = get_topogen()
    if "watch" not in STATE:
        pytest.skip("fabric did not converge")

    STATE["streams"] = {}
    t_start = time.time()
    for robot in ROBOTS:
        stream = _Stream(tgen, robot, STATE["watch"].views[robot["name"]])
        # Run until teardown: a fixed duration ran out before the last moves
        # once the counter snapshots made the run longer.
        stream.start(0)
        STATE["streams"][robot["name"]] = stream
    VIZ.log("Baseline: {:.0f} s of instructions with the robots standing still".format(BASELINE))
    STATE["counts_baseline_start"] = _count_snapshot(tgen)
    time.sleep(BASELINE)

    STATE["baseline_by_robot"] = {}
    for robot in ROBOTS:
        # Skip the first second while the stream starts up.
        probes = STATE["streams"][robot["name"]].probes(t_start + 1, time.time() - 1)
        result = _analyze(probes, t_start)
        rtts = sorted(rtt for _, _, rtt in probes if rtt is not None)
        p99 = rtts[int(len(rtts) * 0.99)] * 1000 if rtts else None
        STATE["baseline_by_robot"][robot["name"]] = dict(result, p99_ms=p99)
        _announce("Baseline {}: {} instructions, {} missed; {} of {} probes failed; "
                  "p99 rtt {} ms".format(
                      robot["name"], result["instructions"], result["missed_instructions"],
                      result["failed_probes"], result["probes"],
                      "{:.2f}".format(p99) if p99 is not None else "-"))
    # One robot keeps the original single "baseline" entry.
    STATE["baseline"] = STATE["baseline_by_robot"][VIZ_ROBOT["name"]]
    missed = sum(b["missed_instructions"] for b in STATE["baseline_by_robot"].values())
    total = sum(b["instructions"] for b in STATE["baseline_by_robot"].values())
    VIZ.log("Baseline: {} of {} instructions missed".format(missed, total),
            "good" if not missed else "bad")
    for name, result in STATE["baseline_by_robot"].items():
        assert result["probes"] > 0, "{}: no probes were sent".format(name)
        assert result["missed_instructions"] == 0, (
            "{}: instructions were missed with the robots standing still, so the "
            "fabric itself is lossy and move outages cannot be measured: {}".format(
                name, result))


def _run_move(tgen, robot, no):
    "Run and analyze one move of one robot; return its move dict."
    name = robot["name"]
    view, stream = STATE["watch"].views[name], STATE["streams"][name]
    label = "Move {}".format(no) if NUM_ROBOTS == 1 else "{} move {}".format(name, no)
    old_leaf = STATE["robot_at"][name]
    new_leaf = [l for l in robot["leaves"] if l != old_leaf][0]
    STATE["robot_at"][name] = new_leaf
    VIZ.send({"action": "ADD_LINK", "source": new_leaf, "target": name})
    VIZ.send({"action": "DEL_LINK", "source": old_leaf, "target": name})
    VIZ.log("{}: {} roams {} -> {}".format(label, name, old_leaf, new_leaf), "warn")
    if robot is VIZ_ROBOT:
        _refresh_views()

    # A move only measures EVPN if leaf5 routes the robot's /32 when it
    # starts; otherwise traffic is already on the subnet route.
    leaf5_before = view.view["leaf5"]
    t_move, t_on, t_arp, t_old_off = _roam(tgen, robot, old_leaf, new_leaf)
    _announce("{}: {} -> {} at {:.6f} ({}, robot on the new link after {:.1f} ms{})".format(
        label, old_leaf, new_leaf, t_move, MODE, (t_on - t_move) * 1000,
        ", off the old link after {:.1f} ms".format((t_old_off - t_move) * 1000)
        if t_old_off else ""))

    # Let the move play out, replay it slowly in the visualizer (one robot
    # only), snapshot EVPN (vtysh) near the end of the window, away from the
    # move itself, then wait for the window to close.
    time.sleep(REPLAY_AFTER)
    now = time.time()
    _replay(no, old_leaf, new_leaf, t_move, t_on, leaf5_before,
            view.between(t_move - 0.05, now),
            stream.probes(t_move - PROBE_INTERVAL, now))
    time.sleep(max(0.0, t_move + GAP - 3 - time.time()))
    snapshot_text, snapshot = _evpn_snapshot(tgen, robot)
    time.sleep(max(0.0, t_move + GAP - time.time()))
    t_end = time.time()
    # Give the last probes of the window their full budget to be answered
    # before judging them; otherwise a probe sent just before t_end counts
    # as failed and the move looks like it never recovered.
    time.sleep(BUDGET)

    events = view.between(t_move - 0.05, t_end)
    # Include a probe sent just before the switch: it was in flight.
    probes = stream.probes(t_move - PROBE_INTERVAL, t_end)
    move = {"robot": name, "no": no, "old": old_leaf, "new": new_leaf, "t_move": t_move,
            "chain": _chain(events, old_leaf, new_leaf), "evpn": snapshot}
    move.update(_analyze(probes, t_move))
    move["t_on"] = t_on
    move["t_arp"] = t_arp
    move["robot_switch_ms"] = (t_on - t_move) * 1000
    move["mode"] = MODE
    move["t_old_off"] = t_old_off
    move["mbb_overlap_ms"] = (t_old_off - t_on) * 1000 if t_old_off else None
    if MODE == "mbb":
        # The robot is never off the air, so the whole outage is the
        # fabric's.
        move["fabric_outage_ms"] = move["outage_ms"]
    else:
        # The fabric's share: from the robot being back on air to delivery.
        move["fabric_outage_ms"] = (
            max(0.0, (move["recovered_at"] - t_on) * 1000) if move["recovered_at"] else None)
    move["leaf5_before"] = leaf5_before
    move["measures_evpn"] = leaf5_before == old_leaf
    move["timeline"] = _write_timeline(tgen, move, events, probes, snapshot_text)

    _announce("{}: {}".format(label, "outage {:.1f} ms, {} instructions missed{}".format(
        move["outage_ms"], move["missed_instructions"],
        "" if move["recovered"] else ", NEVER RECOVERED")))
    for t, leaf, what in move["chain"]:
        _announce("   {}  {:6} {}".format(_ms(t, t_move), leaf, what))
    _viz_move_summary(move)
    return move


def test_moves():
    "Every move loses instructions, until the control plane moves the robot's path."
    tgen = get_topogen()
    if "streams" not in STATE:
        pytest.skip("baseline did not run")

    # Each robot moves every GAP seconds; robots are staggered evenly across
    # the gap. Robot k's move j starts at t0 + (j-1)*GAP + (k-1)*GAP/N.
    STATE["counts_moves_start"] = _count_snapshot(tgen)
    t0 = time.time()
    stagger = GAP / NUM_ROBOTS
    lock = threading.Lock()
    errors = []

    def robot_loop(index, robot):
        try:
            for no in range(1, MOVES + 1):
                time.sleep(max(0.0, t0 + (no - 1) * GAP + index * stagger - time.time()))
                move = _run_move(tgen, robot, no)
                with lock:
                    STATE["moves"].append(move)
        except Exception as exc:  # reported and re-raised below
            logger.exception("%s failed", robot["name"])
            with lock:
                errors.append("{}: {!r}".format(robot["name"], exc))

    threads = [threading.Thread(target=robot_loop, args=(k, r), daemon=True)
               for k, r in enumerate(ROBOTS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    STATE["moves"].sort(key=lambda m: m["t_move"])
    assert not errors, "Robot move loops failed: {}".format(errors)

    _finish_counters(tgen)
    _save_results(tgen)

    for move in STATE["moves"]:
        assert move["probes"] > 0, "{} move {}: no probes were sent".format(
            move["robot"], move["no"])
        if MODE == "mbb":
            # mbb measures the outage; it isn't expected to reproduce one.
            continue
        if not move["measures_evpn"] or not move["recovered"]:
            continue
        assert move["missed_instructions"] > 0 or move["failed_probes"] > 0, (
            "{} move {} lost nothing; the outage was not reproduced".format(
                move["robot"], move["no"]))
        # Some leaf on the controller's path (leaf5's route, or the old leaf's
        # MAC entry) must have moved the robot...
        fixes = [t for t, _ in _path_fixes(move)]
        assert fixes, (
            "{} move {}: traffic recovered but no leaf on the path was seen moving "
            "the robot; see {}".format(move["robot"], move["no"], move["timeline"]))
        # ...and the outage must not end before the update reached the fabric.
        # It reaches every leaf within a few ms, but one leaf's monitor can
        # print late on a busy machine, so take the first leaf that saw it.
        arrived = min([t for t, leaf, what in move["chain"]
                       if leaf != move["new"] and what.startswith("points")] + fixes)
        assert move["recovered_at"] >= arrived - 2 * PROBE_INTERVAL, (
            "{} move {}: traffic recovered {:.1f} ms before the EVPN update reached "
            "any leaf; see {}".format(move["robot"], move["no"],
                                      (arrived - move["recovered_at"]) * 1000,
                                      move["timeline"]))


def _save_results(tgen):
    path = os.path.join(_evidence_dir(), "results.json")
    data = {
        "settings": {"moves": MOVES, "robots": NUM_ROBOTS, "dad": DAD,
                     "leaves": NUM_LEAVES, "leaf_names": list(LEAVES),
                     "stagger_s": GAP / NUM_ROBOTS,
                     "gap_s": GAP, "budget_ms": BUDGET * 1000,
                     "probe_interval_s": PROBE_INTERVAL,
                     "instruction_every": INSTRUCTION_EVERY,
                     "rearp_count": REARP_COUNT, "rearp_interval_s": REARP_INTERVAL,
                     "vxlan_learning": VXLAN_LEARNING, "mode": MODE,
                     "mbb_overlap_s": MBB_OVERLAP if MODE == "mbb" else None,
                     "mbb_old_tx": MBB_OLD_TX if MODE == "mbb" else None},
        "baseline": STATE.get("baseline"),
        "baseline_by_robot": STATE.get("baseline_by_robot"),
        "robots": [{k: r[k] for k in ("name", "addr", "mac", "home")} for r in ROBOTS],
        "moves": STATE["moves"],
        "counters": STATE.get("counters"),
    }
    with open(path, "w") as f:
        json.dump(data, f, indent=2, default=str)
    _announce("Results and per-move timelines written to {}".format(_evidence_dir()))


def test_move_summary():
    "Print the move table; the worst fabric outage is over the budget."
    if not STATE["moves"]:
        pytest.skip("no moves ran")
    lines = ["  robot    move path          robot_ms fabric_ms missed  path fixed by"
             "          counted"]
    for m in STATE["moves"]:
        fixes = _path_fixes(m)
        fix = "{} at {:+.0f} ms".format(min(fixes)[1], (min(fixes)[0] - m["t_move"]) * 1000) \
            if fixes else "-"
        if not m["recovered"]:
            counted = "no: never recovered"
        elif not m["measures_evpn"]:
            counted = "no: leaf5 had no /32"
        else:
            counted = "yes"
        lines.append("  {:8} {:>4} {:14} {:>8.1f} {:>9} {:>6}  {:22} {}".format(
            m["robot"], m["no"], "{}->{}".format(m["old"], m["new"]), m["robot_switch_ms"],
            "{:.1f}".format(m["fabric_outage_ms"]) if m["fabric_outage_ms"] is not None else "-",
            m["missed_instructions"], fix, counted))
    _announce("Move outage vs {:.0f} ms budget (robot_ms: the robot switching links; "
              "fabric_ms: the rest)\n{}".format(BUDGET * 1000, "\n".join(lines)))

    counted = [m for m in STATE["moves"] if m["recovered"] and m["measures_evpn"]]
    skipped = ["{} move {}".format(m["robot"], m["no"]) for m in STATE["moves"]
               if m not in counted]
    if skipped:
        _announce("Moves {} not counted: the robot's IP was lost (the IP-relearn problem), "
                  "see their timelines".format(skipped))
    assert counted, "No move could be measured; see the move timelines"
    worst = max(m["fabric_outage_ms"] for m in counted)
    best = min(m["fabric_outage_ms"] for m in counted)
    verdict = ("Fabric outage per move: {:.0f}-{:.0f} ms against a {:.0f} ms budget "
               "({} robot(s), DAD {}, {}, {})").format(
        best, worst, BUDGET * 1000, NUM_ROBOTS, DAD,
        "VXLAN data-plane learning on" if VXLAN_LEARNING else "EVPN only",
        "make-before-break, {:.0f} ms overlap, old link {}".format(
            MBB_OVERLAP * 1000,
            "send and receive" if MBB_OLD_TX == "on" else "receive only")
        if MODE == "mbb" else "break-before-make")
    _announce(verdict)
    VIZ.log(verdict, "bad" if worst > BUDGET * 1000 else "good")
    if MODE == "mbb":
        return
    assert worst > BUDGET * 1000, (
        "Problem not reproduced: every measured move stayed within the budget")


if __name__ == "__main__":
    args = ["-s"] + sys.argv[1:]
    sys.exit(pytest.main(args))
