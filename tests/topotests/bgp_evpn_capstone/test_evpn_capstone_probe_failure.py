#!/usr/bin/env python
# SPDX-License-Identifier: ISC

#
# test_evpn_capstone_probe_failure.py
# Part of NetDEF Topology Tests
#
# Copyright (c) 2026 by the FRR Capstone Program
#

"""
test_evpn_capstone_probe_failure.py: moves where the new leaf can't confirm
the robot's old IP.

With the zebra fix (reproduction_next_steps.md step 49), when a robot's MAC
becomes local on a leaf that holds zebra's remote copy of an IP on that MAC,
zebra replaces the copy with an unconfirmed PROBE entry, and the kernel asks
the robot. This test covers the cases where nobody answers, to check that
the new leaf never advertises an IP the robot didn't confirm and that
nothing stale is left behind. It runs the same way with stock zebra, for
comparison.

Topology, wiring and radio: the same as test_evpn_capstone_fleet_mobility.py
(imported). Each scenario is one make-before-break move of one robot, with
the robot's radio, IP and routes changed directly by the test:

  ip_changed      host12 leaf1 -> leaf2, arriving with a different IP
                  (45.0.0.112). Nothing owns 45.0.0.12 any more, so a probe
                  for it can't be answered. 45.0.0.12 must disappear
                  everywhere, and 45.0.0.112 must be learned on leaf2.
  no_arp_reply    host22 leaf2 -> leaf3, same IP, but the robot ignores
                  every ARP request (arp_ignore=8). Its arrival ARP is its
                  only ARP, so a probe gets no answer although the robot is
                  there.
  control         host32 leaf3 -> leaf4, a normal move. With the fix the
                  probe is answered.

Recorded per scenario, from about 1 s before (including the monitors'
starting snapshot) to WINDOW s after the move:

  * the kernel neighbor events for the robot's IPs on every robot leaf;
  * zebra's own decisions on every robot leaf ("debug zebra vxlan"): what it
    sent to BGP for the robot's MAC, and probe messages;
  * every MAC and MAC+IP route for the robot in leaf5's EVPN table, polled
    every 0.25 s (which leaf advertised which IP, and when);
  * leaf5's route events for the robot's IPs;
  * the end state: kernel entries, zebra's ARP cache, BGP routes and leaf5's
    /32 for each IP.

The test fails only on a measurement problem, or (always) if a leaf ever
advertised an IP the robot no longer owned (ip_changed), since that would be
a wrong binding. Everything else is reported.

Results: printed (pytest -s) and in <logdir>/probe_failure/results.json.
Run (inside frr-dev, from this directory):
  sudo -E python3 -m pytest -s -v test_evpn_capstone_probe_failure.py
"""

import json
import os
import re
import subprocess
import sys
import threading
import time

import pytest

CWD = os.path.dirname(os.path.realpath(__file__))
sys.path.append(os.path.join(CWD, "../"))
sys.path.insert(0, CWD)

# pylint: disable=C0413
from lib.topogen import get_topogen  # noqa: E402
from lib.topolog import logger  # noqa: E402

import test_evpn_capstone as base  # noqa: E402
import test_evpn_capstone_fleet_mobility as fleet  # noqa: E402

# The original bring-up checks and the fleet start-state check, unchanged.
from test_evpn_capstone import (  # noqa: E402,F401
    test_routers_running,
    test_bgp_underlay_established,
    test_evpn_sessions_established,
    test_evpn_vnis_present,
    test_evpn_type2_host_adjacencies,
    test_evpn_type2_routes_imported,
)
from test_evpn_capstone_fleet_mobility import (  # noqa: E402,F401
    test_fleet_start_state,
)

pytestmark = [pytest.mark.bgpd, pytest.mark.evpn]

WINDOW = float(os.environ.get("PROBE_FAIL_WINDOW", "8"))
OVERLAP = 0.5
RESULTS = {"scenarios": {}}

SCENARIOS = [
    {"name": "ip_changed", "robot": "host12", "to": "leaf2",
     "new_ip": "45.0.0.112/24", "arp_ignore": None},
    {"name": "no_arp_reply", "robot": "host22", "to": "leaf3",
     "new_ip": None, "arp_ignore": 8},
    {"name": "control", "robot": "host32", "to": "leaf4",
     "new_ip": None, "arp_ignore": None},
]


