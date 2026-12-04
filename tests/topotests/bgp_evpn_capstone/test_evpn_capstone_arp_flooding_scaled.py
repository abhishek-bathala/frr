#!/usr/bin/env python
# SPDX-License-Identifier: ISC

#
# test_evpn_capstone_arp_flooding_scaled.py
# Part of NetDEF Topology Tests
#
# Copyright (c) 2026 by the FRR Capstone Program
#

"""
test_evpn_capstone_arp_flooding_scaled.py: ARP flooding in a larger fabric.

Same measurement as test_evpn_capstone_arp_flooding.py (both use
arp_flood_meter.py), on a bigger version of the original fabric to see
whether flooding per ARP grows with the fabric or stays the same.

Topology (defaults; change with the environment variables below)

  * spine1, spine2               as in test_evpn_capstone.py (AS 65000)
  * leaf1 .. leaf10              robot leaves, L2VNI 1000, 45.0.0.0/24,
                                 anycast SVI 45.0.0.1
  * leaf11                       controller leaf, L2VNI 2000, 20.0.0.1
  * robot01 .. robot50           5 robots per robot leaf, 45.0.0.11 ..
                                 45.0.0.60, MAC 00:00:00:01:00:<n>
  * controller                   behind leaf11, 20.0.0.51 (as in the
                                 original)
  * all leaves                   L3VNI 500 in VRF500

Everything except the counts is the original fabric:

  * the dataplane is built with test_evpn_capstone._setup_leaf_dataplane;
  * every router's frr.conf is generated from the original leaf1 (robot
    leaves), leaf5 (controller leaf) and spine1 files by changing only the
    per-router values (hostname, loopback, ASN 650<10+i>, RD, router-id,
    and the spines' leaf neighbor list). setup_module first regenerates
    leaf2-leaf4, leaf5 and spine2 for the original fabric and asserts they
    are identical to the files in the repo, so the derivation is checked;
  * ARP suppression (neigh_suppress) stays off.

build_topo and the bring-up checks are written here rather than imported,
because the ones in test_evpn_capstone.py read its fixed LEAVES table;
test_routers_running is imported unchanged.

The last test compares each per-ARP metric with what the 4-leaf run
suggested (every ARP goes everywhere): copies per request = robot leaves - 1,
deliveries per request = robots - 1, gateway replies per request = robot
leaves. It only records the comparison; it never fails on it.

Environment variables:
  ARP_SCALE_ROBOT_LEAVES     number of robot leaves (default 10)
  ARP_SCALE_ROBOTS_PER_LEAF  robots per robot leaf (default 5)
  and the same ARP_* variables as test_evpn_capstone_arp_flooding.py.

Run (inside frr-dev, from this directory):
  sudo -E python3 -m pytest -s -v test_evpn_capstone_arp_flooding_scaled.py

Results: arp_flooding_scaled_results.json in the topotest log directory.
"""

import json
import os
import re
import subprocess
import sys

import pytest

# Save the Current Working Directory to find configuration files.
CWD = os.path.dirname(os.path.realpath(__file__))
sys.path.append(os.path.join(CWD, "../"))
sys.path.insert(0, CWD)

# pylint: disable=C0413
from lib import topotest
from lib.topogen import Topogen, get_topogen
from lib.topolog import logger

import test_evpn_capstone as base  # noqa: E402
from arp_flood_meter import ArpFloodMeter, env_float  # noqa: E402

# Unchanged from the original: it only walks tgen.routers().
from test_evpn_capstone import test_routers_running  # noqa: E402,F401

pytestmark = [pytest.mark.bgpd, pytest.mark.evpn]

ROBOT_VNI = 1000
N_ROBOT_LEAVES = int(os.environ.get("ARP_SCALE_ROBOT_LEAVES", "10"))
ROBOTS_PER_LEAF = int(os.environ.get("ARP_SCALE_ROBOTS_PER_LEAF", "5"))
N_ROBOTS = N_ROBOT_LEAVES * ROBOTS_PER_LEAF
ROBOT_IP_BASE = 10  # robot n gets 45.0.0.(10 + n)

