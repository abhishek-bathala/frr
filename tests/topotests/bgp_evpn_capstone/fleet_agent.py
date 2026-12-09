#!/usr/bin/env python3
# SPDX-License-Identifier: ISC

#
# fleet_agent.py
# Part of NetDEF Topology Tests
#
# Copyright (c) 2026 by the FRR Capstone Program
#

"""
fleet_agent.py: controller and robot programs for
test_evpn_capstone_fleet_mobility.py.

Both run inside topotest host namespaces and exit on their own, so the test
never has to signal a process inside a namespace. Each prints one JSON object
(its full log) to stdout when it exits. All times are time.time()
(CLOCK_REALTIME), which every namespace shares, so the test can line them up
with kernel monitor timestamps.

Messages
--------

Every message is one UDP datagram whose payload is compact JSON (UTF-8).

Controller -> robot, to UDP port 7000 (INSTR_PORT), from the controller's
port 7001:

  HOLD   {"type":"HOLD","robot":"host11","seq":42,"known_moves":2,
          "at":"leaf3","t_sent":1796225932.410963}
         "Stay where you are." Sent every --interval seconds to a robot whose
         position the controller knows. "at" is where the controller thinks the
         robot is; "known_moves" is how many moves it knows the robot finished.

  MOVE   {"type":"MOVE","robot":"host11","seq":43,"known_moves":2,"move_no":3,
          "from":"leaf3","to":"leaf4","attempt":1,"t_sent":1796225932.510963}
         "Go to leaf4's access point." Sent when the robot's next move is due,
         and only if the controller knows where the robot is. Resent every
         --interval seconds (attempt 2, 3, ...) until the robot acknowledges it.

  END    {"type":"END","robot":"host11","seq":9001,"t_sent":...}
         The run is over; the robot program exits. Not acknowledged.

Robot -> controller, to UDP port 7001 (REPLY_PORT):

  ACK      {"type":"ACK","robot":"host11","seq":43,"at":"leaf3",
            "t_rx":1796225932.512001}
           Sent for every HOLD and MOVE received, at once, before acting on it.

  POSITION {"type":"POSITION","robot":"host11","move_no":3,"at":"leaf4",
            "t_sent":...}
           "I finished move 3 and I am at leaf4." move_no 0 is the start
           position. Repeated every --interval seconds until an instruction
           arrives with known_moves >= move_no, i.e. until the robot knows the
           controller has the new position.

Controller rules
----------------

  * It sends nothing to a robot until that robot has reported its position.
  * From the moment it sends a MOVE until the robot's POSITION for that move
    arrives, it sends that robot no HOLDs (the robot is "in transit").
  * Robots never move on their own; a robot moves only when a MOVE arrives.
  * A MOVE is sent when the robot's slot in the schedule has come and the
    robot has been at its current leaf for --min-stay seconds since its
    POSITION report, so a robot that was unreachable doesn't make its
    overdue move the instant it is reachable again.

Robot move (make-before-break)
------------------------------

Each access link has a "radio": tc drop filters (pref 10) on the robot's side
of the link, ingress and egress. A move from leaf A to leaf B:

  1. radio on at B's link;
  2. the robot's IP and default route move to B's link, and its neighbor
     cache on that link is flushed;
  3. with --old-tx off, the robot stops transmitting on A's link here;
  4. one ping to the gateway out B's link (an ARP, then an ICMP echo), so B's
     leaf sees the robot;
  5. wait --overlap seconds, still receiving on A's link;
  6. radio off at A's link;
  7. POSITION(move_no, B).

Both leaves' access ports stay up and bridged throughout: A's leaf only learns
of the move through EVPN.

Robot move (break-before-make, --move-mode bbm)
-----------------------------------------------

The old leaf is told the robot left, as if its access point reported the
disassociation, and the robot reappears at the new leaf after a gap:

  1. radio off at A's link;
  2. DISASSOC to A's access-point program (below), which drops the robot
     from A's leaf, so zebra withdraws the robot's routes;
  3. wait until --gap seconds after step 1 (the robot is off the air);
  4. radio on at B's link;
  5. the robot's IP and default route move to B's link, and its neighbor
     cache on that link is flushed;
  6. one ping to the gateway out B's link;
  7. POSITION(move_no, B).

Access point (ap)
-----------------

One per robot leaf, in the leaf's namespace, for --move-mode bbm. It reads
datagrams on a UNIX socket in the test's log directory (one filesystem for
every namespace):

  DISASSOC {"type":"DISASSOC","robot":"host11","ip":"45.0.0.11",
            "mac":"00:00:00:00:00:11","port":"eth-host11","t_sent":...}
           From a robot that just turned its radio off at this leaf. The
           program deletes the robot's neighbor entry on the bridge and its
           MAC on the access port (ip neigh del, bridge fdb del ... master),
           the same two commands as the warehouse test's bbm mode.
  END      {"type":"END"} from the test: exit.
"""