def setup_module(mod):
    "The fleet test's topology and setup."
    fleet.setup_module(mod)


def teardown_module(mod):
    fleet.teardown_module(mod)


def _announce(msg):
    print("[probe-fail] {}".format(msg), flush=True)
    logger.info(msg)


def _outdir(tgen):
    path = os.path.join(tgen.logdir, "probe_failure")
    os.makedirs(path, exist_ok=True)
    return path


def _zebra_build(tgen):
    "Whether the running zebra has the probe fix (its debug string)."
    out = tgen.net["leaf1"].cmd(
        "grep -c 'Probing remote neighbor' /usr/lib/frr/zebra; "
        "md5sum /usr/lib/frr/zebra")
    lines = out.strip().splitlines()
    fix = lines and lines[0].strip() not in ("", "0")
    return {"probe_fix": bool(fix),
            "md5": lines[-1].split()[0] if lines else None}


def _move(tgen, r, to, new_ip):
    """Make-before-break move of robot r from its home leaf to leaf `to`.

    Returns the time the radio came on at the new link.
    """
    host = tgen.net[r["name"]]
    old_if = r["ifaces"][r["home"]]
    new_if = r["ifaces"][to]
    ip = new_ip or r["ip"]
    t_on = time.time()
    host.cmd_raises(
        "tc filter del dev {n} ingress pref {p} && "
        "tc filter del dev {n} egress pref {p}".format(
            n=new_if, p=fleet.RADIO_PREF))
    host.cmd_raises(
        "ip addr replace {ip} dev {new} && "
        "ip route replace default via {gw} dev {new} && "
        "ip addr del {old_ip} dev {old}; ip neigh flush dev {new}".format(
            ip=ip, new=new_if, gw=r["gw"], old_ip=r["ip"], old=old_if))
    host.cmd("ping -c 1 -W 1 {} >/dev/null 2>&1 &".format(r["gw"]))
    time.sleep(OVERLAP)
    host.cmd_raises(fleet._radio_off_cmd(old_if))
    return t_on


def _bgp_routes(tgen, mac):
    "{(rd, ip or ''), ...} for the MAC in leaf5's EVPN table."
    out = tgen.gears[fleet.CONTROLLER_LEAF].vtysh_cmd(
        "show bgp l2vpn evpn route type macip json", isjson=True) or {}
    found = set()
    for rd, block in out.items():
        if not isinstance(block, dict):
            continue
        for key in block:
            m = fleet.MACIP_KEY.match(key)
            if m and m.group(1) == mac:
                found.add((rd, m.group(2) or ""))
    return found


class _BgpPoller:
    "Poll leaf5's EVPN table for one MAC every 0.25 s."

    def __init__(self, tgen, mac):
        self.tgen, self.mac = tgen, mac
        self.samples = []
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        while not self.stop.is_set():
            t = time.time()
            try:
                routes = _bgp_routes(self.tgen, self.mac)
            except Exception:  # pylint: disable=broad-except
                routes = None
            self.samples.append((t, sorted(routes) if routes is not None
                                 else None))
            self.stop.wait(0.25)

    def start(self):
        self.thread.start()

    def finish(self):
        self.stop.set()
        self.thread.join(5)
        return self.samples


def _log_size(tgen, leaf):
    path = os.path.join(tgen.logdir, leaf, "zebra.log")
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _zebra_lines(tgen, leaf, offset, needles):
    "zebra.log lines written since offset that mention any needle."
    path = os.path.join(tgen.logdir, leaf, "zebra.log")
    try:
        with open(path, errors="replace") as f:
            f.seek(offset)
            text = f.read()
    except OSError:
        return []
    keep = ("Send MACIP", "Probing remote neighbor", "answered probe",
            "still being probed", "being probed, keeping",
            "Processing neighbors on local MAC", "Recv MACIP")
    out = []
    for ln in text.splitlines():
        if any(n in ln for n in needles) and any(k in ln for k in keep):
            out.append(ln.strip())
    return out