# Loopbacks are 10.0.0.<leaf index> and the spines use .101/.102; robot IPs
# must stay below the unused targets (45.0.0.200/.201) in the /24.
assert 2 <= N_ROBOT_LEAVES and N_ROBOT_LEAVES + 1 <= 100, (
    "ARP_SCALE_ROBOT_LEAVES must be 2..99")
assert ROBOTS_PER_LEAF >= 1 and ROBOT_IP_BASE + N_ROBOTS < 200, (
    "too many robots for 45.0.0.0/24 (max {})".format(199 - ROBOT_IP_BASE))

SPINES = base.SPINES


def _build_leaves():
    "Return a LEAVES dict in the shape of test_evpn_capstone.LEAVES."
    tmpl_robot = base.LEAVES["leaf1"]
    tmpl_ctrl = base.LEAVES["leaf5"]
    leaves = {}
    n = 0
    for i in range(1, N_ROBOT_LEAVES + 1):
        hosts = {}
        for _ in range(ROBOTS_PER_LEAF):
            n += 1
            hosts["robot{:02d}".format(n)] = (
                "45.0.0.{}/24".format(ROBOT_IP_BASE + n),
                "00:00:00:01:{:02x}:{:02x}".format(n >> 8, n & 0xFF))
        leaves["leaf{}".format(i)] = {
            "lo": "10.0.0.{}".format(i),
            "l2vni": tmpl_robot["l2vni"],
            "l2br": tmpl_robot["l2br"],
            "svi": tmpl_robot["svi"],
            "hosts": hosts,
            "gw": tmpl_robot["gw"],
        }
    c = N_ROBOT_LEAVES + 1
    leaves["leaf{}".format(c)] = {
        "lo": "10.0.0.{}".format(c),
        "l2vni": tmpl_ctrl["l2vni"],
        "l2br": tmpl_ctrl["l2br"],
        "svi": tmpl_ctrl["svi"],
        "hosts": dict(tmpl_ctrl["hosts"]),
        "gw": tmpl_ctrl["gw"],
    }
    return leaves


LEAVES = _build_leaves()
CONTROLLER_LEAF = "leaf{}".format(N_ROBOT_LEAVES + 1)

METER = ArpFloodMeter(
    LEAVES,
    ROBOT_VNI,
    results_name="arp_flooding_scaled_results.json",
    tag="arp-flooding-scaled",
    idle_s=env_float("ARP_IDLE_SECONDS", "10"),
    settle_s=env_float("ARP_SETTLE_SECONDS", "2"),
    unknown_ip=os.environ.get("ARP_UNKNOWN_IP", "45.0.0.200"),
    kernel_unknown_ip=os.environ.get("ARP_KERNEL_UNKNOWN_IP", "45.0.0.201"),
    rate=env_float("ARP_RATE", "10"),
    rate_s=env_float("ARP_RATE_SECONDS", "10"),
)


# ---------------------------------------------------------------------------
# Configs, derived from the original files
# ---------------------------------------------------------------------------


def _read_orig(router):
    with open(os.path.join(base.CWD, router, "frr.conf")) as f:
        return f.read()


def _leaf_conf(tmpl_idx, idx):
    """Original leaf<tmpl_idx>/frr.conf with leaf<tmpl_idx>'s per-router
    values replaced by leaf<idx>'s: hostname, loopback/router-id/RD
    (10.0.0.<i>) and ASN (65010 + i)."""
    text = _read_orig("leaf{}".format(tmpl_idx))
    text = text.replace("hostname leaf{}\n".format(tmpl_idx),
                        "hostname leaf{}\n".format(idx))
    text = re.sub(r"\b10\.0\.0\.{}\b".format(tmpl_idx),
                  "10.0.0.{}".format(idx), text)
    text = re.sub(r"\b{}\b".format(65010 + tmpl_idx), str(65010 + idx), text)
    return text


