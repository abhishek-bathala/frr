#!/usr/bin/env python3
# SPDX-License-Identifier: ISC
#
# move_outage_traffic.py
# Part of NetDEF Topology Tests
#
# Copyright (c) 2026 by the FRR Capstone Program
#

"""
Traffic helper for test_evpn_capstone_move_outage.py.

Runs inside a topotest host namespace:

  echo    UDP echo responder (the robot).
  stream  Send a numbered UDP probe every --interval seconds and print one
          line per event (the controller):
              S <seq> <send_time>
              R <seq> <recv_time>
          Times are time.time() values, so they line up with the kernel
          monitor timestamps the test collects on the leaves.
  multistream  Like stream, but to every address in --targets from one
          process, the targets spread evenly over each interval:
              S <index> <seq> <send_time>
              R <index> <seq> <recv_time>   (kernel arrival time)
              D <drain_time>                (every reply that arrived before
                                             drain_time has been printed)
          (index: the target's position in --targets). Used by
          test_evpn_capstone_ctrlr_mv_init.py. With --icmp the probes are
          ICMP echo requests, answered by the target's kernel, so the
          target needs no echo process.
  heartbeat  Print "P <start> <length>" whenever a 10 ms sleep wakes
          --threshold seconds late (the VM paused or starved of CPU).
  arp     Send ARP requests "who has --target, tell --src-ip" out --iface
          (the robot announcing itself after a roam).
  agent   Roam on command (the robot). Reads one line per move from stdin:
              roam <old_if> <new_if> <ip/len> <gw> <arp_count> <arp_interval>
                   [<mode> <overlap> [<old_tx>]]
          and prints "T <t_off> <t_on> <t_arp>": when the switch started, when
          the robot could send and receive on the new link, and when the
          first ARP went out. mode is "bbm" (default: radio off on the old
          link, then on at the new one) or "mbb" (radio on at the new link
          first, off on the old link <overlap> seconds after the first ARP);
          in mbb the line has a fourth time, when the old link went off.
          old_tx (mbb only) is "on" (default: the robot can still send on
          the old link during the overlap, so it answers ARP there) or
          "off" (once its IP, route and first ARP are on the new link it
          sends nothing on the old link, but still receives there, like an
          active-backup bond that transmits only on the new link). The process is already running, so a move costs one
          ip and one tc call instead of a shell pipeline.
          If the two links are slaves of an active-backup bond (the robot's
          IP and ARP table on the bond), the move switches the bond's
          active link instead of moving the IP; old_tx has no effect then,
          since the bond only ever sends on its active link.
  cmd_agent  Like agent, but takes its moves from the controller over the
          network (UDP --port): "MV <id> roam ..." in, "ACK <id> T ..." back
          after the move. Used by test_evpn_capstone_ctrlr_mv_init.py.
  commander  The controller's side of cmd_agent: reads
          "<target> <id> <timeout> <attempts> roam ..." on stdin, sends the
          command, retries until ACKed or out of attempts, and prints
          "OK <id> <attempt> <t_first_send> <T times>" or
          "LOST <id> <attempts> <t_first_send>".
"""

import argparse
import os
import queue
import re
import select
import socket
import struct
import subprocess
import sys
import threading
import time


def run_heartbeat(args):
    """Sleep --interval at a time and print "P <start> <length>" (time.time()
    values) whenever a wake-up comes --threshold seconds or more late: the
    whole VM was paused by its host, or starved of CPU, for that long. It's a
    separate process, so a stall in the test process itself doesn't show."""
    while True:
        before = time.monotonic()
        time.sleep(args.interval)
        late = time.monotonic() - before - args.interval
        if late >= args.threshold:
            now = time.time()
            print("P {:.6f} {:.6f}".format(now - late, late), flush=True)


def run_echo(args):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", args.port))
    while True:
        data, peer = sock.recvfrom(2048)
        sock.sendto(data, peer)


