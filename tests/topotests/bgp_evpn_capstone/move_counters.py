#!/usr/bin/env python3
# SPDX-License-Identifier: ISC
"""Count what each robot move costs the fabric. No timing is measured.

Table changes come from the ip/bridge monitor logs the move-outage test saves
for each leaf. One change can appear as several notifications (the bridge and
VXLAN copies of a MAC entry, for example), so an entry is counted only when
its value changes:

  route    the robot's /32 added to or deleted from the tenant VRF table
  neigh    the robot's IP entry removed, or becoming local or remote
           (reachability-only state changes aren't counted)
  mac      the robot's MAC changing location (local port or remote VTEP), or
           its bridge entry being rewritten by someone else at the same
           location (with VXLAN learning on: the data plane, then EVPN)
  vtep_nh  a VTEP's next-hop neighbor added or removed on the L3VNI bridge
  nexthop  a kernel next-hop object added, changed or deleted

route, neigh and mac belong to one robot, so they are also reported per move
with a worst case. vtep_nh and nexthop are shared between robots, so they are
reported as a run total divided by the number of moves.

Re-analyze a saved run (the logs' timestamps are local to the frr-dev
container, which uses UTC):

  TZ=UTC python3 move_counters.py <run>/move_outage    (or <run>/move_counts
                                                       from the renamed copy)
"""

import calendar
import json
import os
import re
import sys
import time
from datetime import datetime

# From the project lead: the most routing table modifications a router can
# make per second, per router (each leaf or spine, not the whole fabric). It's stated for the routing table only (the "route" count).
# Neighbor, MAC and next-hop changes aren't usually measured in industry, but
# they're still real work for the router and worth reducing, so they're still
# counted and reported.
ROUTER_LIMIT = 25000
# The large example warehouse: 50,000 robots, each moving once every 12 s
# (about 4,170 moves/s across the fabric).
TARGET_MOVES_PER_S = 50000 / 12

LEAF_LOG = re.compile(r"^(leaf\d+)_ip\.log$")
PER_ROBOT = ("route", "neigh", "mac")
SHARED = ("vtep_nh", "nexthop")

IP_TS = re.compile(r"^\[(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+)\] (.*)$")
BRIDGE_TS = re.compile(r"^Timestamp: \w+ (\w+ +\d+ \d\d:\d\d:\d\d \d{4}) +(\d+) usec")
DST = re.compile(r" dst (\S+)")
VTEP_NEIGH = re.compile(r"^(\d+\.\d+\.\d+\.\d+) dev (\S+)")


def _ip_lines(path):
    "Yield (t, text) from an 'ip -ts monitor' log."
    if not os.path.exists(path):
        return
    with open(path) as log:
        for raw in log:
            m = IP_TS.match(raw.rstrip("\n"))
            if m:
                t = datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S.%f").timestamp()
                yield t, m.group(2)


def _fdb_lines(path):
    "Yield (t, text) from a 'bridge -timestamp monitor fdb' log."
    if not os.path.exists(path):
        return
    t = None
    with open(path) as log:
        for raw in log:
            line = raw.rstrip("\n")
            m = BRIDGE_TS.match(line)
            if m:
                stamp = time.strptime(" ".join(m.group(1).split()), "%b %d %H:%M:%S %Y")
                t = time.mktime(stamp) + int(m.group(2)) / 1e6
            elif t is not None and line.strip():
                yield t, line


def _ip_events(path, robots, l2br, l3br, l3table):
    "Return [(t, category, robot name or None)] from one leaf's ip monitor log."
    out = []
    neigh = {r["name"]: None for r in robots}
    vtep = {}
    route_marks = {r["addr"] + " ": r["name"] for r in robots}
    neigh_marks = {"{} dev {}".format(r["addr"], l2br): r["name"] for r in robots}
    table = " table {}".format(l3table)
    for t, line in _ip_lines(path):
        deleted = line.startswith("Deleted ")
        body = line[len("Deleted "):] if deleted else line
        name = next((n for mark, n in route_marks.items() if body.startswith(mark)), None)
        if name and table in body:
            out.append((t, "route", name))
            continue
        name = next((n for mark, n in neigh_marks.items() if body.startswith(mark)), None)
        if name:
            if deleted or "FAILED" in body:
                # zebra's removal shows up as FAILED, then Deleted: one change.
                if neigh[name]:
                    out.append((t, "neigh", name))
                    neigh[name] = None
            else:
                state = "remote" if "extern_learn" in body else "local"
                if state != neigh[name]:
                    out.append((t, "neigh", name))
                    neigh[name] = state
            continue
        m = VTEP_NEIGH.match(body)
        if m and m.group(2) == l3br and m.group(1).startswith("10.0.0."):
            present = "lladdr" in body and not deleted
            if present != vtep.get(m.group(1), False):
                out.append((t, "vtep_nh", None))
                vtep[m.group(1)] = present
    return out