def _spine_conf(spine_idx, leaves):
    """Original spine1/frr.conf for spine<spine_idx>, with one neighbor line
    per leaf in `leaves`."""
    text = _read_orig("spine1")
    neighbor = re.compile(r"^ neighbor eth-leaf\d+ interface peer-group "
                          r"fabric\n", re.M)
    lines = "".join(" neighbor eth-{} interface peer-group fabric\n".format(l)
                    for l in leaves)
    first = neighbor.search(text).start()
    text = neighbor.sub("", text)
    text = text[:first] + lines + text[first:]
    text = text.replace("hostname spine1\n",
                        "hostname spine{}\n".format(spine_idx))
    text = re.sub(r"\b10\.0\.0\.101\b", "10.0.0.{}".format(100 + spine_idx),
                  text)
    return text


def _check_derivation():
    "The derivation must reproduce the original fabric's files exactly."
    for idx in (2, 3, 4):
        assert _leaf_conf(1, idx) == _read_orig("leaf{}".format(idx)), (
            "deriving leaf{} from leaf1 does not match the repo file".format(
                idx))
    assert _leaf_conf(5, 5) == _read_orig("leaf5")
    for idx in (1, 2):
        assert _spine_conf(idx, list(base.LEAVES)) == _read_orig(
            "spine{}".format(idx)), (
                "deriving spine{} from spine1 does not match the repo "
                "file".format(idx))


def _write_configs(tgen):
    "Write every router's generated frr.conf; return router -> path."
    paths = {}
    outdir = os.path.join(tgen.logdir, "generated_configs")
    for rname in list(SPINES) + list(LEAVES):
        if rname in SPINES:
            text = _spine_conf(int(rname[len("spine"):]), list(LEAVES))
        elif rname == CONTROLLER_LEAF:
            text = _leaf_conf(5, int(rname[len("leaf"):]))
        else:
            text = _leaf_conf(1, int(rname[len("leaf"):]))
        os.makedirs(os.path.join(outdir, rname), exist_ok=True)
        path = os.path.join(outdir, rname, "frr.conf")
        with open(path, "w") as f:
            f.write(text)
        paths[rname] = path
    return paths


# ---------------------------------------------------------------------------
# Topology
# ---------------------------------------------------------------------------


def build_topo(tgen):
    "test_evpn_capstone.build_topo, over this module's LEAVES."
    for spine in SPINES:
        tgen.add_router(spine)
    for leaf in LEAVES:
        tgen.add_router(leaf)

    for spine in SPINES:
        for leaf in LEAVES:
            tgen.add_link(tgen.gears[spine], tgen.gears[leaf],
                          "eth-{}".format(leaf), "eth-{}".format(spine))

    for leaf, spec in LEAVES.items():
        for host, (ip, _) in spec["hosts"].items():
            tgen.add_host(host, ip, "via {}".format(spec["gw"]))
            tgen.add_link(tgen.gears[host], tgen.gears[leaf], "eth0",
                          "eth-{}".format(host))


def setup_module(mod):
    "Bring up the scaled fabric."
    _check_derivation()

    tgen = Topogen(build_topo, mod.__name__)
    tgen.start_topology()

    for leaf, spec in LEAVES.items():
        logger.info("Programming EVPN dataplane on %s", leaf)
        base._setup_leaf_dataplane(tgen, leaf, spec)

    for spec in LEAVES.values():
        for host, (_, mac) in spec["hosts"].items():
            tgen.net[host].cmd_raises(
                "ip link set dev eth0 address {}".format(mac))

    paths = _write_configs(tgen)
    for rname, router in tgen.routers().items():
        router.load_frr_config(paths[rname])
    tgen.start_router()

    METER.results["config"].update({
        "robots_per_leaf": ROBOTS_PER_LEAF,
        "controller_leaf": CONTROLLER_LEAF,
        "generated_configs": os.path.join(tgen.logdir, "generated_configs"),
    })
    METER.announce("fabric: {} spines, {} robot leaves x {} robots = {} "
                   "robots, controller on {}".format(
                       len(SPINES), N_ROBOT_LEAVES, ROBOTS_PER_LEAF,
                       N_ROBOTS, CONTROLLER_LEAF))