def run_stream(args):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setblocking(False)
    out = sys.stdout
    seq = 0
    start = time.time()
    next_send = start
    end = start + args.duration if args.duration > 0 else float("inf")

    while True:
        now = time.time()
        if now >= next_send:
            if now >= end:
                break
            sock.sendto(struct.pack("!I", seq), (args.target, args.port))
            out.write("S {} {:.6f}\n".format(seq, now))
            seq += 1
            next_send += args.interval
            # Never try to catch up after a scheduling hiccup.
            if next_send < now:
                next_send = now + args.interval

        timeout = max(0.0, next_send - time.time())
        ready, _, _ = select.select([sock], [], [], timeout)
        while ready:
            try:
                data = sock.recv(2048)
            except BlockingIOError:
                break
            if len(data) >= 4:
                out.write(
                    "R {} {:.6f}\n".format(struct.unpack("!I", data[:4])[0], time.time())
                )
        out.flush()


# multistream: seconds between passes, the longest stall it catches up on
# (longer ones skip the missed probes), and its receive buffer (forced past
# net.core.rmem_max when the process may): enough for seconds of replies, so a
# stall delays reading them instead of dropping them.
MULTISTREAM_PASS = 0.001
MULTISTREAM_CATCH_UP = 0.1
MULTISTREAM_RCVBUF = 64 << 20
SO_TIMESTAMPNS = getattr(socket, "SO_TIMESTAMPNS", 35)
SO_RCVBUFFORCE = getattr(socket, "SO_RCVBUFFORCE", 33)
SO_ATTACH_FILTER = getattr(socket, "SO_ATTACH_FILTER", 26)
ICMP_ECHO_REPLY = 0
ICMP_ECHO_REQUEST = 8