def _fdb_events(path, robots):
    "Return [(t, 'mac', robot name)] from one leaf's bridge monitor log."
    out = []
    where = {}
    # Who wrote the bridge's entry: the local port, EVPN (extern_learn), or
    # the bridge itself from a frame that arrived over VXLAN (data plane).
    source = {}
    by_mac = {r["mac"]: r["name"] for r in robots}
    for t, line in _fdb_lines(path):
        if line.startswith("Deleted"):
            continue
        name = by_mac.get(line.split()[0])
        if not name:
            continue
        old = where.get(name)
        dst = DST.search(line)
        writer = None
        if "eth-robot" in line:
            new = "local"
            writer = "local"
        elif dst:
            new = "remote:" + dst.group(1)
        elif "master" in line:
            # The bridge's copy doesn't name the VTEP. Keep a known one.
            new = old if old and old.startswith("remote") else "remote"
            writer = "evpn" if "extern_learn" in line else "data plane"
        else:
            continue
        # The two copies of one remote entry are the same change.
        same = new == old or (old == "remote" and new.startswith("remote:"))
        # With VXLAN learning on, the old leaf's bridge first learns the
        # robot behind VXLAN from a frame, then EVPN overwrites that entry:
        # same location, but a second write.
        rewritten = (writer is not None and source.get(name) is not None
                     and writer != source[name])
        if not same or rewritten:
            out.append((t, "mac", name))
        where[name] = new
        if writer is not None:
            source[name] = writer
    return out


def _nexthop_events(path):
    "Return [(t, 'nexthop', None)] from one leaf's nexthop monitor log."
    return [(t, "nexthop", None) for t, line in _ip_lines(path)
            if line.startswith("id ") or line.startswith("Deleted id ")]


def _move_index(windows, t):
    "Return the index of the window holding t, or None."
    for i, (start, end) in enumerate(windows):
        if start <= t < end:
            return i
    return None


def leaves_in(logdir):
    "Return the leaves that have a monitor log in logdir, leaf1, leaf2, ... order."
    names = [m.group(1) for m in map(LEAF_LOG.match, os.listdir(logdir)) if m]
    return sorted(names, key=lambda name: int(name[len("leaf"):]))


def count_tables(logdir, robots, moves, t_end, l2br="br1000", l3br="br500", l3table=500):
    "Return each leaf's table changes during the moves."
    windows = {}
    for robot in robots:
        times = sorted(m["t_move"] for m in moves if m["robot"] == robot["name"])
        windows[robot["name"]] = list(zip(times, times[1:] + [t_end]))
    t_start = min(m["t_move"] for m in moves)
    n_moves = len(moves)

    result = {}
    for leaf in leaves_in(logdir):
        events = _ip_events(os.path.join(logdir, leaf + "_ip.log"), robots, l2br, l3br, l3table)
        events += _fdb_events(os.path.join(logdir, leaf + "_fdb.log"), robots)
        events += _nexthop_events(os.path.join(logdir, leaf + "_nh.log"))

        totals = dict.fromkeys(PER_ROBOT + SHARED, 0)
        per_move = {name: [dict.fromkeys(PER_ROBOT, 0) for _ in win]
                    for name, win in windows.items()}
        for t, category, name in events:
            if name is None:
                if t_start <= t < t_end:
                    totals[category] += 1
                continue
            i = _move_index(windows[name], t)
            if i is not None:
                totals[category] += 1
                per_move[name][i][category] += 1

        moves_flat = [c for counts in per_move.values() for c in counts]
        core = [sum(c.values()) for c in moves_flat]
        entry = {"totals": totals,
                 "per_move": {k: v / n_moves for k, v in totals.items()},
                 "worst_move": {k: max(c[k] for c in moves_flat) for k in PER_ROBOT}}
        entry["worst_move"]["route_neigh_mac"] = max(core)
        entry["per_move"]["route_neigh_mac"] = sum(totals[k] for k in PER_ROBOT) / n_moves
        entry["per_move"]["plus_vtep_nh"] = (
            entry["per_move"]["route_neigh_mac"] + entry["per_move"]["vtep_nh"])
        entry["per_move"]["all"] = (
            entry["per_move"]["plus_vtep_nh"] + entry["per_move"]["nexthop"])
        result[leaf] = entry
    return result


def snapshot_delta(start, end):
    "Return end - start for nested dicts of counters."
    out = {}
    for key, value in end.items():
        if isinstance(value, dict):
            out[key] = snapshot_delta(start.get(key, {}), value)
        else:
            out[key] = value - start.get(key, 0)
    return out