def teardown_module(mod):
    "Save results and stop the fabric."
    tgen = get_topogen()
    try:
        METER.announce("results saved to {}".format(METER.save(tgen)))
    except Exception as exc:  # pylint: disable=broad-except
        logger.info("Could not save results: %s", exc)
    tgen.stop_topology()


def _skip_on_failure():
    tgen = get_topogen()
    if tgen.routers_have_failure():
        pytest.skip(tgen.errors)
    return tgen


# ---------------------------------------------------------------------------
# Bring-up checks (the originals' logic, over this module's LEAVES)
# ---------------------------------------------------------------------------


def _peers_established(router, afi, expected_peers):
    output = router.vtysh_cmd("show bgp {} summary json".format(afi),
                              isjson=True)
    peers = output.get("peers", {})
    for peer in expected_peers:
        state = peers.get(peer, {}).get("state")
        if state != "Established":
            return "{} {} peer {} state {}".format(router.name, afi, peer,
                                                   state)
    return None


def _expected_peers():
    expected = {spine: ["eth-{}".format(leaf) for leaf in LEAVES]
                for spine in SPINES}
    for leaf in LEAVES:
        expected[leaf] = ["eth-{}".format(spine) for spine in SPINES]
    return expected


def _check_sessions(afi):
    tgen = _skip_on_failure()
    for rname, peers in _expected_peers().items():
        router = tgen.gears[rname]
        _, result = topotest.run_and_expect(
            lambda r=router, p=peers: _peers_established(r, afi, p),
            None, count=120, wait=1)
        assert result is None, "{} did not converge: {}".format(afi, result)


def test_bgp_underlay_established():
    "Every eBGP underlay session reaches Established."
    _check_sessions("ipv4 unicast")


def test_evpn_sessions_established():
    "Every L2VPN EVPN session reaches Established."
    _check_sessions("l2vpn evpn")


def test_evpn_vnis_present():
    "Every leaf learned its L2VNI and the L3VNI (500)."
    tgen = _skip_on_failure()
    for leaf, spec in LEAVES.items():
        router = tgen.gears[leaf]
        wanted = {str(base.L3VNI), str(spec["l2vni"])}

        def _check(router=router, wanted=wanted):
            output = router.vtysh_cmd("show evpn vni json", isjson=True)
            missing = wanted - set(output.keys())
            if missing:
                return "{} missing VNIs {}".format(router.name,
                                                   sorted(missing))
            return None

        _, result = topotest.run_and_expect(_check, None, count=60, wait=1)
        assert result is None, result