def _icmp_checksum(data):
    "The Internet checksum of data."
    if len(data) % 2:
        data += b"\0"
    total = sum(struct.unpack("!{}H".format(len(data) // 2), data))
    total = (total >> 16) + (total & 0xFFFF)
    total += total >> 16
    return ~total & 0xFFFF


def _icmp_echo(ident, seq, payload):
    "An ICMP echo request."
    head = struct.pack("!BBHHH", ICMP_ECHO_REQUEST, 0, 0, ident, seq & 0xFFFF)
    return struct.pack("!BBHHH", ICMP_ECHO_REQUEST, 0, _icmp_checksum(head + payload),
                       ident, seq & 0xFFFF) + payload


def _attach_echo_reply_filter(sock, ident):
    """Let the raw ICMP socket receive only echo replies with this ICMP id,
    so several probe processes on one host don't each read all the replies.
    Classic BPF; on a raw IPv4 socket the packet starts at the IP header."""
    prog = [
        (0xB1, 0, 0, 0),                  # ldxb 4*([0]&0xf): X = IP header length
        (0x50, 0, 0, 0),                  # ldb [x+0]: ICMP type
        (0x15, 0, 3, ICMP_ECHO_REPLY),    # not an echo reply: drop
        (0x48, 0, 0, 4),                  # ldh [x+4]: ICMP id
        (0x15, 0, 1, ident),              # not ours: drop
        (0x06, 0, 0, 0xFFFF),             # accept
        (0x06, 0, 0, 0),                  # drop
    ]
    import ctypes
    code = b"".join(struct.pack("HBBI", *ins) for ins in prog)
    buf = ctypes.create_string_buffer(code, len(code))
    fprog = struct.pack("HL", len(prog), ctypes.addressof(buf))
    sock.setsockopt(socket.SOL_SOCKET, SO_ATTACH_FILTER, fprog)
    return buf


def run_multistream(args):
    """Probe every target in --targets from one process: each target gets a
    numbered probe every --interval seconds, the targets spread evenly over
    the interval. Prints "B <bytes>", the socket's receive buffer, then:
        R <index> <seq> <recv_time>   a reply, timestamped by the kernel on
                                      arrival, so a late read doesn't make it
                                      look late
        D <drain_time>                every reply that arrived before
                                      drain_time has been printed
        S <index> <seq> <send_time>   a probe sent
    index is the target's position in --targets. Output goes through a writer
    thread, so a slow reader never holds up probing. One process replaces one
    stream per target. With --icmp each probe is an ICMP echo request (id:
    this process, sequence: seq mod 65536, payload: index and seq) that the
    target's kernel answers."""
    targets = args.targets.split(",")
    count = len(targets)
    if args.icmp:
        sock = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP)
        ident = os.getpid() & 0xFFFF
        # Kept referenced: the kernel copies the filter, but only on attach.
        _filter = _attach_echo_reply_filter(sock, ident)
    else:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setblocking(False)
    sock.setsockopt(socket.SOL_SOCKET, SO_TIMESTAMPNS, 1)
    for opt in (SO_RCVBUFFORCE, socket.SO_RCVBUF):
        try:
            sock.setsockopt(socket.SOL_SOCKET, opt, MULTISTREAM_RCVBUF)
            break
        except OSError:
            continue
    ancsize = socket.CMSG_SPACE(16)
    # The receive buffer the kernel actually gave (it doubles the request).
    print("B {}".format(sock.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)), flush=True)

    chunks = queue.SimpleQueue()

    def writer():
        fd = sys.stdout.fileno()
        while True:
            chunk = chunks.get()
            if chunk is None:
                return
            data = chunk.encode()
            while data:
                data = data[os.write(fd, data):]

    write_thread = threading.Thread(target=writer, daemon=True)
    write_thread.start()

    seqs = [0] * count
    slot = args.interval / count
    index = 0
    start = time.time()
    next_send = start
    end = start + args.duration if args.duration > 0 else float("inf")

    while True:
        pass_start = time.time()
        if pass_start >= end:
            break
        lines = []
        # Read every reply waiting in the socket.
        drain = time.time()
        while True:
            try:
                data, anc, _, _ = sock.recvmsg(128, ancsize)
            except BlockingIOError:
                break
            arrived = None
            for level, kind, cdata in anc:
                if level == socket.SOL_SOCKET and kind == SO_TIMESTAMPNS and len(cdata) >= 16:
                    sec, nsec = struct.unpack("qq", cdata[:16])
                    arrived = sec + nsec / 1e9
            if args.icmp:
                # IP header, then the 8-byte ICMP header, then our payload.
                start_icmp = (data[0] & 0x0F) * 4 if data else 0
                if (len(data) < start_icmp + 14 or data[start_icmp] != ICMP_ECHO_REPLY
                        or struct.unpack("!H", data[start_icmp + 4:start_icmp + 6])[0] != ident):
                    continue
                data = data[start_icmp + 8:]
            if len(data) >= 6:
                got, seq = struct.unpack("!HI", data[:6])
                if got < count:
                    lines.append("R {} {} {:.6f}\n".format(
                        got, seq, arrived if arrived is not None else time.time()))
        lines.append("D {:.6f}\n".format(drain))
        # Send every probe that's due, in one pass about every millisecond
        # (a pass per probe or per reply spent the CPU on system calls).
        # After a stall that's a burst, so each target keeps its rate; after a
        # stall longer than MULTISTREAM_CATCH_UP the missed slots are skipped
        # rather than sent at once.
        now = time.time()
        if next_send < now - MULTISTREAM_CATCH_UP:
            next_send = now
        while now >= next_send:
            try:
                payload = struct.pack("!HI", index, seqs[index])
                if args.icmp:
                    sock.sendto(_icmp_echo(ident, seqs[index], payload), (targets[index], 0))
                else:
                    sock.sendto(payload, (targets[index], args.port))
            except OSError:
                pass
            lines.append("S {} {} {:.6f}\n".format(index, seqs[index], time.time()))
            seqs[index] += 1
            index = (index + 1) % count
            next_send += slot
        chunks.put("".join(lines))
        # Replies carry their own arrival time, so there's no need to wake
        # for them: sleep until the next send, at least one pass.
        time.sleep(max(0.0, max(pass_start + MULTISTREAM_PASS, next_send) - time.time()))
    chunks.put(None)
    write_thread.join()


def _mac_bytes(mac):
    return bytes(int(part, 16) for part in mac.split(":"))


def _arp_socket(iface, src_ip, target):
    "Return (socket, frame) for an ARP request out iface."
    sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW)
    sock.bind((iface, 0))
    src_mac = sock.getsockname()[4][:6]
    frame = (
        b"\xff" * 6
        + src_mac
        + struct.pack("!H", 0x0806)
        # Ethernet/IPv4, 6-byte MAC, 4-byte IP, ARP request.
        + struct.pack("!HHBBH", 1, 0x0800, 6, 4, 1)
        + src_mac
        + socket.inet_aton(src_ip)
        + b"\x00" * 6
        + socket.inet_aton(target)
    )
    return sock, frame