import argparse
import gc
import json
import os
import select
import socket
import struct
import subprocess
import sys
import threading
import time

INSTR_PORT = 7000
REPLY_PORT = 7001
RADIO_PREF = 10
# The controller's main loop waits at most TICK for a reply before it
# checks what is due; gaps longer than STALL are recorded.
TICK = 0.002
STALL = 0.02
# Linux value; Python 3.10's socket module doesn't export IP_PKTINFO.
IP_PKTINFO = getattr(socket, "IP_PKTINFO", 8)
# struct in_pktinfo { int ipi_ifindex; struct in_addr ipi_spec_dst, ipi_addr; }
PKTINFO = struct.Struct("=i4s4s")
# Kernel receive timestamps (struct timespec), to tell time spent in the
# network from time a datagram waited in the socket for the program to run.
SO_TIMESTAMPNS = getattr(socket, "SO_TIMESTAMPNS", 35)
TIMESPEC = struct.Struct("=qq")
ANC_SIZE = socket.CMSG_SPACE(PKTINFO.size) + socket.CMSG_SPACE(TIMESPEC.size)


def kernel_rx_time(anc):
    "The SCM_TIMESTAMPNS time from recvmsg ancillary data, or None."
    for level, ctype, cdata in anc:
        if level == socket.SOL_SOCKET and ctype == SO_TIMESTAMPNS:
            sec, nsec = TIMESPEC.unpack_from(cdata)
            return sec + nsec / 1e9
    return None


def encode(msg):
    return json.dumps(msg, separators=(",", ":")).encode()


def decode(data):
    try:
        msg = json.loads(data.decode())
    except (ValueError, UnicodeDecodeError):
        return None
    return msg if isinstance(msg, dict) else None


# ---------------------------------------------------------------------------
# Robot
# ---------------------------------------------------------------------------


