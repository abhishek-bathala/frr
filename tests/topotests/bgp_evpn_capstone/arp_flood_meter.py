#!/usr/bin/env python
# SPDX-License-Identifier: ISC
#
# arp_flood_meter.py
# Part of NetDEF Topology Tests
#
# Copyright (c) 2026 by the FRR Capstone Program
#

"""
arp_flood_meter.py: ARP flooding counters and scenarios, shared by
test_evpn_capstone_arp_flooding.py (the original 4+1 leaf fabric) and
test_evpn_capstone_arp_flooding_scaled.py (a larger generated fabric), so
both fabrics are measured with exactly the same code.

The fabric is passed in as a LEAVES dict with the same shape as
test_evpn_capstone.LEAVES: leaf -> {"l2vni", "gw", "hosts": {host: (ip/len,
mac)}, ...}. Hosts in robot_vni are the robots.

What is counted

  tc flower counters (action continue, so they only count) on:

  * every leaf's L2VNI VXLAN device (vni<l2vni>):
      egress  = ARP frames the leaf sends into the fabric (counted once,
                before the VXLAN driver copies them to each remote VTEP)
      ingress = ARP frames the leaf receives from the fabric
  * every leaf's host-facing port (eth-<host>):
      ingress = ARP frames the host sent
      egress  = ARP frames delivered to the host

  Each counter is split into requests and replies, and separately counts
  frames whose sender IP is the leaf's gateway (SVI) address.

Scenarios: idle, host_to_host, gateway, gratuitous, unknown_target,
kernel_unknown, rate. See the test modules for what each one sends.

Metrics, per scenario

  * originated_req:        requests entering the fabric from robots
  * copies_per_request:    fabric frames received / fabric frames sent
  * host_deliveries_per_request: requests delivered to host ports, per
                           request sent
  * unneeded_host_deliveries_per_request: deliveries to hosts that do not
                           own the target (known-target scenarios only)
  * gateway_replies_per_request: gateway-sourced replies delivered to hosts,
                           per gateway request
  * isolation_leaf_frames_in: ARP frames reaching leaves outside robot_vni
  * underlay_bytes_est:    estimated VXLAN bytes (inner frame + 14 Ethernet
                           + 50 IPv4 VXLAN encapsulation per copy)
  * traffic_s:             time spent sending (the scenario's traffic step,
                           without the settle wait)
  * *_per_traffic_s:       rates over traffic_s (rate scenario)
  * max_host_rx_req, max_leaf_fabric_in: the busiest robot and leaf
  * fabric_in_frames_per_s, host_rx_req_per_s: rates over the whole window
                           including settle; kept so results stay comparable
                           with earlier JSON files, but they understate the
                           rate while sending
"""

import json
import os
import subprocess
import time

from lib.topolog import logger

TOOL = os.path.join(os.path.dirname(os.path.realpath(__file__)),
                    "arp_flood_tool.py")

# IPv4 VXLAN encapsulation: outer Ethernet 14 + IPv4 20 + UDP 8 + VXLAN 8.
VXLAN_OVERHEAD = 50
# tc counts bytes from the network header; add the inner Ethernet header.
ETH_HEADER = 14

# tc filter priorities for the counters. Each is an independent count.
KINDS = {
    "req": (40, "arp_op request"),
    "rep": (41, "arp_op reply"),
    "req_gw": (42, "arp_op request arp_sip {gw}"),
    "rep_gw": (43, "arp_op reply arp_sip {gw}"),
}
DIRECTIONS = ("ingress", "egress")


def env_float(name, default):
    return float(os.environ.get(name, default))


def _ratio(num, den):
    return round(float(num) / den, 3) if den else None


def _is_fabric(role):
    return role == "fabric"


def _is_host(role):
    return role.startswith("host:")