def run_arp(args):
    sock, frame = _arp_socket(args.iface, args.src_ip, args.target)
    for i in range(args.count):
        sock.send(frame)
        print("A {} {:.6f}".format(i, time.time()), flush=True)
        if i + 1 < args.count:
            time.sleep(args.interval)


def _batch(tool, commands):
    subprocess.run([tool, "-batch", "-"], input="\n".join(commands) + "\n",
                   text=True, check=True)


def _bond_master(ifname):
    "Return the bond that ifname is enslaved to, or None."
    out = subprocess.run(["ip", "-o", "-d", "link", "show", "dev", ifname],
                         capture_output=True, text=True, check=True).stdout
    m = re.search(r" master (\S+)", out)
    return m.group(1) if m and " bond_slave " in out else None


def _roam_bonded(bond, old_if, new_if, addr, gw, count, interval, mode, overlap,
                 pref, report):
    """Roam a robot whose two links are slaves of an active-backup bond (one
    IP, one ARP table, on the bond). The radio is still the tc drop filters
    on each link; the move switches which link the bond transmits on. The
    bond receives on both links while both radios are on (all_slaves_active),
    so in make-before-break the robot keeps hearing the old access point
    during the overlap but sends only on the new one."""
    radio_off_old = [
        "filter add dev {} ingress pref {} matchall action drop".format(old_if, pref),
        "filter add dev {} egress pref {} matchall action drop".format(old_if, pref),
    ]
    radio_on_new = [
        "filter del dev {} ingress pref {}".format(new_if, pref),
        "filter del dev {} egress pref {}".format(new_if, pref),
    ]
    switch = ["link set {} type bond active_slave {}".format(bond, new_if)]
    sock, frame = _arp_socket(bond, addr, gw)
    t_off = time.time()
    if mode == "mbb":
        _batch("tc", radio_on_new)
        _batch("ip", switch)
        t_on = time.time()
        sock.send(frame)
        t_arp = time.time()
        time.sleep(max(0.0, overlap - (time.time() - t_arp)))
        _batch("tc", radio_off_old)
        t_old_off = time.time()
        report("T {:.6f} {:.6f} {:.6f} {:.6f}".format(t_off, t_on, t_arp, t_old_off))
    else:
        _batch("tc", radio_off_old + radio_on_new)
        _batch("ip", switch)
        t_on = time.time()
        sock.send(frame)
        t_arp = time.time()
        report("T {:.6f} {:.6f} {:.6f}".format(t_off, t_on, t_arp))
    return sock, frame