def _end_state(tgen, ip, mac):
    "Kernel, zebra, BGP and leaf5 state for one IP."
    state = {"kernel": {}, "zebra": {}, "leaf5_route": None}
    for lf in fleet.ROBOT_LEAVES:
        state["kernel"][lf] = tgen.net[lf].cmd(
            "ip -d neigh show {} dev {}".format(ip, fleet.ROBOT_BR)).strip()
        out = tgen.gears[lf].vtysh_cmd(
            "show evpn arp-cache vni {} ip {} json".format(fleet.ROBOT_VNI,
                                                           ip),
            isjson=True) or {}
        e = out.get(ip, out)
        state["zebra"][lf] = ({k: e.get(k) for k in ("type", "mac",
                                                     "remoteVtep", "state")}
                              if isinstance(e, dict) and "type" in e
                              else None)
    prefix = "{}/32".format(ip)
    out = tgen.gears[fleet.CONTROLLER_LEAF].vtysh_cmd(
        "show ip route vrf {} {} json".format(base.TENANT_VRF, prefix),
        isjson=True) or {}
    for entry in out.get(prefix, []):
        for nh in entry.get("nexthops", []):
            if nh.get("ip"):
                state["leaf5_route"] = fleet.VTEP_LEAF.get(nh["ip"], nh["ip"])
    return state


def _run_scenario(tgen, sc):
    r = fleet.ROBOT_BY_NAME[sc["robot"]]
    to = sc["to"]
    old = r["home"]
    old_ip = r["addr"]
    new_ip = sc["new_ip"].split("/")[0] if sc["new_ip"] else None
    ips = [old_ip] + ([new_ip] if new_ip else [])
    rd = {lf: "{}:{}".format(base.LEAVES[lf]["lo"], fleet.ROBOT_VNI)
          for lf in fleet.ROBOT_LEAVES}

    # The new leaf must hold zebra's copy of the robot's IP, or there is
    # nothing to probe.
    copy = tgen.net[to].cmd("ip -d neigh show {} dev {}".format(
        old_ip, fleet.ROBOT_BR)).strip()

    host = tgen.net[r["name"]]
    if sc["arp_ignore"] is not None:
        host.cmd_raises("sysctl -qw net.ipv4.conf.all.arp_ignore={}".format(
            sc["arp_ignore"]))

    outdir = _outdir(tgen)
    mons = fleet._Monitors(tgen, WINDOW + 15, outdir)
    for lf in fleet.ROBOT_LEAVES:
        tgen.gears[lf].vtysh_cmd("debug zebra vxlan")
    offsets = {lf: _log_size(tgen, lf) for lf in fleet.ROBOT_LEAVES}
    mons.start()
    poller = _BgpPoller(tgen, r["mac"])
    poller.start()
    time.sleep(1.0)

    t_on = _move(tgen, r, to, sc["new_ip"])
    time.sleep(WINDOW)

    samples = poller.finish()
    events = mons.finish()
    for lf in fleet.ROBOT_LEAVES:
        tgen.gears[lf].vtysh_cmd("no debug zebra vxlan")
    # Rename the monitor files so scenarios don't overwrite each other.
    for f in os.listdir(outdir):
        if re.match(r"^leaf\d_(neigh|fdb|route)\.txt$", f):
            os.replace(os.path.join(outdir, f),
                       os.path.join(outdir, "{}_{}".format(sc["name"], f)))

    def ms(t):
        return round((t - t_on) * 1000, 1)

    neigh = {}
    for lf in fleet.ROBOT_LEAVES:
        rows = []
        for t, ln in events.get((lf, "neigh"), []):
            if t >= t_on - 1.5 and any(
                    re.match(r"^(Deleted )?{} ".format(re.escape(i)), ln)
                    for i in ips):
                rows.append([ms(t), ln])
        neigh[lf] = rows
    l5 = [[ms(t), ln] for t, ln in events.get((fleet.CONTROLLER_LEAF,
                                               "route"), [])
          if t >= t_on - 1.5 and any(i + " " in ln for i in ips)]
    zebra = {lf: _zebra_lines(tgen, lf, offsets[lf], ips + [r["mac"]])
             for lf in fleet.ROBOT_LEAVES}

    # BGP: when each (rd, ip) was first and last seen during the window.
    seen = {}
    for t, routes in samples:
        if routes is None:
            continue
        for rdx, ipx in routes:
            key = "{} {}".format(rdx, ipx or "(MAC only)")
            first, last = seen.get(key, (ms(t), ms(t)))
            seen[key] = (min(first, ms(t)), max(last, ms(t)))

    end = {ip: _end_state(tgen, ip, r["mac"]) for ip in ips}
    end_bgp = sorted(_bgp_routes(tgen, r["mac"]))

    # Did the new leaf ever advertise an IP the robot no longer owned?
    wrong = []
    if new_ip:
        for t, routes in samples:
            for rdx, ipx in routes or []:
                if rdx == rd[to] and ipx == old_ip:
                    wrong.append(ms(t))
    sent_old_ip = [ln for ln in zebra[to]
                   if "Send MACIP Add" in ln and "IP {} ".format(old_ip) in ln]

    if sc["arp_ignore"] is not None:
        host.cmd("sysctl -qw net.ipv4.conf.all.arp_ignore=0")

    return {
        "robot": r["name"], "from": old, "to": to, "old_ip": old_ip,
        "new_ip": new_ip, "arp_ignore": sc["arp_ignore"],
        "new_leaf_entry_before": copy,
        "neigh": neigh, "leaf5_route_events": l5, "zebra_debug": zebra,
        "bgp_seen_ms": seen, "end_state": end, "end_bgp": end_bgp,
        "new_leaf_advertised_old_ip_ms": wrong,
        "new_leaf_zebra_sent_old_ip": sent_old_ip,
    }