class Robot:
    "One robot: answers instructions and moves only when told to."

    def __init__(self, args):
        self.name = args.name
        self.ip = args.ip  # with prefix length
        self.mac = args.mac
        self.gw = args.gw
        self.controller = (args.controller, REPLY_PORT)
        self.interval = args.interval
        self.mode = args.move_mode
        self.overlap = args.overlap
        self.gap = args.gap
        self.old_tx = args.old_tx
        self.duration = args.duration
        self.ifaces = {}
        for item in args.link:
            leaf, iface = item.split("=", 1)
            self.ifaces[leaf] = iface
        # bbm: each leaf's access-point socket.
        self.ap = {}
        for item in args.ap or []:
            leaf, path = item.split("=", 1)
            self.ap[leaf] = path
        self.ap_sock = None
        if self.ap:
            self.ap_sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.leaf_of = {iface: leaf for leaf, iface in self.ifaces.items()}
        self.cur = args.home

        # Drop filters present, as (iface, "ingress"|"egress"). The test
        # leaves the radio on at the home link and off everywhere else.
        self.drops = set()
        for leaf, iface in self.ifaces.items():
            if leaf != self.cur:
                self.drops.add((iface, "ingress"))
                self.drops.add((iface, "egress"))

        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.setsockopt(socket.IPPROTO_IP, IP_PKTINFO, 1)
        self.sock.setsockopt(socket.SOL_SOCKET, SO_TIMESTAMPNS, 1)
        self.sock.bind(("0.0.0.0", INSTR_PORT))
        self.sock.settimeout(0.05)

        self.lock = threading.Lock()
        self.stop = threading.Event()
        # [seq, type, t_rx, via_leaf, move_no or None, t_ack_sent, k_rx]
        # t_rx: the program read it; k_rx: the kernel received it.
        self.received = []
        self.seen = set()
        self.duplicates = 0
        self.acks_sent = 0
        self.send_errors = 0
        self.cmd_errors = []
        self.moves = []
        self.moving = False
        self.done_moves = 0
        self.pos_pending = 0  # move_no being reported, or None
        self.positions_sent = {}
        self.end_t = None

    # -- helpers ----------------------------------------------------------

    def _sh(self, cmd):
        res = subprocess.run(cmd, shell=True, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT)
        if res.returncode != 0:
            self.cmd_errors.append(
                [time.time(), cmd, res.stdout.decode(errors="replace")])

    def _drop(self, iface, direction, on):
        key = (iface, direction)
        if on and key not in self.drops:
            self.drops.add(key)
            return ("tc filter add dev {} {} pref {} matchall action drop"
                    .format(iface, direction, RADIO_PREF))
        if not on and key in self.drops:
            self.drops.discard(key)
            return "tc filter del dev {} {} pref {}".format(
                iface, direction, RADIO_PREF)
        return None

    def _radio(self, iface, on):
        cmds = [self._drop(iface, d, not on) for d in ("ingress", "egress")]
        return " && ".join(c for c in cmds if c)

    def _send(self, msg):
        try:
            self.sock.sendto(encode(msg), self.controller)
            return True
        except OSError:
            self.send_errors += 1
            return False

    # -- moving ------------------------------------------------------------

    def _move(self, move_no, to):
        if self.mode == "bbm":
            self._move_bbm(move_no, to)
        else:
            self._move_mbb(move_no, to)

    def _move_bbm(self, move_no, to):
        "Break-before-make: leave A, the AP reports it, gap, then join B."
        old = self.cur
        old_if = self.ifaces[old]
        new_if = self.ifaces[to]
        rec = {"move_no": move_no, "from": old, "to": to,
               "t_start": time.time()}

        cmd = self._radio(old_if, False)
        if cmd:
            self._sh(cmd)
        rec["t_off"] = time.time()

        path = self.ap.get(old)
        if path:
            try:
                self.ap_sock.sendto(encode({
                    "type": "DISASSOC", "robot": self.name,
                    "ip": self.ip.split("/")[0], "mac": self.mac,
                    "port": "eth-{}".format(self.name),
                    "t_sent": time.time()}), path)
            except OSError as exc:
                self.cmd_errors.append([time.time(), "DISASSOC " + path,
                                        str(exc)])
        rec["t_disassoc"] = time.time()

        time.sleep(max(0.0, rec["t_off"] + self.gap - time.time()))

        cmd = self._radio(new_if, True)
        if cmd:
            self._sh(cmd)
        rec["t_on"] = time.time()

        self._sh(
            "ip addr replace {ip} dev {new} && "
            "ip route replace default via {gw} dev {new} && "
            "ip addr del {ip} dev {old}; "
            "ip neigh flush dev {new}".format(
                ip=self.ip, gw=self.gw, new=new_if, old=old_if))
        rec["t_ip"] = time.time()

        subprocess.Popen(["ping", "-c", "1", "-W", "1", self.gw],
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
        rec["t_arp"] = time.time()

        with self.lock:
            self.cur = to
            self.done_moves = move_no
            self.pos_pending = move_no
            self.moving = False
            self.moves.append(rec)

    def _move_mbb(self, move_no, to):
        old = self.cur
        old_if = self.ifaces[old]
        new_if = self.ifaces[to]
        rec = {"move_no": move_no, "from": old, "to": to,
               "t_start": time.time()}

        cmd = self._radio(new_if, True)
        if cmd:
            self._sh(cmd)
        rec["t_on"] = time.time()

        # Add on the new link before removing from the old one, so the
        # robot is never without its address or default route.
        self._sh(
            "ip addr replace {ip} dev {new} && "
            "ip route replace default via {gw} dev {new} && "
            "ip addr del {ip} dev {old}; "
            "ip neigh flush dev {new}".format(
                ip=self.ip, gw=self.gw, new=new_if, old=old_if))
        rec["t_ip"] = time.time()

        if self.old_tx == "off":
            cmd = self._drop(old_if, "egress", True)
            if cmd:
                self._sh(cmd)
            rec["t_old_tx_off"] = time.time()

        # One ping to the gateway: an ARP, then an echo, out the new link.
        subprocess.Popen(["ping", "-c", "1", "-W", "1", self.gw],
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
        rec["t_arp"] = time.time()

        time.sleep(max(0.0, rec["t_arp"] + self.overlap - time.time()))

        cmd = self._radio(old_if, False)
        if cmd:
            self._sh(cmd)
        rec["t_off"] = time.time()

        with self.lock:
            self.cur = to
            self.done_moves = move_no
            self.pos_pending = move_no
            self.moving = False
            self.moves.append(rec)

    # -- position reports ---------------------------------------------------

    def _reporter(self):
        while not self.stop.is_set():
            with self.lock:
                pending = self.pos_pending
                at = self.cur
            if pending is not None:
                self._send({"type": "POSITION", "robot": self.name,
                            "move_no": pending, "at": at,
                            "t_sent": time.time()})
                key = str(pending)
                self.positions_sent[key] = self.positions_sent.get(key, 0) + 1
            self.stop.wait(self.interval)

    # -- main loop -----------------------------------------------------------

    def run(self):
        reporter = threading.Thread(target=self._reporter, daemon=True)
        reporter.start()
        t_end = time.time() + self.duration
        while time.time() < t_end and not self.stop.is_set():
            try:
                data, anc, _, _ = self.sock.recvmsg(4096, ANC_SIZE)
            except socket.timeout:
                continue
            except OSError:
                continue
            t_rx = time.time()
            via = None
            for level, ctype, cdata in anc:
                if level == socket.IPPROTO_IP and ctype == IP_PKTINFO:
                    ifindex = PKTINFO.unpack_from(cdata)[0]
                    try:
                        via = self.leaf_of.get(socket.if_indextoname(ifindex))
                    except OSError:
                        via = None
            msg = decode(data)
            if msg is None or msg.get("robot") != self.name:
                continue
            mtype = msg.get("type")
            if mtype == "END":
                self.end_t = t_rx
                break
            if mtype not in ("HOLD", "MOVE"):
                continue
            seq = msg.get("seq")

            row = None
            with self.lock:
                at = self.cur
                if seq in self.seen:
                    self.duplicates += 1
                else:
                    self.seen.add(seq)
                    row = [seq, mtype, t_rx, via, msg.get("move_no")]
                    self.received.append(row)
                if (self.pos_pending is not None
                        and msg.get("known_moves", -1) >= self.pos_pending):
                    self.pos_pending = None

            if self._send({"type": "ACK", "robot": self.name, "seq": seq,
                           "at": at, "t_rx": t_rx}):
                self.acks_sent += 1
            if row is not None:
                row.append(time.time())
                row.append(kernel_rx_time(anc))

            if mtype == "MOVE":
                move_no = msg.get("move_no", 0)
                with self.lock:
                    start = (not self.moving
                             and move_no == self.done_moves + 1
                             and msg.get("to") in self.ifaces
                             and msg.get("to") != self.cur)
                    if start:
                        self.moving = True
                if start:
                    threading.Thread(target=self._move,
                                     args=(move_no, msg["to"]),
                                     daemon=True).start()

        self.stop.set()
        reporter.join(1)
        # Let a move in progress finish so its record is complete.
        deadline = time.time() + max(self.overlap, self.gap) + 2
        while self.moving and time.time() < deadline:
            time.sleep(0.05)

        json.dump({
            "robot": self.name,
            "received": self.received,
            "duplicates": self.duplicates,
            "acks_sent": self.acks_sent,
            "send_errors": self.send_errors,
            "positions_sent": self.positions_sent,
            "moves": self.moves,
            "final_leaf": self.cur,
            "end_t": self.end_t,
            "cmd_errors": self.cmd_errors,
        }, sys.stdout)
        sys.stdout.flush()


# ---------------------------------------------------------------------------
# Access point (bbm)
# ---------------------------------------------------------------------------


class AccessPoint:
    "Drops a robot from this leaf when the robot reports it left (DISASSOC)."

    def __init__(self, args):
        self.leaf = args.leaf
        self.bridge = args.bridge
        self.path = args.sock
        self.duration = args.duration
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.sock.bind(self.path)
        self.sock.settimeout(0.2)
        self.events = []

    @staticmethod
    def _run(argv):
        res = subprocess.run(argv, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT)
        return [res.returncode, res.stdout.decode(errors="replace").strip()]

    def run(self):
        t_end = time.time() + self.duration
        while time.time() < t_end:
            try:
                data = self.sock.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                continue
            t_rx = time.time()
            msg = decode(data)
            if msg is None:
                continue
            if msg.get("type") == "END":
                break
            if msg.get("type") != "DISASSOC":
                continue
            neigh = self._run(["ip", "neigh", "del", msg["ip"], "dev",
                               self.bridge])
            t_neigh = time.time()
            fdb = self._run(["bridge", "fdb", "del", msg["mac"], "dev",
                             msg["port"], "master"])
            self.events.append({
                "robot": msg.get("robot"), "t_sent": msg.get("t_sent"),
                "t_rx": t_rx, "t_neigh_del": t_neigh, "t_fdb_del": time.time(),
                "neigh": neigh, "fdb": fdb})
        try:
            os.unlink(self.path)
        except OSError:
            pass
        json.dump({"leaf": self.leaf, "events": self.events}, sys.stdout)
        sys.stdout.flush()


# ---------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------


class Controller:
    "Sends HOLD/MOVE instructions, only to robots whose position it knows."

    def __init__(self, args):
        self.interval = args.interval
        self.moves = args.moves
        self.move_interval = args.move_interval
        self.min_stay = args.min_stay
        self.baseline = args.baseline
        self.tail = args.tail
        self.strand = args.strand
        self.start_timeout = args.start_timeout
        self.leaves = args.leaves.split(",")
        self.robots = {}
        for i, item in enumerate(args.robot):
            name, addr = item.split("=", 1)
            self.robots[name] = {
                "index": i, "addr": addr, "state": "unknown", "pos": None,
                "moves_done": 0, "next_hold": 0.0, "next_retx": 0.0,
                "move_seq": [], "move_to": None, "attempt": 0,
                "t_informed": None,
            }

        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.setsockopt(socket.SOL_SOCKET, SO_TIMESTAMPNS, 1)
        self.sock.bind(("0.0.0.0", REPLY_PORT))
        self.sock.settimeout(0.05)

        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.seq = 0
        # [seq, robot, type, t_sent, move_no, to, attempt, t_due]; t_due is
        # when the instruction was scheduled, so t_sent - t_due is the
        # controller's own lag.
        self.sent = []
        self.stalls = []     # [t, gap]: main loop gaps over STALL seconds
        self.send_errors = 0
        self.kind = {}       # seq -> (robot, type, move_no)
        self.acks = {}       # seq -> [t_ack, at, t_rx_robot, k_rx]
        self.dup_acks = 0
        self.positions = []  # [robot, move_no, at, t_rx, t_robot_sent, used]
        self.t_all_known = None
        self.t_moves_start = None

    def _next_leaf(self, leaf):
        i = self.leaves.index(leaf)
        return self.leaves[(i + 1) % len(self.leaves)]

    def _send(self, name, msg, move_no=None, to=None, attempt=None,
              due=None):
        "Send one instruction; caller holds the lock."
        self.seq += 1
        msg["seq"] = self.seq
        msg["t_sent"] = time.time()
        self.sent.append([self.seq, name, msg["type"], msg["t_sent"],
                          move_no, to, attempt,
                          msg["t_sent"] if due is None else due])
        self.kind[self.seq] = (name, msg["type"], move_no)
        try:
            self.sock.sendto(encode(msg), (self.robots[name]["addr"],
                                           INSTR_PORT))
        except OSError:
            # Counted as missed: no ACK will come back.
            self.send_errors += 1
        return self.seq

    def _drain(self):
        "Read every datagram waiting in the socket (non-blocking)."
        while True:
            try:
                data, anc, _, _ = self.sock.recvmsg(
                    4096, socket.CMSG_SPACE(TIMESPEC.size))
            except (BlockingIOError, InterruptedError):
                return
            except OSError:
                return
            t_rx = time.time()
            k_rx = kernel_rx_time(anc)
            msg = decode(data)
            if msg is None:
                continue
            name = msg.get("robot")
            with self.lock:
                r = self.robots.get(name)
                if r is None:
                    continue
                if msg.get("type") == "ACK":
                    seq = msg.get("seq")
                    if seq in self.acks:
                        self.dup_acks += 1
                        continue
                    self.acks[seq] = [t_rx, msg.get("at"), msg.get("t_rx"),
                                      k_rx]
                    if r["state"] == "moving" and seq in r["move_seq"]:
                        r["state"] = "acked"
                elif msg.get("type") == "POSITION":
                    move_no = msg.get("move_no", -1)
                    used = False
                    if r["state"] == "unknown" and move_no == 0:
                        used = True
                    elif (r["state"] in ("moving", "acked")
                          and move_no == r["moves_done"] + 1):
                        r["moves_done"] = move_no
                        used = True
                    if used:
                        r["state"] = "known"
                        r["pos"] = msg.get("at")
                        r["next_hold"] = t_rx  # resume at once
                        r["t_informed"] = t_rx
                    self.positions.append([name, move_no, msg.get("at"), t_rx,
                                           msg.get("t_sent"), used])

    def _move_due(self, r, k):
        n = len(self.robots)
        return (self.t_moves_start + r["index"] * self.move_interval / n
                + k * self.move_interval)

    def _tick(self, now):
        "Send whatever is due; caller holds the lock."
        if self.t_all_known is None:
            if all(r["state"] != "unknown" for r in self.robots.values()) \
                    or now - self.t_start >= self.start_timeout:
                self.t_all_known = now
                self.t_moves_start = now + self.baseline

        for name, r in self.robots.items():
            if r["state"] == "known":
                if (self.t_moves_start is not None
                        and r["moves_done"] < self.moves
                        and now >= self._move_due(r, r["moves_done"])
                        and now >= r["t_informed"] + self.min_stay):
                    r["state"] = "moving"
                    r["move_to"] = self._next_leaf(r["pos"])
                    r["attempt"] = 0
                    r["move_seq"] = []
                    r["next_retx"] = now
                elif now >= r["next_hold"]:
                    self._send(name, {"type": "HOLD", "robot": name,
                                      "known_moves": r["moves_done"],
                                      "at": r["pos"]}, due=r["next_hold"])
                    r["next_hold"] += self.interval
                    if r["next_hold"] < now:
                        r["next_hold"] = now + self.interval
            if r["state"] == "moving" and now >= r["next_retx"]:
                r["attempt"] += 1
                move_no = r["moves_done"] + 1
                seq = self._send(
                    name,
                    {"type": "MOVE", "robot": name,
                     "known_moves": r["moves_done"], "move_no": move_no,
                     "from": r["pos"], "to": r["move_to"],
                     "attempt": r["attempt"]},
                    move_no=move_no, to=r["move_to"], attempt=r["attempt"],
                    due=r["next_retx"])
                r["move_seq"].append(seq)
                r["next_retx"] = now + self.interval

    def _finished(self, now):
        if self.t_moves_start is None:
            return False
        last = None
        for r in self.robots.values():
            if r["state"] == "unknown":
                continue
            if r["state"] != "known" or r["moves_done"] < self.moves:
                return False
            last = max(last or 0, r["t_informed"] or 0)
        return last is not None and now >= last + self.tail

    def run(self):
        """One thread: read every reply waiting, send what is due, wait up
        to TICK for the next reply. (Two threads, a receiver and a sender,
        competed for Python's global interpreter lock: with 40 robots
        replies waited a median 146 ms in the socket.)"""
        self.sock.setblocking(False)
        self.t_start = time.time()
        cap = None
        ended_by = "done"
        last = self.t_start
        while True:
            now = time.time()
            if now - last > STALL:
                self.stalls.append([last, round(now - last, 4)])
            last = now
            self._drain()
            now = time.time()
            with self.lock:
                self._tick(now)
                if cap is None and self.t_moves_start is not None:
                    cap = (self.t_moves_start
                           + (self.moves + 1) * self.move_interval
                           + self.tail + self.strand)
                if self._finished(now):
                    break
                if cap is not None and now >= cap:
                    ended_by = "cap"
                    break
                if cap is None and now - self.t_start > self.start_timeout + 5:
                    ended_by = "no_robots"
                    break
            select.select([self.sock], [], [], TICK)

        t_end = time.time()
        for _ in range(3):
            with self.lock:
                for name in self.robots:
                    self._send(name, {"type": "END", "robot": name})
            time.sleep(0.05)
        # Late ACKs.
        until = time.time() + 1.0
        while time.time() < until:
            self._drain()
            select.select([self.sock], [], [], 0.05)
        self.stop.set()

        json.dump({
            "settings": {
                "interval": self.interval, "moves": self.moves,
                "move_interval": self.move_interval,
                "min_stay": self.min_stay,
                "baseline": self.baseline, "tail": self.tail,
                "strand": self.strand, "leaves": self.leaves,
            },
            "robots": {n: {"addr": r["addr"], "index": r["index"],
                           "state": r["state"], "pos": r["pos"],
                           "moves_done": r["moves_done"]}
                       for n, r in self.robots.items()},
            "t_start": self.t_start,
            "t_all_known": self.t_all_known,
            "t_moves_start": self.t_moves_start,
            "t_end": t_end,
            "ended_by": ended_by,
            "sent": self.sent,
            "send_errors": self.send_errors,
            "stalls": self.stalls,
            "acks": {str(k): v for k, v in self.acks.items()},
            "dup_acks": self.dup_acks,
            "positions": self.positions,
        }, sys.stdout)
        sys.stdout.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    sub = parser.add_subparsers(dest="mode", required=True)

    rob = sub.add_parser("robot", help="robot program")
    rob.add_argument("--name", required=True)
    rob.add_argument("--ip", required=True, help="address/prefix")
    rob.add_argument("--gw", required=True)
    rob.add_argument("--controller", required=True)
    rob.add_argument("--home", required=True, help="leaf the robot starts on")
    rob.add_argument("--link", action="append", required=True,
                     help="leaf=iface, one per access link")
    rob.add_argument("--mac", required=True)
    rob.add_argument("--interval", type=float, default=0.1)
    rob.add_argument("--move-mode", choices=("mbb", "bbm"), default="mbb")
    rob.add_argument("--overlap", type=float, default=0.5,
                     help="mbb: seconds on both links")
    rob.add_argument("--gap", type=float, default=0.05,
                     help="bbm: seconds from radio off at the old leaf to "
                     "radio on at the new one")
    rob.add_argument("--ap", action="append",
                     help="bbm: leaf=socket path of that leaf's access point")
    rob.add_argument("--old-tx", choices=("on", "off"), default="on")
    rob.add_argument("--duration", type=float, required=True)

    ap = sub.add_parser("ap", help="access point program (bbm)")
    ap.add_argument("--leaf", required=True)
    ap.add_argument("--sock", required=True, help="UNIX socket path")
    ap.add_argument("--bridge", required=True)
    ap.add_argument("--duration", type=float, required=True)

    ctl = sub.add_parser("controller", help="controller program")
    ctl.add_argument("--robot", action="append", required=True,
                     help="name=address, one per robot")
    ctl.add_argument("--leaves", required=True,
                     help="comma-separated robot leaves, in move order")
    ctl.add_argument("--interval", type=float, default=0.1)
    ctl.add_argument("--moves", type=int, default=8)
    ctl.add_argument("--move-interval", type=float, default=10.0)
    ctl.add_argument("--min-stay", type=float, default=10.0,
                     help="seconds a robot stays after its POSITION report "
                     "before its next MOVE")
    ctl.add_argument("--baseline", type=float, default=10.0)
    ctl.add_argument("--tail", type=float, default=5.0)
    ctl.add_argument("--strand", type=float, default=30.0)
    ctl.add_argument("--start-timeout", type=float, default=20.0)

    args = parser.parse_args()
    # No reference cycles here; the cyclic collector's full passes over the
    # growing logs (100k rows at 100 robots) stall the program for 100+ ms.
    gc.disable()
    if args.mode == "robot":
        Robot(args).run()
    elif args.mode == "ap":
        AccessPoint(args).run()
    else:
        Controller(args).run()


if __name__ == "__main__":
    main()