class ArpFloodMeter:
    "Counters, scenarios and results for one fabric."

    def __init__(self, leaves, robot_vni, results_name, tag="arp-flooding",
                 idle_s=10.0, settle_s=2.0, unknown_ip="45.0.0.200",
                 kernel_unknown_ip="45.0.0.201", rate=10.0, rate_s=10.0):
        self.leaves = leaves
        self.robot_vni = robot_vni
        self.results_name = results_name
        self.tag = tag
        self.idle_s = idle_s
        self.settle_s = settle_s
        self.unknown_ip = unknown_ip
        self.kernel_unknown_ip = kernel_unknown_ip
        self.rate = rate
        self.rate_s = rate_s

        self.robot_leaves = [leaf for leaf, spec in leaves.items()
                             if spec["l2vni"] == robot_vni]
        self.other_leaves = [leaf for leaf in leaves
                             if leaf not in self.robot_leaves]
        # host -> {"leaf", "ip", "mac"} for every host in robot_vni.
        self.robots = {}
        for leaf in self.robot_leaves:
            for host, (addr, mac) in leaves[leaf]["hosts"].items():
                self.robots[host] = {"leaf": leaf, "ip": addr.split("/")[0],
                                     "mac": mac}
        self.robot_ips = {spec["ip"] for spec in self.robots.values()}
        self.gateway = leaves[self.robot_leaves[0]]["gw"]
        for ip in (unknown_ip, kernel_unknown_ip):
            assert ip not in self.robot_ips and ip != self.gateway, (
                "{} is in use in the fabric; pick an unused address".format(ip))

        self.results = {"config": {
            "idle_s": idle_s,
            "settle_s": settle_s,
            "unknown_ip": unknown_ip,
            "kernel_unknown_ip": kernel_unknown_ip,
            "rate_per_host": rate,
            "rate_s": rate_s,
            "robot_vni": robot_vni,
            "robot_leaves": self.robot_leaves,
            "other_leaves": self.other_leaves,
            "num_robot_leaves": len(self.robot_leaves),
            "num_robots": len(self.robots),
            "robots": sorted(self.robots),
        }, "fabric": {}, "scenarios": {}}

    # ------------------------------------------------------------------
    # Output
    # ------------------------------------------------------------------

    def announce(self, msg):
        "Print a status line to the pytest console (needs pytest -s)."
        print("[{}] {}".format(self.tag, msg), flush=True)
        logger.info(msg)

    def save(self, tgen):
        path = os.path.join(tgen.logdir, self.results_name)
        with open(path, "w") as f:
            json.dump(self.results, f, indent=2)
        return path

    # ------------------------------------------------------------------
    # Counters
    # ------------------------------------------------------------------

    def _counter_points(self):
        """Yield (leaf, device, role) for every counted device.

        role is "fabric" for the L2VNI VXLAN device, "host:<name>" for an
        access port.
        """
        for leaf, spec in self.leaves.items():
            yield leaf, "vni{}".format(spec["l2vni"]), "fabric"
            for host in spec["hosts"]:
                yield leaf, "eth-{}".format(host), "host:{}".format(host)

    def install_counters(self, tgen):
        for leaf, dev, _ in self._counter_points():
            gw = self.leaves[leaf]["gw"]
            node = tgen.net[leaf]
            node.cmd_raises("tc qdisc add dev {} clsact".format(dev))
            for direction in DIRECTIONS:
                for pref, match in KINDS.values():
                    node.cmd_raises(
                        "tc filter add dev {dev} {dir} pref {pref} protocol "
                        "arp flower {match} action continue".format(
                            dev=dev, dir=direction, pref=pref,
                            match=match.format(gw=gw))
                    )
        snap = self.snapshot(tgen)
        for leaf, roles in snap.items():
            for role, dirs in roles.items():
                for direction, kinds in dirs.items():
                    assert kinds is not None, (
                        "ARP counter not readable on {} {} {}".format(
                            leaf, role, direction))

    @staticmethod
    def _read_device(node, dev, direction):
        "Return {kind: [packets, bytes]} for one device and direction."
        out = node.cmd("tc -s -j filter show dev {} {}".format(dev, direction))
        try:
            entries = json.loads(out)
        except ValueError:
            return None
        by_pref = {}
        for entry in entries:
            pref = entry.get("pref")
            for action in entry.get("options", {}).get("actions", []):
                stats = action.get("stats", {})
                acc = by_pref.setdefault(pref, [0, 0])
                acc[0] += stats.get("packets", 0)
                acc[1] += stats.get("bytes", 0)
        result = {}
        for kind, (pref, _) in KINDS.items():
            if pref not in by_pref:
                return None
            result[kind] = by_pref[pref]
        return result

    def snapshot(self, tgen):
        "Return {leaf: {role: {direction: {kind: [packets, bytes]}}}}."
        snap = {}
        for leaf, dev, role in self._counter_points():
            for direction in DIRECTIONS:
                snap.setdefault(leaf, {}).setdefault(role, {})[direction] = (
                    self._read_device(tgen.net[leaf], dev, direction))
        return snap

    @staticmethod
    def _delta(before, after):
        out = {}
        for leaf, roles in after.items():
            for role, dirs in roles.items():
                for direction, kinds in dirs.items():
                    prev = before[leaf][role][direction]
                    assert kinds is not None and prev is not None, (
                        "ARP counter missing on {} {} {}".format(
                            leaf, role, direction))
                    out.setdefault(leaf, {}).setdefault(role, {})[
                        direction] = {
                            kind: [kinds[kind][0] - prev[kind][0],
                                   kinds[kind][1] - prev[kind][1]]
                            for kind in KINDS}
        return out

    @staticmethod
    def _sum(delta, role_filter, direction, kind, leaves=None, field=0):
        total = 0
        for leaf, roles in delta.items():
            if leaves is not None and leaf not in leaves:
                continue
            for role, dirs in roles.items():
                if role_filter(role):
                    total += dirs[direction][kind][field]
        return total

    def _summarise(self, delta, window_s, traffic_s,
                   intended_per_request=None, gateway=False):
        """Derive the scenario metrics from a counter delta.

        intended_per_request: number of host ports that own the target of
        each request (1 for host targets, 0 for the gateway or an unused
        IP); None if "unneeded" doesn't apply.
        """
        s_ = self._sum
        originated_req = s_(delta, _is_host, "ingress", "req")
        originated_rep = s_(delta, _is_host, "ingress", "rep")
        out_req = s_(delta, _is_fabric, "egress", "req")
        out_rep = s_(delta, _is_fabric, "egress", "rep")
        in_req = s_(delta, _is_fabric, "ingress", "req")
        in_rep = s_(delta, _is_fabric, "ingress", "rep")
        in_pkts = in_req + in_rep
        in_bytes = (s_(delta, _is_fabric, "ingress", "req", field=1)
                    + s_(delta, _is_fabric, "ingress", "rep", field=1))
        host_rx_req = s_(delta, _is_host, "egress", "req")
        host_rx_rep = s_(delta, _is_host, "egress", "rep")
        gw_rep_to_hosts = s_(delta, _is_host, "egress", "rep_gw")

        per_leaf = {}
        for leaf in delta:
            per_leaf[leaf] = {
                "fabric_out_req": s_(delta, _is_fabric, "egress", "req",
                                     [leaf]),
                "fabric_out_rep": s_(delta, _is_fabric, "egress", "rep",
                                     [leaf]),
                "fabric_in_req": s_(delta, _is_fabric, "ingress", "req",
                                    [leaf]),
                "fabric_in_rep": s_(delta, _is_fabric, "ingress", "rep",
                                    [leaf]),
                "fabric_out_req_from_gw": s_(delta, _is_fabric, "egress",
                                             "req_gw", [leaf]),
                "fabric_out_rep_from_gw": s_(delta, _is_fabric, "egress",
                                             "rep_gw", [leaf]),
            }
        per_host = {}
        for leaf, roles in delta.items():
            for role, dirs in roles.items():
                if _is_host(role):
                    per_host[role.split(":", 1)[1]] = {
                        "sent_req": dirs["ingress"]["req"][0],
                        "sent_rep": dirs["ingress"]["rep"][0],
                        "rx_req": dirs["egress"]["req"][0],
                        "rx_rep": dirs["egress"]["rep"][0],
                        "rx_rep_from_gw": dirs["egress"]["rep_gw"][0],
                    }

        robot_rx = [v["rx_req"] for h, v in per_host.items()
                    if h in self.robots]
        leaf_in = {leaf: v["fabric_in_req"] + v["fabric_in_rep"]
                   for leaf, v in per_leaf.items()
                   if leaf in self.robot_leaves}
        busiest_leaf = max(leaf_in, key=leaf_in.get) if leaf_in else None

        summary = {
            "window_s": round(window_s, 3),
            "traffic_s": round(traffic_s, 3),
            "originated_req": originated_req,
            "originated_rep": originated_rep,
            "fabric_out_req": out_req,
            "fabric_out_rep": out_rep,
            "fabric_in_req": in_req,
            "fabric_in_rep": in_rep,
            "copies_per_request": _ratio(in_req, out_req),
            "host_deliveries_req": host_rx_req,
            "host_deliveries_rep": host_rx_rep,
            "host_deliveries_per_request": _ratio(host_rx_req,
                                                  originated_req),
            "isolation_leaf_frames_in": sum(
                per_leaf[leaf]["fabric_in_req"]
                + per_leaf[leaf]["fabric_in_rep"]
                for leaf in self.other_leaves),
            "underlay_bytes_est": in_bytes + in_pkts * (ETH_HEADER
                                                        + VXLAN_OVERHEAD),
            "max_host_rx_req": max(robot_rx) if robot_rx else 0,
            "min_host_rx_req": min(robot_rx) if robot_rx else 0,
            "max_leaf_fabric_in": leaf_in.get(busiest_leaf, 0),
            "max_leaf_fabric_in_leaf": busiest_leaf,
            "fabric_in_frames_per_s": _ratio(in_pkts, window_s),
            "host_rx_req_per_s": _ratio(host_rx_req, window_s),
            "fabric_in_frames_per_traffic_s": _ratio(in_pkts, traffic_s),
            "host_rx_req_per_traffic_s": _ratio(host_rx_req, traffic_s),
            "max_host_rx_req_per_traffic_s": _ratio(
                max(robot_rx) if robot_rx else 0, traffic_s),
            "max_leaf_fabric_in_per_traffic_s": _ratio(
                leaf_in.get(busiest_leaf, 0), traffic_s),
            "per_leaf": per_leaf,
            "per_host": per_host,
        }
        if intended_per_request is not None:
            summary["unneeded_host_deliveries"] = (
                host_rx_req - intended_per_request * originated_req)
            summary["unneeded_host_deliveries_per_request"] = _ratio(
                summary["unneeded_host_deliveries"], originated_req)
        if gateway:
            summary["gateway_replies_to_hosts"] = gw_rep_to_hosts
            summary["gateway_replies_per_request"] = _ratio(gw_rep_to_hosts,
                                                            originated_req)
            summary["gateway_replies_via_fabric"] = s_(
                delta, _is_fabric, "ingress", "rep_gw")
        return summary

    def _print_summary(self, name, s):
        a = self.announce
        a("{}: window {:.1f} s (sending {:.1f} s)".format(
            name, s["window_s"], s["traffic_s"]))
        a("  originated by hosts: {} requests, {} replies".format(
            s["originated_req"], s["originated_rep"]))
        a("  into fabric: {} req / {} rep; out of fabric: {} req / {} rep"
          "; copies per request: {}".format(
              s["fabric_out_req"], s["fabric_out_rep"], s["fabric_in_req"],
              s["fabric_in_rep"], s["copies_per_request"]))
        a("  delivered to host ports: {} req ({} per request), {} rep"
          .format(s["host_deliveries_req"], s["host_deliveries_per_request"],
                  s["host_deliveries_rep"]))
        a("  busiest robot received {} requests (quietest {}); busiest leaf "
          "({}) received {} frames from the fabric".format(
              s["max_host_rx_req"], s["min_host_rx_req"],
              s["max_leaf_fabric_in_leaf"], s["max_leaf_fabric_in"]))
        if "unneeded_host_deliveries" in s:
            a("  unneeded host deliveries: {} ({} per request)".format(
                s["unneeded_host_deliveries"],
                s["unneeded_host_deliveries_per_request"]))
        if "gateway_replies_to_hosts" in s:
            a("  gateway replies to hosts: {} ({} per request, {} came "
              "over the fabric)".format(
                  s["gateway_replies_to_hosts"],
                  s["gateway_replies_per_request"],
                  s["gateway_replies_via_fabric"]))
        a("  frames reaching {} (other VNI): {}; underlay bytes (est.): {}"
          .format(",".join(self.other_leaves), s["isolation_leaf_frames_in"],
                  s["underlay_bytes_est"]))
        for leaf, v in sorted(s["per_leaf"].items()):
            a("    {}: out {}/{} in {}/{} (req/rep), gw-sourced out "
              "{}/{}".format(leaf, v["fabric_out_req"], v["fabric_out_rep"],
                             v["fabric_in_req"], v["fabric_in_rep"],
                             v["fabric_out_req_from_gw"],
                             v["fabric_out_rep_from_gw"]))

    # ------------------------------------------------------------------
    # Traffic
    # ------------------------------------------------------------------

    def _tool_args(self, host, mode, targets=(), rounds=1, rate=0.0):
        spec = self.robots[host]
        args = ["python3", TOOL, "--iface", "eth0", "--mac", spec["mac"],
                "--ip", spec["ip"], "--mode", mode,
                "--rounds", str(rounds), "--rate", str(rate)]
        if targets:
            args += ["--targets", ",".join(targets)]
        return args

    def _run_tool(self, tgen, host, mode, targets=()):
        "Run arp_flood_tool.py in a host and return the frames it sent."
        out = tgen.net[host].cmd_raises(
            " ".join(self._tool_args(host, mode, targets)))
        return json.loads(out.strip().splitlines()[-1])["sent"]

    def _run_tool_parallel(self, tgen, jobs, timeout):
        """Start one tool per (host, args) job at once; return frames sent."""
        procs = [tgen.net[host].popen(args, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE)
                 for host, args in jobs]
        sent = 0
        for proc in procs:
            out, err = proc.communicate(timeout=timeout)
            if isinstance(out, bytes):
                out, err = out.decode(), err.decode()
            assert proc.returncode == 0, "arp_flood_tool failed: {}".format(
                err)
            sent += json.loads(out.strip().splitlines()[-1])["sent"]
        return sent

    def measure(self, tgen, name, traffic, intended_per_request=None,
                gateway=False):
        """Snapshot counters, run traffic(), settle, snapshot, store, print.

        traffic() returns the number of ARP frames the tool sent (or None
        for scenarios the kernel drives).
        """
        before = self.snapshot(tgen)
        start = time.monotonic()
        sent = traffic()
        traffic_s = time.monotonic() - start
        time.sleep(self.settle_s)
        window = time.monotonic() - start
        after = self.snapshot(tgen)

        summary = self._summarise(self._delta(before, after), window,
                                  traffic_s, intended_per_request, gateway)
        summary["tool_sent"] = sent
        self.results["scenarios"][name] = summary
        self._print_summary(name, summary)
        self.save(tgen)

        if sent is not None:
            assert summary["originated_req"] >= sent, (
                "{}: tool sent {} requests but the leaves' host ports "
                "counted {}".format(name, sent, summary["originated_req"]))
        return summary

    # ------------------------------------------------------------------
    # Fabric facts
    # ------------------------------------------------------------------

    def fabric_facts(self, tgen):
        "Record what decides ARP flooding: flood lists and port flags."
        facts = {}
        for leaf, spec in self.leaves.items():
            vni = spec["l2vni"]
            dev = "vni{}".format(vni)
            node = tgen.net[leaf]
            router = tgen.gears[leaf]

            vni_json = router.vtysh_cmd("show evpn vni {} json".format(vni),
                                        isjson=True)
            fdb = node.cmd("bridge fdb show dev {}".format(dev))
            flood = [line.split()[2] for line in fdb.splitlines()
                     if line.startswith("00:00:00:00:00:00 dst ")]
            link = node.cmd("bridge -d link show dev {}".format(dev))

            def _flag(name, text=link):
                token = "{} ".format(name)
                if token not in text:
                    return None
                return text.split(token, 1)[1].split()[0]

            facts[leaf] = {
                "vni": vni,
                "num_remote_vteps": vni_json.get("numRemoteVteps"),
                "her_flood_dsts": sorted(flood),
                "neigh_suppress": _flag("neigh_suppress"),
                "learning": _flag("learning"),
            }
            self.announce(
                "{} vni{}: remote VTEPs {}, flood list {}, neigh_suppress "
                "{}, learning {}".format(
                    leaf, vni, facts[leaf]["num_remote_vteps"],
                    facts[leaf]["her_flood_dsts"],
                    facts[leaf]["neigh_suppress"], facts[leaf]["learning"]))

        host = next(iter(self.robots))
        sysctls = {}
        for key in ("mcast_solicit", "ucast_solicit", "app_solicit",
                    "retrans_time_ms", "base_reachable_time_ms"):
            sysctls[key] = tgen.net[host].cmd(
                "cat /proc/sys/net/ipv4/neigh/eth0/{}".format(key)).strip()
        facts["host_neigh_sysctls"] = {"host": host, "values": sysctls}
        self.announce("{} eth0 neighbor sysctls: {}".format(host, sysctls))

        self.results["fabric"] = facts
        for leaf in self.robot_leaves:
            assert facts[leaf]["num_remote_vteps"] is not None, (
                "{}: no numRemoteVteps in 'show evpn vni {}'".format(
                    leaf, self.robot_vni))
        return facts

    # ------------------------------------------------------------------
    # Scenarios
    # ------------------------------------------------------------------

    def idle(self, tgen):
        "Background ARP with no generated traffic."
        def traffic():
            time.sleep(max(0.0, self.idle_s - self.settle_s))
            return None
        return self.measure(tgen, "idle", traffic)

    def host_to_host(self, tgen):
        "Every robot asks for every other robot once."
        def traffic():
            sent = 0
            for host, spec in self.robots.items():
                targets = sorted(self.robot_ips - {spec["ip"]})
                sent += self._run_tool(tgen, host, "request", targets)
            return sent
        return self.measure(tgen, "host_to_host", traffic,
                            intended_per_request=1)

    def gateway_requests(self, tgen):
        "Every robot asks for its (anycast) gateway once."
        def traffic():
            return sum(self._run_tool(tgen, host, "request", [self.gateway])
                       for host in self.robots)
        return self.measure(tgen, "gateway", traffic, intended_per_request=0,
                            gateway=True)

    def gratuitous(self, tgen):
        "Every robot sends one gratuitous ARP, as after a move."
        def traffic():
            return sum(self._run_tool(tgen, host, "gratuitous")
                       for host in self.robots)
        return self.measure(tgen, "gratuitous", traffic)

    def unknown_target(self, tgen):
        "Every robot asks once for an address no one owns."
        def traffic():
            return sum(self._run_tool(tgen, host, "request",
                                      [self.unknown_ip])
                       for host in self.robots)
        return self.measure(tgen, "unknown_target", traffic,
                            intended_per_request=0)

    def kernel_unknown(self, tgen):
        "One failed kernel resolution: how many requests does it flood?"
        host = next(iter(self.robots))

        def traffic():
            tgen.net[host].cmd("ping -c 1 -W 5 {}".format(
                self.kernel_unknown_ip))
            return None

        s = self.measure(tgen, "kernel_unknown", traffic,
                         intended_per_request=0)
        s["host"] = host
        s["host_requests_sent"] = s["per_host"][host]["sent_req"]
        self.announce("  {} sent {} requests for {} before giving up".format(
            host, s["host_requests_sent"], self.kernel_unknown_ip))
        self.save(tgen)
        return s

    def rate_run(self, tgen):
        "All robots ARP for their peers at rate per second, together."
        rounds = max(1, int(round(self.rate * self.rate_s
                                  / (len(self.robots) - 1))))

        def traffic():
            jobs = []
            for host, spec in self.robots.items():
                targets = sorted(self.robot_ips - {spec["ip"]})
                jobs.append((host, self._tool_args(host, "request", targets,
                                                   rounds, self.rate)))
            return self._run_tool_parallel(tgen, jobs,
                                           timeout=self.rate_s * 3 + 30)

        s = self.measure(tgen, "rate", traffic, intended_per_request=1)
        s["rate_per_host_target"] = self.rate
        s["rounds"] = rounds
        self.announce("  while sending ({:.1f} s): {} frames/s into robot "
                      "leaves from the fabric, {} requests/s to robots, "
                      "busiest robot {} /s, busiest leaf {} /s".format(
                          s["traffic_s"], s["fabric_in_frames_per_traffic_s"],
                          s["host_rx_req_per_traffic_s"],
                          s["max_host_rx_req_per_traffic_s"],
                          s["max_leaf_fabric_in_per_traffic_s"]))
        self.save(tgen)
        return s

    def summary_table(self, tgen):
        "Print one comparison table across scenarios."
        n_leaves = len(self.robot_leaves)
        n_robots = len(self.robots)
        self.announce("fabric: {} robot leaves, {} robots".format(
            n_leaves, n_robots))
        rows = [
            ("scenario", "orig req", "copies/req", "host rx/req",
             "unneeded/req", "gw rep/req", "max robot rx", "other-VNI",
             "bytes est"),
        ]
        for name, s in self.results["scenarios"].items():
            rows.append((
                name,
                str(s["originated_req"]),
                str(s["copies_per_request"]),
                str(s["host_deliveries_per_request"]),
                str(s.get("unneeded_host_deliveries_per_request", "-")),
                str(s.get("gateway_replies_per_request", "-")),
                str(s["max_host_rx_req"]),
                str(s["isolation_leaf_frames_in"]),
                str(s["underlay_bytes_est"]),
            ))
        widths = [max(len(row[i]) for row in rows)
                  for i in range(len(rows[0]))]
        for row in rows:
            self.announce("  ".join(cell.ljust(w)
                                    for cell, w in zip(row, widths)))
        self.save(tgen)