def _print(name, res):
    _announce("Scenario {}: {} {} -> {} (old IP {}, new IP {}, arp_ignore "
              "{})".format(name, res["robot"], res["from"], res["to"],
                           res["old_ip"], res["new_ip"], res["arp_ignore"]))
    print("  new leaf's entry before the move: {}".format(
        res["new_leaf_entry_before"] or "(none)"))
    print("  kernel neighbor events (ms from radio-on):")
    for lf, rows in res["neigh"].items():
        for t, ln in rows:
            print("    {:>8} {:<6} {}".format(t, lf, ln[:100]))
    print("  zebra debug on the new leaf ({}):".format(res["to"]))
    for ln in res["zebra_debug"][res["to"]]:
        print("    {}".format(ln[:160]))
    print("  BGP routes for the robot's MAC at leaf5 (first..last seen, ms):")
    for key, (a, b) in sorted(res["bgp_seen_ms"].items()):
        print("    {:<45} {:>8} .. {:>8}".format(key, a, b))
    print("  leaf5 route events:")
    for t, ln in res["leaf5_route_events"]:
        print("    {:>8} {}".format(t, ln[:100]))
    print("  end state:")
    for ip, st in res["end_state"].items():
        print("    {}: leaf5 /32 via {}".format(ip, st["leaf5_route"]))
        for lf in fleet.ROBOT_LEAVES:
            print("      {:<6} kernel: {:<70} zebra: {}".format(
                lf, (st["kernel"][lf] or "-")[:70], st["zebra"][lf]))
    print("  BGP at the end: {}".format(res["end_bgp"]))
    print("  new leaf advertised the robot's old IP: {}".format(
        res["new_leaf_advertised_old_ip_ms"] or "never"))


def test_probe_failure_scenarios():
    "Run each scenario and record what every leaf did."
    tgen = get_topogen()
    if tgen.routers_have_failure():
        pytest.skip(tgen.errors)

    RESULTS["zebra"] = _zebra_build(tgen)
    _announce("zebra under test: {}".format(RESULTS["zebra"]))
    for sc in SCENARIOS:
        res = _run_scenario(tgen, sc)
        RESULTS["scenarios"][sc["name"]] = res
        _print(sc["name"], res)

    with open(os.path.join(_outdir(tgen), "results.json"), "w") as f:
        json.dump(RESULTS, f, indent=1)
    _announce("Results in {}".format(_outdir(tgen)))

    for name, res in RESULTS["scenarios"].items():
        assert "extern_learn" in res["new_leaf_entry_before"], \
            "{}: new leaf had no zebra copy to probe: {}".format(
                name, res["new_leaf_entry_before"])
    ipc = RESULTS["scenarios"]["ip_changed"]
    assert not ipc["new_leaf_advertised_old_ip_ms"], \
        "new leaf advertised an IP the robot no longer owned"


if __name__ == "__main__":
    args = ["-s"] + sys.argv[1:]
    sys.exit(pytest.main(args))