def test_evpn_type2_host_adjacencies():
    """Every robot leaf knows every robot MAC (local or by RT-2) and has a
    MAC/IP route for every robot IP."""
    tgen = _skip_on_failure()

    # Prime: every host pings its gateway, all at once.
    procs = []
    for spec in LEAVES.values():
        for host in spec["hosts"]:
            procs.append(tgen.net[host].popen(
                ["ping", "-c", "2", "-W", "1", spec["gw"]],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    for proc in procs:
        proc.wait(timeout=30)

    wanted_macs = {r["mac"] for r in METER.robots.values()}
    wanted_ips = set(METER.robot_ips)
    for leaf in METER.robot_leaves:
        router = tgen.gears[leaf]

        def _check_macs(router=router):
            output = router.vtysh_cmd(
                "show evpn mac vni {} json".format(ROBOT_VNI), isjson=True)
            learned = set(output.get("macs", output).keys())
            missing = wanted_macs - learned
            if missing:
                return "{} missing {} robot MACs, e.g. {}".format(
                    router.name, len(missing), sorted(missing)[:3])
            return None

        _, result = topotest.run_and_expect(_check_macs, None, count=120,
                                            wait=1)
        assert result is None, result

    for leaf in METER.robot_leaves:
        router = tgen.gears[leaf]

        def _check_type2(router=router):
            output = router.vtysh_cmd(
                "show bgp l2vpn evpn route type macip json", isjson=True)
            blob = json.dumps(output)
            missing = [ip for ip in wanted_ips
                       if '"{}"'.format(ip) not in blob
                       and "[{}]".format(ip) not in blob]
            if missing:
                return "{} missing Type-2 routes for {} robots, e.g. {}".format(
                    router.name, len(missing), sorted(missing)[:3])
            return None

        _, result = topotest.run_and_expect(_check_type2, None, count=120,
                                            wait=1)
        assert result is None, result


# ---------------------------------------------------------------------------
# Measurement (same scenarios, same code, as the 4-leaf test)
# ---------------------------------------------------------------------------


def test_fabric_flood_facts():
    "Record what decides ARP flooding: flood lists and suppression flags."
    METER.fabric_facts(_skip_on_failure())


def test_install_arp_counters():
    "Install the tc ARP counters on every leaf."
    METER.install_counters(_skip_on_failure())


def test_arp_idle_background():
    "1. Background ARP with no generated traffic."
    METER.idle(_skip_on_failure())


def test_arp_host_to_host():
    "2. Every robot asks for every other robot once."
    METER.host_to_host(_skip_on_failure())


def test_arp_gateway():
    "3. Every robot asks for its (anycast) gateway once."
    METER.gateway_requests(_skip_on_failure())


def test_arp_gratuitous():
    "4. Every robot sends one gratuitous ARP, as after a move."
    METER.gratuitous(_skip_on_failure())


def test_arp_unknown_target():
    "5. Every robot asks once for an address no one owns."
    METER.unknown_target(_skip_on_failure())


def test_arp_kernel_unknown_target():
    "6. One failed kernel resolution: how many requests does it flood?"
    METER.kernel_unknown(_skip_on_failure())


def test_arp_rate():
    "7. All robots ARP for their peers at ARP_RATE per second, together."
    METER.rate_run(_skip_on_failure())


def test_arp_flooding_summary():
    "Print one comparison table across scenarios."
    METER.summary_table(_skip_on_failure())


def test_arp_flooding_scaling_check():
    """Compare per-ARP metrics with the 'every ARP goes everywhere' model
    from the 4-leaf run. Records only; never fails on the comparison."""
    tgen = _skip_on_failure()
    L, N = N_ROBOT_LEAVES, N_ROBOTS
    sc = METER.results["scenarios"]
    checks = [
        ("host_to_host", "copies_per_request", L - 1),
        ("host_to_host", "host_deliveries_per_request", N - 1),
        ("host_to_host", "unneeded_host_deliveries_per_request", N - 2),
        ("gateway", "copies_per_request", L - 1),
        ("gateway", "host_deliveries_per_request", N - 1),
        ("gateway", "gateway_replies_per_request", L),
        ("gratuitous", "copies_per_request", L - 1),
        ("gratuitous", "host_deliveries_per_request", N - 1),
        ("unknown_target", "copies_per_request", L - 1),
        ("unknown_target", "host_deliveries_per_request", N - 1),
        ("rate", "copies_per_request", L - 1),
        ("rate", "host_deliveries_per_request", N - 1),
        ("host_to_host", "isolation_leaf_frames_in", 0),
    ]
    out = []
    for scen, metric, predicted in checks:
        measured = sc.get(scen, {}).get(metric)
        out.append({"scenario": scen, "metric": metric,
                    "predicted": predicted, "measured": measured,
                    "match": measured == predicted})
        METER.announce("{:<15} {:<38} predicted {:>5}  measured {}".format(
            scen, metric, predicted, measured))
    METER.results["scaling_check"] = {
        "model": "every ARP request reaches every robot leaf and every "
                 "robot: copies = robot leaves - 1, deliveries = robots - 1,"
                 " gateway replies = robot leaves",
        "robot_leaves": L,
        "robots": N,
        "rows": out,
    }
    METER.save(tgen)


if __name__ == "__main__":
    args = ["-s"] + sys.argv[1:]
    sys.exit(pytest.main(args))