def _roam_once(parts, pref, report):
    """Carry out one "roam ..." command (split into parts). report() is
    called with the "T ..." line at the moment the old agent printed it, before
    the old link's address is flushed and the re-ARPs start. If the links are
    slaves of a bond, the move is done on the bond instead (_roam_bonded)."""
    old_if, new_if, prefix, gw = parts[1:5]
    count, interval = int(parts[5]), float(parts[6])
    mode, overlap = (parts[7], float(parts[8])) if len(parts) >= 9 else ("bbm", 0.0)
    old_tx = parts[9] if len(parts) == 10 else "on"
    addr = prefix.split("/")[0]
    bond = _bond_master(new_if)
    if bond:
        sock, frame = _roam_bonded(bond, old_if, new_if, addr, gw, count, interval, mode,
                                   overlap, pref, report)
        _start_rearp(sock, frame, count, interval)
        return
    sock, frame = _arp_socket(new_if, addr, gw)
    radio_off_old = [
        "filter add dev {} ingress pref {} matchall action drop".format(old_if, pref),
        "filter add dev {} egress pref {} matchall action drop".format(old_if, pref),
    ]
    radio_on_new = [
        "filter del dev {} ingress pref {}".format(new_if, pref),
        "filter del dev {} egress pref {}".format(new_if, pref),
    ]
    move_ip = ["addr replace {} dev {}".format(prefix, new_if),
               "route replace default via {} dev {}".format(gw, new_if)]

    if mode == "mbb":
        # Radio on at the new link and move the IP there while the old
        # link still works (replies already leave by the new link), then
        # drop the old link after the overlap. With old_tx "off" the old
        # link only receives during the overlap: its egress is dropped
        # right after the IP, default route and first ARP have moved to
        # the new link (dropping it earlier would also drop the robot's
        # replies, which follow the default route out the old link until
        # it moves), and only its ingress is added at the end.
        # Its address goes at the same moment: while the old link still has
        # it, the robot has a connected route for its subnet on both links
        # and keeps sending to hosts on that subnet (a controller sharing
        # the robots' subnet) out the old link, where egress is dropped.
        # The robot still receives on the old link, since Linux accepts
        # packets for a local address on any interface.
        quiet_old = old_tx == "off"
        t_off = time.time()
        _batch("tc", radio_on_new)
        _batch("ip", move_ip)
        t_on = time.time()
        sock.send(frame)
        t_arp = time.time()
        if quiet_old:
            _batch("tc", radio_off_old[1:])
            _batch("ip", ["addr flush dev {}".format(old_if)])
        time.sleep(max(0.0, overlap - (time.time() - t_arp)))
        _batch("tc", radio_off_old[:1] if quiet_old else radio_off_old)
        t_old_off = time.time()
        report("T {:.6f} {:.6f} {:.6f} {:.6f}".format(t_off, t_on, t_arp, t_old_off))
    else:
        # Radio off on the old link and on at the new one, then send
        # replies out the new link. The robot is reachable again once both
        # are done.
        t_off = time.time()
        _batch("tc", radio_off_old + radio_on_new)
        _batch("ip", move_ip)
        t_on = time.time()
        sock.send(frame)
        t_arp = time.time()
        report("T {:.6f} {:.6f} {:.6f}".format(t_off, t_on, t_arp))
    _batch("ip", ["addr flush dev {}".format(old_if)])
    _start_rearp(sock, frame, count, interval)


def _start_rearp(sock, frame, count, interval):
    "Send the robot's extra ARPs (if any) in the background, then close."

    def rearp(sock=sock, frame=frame, count=count, interval=interval):
        for _ in range(count):
            time.sleep(interval)
            sock.send(frame)
        sock.close()

    threading.Thread(target=rearp, daemon=True).start()


def _valid_roam(parts):
    return len(parts) in (7, 9, 10) and parts[0] == "roam"


def run_agent(args):
    pref = args.radio_pref
    # Warm up ip and tc so the first move is not slowed by cold caches.
    _batch("ip", ["link show lo"])
    _batch("tc", ["qdisc show dev lo"])
    for line in sys.stdin:
        parts = line.split()
        if not _valid_roam(parts):
            continue
        _roam_once(parts, pref, lambda t: print(t, flush=True))