def limit_rows(tables):
    """Return rows for the busiest leaf: the routing table, which the limit is
    stated for, then the other tables, which aren't usually measured in
    industry but are still worth reducing."""
    rows = []
    for key, label, limited in (("route", "routing table (limited)", True),
                                ("route_neigh_mac", "route + neighbor + MAC", False),
                                ("all", "all tables counted", False)):
        leaf = max(tables, key=lambda l: tables[l]["per_move"][key])
        cost = tables[leaf]["per_move"][key]
        worst = tables[leaf]["worst_move"].get(key)
        rows.append({"counts": label, "limited": limited, "leaf": leaf, "per_move": cost,
                     "worst_move": worst,
                     "per_s_at_target": cost * TARGET_MOVES_PER_S,
                     "share_of_limit": cost * TARGET_MOVES_PER_S / ROUTER_LIMIT,
                     "moves_per_s_at_limit": ROUTER_LIMIT / cost if cost else None})
    return rows


def move_summary(moves):
    """Return, per robot and in total, counts of moves that:
    lost_traffic        lost any probe, in a window without a VM pause;
    vm_paused           had its window overlap a pause of the whole VM
                        (controller-initiated test only), so lost probes
                        there may be the pause's;
    lost_in_pause       lost any probe in a window with a VM pause (not in
                        lost_traffic);
    never_recovered     weren't recovered before the robot's next move;
    started_without_32  started with leaf5 not routing the robot's /32 to its
                        old leaf (the previous move's IP never came back);
    didnt_move          ended (at the EVPN snapshot) without the new leaf
                        holding the robot's MAC as local, or with another leaf
                        also holding it as local;
    duplicate           had any leaf flag the robot's MAC as a duplicate;
    extra_seq           raised the MAC's sequence number by more than 1 (the
                        MAC went back and forth during the move);
    command_lost        (controller-initiated test only) never got the move
                        command through, so the robot didn't move.
    Counts only. Recovery and the snapshot are judged within the robot's own
    window, so they depend on the gap between its moves."""
    keys = ("moves", "lost_traffic", "vm_paused", "lost_in_pause", "never_recovered",
            "started_without_32", "didnt_move", "duplicate", "extra_seq", "command_lost")
    out = {}
    last_seq = {}
    for m in sorted(moves, key=lambda m: (m["robot"], m["no"])):
        r = out.setdefault(m["robot"], dict.fromkeys(keys, 0))
        r["moves"] += 1
        paused = bool(m.get("vm_paused"))
        r["vm_paused"] += 1 if paused else 0
        r["lost_traffic"] += 1 if m.get("failed_probes") and not paused else 0
        r["lost_in_pause"] += 1 if m.get("failed_probes") and paused else 0
        r["never_recovered"] += 0 if m.get("recovered", True) else 1
        r["started_without_32"] += 0 if m.get("measures_evpn", True) else 1
        r["command_lost"] += 1 if (m.get("command") or {}).get("delivered") is False else 0
        evpn = m.get("evpn") or {}
        new = evpn.get(m["new"]) or {}
        others_local = any((v or {}).get("type") == "local"
                           for leaf, v in evpn.items() if leaf != m["new"])
        if evpn:
            r["didnt_move"] += 1 if new.get("type") != "local" or others_local else 0
            r["duplicate"] += 1 if any((v or {}).get("isDuplicate") for v in evpn.values()) else 0
        seq = new.get("localSequence")
        if isinstance(seq, int):
            prev = last_seq.get(m["robot"], seq - 1 if m["no"] == 1 else None)
            if prev is not None and seq - prev > 1:
                r["extra_seq"] += 1
            last_seq[m["robot"]] = seq
    total = {k: sum(r[k] for r in out.values()) for k in keys}
    return {"robots": out, "total": total}


