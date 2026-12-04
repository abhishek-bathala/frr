#!/usr/bin/env python
# SPDX-License-Identifier: ISC

#
# test_evpn_capstone_arp_flooding.py
# Part of NetDEF Topology Tests
#
# Copyright (c) 2026 by the FRR Capstone Program
#

"""
test_evpn_capstone_arp_flooding.py: measure ARP flooding in the Capstone fabric.

The fabric is the original one from test_evpn_capstone.py: its topology,
dataplane setup and router configs are imported from that module, not
copied, and its bring-up checks run first, unchanged. The VNI 1000 hosts
(host11..host42 behind leaf1..leaf4) stand in for robots. Nothing in the
fabric is changed: ARP suppression (neigh_suppress) stays off, as in the
original test.

What is counted

  tc flower counters (action continue, so they only count) on:

  * every leaf's L2VNI VXLAN device (vni1000, or vni2000 on leaf5):
      egress  = ARP frames the leaf sends into the fabric
      ingress = ARP frames the leaf receives from the fabric
  * every leaf's host-facing port (eth-<host>):
      ingress = ARP frames the host sent
      egress  = ARP frames delivered to the host

  Each counter is split into requests and replies, and separately counts
  frames whose sender IP is the leaf's gateway (SVI) address, so ARPs and
  replies from the anycast gateway can be told apart from host ones.

Scenarios (one test each, in this order)

  1. idle            no generated ARP for ARP_IDLE_SECONDS: background rate
  2. host_to_host    every VNI 1000 host sends one request for every other
                     VNI 1000 host
  3. gateway         every VNI 1000 host sends one request for its gateway
                     (the anycast SVI, present on every leaf)
  4. gratuitous      every VNI 1000 host sends one gratuitous ARP, as a robot
                     would after a move
  5. unknown_target  every VNI 1000 host sends one request for an address no
                     one owns (ARP_UNKNOWN_IP)
  6. kernel_unknown  host11 pings an unused address and the kernel does its
                     own ARP retries; counts how many requests one failed
                     resolution costs
  7. rate            every VNI 1000 host sends requests to its peers at
                     ARP_RATE per second for ARP_RATE_SECONDS, all at once

  Scripted scenarios (2-5, 7) send frames with arp_flood_tool.py, so the
  number of frames sent is exact.

Metrics, per scenario

  * originated:        ARP frames entering the fabric from hosts
  * fabric_out/in:     ARP frames each leaf sent to / received from the fabric
  * copies_per_request: fabric frames received, divided by fabric frames sent;
                       with head-end replication this is expected to equal the
                       number of remote VTEPs in the VNI
  * host_deliveries:   ARP frames delivered to host ports
  * unneeded_host_deliveries: deliveries to hosts that do not own the target
                       IP (scenarios with a known target only)
  * gateway_replies_per_request: replies from the gateway address delivered
                       to hosts, per gateway request (anycast: every leaf's
                       SVI may answer a flooded request)
  * isolation:         ARP frames reaching leaf5, which is in another VNI
  * underlay_bytes_est: estimated VXLAN bytes on the wire, from the measured
                       inner frame size plus 50 bytes of IPv4 VXLAN
                       encapsulation per copy (an estimate, not a capture)

  The fabric facts recorded first (remote VTEPs per leaf, the head-end
  replication flood entries, and the neigh_suppress / learning flags on the
  VXLAN ports) explain the copy counts.

Results are printed (run pytest with -s) and written as JSON to
arp_flooding_results.json in the topotest log directory. The tests only fail
when a measurement is invalid (counters missing, or fewer frames seen than
were sent), never because of how much flooding there is.

Environment variables:
  ARP_IDLE_SECONDS     length of the idle window (default 10)
  ARP_SETTLE_SECONDS   wait after each scenario before reading counters, for
                       replies and kernel retries (default 2)
  ARP_UNKNOWN_IP       unused target for scenario 5 (default 45.0.0.200)
  ARP_KERNEL_UNKNOWN_IP unused target for scenario 6 (default 45.0.0.201)
  ARP_RATE             requests per second per host in scenario 7 (default 10)
  ARP_RATE_SECONDS     length of scenario 7 (default 10)

Run (inside frr-dev, from this directory):
  sudo -E python3 -m pytest -s -v test_evpn_capstone_arp_flooding.py

The visualizer and route sampler from test_evpn_capstone.py are not
started: the sampler's vtysh polling adds load while measuring.

The counters, scenarios and metrics live in arp_flood_meter.py, shared with
test_evpn_capstone_arp_flooding_scaled.py so both fabrics are measured with
the same code. That module also records traffic_s (time spent sending) and
rates over it, and the busiest robot and leaf per scenario.
"""

import os
import sys

import pytest

# Save the Current Working Directory to find configuration files.
CWD = os.path.dirname(os.path.realpath(__file__))
sys.path.append(os.path.join(CWD, "../"))
sys.path.insert(0, CWD)

# pylint: disable=C0413
from lib.topogen import Topogen, get_topogen
from lib.topolog import logger

# The original fabric: topology, dataplane and helpers.
import test_evpn_capstone as base  # noqa: E402
from arp_flood_meter import ArpFloodMeter, env_float  # noqa: E402

# The original bring-up checks, run here unchanged and first.
from test_evpn_capstone import (  # noqa: E402,F401
    test_routers_running,
    test_bgp_underlay_established,
    test_evpn_sessions_established,
    test_evpn_vnis_present,
    test_evpn_type2_host_adjacencies,
)

pytestmark = [pytest.mark.bgpd, pytest.mark.evpn]

# The VNI the robots (hosts) share.
ROBOT_VNI = 1000

METER = ArpFloodMeter(
    base.LEAVES,
    ROBOT_VNI,
    results_name="arp_flooding_results.json",
    idle_s=env_float("ARP_IDLE_SECONDS", "10"),
    settle_s=env_float("ARP_SETTLE_SECONDS", "2"),
    unknown_ip=os.environ.get("ARP_UNKNOWN_IP", "45.0.0.200"),
    kernel_unknown_ip=os.environ.get("ARP_KERNEL_UNKNOWN_IP", "45.0.0.201"),
    rate=env_float("ARP_RATE", "10"),
    rate_s=env_float("ARP_RATE_SECONDS", "10"),
)


def setup_module(mod):
    "Bring up the original Capstone fabric, without visualizer or sampler."
    tgen = Topogen(base.build_topo, mod.__name__)
    tgen.start_topology()

    for leaf, spec in base.LEAVES.items():
        logger.info("Programming EVPN dataplane on %s", leaf)
        base._setup_leaf_dataplane(tgen, leaf, spec)

    for spec in base.LEAVES.values():
        for host in spec["hosts"]:
            tgen.net[host].cmd_raises(
                "ip link set dev eth0 address {}".format(spec["hosts"][host][1])
            )

    for rname, router in tgen.routers().items():
        router.load_frr_config(
            os.path.join(base.CWD, "{}/frr.conf".format(rname))
        )
    tgen.start_router()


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


if __name__ == "__main__":
    args = ["-s"] + sys.argv[1:]
    sys.exit(pytest.main(args))