def run_cmd_agent(args):
    """Roam when the controller says so, over the network. Listens on UDP
    --port for "MV <id> roam ..." and, after carrying out the move, answers
    the sender with "ACK <id> T ...". A repeated id (the controller retrying
    because an ACK was lost) gets the same ACK again without moving again."""
    pref = args.radio_pref
    _batch("ip", ["link show lo"])
    _batch("tc", ["qdisc show dev lo"])
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", args.port))
    last_id, last_ack = None, None
    while True:
        data, peer = sock.recvfrom(4096)
        msg = data.decode(errors="replace").split()
        if len(msg) < 3 or msg[0] != "MV":
            continue
        mid, parts = msg[1], msg[2:]
        if mid == last_id:
            sock.sendto(last_ack, peer)
            print("DUP {} {:.6f}".format(mid, time.time()), flush=True)
            continue
        if not _valid_roam(parts):
            continue
        print("CMD {} {:.6f}".format(mid, time.time()), flush=True)
        times = []
        _roam_once(parts, pref, times.append)
        last_id, last_ack = mid, "ACK {} {}".format(mid, times[0]).encode()
        sock.sendto(last_ack, peer)
        print("MOVED {} {}".format(mid, times[0]), flush=True)


def run_commander(args):
    """Send move commands from the controller (one commander per robot).
    Reads lines "<target> <id> <timeout> <attempts> roam ..." from stdin,
    sends "MV <id> roam ..." to <target>:--port, and waits up to <timeout>
    seconds for "ACK <id> ...", retrying up to <attempts> times in all. Prints
    "OK <id> <attempt> <t_first_send> <T times...>" or
    "LOST <id> <attempts> <t_first_send>"."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    for line in sys.stdin:
        f = line.split()
        if len(f) < 5:
            continue
        target, mid, timeout, attempts = f[0], f[1], float(f[2]), int(f[3])
        msg = ("MV {} {}".format(mid, " ".join(f[4:]))).encode()
        t_first = time.time()
        result = None
        for attempt in range(1, attempts + 1):
            try:
                sock.sendto(msg, (target, args.port))
            except OSError:
                pass
            deadline = time.time() + timeout
            while result is None:
                left = deadline - time.time()
                if left <= 0:
                    break
                ready, _, _ = select.select([sock], [], [], left)
                if not ready:
                    break
                try:
                    data = sock.recv(4096).decode(errors="replace").split()
                except OSError:
                    continue
                if len(data) >= 3 and data[0] == "ACK" and data[1] == mid:
                    result = "OK {} {} {:.6f} {}".format(mid, attempt, t_first,
                                                         " ".join(data[3:]))
            if result:
                break
        print(result or "LOST {} {} {:.6f}".format(mid, attempts, t_first), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)

    p = sub.add_parser("cmd_agent")
    p.add_argument("--radio-pref", type=int, required=True)
    p.add_argument("--port", type=int, required=True)

    p = sub.add_parser("commander")
    p.add_argument("--port", type=int, required=True)

    p = sub.add_parser("echo")
    p.add_argument("--port", type=int, required=True)

    p = sub.add_parser("stream")
    p.add_argument("--target", required=True)
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--interval", type=float, default=0.01)
    p.add_argument("--duration", type=float, default=0)

    p = sub.add_parser("multistream")
    p.add_argument("--targets", required=True, help="comma-separated addresses")
    p.add_argument("--port", type=int, default=0, help="UDP port (not used with --icmp)")
    p.add_argument("--interval", type=float, default=0.01)
    p.add_argument("--duration", type=float, default=0)
    p.add_argument("--icmp", action="store_true",
                   help="probe with ICMP echo requests (needs CAP_NET_RAW)")

    p = sub.add_parser("heartbeat")
    p.add_argument("--interval", type=float, default=0.01)
    p.add_argument("--threshold", type=float, default=0.1)

    p = sub.add_parser("arp")
    p.add_argument("--iface", required=True)
    p.add_argument("--src-ip", required=True)
    p.add_argument("--target", required=True)
    p.add_argument("--count", type=int, default=1)
    p.add_argument("--interval", type=float, default=0.1)

    p = sub.add_parser("agent")
    p.add_argument("--radio-pref", type=int, default=10)

    args = parser.parse_args()
    {"echo": run_echo, "heartbeat": run_heartbeat, "stream": run_stream,
     "multistream": run_multistream, "arp": run_arp,
     "agent": run_agent, "cmd_agent": run_cmd_agent,
     "commander": run_commander}[args.mode](args)


if __name__ == "__main__":
    main()
