# Other Teams' Branches: Make-Before-Break

This is the make-before-break part of
[teammate_repos_review.md](teammate_repos_review.md). The full review has the
branch tips, the method and the other findings. Here the other teams' MBB
results are set against our own MBB results in
[mobility_reproduction_findings.md](mobility_reproduction_findings.md)
([stress test](mobility_reproduction_findings.md#make-before-break-stress_mbb),
[move-outage test, 0.5 s overlap](mobility_reproduction_findings.md#make-before-break-in-the-move-outage-test-05-s-overlap),
[10 moves, DAD off](mobility_reproduction_findings.md#make-before-break-10-moves-with-duplicate-detection-off)).

Two other teams have MBB data: lostone (six robots, Linux bond) and guna (one
robot, second veth). Their harnesses differ from ours, so their results back
up ours rather than add to our run counts.

## Summary

1. **lostone's bond-based MBB never flip-flopped.** In 96 moves per run, in
   both runs, the old leaf never took the robot's MAC back during the 0.5 s
   overlap. Sequence numbers rose by exactly 1 per move. In our move-outage
   MBB, every leaf1 → leaf2 move flip-flopped (+3 per move). The likely
   difference is that lostone's robot only transmits on the new link. That's
   an inference, but it bears directly on our step 32 idea of stopping the
   robot answering on its old link.
2. **guna's MBB, where the robot keeps transmitting on the old link, shows
   the same +3 pattern as ours.** The sequence reached 3 in 8 of its 10 runs
   with a 250 or 500 ms overlap. Its loss was also worst at the longest
   overlap.
3. **IP learning in MBB depends on what reaches the new leaf first.** In
   lostone's runs the IP was missed only on moves where the new leaf still
   held zebra's `NOARP` entry when the robot ARPed (6 of 96). The other 90
   learned it, because an earlier frame had started the MAC move ~285 ms
   before the ARP, giving the withdraw time to clear the entry.
4. **The zebra patch made no difference in MBB:** 6 of 96 missed with it and
   6 of 96 without it, the same six moves, failing a different way.
5. **New timing figure:** in MBB, the new leaf's entry for the robot was
   cleared ~215 ms (176–241 ms) after the new leaf learned the MAC. That's
   the whole new leaf → old leaf → new leaf round trip.
6. **Neither team measured the per-move outage under MBB.** lostone had no
   controller traffic. guna had 10 Hz probes with a 1 s timeout and only
   counts lost probes.

## How the three MBB models differ

| | Ours: move-outage test (`MOVE_OUTAGE_MODE=mbb`) | lostone: `multiple_robot_movement - MBB/` | guna: `test_phase1_mbb.py` |
|---|---|---|---|
| Robots | 1 (`MOVE_OUTAGE_ROBOTS` not run yet) | 6, two each on leaf1–3, moved in batches | 1 (host11) |
| Leaves | leaf1 ↔ leaf2 | leaf1–3 round trip, leaf4 observes | leaf1 → leaf2 |
| How the robot is on both links | two interfaces, "radio" on/off, both access ports stay up | one active-backup bond (`all_slaves_active 1`, `num_grat_arp 0`) with two slave cables | original `eth0` plus a second veth with the same MAC and no IP |
| Where the IP is during the overlap | moved to the new link when it joins | on the bond (one netdev), sent out the new slave | stays on the old `eth0`; moved after the old link is detached |
| Which link the robot transmits on during the overlap | new (but it answers ARP on the old one too, which causes our flip-flop) | new only (active slave) | old (IP traffic), plus one raw gratuitous ARP out the new link |
| Trigger at the new leaf | one ARP when joining; 30 re-ARPs only after the overlap | one Scapy ARP for the gateway | one raw gratuitous ARP |
| Overlap | 0.5 s (measured 509–565 ms) | ≥ 0.5 s after the ARP, plus a 200 ms carrier wait (measured, `mbb_checks.csv`) | 100 / 250 / 500 ms requested (~113 / 263 / 517 ms measured) |
| How the old link ends | radio off; the access port stays up | old cable taken down and removed from the bridge | old veth detached |
| DAD | off in the 10-move run (`MOVE_OUTAGE_DAD=off`) | on, FRR defaults (5 moves in 180 s) | on, defaults |
| Controller traffic | 10 ms probes, 100 ms instruction budget | none | 10 Hz ICMP, 1 s timeout |
| State recorded | kernel netlink monitors, per-move timelines | kernel neighbor and FDB monitors, BGP and ARP captures, leaf4 polling | sequential CLI snapshots, captures |

## lostone: bond-based MBB

Details: [review §2](teammate_repos_review.md#2-lostones-multi-robot-bbm-and-mbb-tests)
and [§1, what lostone's runs show](teammate_repos_review.md#what-lostones-runs-show).
Two runs, both 6 robots and 96 moves: 11-17 with stock zebra and 11-18 with
the zebra patch. The patch is identified from the kernel logs. The 11-18 run
has no `NOARP proto zebra` entries.

### No flip-flop

From the kernel FDB logs (`leafN-fdb.jsonl`), checked per move from the new
leaf learning the MAC until the old cable was removed:

| | 11-17 | 11-18 |
|---|---|---|
| Moves where the old leaf relearned the robot's MAC on its own port during the overlap | **0 / 96** | **0 / 96** |
| host11's sequence numbers after 16 moves | 1, 2, …, 16 (+1 per move) | 1, 2, …, 16 (+1 per move) |

The sequence numbers are from their `analysis/summary.json`. Each value
appears twice there, from two advertisements per move.

Compare our 10-move MBB run: every leaf1 → leaf2 move flip-flopped. The old
leaf relearned the MAC on its port 372–465 ms into the move, after the
robot answered, on its old link, an ARP that the new leaf had flooded. That
cost +3 sequence numbers and a 104–173 ms outage per flip. In lostone's model
the robot's only transmitting interface during the overlap is the new
slave, so a reply can't leave on the old cable. That would explain the
difference, but it's inferred from the bond mode, not checked with an
old-port capture (only ARP was captured, and only on the new leaf's ports
during the move).

### Duplicate flags anyway

Both MBB runs reported 162 duplicate flags at the checkpoints. Their 6 BBM
runs reported 0 in five and 7 in one, with the same DAD defaults (5 moves in
180 s) and the same 16 moves per robot. Moving 16 times in about 50 s is more
than 5 moves in 180 s, so the flags could come from move count alone. But the
BBM runs, with the same count, mostly had none. The sequence numbers rule out
extra MAC moves from flip-flops. Why MBB trips DAD here and BBM doesn't isn't
established.

### IP learning

| | 11-17, stock zebra | 11-18, patched zebra |
|---|---|---|
| New leaf held zebra's `NOARP` entry when the robot ARPed | 6 | 0 |
| IP never learned during the move | 6 (the same 6) | 6 |
| Which moves | batch 1, each robot's first move | batch 1, each robot's first move |
| IP learned on the other 90, after the ARP | 7–34 ms (median 15) | 2–42 ms (median 12) |

**Why only batch 1:** from batch 3 on (84 of 96 moves), the new leaf learned
the robot's MAC ~285 ms (median) *before* the deliberate ARP, from a frame
that isn't an ARP and wasn't identified. That started the old leaf's withdraw
early. The new leaf's entry was gone 176–241 ms (median 215 ms) after it
learned the MAC, before the ARP arrived. In batches 1–2 the MAC was learned
at the ARP itself. Batch 1 had an entry in place and missed every time.
Batch 2 had none, because batch 1's misses had cleared it.

This is the same race as in our stress test's MBB run, where 24 of 28 moves
with an entry missed. lostone's harness mostly avoids it by accident. Until
the early frame is identified, its 90/96 shouldn't be read as MBB learning
the IP reliably.

**With the patch** the batch-1 moves still failed. The new leaf held its own
`STALE` entry from the robot's flooded gateway ARPs. The robot's ARP raised
no event, and the old leaf's withdraw deleted the entry (zebra's
`zebra_evpn_neigh_uninstall()`, `zebra/zebra_evpn_neigh.c:801`; the kernel
deletes by address, Linux v6.8 `net/core/neighbour.c:1941-1952`). See
[review §1](teammate_repos_review.md#1-the-zebra-patch-yifan-zv1-lostone).

## guna: dual veth, overlap sweep

Details: [review §3, `phase1-bbm-vs-mbb/`](teammate_repos_review.md#phase1-bbm-vs-mbb),
from guna's `doc/capstone/experiment-results/phase1-bbm-vs-mbb/`
(`README.md`, `PHASE1_DEEP_DIVE.md`, `comparison.csv`). Five trials per
setting, run in a fixed order. State comes from sequential CLI snapshots, so
short transients can be missed.

| Setting | Lost probes per run (10 Hz) | Runs where the new leaf's sequence reached 3 | Runs with leaf5's `/32` sampled missing |
|---|---|---|---|
| BBM | 0, 0, 0, 1, 1 | — | 0 / 5 |
| MBB 100 ms | 0, 0, 0, 0, 0 | — | 4 / 5 |
| MBB 250 ms | 0, 0, 0, 1, 0 | 3 / 5 | 0 / 5 |
| MBB 500 ms | 0, 1, 1, 0, 3 | 5 / 5 | 5 / 5 |

- **Sequence 3 is our flip-flop's signature.** guna's own hypothesis is
  traffic on the old interface after the gratuitous ARP. In guna's model the
  robot keeps sending IP traffic on the old link through the whole overlap.
  So the longer the overlap, the more chances the old leaf has to relearn the
  MAC: 3 of 5 at 250 ms, 5 of 5 at 500 ms. That matches lostone (no old-link
  transmit, no flip-flop) and ours (answers on the old link, flip-flop).
- **Longest overlap, most loss.** MBB 500 ms had the most lost probes (up to
  3 in a row), more than BBM. 1 s timeouts and 10 Hz probes can't show
  outages as short as ours (104–173 ms), so these are counts, not durations.
- **`/32` missing, with leaf5 resolving to leaf3.** In all 9 runs where the
  `/32` was sampled missing, leaf5's lookup pointed to leaf3 (`10.0.0.3`),
  which took no part in the move. Our move-outage MBB analysis inferred that
  the subnet route always lands on leaf2. guna's data shows it can land
  elsewhere, so the next hop should be recorded per move (step 35's idea).
- **Why the IP may be missed here (inference):** the trigger is a gratuitous
  ARP (sender = target = robot IP). Linux ignores it for zebra's `NOARP`
  entry, and won't create a new entry from it without `arp_accept`
  (v6.8 `net/ipv4/arp.c:432-450`, `:888-933`). guna doesn't set
  `arp_accept`, so the new leaf would only learn the IP once the robot sends
  ordinary traffic there, after the IP moves at the end of the overlap.

## What this suggests for our MBB work (to be agreed first)

- **Stop the robot answering on its old link during the overlap**
  (step 32's first idea). Both other harnesses point the same way: no
  old-link transmit (lostone) means no flip-flop, and old-link transmit
  (guna) means a flip-flop more often as the overlap grows. A bond-like
  setup (active-backup, transmit only on the new link) is one way to do it.
  `arp_ignore`/`arp_filter` or an egress drop on the old link are others.
  Expected: leaf1 → leaf2 moves lose their 104–173 ms outage and their
  +3 sequence bumps.
- **Re-ARP during the overlap, not after it** (from step 35). lostone's data
  shows the IP is learned within ~40 ms once an ARP arrives after the
  withdraw. The withdraw clears the new leaf's entry ~215 ms after the new
  leaf learns the MAC, well inside a 0.5 s overlap.
- **Run with `MOVE_OUTAGE_REARP_COUNT=0`** (step 32's last idea) for the
  IP-learning problem alone. lostone's batch-1 moves predict a miss on every
  move where the new leaf holds zebra's entry.
- **Record leaf5's subnet-route next hop per move,** since guna saw it
  resolve to an uninvolved leaf.
- **Find lostone's early frame** before using its MBB numbers. It decides
  whether its harness exercises the race at all.
- **The zebra patch** isn't a fix for MBB on present evidence (6 of 96
  missed, with or without it). Measuring it in our move-outage MBB is still
  open.