def report(counters):
    "Return a text report of the counters."
    n_moves = counters["moves"]
    lines = ["Counts for {} moves ({} robot(s))".format(n_moves, counters["robots"]), "",
             "Table changes per move, by leaf"]
    lines.append("  leaf    route  neigh    mac  vtep_nh  nexthop   r+n+m    all  worst r+n+m")
    for leaf, t in counters["tables"].items():
        p = t["per_move"]
        lines.append("  {:6} {:6.2f} {:6.2f} {:6.2f} {:8.2f} {:8.2f} {:7.2f} {:6.2f} {:12d}".format(
            leaf, p["route"], p["neigh"], p["mac"], p["vtep_nh"], p["nexthop"],
            p["route_neigh_mac"], p["all"], t["worst_move"]["route_neigh_mac"]))

    lines += ["", "Busiest leaf at {:,.0f} fabric moves/s, against the {:,}/s per-router routing-table limit".format(
        TARGET_MOVES_PER_S, ROUTER_LIMIT),
        "(the limit is stated for the routing table; the other tables aren't usually",
        " measured in industry, but they're still router work worth reducing)"]
    for r in counters["limit"]:
        if r.get("limited", r["counts"].startswith("routes")):
            worst = r.get("worst_move")
            lines.append("  {:24} {:6} {:6.2f}/move  {:7,.0f}/s  {:4.0f}%  limit at {} moves/s{}".format(
                r["counts"], r["leaf"], r["per_move"], r["per_s_at_target"],
                r["share_of_limit"] * 100,
                "{:,.0f}".format(r["moves_per_s_at_limit"]) if r["moves_per_s_at_limit"] else "-",
                "; worst move {} ({:,.0f}/s, {:.0f}%)".format(
                    worst, worst * TARGET_MOVES_PER_S,
                    100 * worst * TARGET_MOVES_PER_S / ROUTER_LIMIT) if worst else ""))
        else:
            lines.append("  {:24} {:6} {:6.2f}/move  {:7,.0f}/s  (not in the stated limit)".format(
                r["counts"], r["leaf"], r["per_move"], r["per_s_at_target"]))

    summary = counters.get("moves_summary")
    if summary:
        t = summary["total"]
        lines += ["", "Moves (counts; judged before each robot's next move)",
                  "  total: {} moves, {} lost traffic, {} never recovered, {} started "
                  "without leaf5's /32,".format(t["moves"], t["lost_traffic"],
                                                t["never_recovered"], t["started_without_32"]),
                  "         {} didn't move, {} flagged duplicate, {} with extra sequence "
                  "bumps".format(t.get("didnt_move", 0), t.get("duplicate", 0),
                                 t.get("extra_seq", 0)),
                  "         {} move commands that never got through (controller-initiated "
                  "test only)".format(t.get("command_lost", 0)),
                  "         {} moves overlapped a VM pause; {} of them lost traffic (not "
                  "counted in lost traffic above)".format(t.get("vm_paused", 0),
                                                          t.get("lost_in_pause", 0)),
                  "  robot     moves  lost  never_rec  no_/32  didnt_move  dup  extra_seq"]
        for robot, r in sorted(summary["robots"].items(), key=lambda kv: int(kv[0][5:])):
            lines.append("  {:8} {:6} {:5} {:10} {:7} {:11} {:4} {:10}".format(
                robot, r["moves"], r["lost_traffic"], r["never_recovered"],
                r["started_without_32"], r.get("didnt_move", 0), r.get("duplicate", 0),
                r.get("extra_seq", 0)))

    during = counters.get("during_moves")
    if during:
        lines += ["", "BGP UPDATE messages per move (one message can carry several routes)",
                  "  router   sent   received"]
        for router, c in during["bgp"].items():
            lines.append("  {:7} {:6.2f} {:8.2f}".format(
                router, c["sent"] / n_moves, c["recv"] / n_moves))
        lines += ["", "ARP packets per move (depends on the test's re-ARP count)",
                  "  leaf    from robots  to robots  into fabric (VXLAN copies)"]
        for leaf, c in during["arp"].items():
            lines.append("  {:6} {:12.2f} {:10.2f} {:12.2f}".format(
                leaf, c["from_robots"] / n_moves, c["to_robots"] / n_moves,
                c["vxlan_out"] / n_moves))
        gateway = during.get("gateway_arp")
        if gateway:
            lines += ["", "Leaves' own ARP requests for a robot, whole run "
                      "(sent from the anycast gateway MAC into VXLAN)"]
            for leaf, by_robot in gateway["requests_sent"].items():
                lines.append("  {:6} {}".format(leaf, "  ".join(
                    "{}={}".format(r, n) for r, n in by_robot.items())))
            lines.append("  Robot ARP replies to the gateway MAC, at each leaf's "
                         "robot ports: {}".format(gateway["robot_replies_at_port"]))
            lines.append("  Those replies arriving at a leaf over VXLAN: {}".format(
                gateway["replies_over_vxlan"]))
    background = counters.get("background")
    if background:
        lines += ["", "Background with no moves, whole baseline (not per move): "
                  "{} BGP UPDATEs received, {} ARP packets from robots".format(
                      sum(c["recv"] for c in background["bgp"].values()),
                      sum(c["from_robots"] for c in background["arp"].values()))]
    return "\n".join(lines)


def main():
    logdir = sys.argv[1]
    with open(os.path.join(logdir, "results.json")) as f:
        data = json.load(f)
    moves = data["moves"]
    last = max(m["t_move"] for m in moves)
    tables = count_tables(logdir, data["robots"], moves, last + data["settings"]["gap_s"])
    counters = dict(data.get("counters") or {})
    counters.update({"moves": len(moves), "robots": len(data["robots"]), "tables": tables,
                     "limit": limit_rows(tables), "moves_summary": move_summary(moves)})
    print(report(counters))


if __name__ == "__main__":
    main()
