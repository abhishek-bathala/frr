# Mobility Reproduction: Findings

Results from
`tests/topotests/bgp_evpn_capstone/test_evpn_capstone_mobility_stress.py`,
following the plan in [reproduction_next_steps.md](reproduction_next_steps.md).
A short what-and-why is in [ip_mobility_problem.md](ip_mobility_problem.md);
the steps of a single move are in [move_breakdown.md](move_breakdown.md).

Only runs saved with full parameters in `summary.json` count as evidence.
At the time of writing that is six stress runs, all break-before-make, in
`~/packet_captures/bbm/` (make-before-break runs go in `~/packet_captures/mbb/`):
`stress_separate` and `stress_shared`, plus the control runs
`stress_delay_0.025s`, `stress_delay_0.05s`, `stress_delay_0.3s` and
`stress_delay_0.5s`.
Earlier runs are disregarded because their parameters weren't all recorded.

**Summary:** when a robot attaches to its new leaf before that leaf has
processed the old leaf's withdraw, the new leaf never learns the robot's IP.
The fabric keeps the robot's MAC but loses its `/32` host route, and traffic
routed to the robot is mostly lost until it ARPs again or moves on. In
`stress_separate` this happened on 14 of 48 break-before-make moves (29%),
and those moves lost 61% of the controller's pings on average. The cause is
confirmed in FRR and Linux source: zebra installs remote host IPs as `NOARP`
kernel entries, the kernel ignores ARP for `NOARP` entries, and zebra
deliberately leaves those entries alone when the host's MAC becomes local (a
"TBD" in zebra since 2018, still present in upstream FRR master). Only routed
traffic is affected: in `stress_shared`, with the controller on the robots'
subnet, the IP was missed on 20 of 48 moves but the controller saw no extra
loss. Control runs that kept the robot off the network a little longer
between leaves (0.05, 0.3 or 0.5 s), so the old leaf's withdraw arrived
first, had every move learn the IP and converge, which confirms the race as
the cause. The withdraw takes a steady ~120 ms (median) to reach the new
leaf, about the same time the robot normally takes to reappear there, which
is why the race is close: an extra ~50 ms won it on every move in one run,
with as little as 18 ms to spare, and an extra 25 ms still lost it once in 48
moves.

**A second, separate problem: every move has an outage longer than 100 ms.**
In the move-outage test (realistic roaming, one robot), every counted move
lost the controller's traffic for 152–276 ms (1–3 instructions at one per
100 ms), even when the IP was learned. Traffic came back within 0–18 ms of the
old leaf learning, through EVPN, that the robot's MAC had moved, which took
132–227 ms after the new leaf learned it. Until then the controller's traffic
still goes to the old leaf. This is EVPN convergence time in this fabric, not
the IP-learning bug, and re-ARPs don't change it. See [The per-move
outage](#second-problem-the-per-move-outage).

**Make-before-break (`stress_mbb`, one run):** the robot's sequence number
rose on every move for all 8 robots, and the IP was missed on 24 of 48 moves:
on 24 of the 28 moves where the new leaf held a remote entry, and on none of
the 20 where it didn't. Moves alternate missed/learned for every robot. On
moves that learned the IP, the longest silence was 165 ms (median), so the
overlap didn't remove the per-move outage; in this test the robot only keeps
both links for ~76 ms. See [Make-before-break](#make-before-break-stress_mbb).

**Limit update from the project lead: 25,000/s, routing table only.** The
limit is 25,000 routing-table changes per second per router (each leaf or
spine on its own, not the whole network), and it's
stated for the routing table only (the robot's `/32` routes). Neighbor, MAC
and next-hop changes aren't usually measured in industry, but they're still
router work and still worth reducing, so they stay in the counts. Against it, a leaf the robot isn't attached to makes about
**2 routing-table changes per move** (2.04 stock, 2.01 with the zebra change,
9 leaves), worst move 3. At 2,500 moves/s that's about **20% of the limit**
(30% for every move at the worst case). The zebra change doesn't change
routing-table updates; the planned bgpd change targets them (about 1 per
move, 10%). The 35,000/s figures and percentages below are the earlier
reading of the limit, kept as history.

**New direction from the project lead: count, don't time.** A router can
make at most 35,000 routing table modifications per second. Timing in this
simulation depends too much on the processor, so results should be counts
that carry over to a real system (table updates or packets per robot move),
for make-before-break. The millisecond figures elsewhere in this file are
kept as history but are no longer evidence. First counts from the saved
runs: a leaf not involved in a move makes **2 route changes**, or about
**5.5 route, neighbor and MAC changes**, per move. At the large warehouse's
2,500 moves per second that's 14% or 39% of the limit. See [Table updates
per move](#table-updates-per-move-against-the-35000s-limit). A 5-robot run
with the new counters gives 2.05 route changes and 5.69 route, neighbor and
MAC changes per move on the busiest leaf (15% and 41%), and no VTEP next-hop
churn. It also found that robots whose traffic falls back to a bystander leaf
(leaf4) lose traffic: every one of the 36 moves the probes fully covered,
against 0 of 56 for the others. That run ended with a test failure: the probe
stream stopped before the last 8 moves. That's now fixed.
See [Counts with 5 robots](#counts-with-5-robots-first-run-with-the-counters).

**Make-before-break flip-flop: cause confirmed.** In the move-outage test,
every leaf1 → leaf2 move flip-flopped (91–184 ms outage, +3 sequence),
because the robot answered a flooded ARP on its old link. In one 10-move run
with the robot silent on its old link during the overlap, no move
flip-flopped: +1 sequence per move, and no outage when the old link went
off. A short start-of-move outage in that run came from the test's own
command order. With that fixed, the next 10-move run had no outage on 9 of
10 moves. The tenth lost a single probe (7 ms) while leaf2 resolved the
robot after leaf5 dropped the `/32`, a knock-on of the IP-learning problem.
A 50-move run with the same settings had no flip-flop, +1 sequence per move,
and 0 of 7,177 instructions missed. One probe (2–10 ms) was lost on 5 of 25
leaf1 → leaf2 moves, the same knock-on, and on none in the other direction
apart from a test-side sender stall. At a 5 s gap the results were the
same: 4 of 25 leaf1 → leaf2 moves lost one probe and 0 of 2,384 instructions
were missed. See [50 moves](#robot-silent-on-its-old-link-50-moves), [50
moves at 5 s](#robot-silent-on-its-old-link-50-moves-at-a-5-s-gap),
[Robot silent on its old
link](#robot-silent-on-its-old-link-during-the-overlap-move_outage_mbb_old_txoff)
and [with the command order
fixed](#robot-silent-on-its-old-link-with-the-command-order-fixed).

**Other teams' branches:** guna found the same `NOARP` mechanism on its own.
Three branches carry a zebra patch that stops installing remote host IPs in
the kernel. In lostone's one before/after pair it didn't reduce the misses
(6 of 96 both times), because zebra's delete on the withdraw then removed the
new leaf's own entry. See [Evidence from other teams'
branches](#evidence-from-other-teams-branches).

**Move style of the data:** all runs except `stress_mbb` are
break-before-make (see [Move style of the data so
far](#move-style-of-the-data-so-far)).

## Setup

`stress_separate` and `stress_shared` used the same settings except the
controller subnet. The `stress_delay_*` runs are `stress_separate` plus
`ATTACH_DELAY` set to 0.025, 0.05, 0.3 or 0.5 (see
[Control: `ATTACH_DELAY`](#control-attach_delay)).

| Parameter | Value |
|---|---|
| Fabric | checked-in topology: spine1–2, robot leaves leaf1–4 (L2VNI 1000), leaf5 for the controller |
| Robots | 8 (`45.0.0.101`–`.108`), each cabled to all four robot leaves, one link live at a time |
| Moves | 6 per robot, round-robin, one every 10 s per robot (0.8 moves/s fabric-wide) |
| Move mode | break-before-make (`bbm`): unplug old leaf, then plug new leaf (~70–90 ms apart), robot pings its gateway out the new link |
| DAD | off (`no dup-addr-detection`), per the customer decision |
| Controller pings | every 0.2 s to each robot |
| Visualizer, route sampler | both on |
| Controller subnet | `stress_separate`: checked-in setup, controller `20.0.0.51` on VNI 2000, traffic to robots is **routed** (VRF500 / L3VNI 500). `stress_shared`: leaf5 gets leaf1's config with its own identity, controller `45.0.0.51` on VNI 1000, traffic to robots is **switched** by MAC |

**Measurement:**

- *Convergence:* move start until every leaf has the new location: MAC local
  on the new leaf, remote via the new VTEP on the other robot leaves, and on
  leaf5 the `/32` via the new VTEP (separate) or the MAC (shared). Timed from
  `bridge monitor fdb` and `ip monitor route` events.
- *IP learned* (`ip_learn_s`): when the new leaf's kernel learned the robot's
  IP from the robot (`ip monitor neigh`).
- *Ping loss and longest silence:* over the robot's whole stay at the new
  leaf.
- *Raw events:* every FDB, ARP-table and route change mentioning a robot, in
  `events.csv`.

## Move style of the data so far

| Runs | Move style | Old leaf's port | Robot off the air |
|---|---|---|---|
| `stress_separate`, `stress_shared` | Break-before-make (`MV_MODE=bbm`) | Goes down: old leaf drops the robot's MAC at once | ~70–90 ms |
| `stress_delay_*` | Break-before-make, plus `ATTACH_DELAY` | Goes down | ~70–90 ms plus the delay |
| `move_outage`, `move_outage_rearp_29` | Break-before-make on the robot's side (radio off on the old link, then on at the new one, `move_outage_traffic.py:140-145`) | **Stays up**: old leaf keeps the robot's MAC until EVPN tells it otherwise | 22–121 ms |

| `stress_mbb` (in `~/packet_captures/mbb/`) | **Make-before-break** (`MV_MODE=mbb`): new leaf's port and the robot's new link come up, the robot moves its IP and pings out the new link, then the old leaf's port goes down | Goes down ~76 ms after the new link comes up | None (on both links for ~76 ms) |

Earlier make-before-break stress runs were disregarded because their
parameters weren't saved. The move-outage test has its own make-before-break
mode (`MOVE_OUTAGE_MODE=mbb`), which keeps both access ports up.

**Stress test limitations (why it's on hold for make-before-break):**
- Its `mbb` mode brings the old leaf's access port down ~76 ms after the new
  link comes up. That starts the old leaf's withdraw early, which real
  roaming (access points staying up) wouldn't do, so it isn't a realistic
  make-before-break model.
- Its ping-loss figure counts expected pings as window ÷ `PING_INT`; at small
  intervals (20 ms) the real send rate falls behind and the shortfall reads
  as loss. Longest silence is reliable.
- It has no control over the make-before-break overlap.

It remains the only test that covers scale (many robots, four leaves).

## Results

| | `stress_separate` | `stress_shared` |
|---|---|---|
| Moves converged | 34 / 48 | 48 / 48 |
| New leaf never learned the robot's IP | 14 / 48 (29%) | 20 / 48 (42%) |
| Convergence median / p95 | 0.35 / 0.55 s | 0.27 / 0.34 s |
| Ping loss median / p95 | 6% / 100% | 6% / 24%\* |
| Longest silence, max | 10.0 s | 1.05 s\* |
| BGP UPDATEs per move | 54.2 | 51.7 |

\*`stress_shared`'s worst loss came from a ~1–2 s stall of the whole VM
(below), not from the fabric.

By whether the new leaf learned the robot's IP:

| | Moves | Converged | Avg ping loss | Longest silence (median / max) |
|---|---|---|---|---|
| `stress_separate`, IP learned | 34 | 34 | 5% | 0.30 / 2.23 s |
| `stress_separate`, IP **not** learned | 14 | 0 | **61%** | **9.94 / 10.0 s** |
| `stress_shared`, IP learned | 28 | 28 | 9% | 0.26 / 1.05 s |
| `stress_shared`, IP **not** learned | 20 | 20 | 7% | 0.26 / 1.01 s |

- **In `stress_separate`, every failed move is a move where the IP wasn't
  learned, and vice versa.** All 14 show `leaf5=None` as the leaf that never
  converged. No robot leaf ever failed on the MAC side.
- **A failed move's outage lasts about as long as the robot stays.** Median
  longest silence 9.94 s against a 10 s stay.
- **The shared subnet hides the problem from the controller.** The IP is
  missed just as often, but the controller's traffic is switched on the MAC,
  which converged on every move.

## What goes wrong

Each step below is confirmed in source: this fork, upstream FRR master, and
Linux v6.8 (the kernel this lab runs).

1. When a leaf learns a robot's MAC+IP route from another leaf, zebra
   installs the robot's IP in the kernel as `NOARP` plus `NTF_EXT_LEARNED`
   (`zebra/zebra_dplane.c:5973`, `zebra/zebra_evpn_neigh.c:110`; shown as
   `extern_learn NOARP proto zebra` in `events.csv`). Every robot leaf imports
   VNI 1000, so the leaf a robot moves to already has this entry.
2. The robot attaches to the new leaf and ARPs. A received ARP updates the
   sender's entry through `neigh_event_ns()` without the admin flag
   (`net/ipv4/arp.c:849`, `net/core/neighbour.c:1517`), and the kernel
   ignores non-admin updates to `NOARP` entries
   (`net/core/neighbour.c:1320-1322`). Replies and gratuitous ARPs take the
   same path (`net/ipv4/arp.c:933`). So if the old leaf's withdraw hasn't
   removed the entry yet, the robot's ARP changes nothing.
3. zebra doesn't touch the remote entry when the robot's MAC becomes local.
   It processes only local IP entries on that MAC: "The action for remote
   neighbors is TBD. NOTE: We can't simply uninstall remote neighbors as the
   kernel may accidentally end up deleting a just-learnt local neighbor"
   (`zebra/zebra_evpn_neigh.c:883` onward). This comment first appears in
   commit `f07e1c99d6` (2018-08-20, "EVPN extended mobility support") and the
   function is unchanged in upstream master as of 2026-11-09.
4. The new leaf learns the MAC from the robot's frames and advertises a
   MAC-only Type-2 route. It doesn't advertise a MAC+IP route.
5. The old leaf's ARP entry for the robot goes inactive and it withdraws its
   MAC+IP route. Every leaf then deletes the robot's IP
   (`FAILED proto zebra` → `Deleted`), and leaf5 deletes the `/32`. Now no
   leaf advertises the robot's IP.

**Recovery** needs the new leaf to learn the IP later. In `stress_separate`,
5 moves lost the race but still learned the IP later, 129 ms to 5.1 s after
attach; none did in `stress_shared`. What triggered those late learns isn't
established yet.

**Why the traffic is lost** even though leaf5 still has the `45.0.0.0/24`
route: that route load-balances across all robot leaves, and a leaf the robot
isn't attached to can't resolve it. Its ARP request reaches the robot, but
the reply is addressed to the anycast gateway MAC, which the robot's own leaf
also owns, so the leaf that asked never gets it. This explanation fits the
loss and the repeated `FAILED` ARP entries on non-local leaves, but it hasn't
been confirmed with a packet capture.

### Evidence: a failure needs a remote entry on the new leaf

"Remote entry" means the new leaf held FRR's `NOARP` entry for the robot's IP
when the move started.

| Run | Remote entry, IP learned | Remote entry, IP **not** learned | No remote entry, IP learned | No remote entry, IP **not** learned |
|---|---|---|---|---|
| `stress_separate` | 23 | 14 | 11 | 0 |
| `stress_shared` | 12 | 20 | 16 | 0 |

- **No remote entry, no failure,** in both runs.
- **The race is close.** In the moves that lost it, the new leaf's remote
  entry was removed 8–45 ms after the robot attached (`stress_separate`,
  median 25 ms) or 11–68 ms (`stress_shared`, median 27 ms). In the moves that
  won it outright, the entry was already gone (or went within 6 ms) and the
  IP was learned 2–29 ms after attach.

### Evidence: one failed move

`stress_separate`, move 9, robot1 (`45.0.0.101`) leaf2 → leaf3. Ping loss
98%, longest silence 9.99 s.

| Time after move start | Event |
|---|---|
| +0.017 s | leaf2: robot's MAC deleted (port unplugged) |
| +0.100 s | leaf3: robot's MAC learned locally (robot attached at +0.109 s and ARPed) |
| — | leaf3 never logs a kernel-learned (`STALE`) entry for `45.0.0.101` |
| +0.137 s | leaf1, leaf3, leaf4: `45.0.0.101 FAILED proto zebra` → `Deleted` (about 28 ms too late for leaf3) |
| +0.190 s | leaf5: `Deleted 45.0.0.101 ... via 10.0.0.2`, never replaced |
| +0.23–0.28 s | leaf1, leaf2, leaf4: robot's MAC via `10.0.0.3` (MAC converged) |

### Evidence: a robot's next move always succeeds

A move that misses the IP clears the robot's ARP entry from every leaf, so
nothing can block its next move.

| Run | After a move that missed the IP, next move learned it |
|---|---|
| `stress_separate` | 11 / 11 |
| `stress_shared` | 16 / 16 |

### Evidence: the route sampler shows it fabric-wide

Before the moves every leaf held 18 Type-2 routes (8 robots × MAC and MAC+IP,
plus the controller's 2). During the moves the median was 15–16 and the
minimum 12–13 in both runs: at any moment about 2–3 of the 8 robots had no IP
route in the fabric.

### What decides the race

- **Break-before-make** (all six runs): unplugging the old port starts the
  withdraw, and the robot attaches about 115 ms later (median, from the old
  leaf deleting its MAC; 140–661 ms in the delay runs). The withdraw takes ~120 ms (see "Withdraw latency" below), so
  without a delay the two overlap: it cleared the new leaf's remote entry in
  time on 18 of the 37 moves where one existed in `stress_separate`, and was
  8–45 ms late on the 14 that failed.
- **Make-before-break** (not measured in these runs): the old leaf would only
  withdraw after the new leaf has advertised the robot's MAC, which happens
  when the robot's first frame (its ARP) arrives. By that reasoning the race
  would be lost whenever the new leaf holds a remote entry.
- **A real warehouse is likely closer to make-before-break.** Access points
  stay connected to their leaves, so the old leaf never sees a port go down;
  it keeps the robot's MAC until the new leaf's higher-sequence route arrives
  or the bridge entry ages out (300 s by default,
  `include/linux/if_bridge.h:65`). This is an inference from the wiring, not
  a measurement.

## Control: `ATTACH_DELAY`

If the race explains the failures, a robot that stays off the network long
enough for the old leaf's withdraw to arrive should never lose its IP. The
delay runs test that: the same settings as `stress_separate`, but the robot
unplugs from the old leaf, waits `ATTACH_DELAY` seconds, then plugs into the
new one and ARPs.

| | `stress_separate` | `stress_delay_0.025s` | `stress_delay_0.05s` | `stress_delay_0.3s` | `stress_delay_0.5s` |
|---|---|---|---|---|---|
| `ATTACH_DELAY` | 0 | 0.025 s | 0.05 s | 0.3 s | 0.5 s |
| Robot arrival after the old leaf deletes its MAC (median, range) | 115 ms (89–311) | 140 ms (119–221) | 169 ms (145–233) | 420 ms (390–534) | 661 ms (591–959) |
| New leaf held a remote `NOARP` entry at move start | 37 / 48 | 47 / 48 | **48 / 48** | **48 / 48** | **48 / 48** |
| New leaf never learned the IP | 14 | **1** | **0** | **0** | **0** |
| Moves converged | 34 / 48 | 47 / 48 | **48 / 48** | **48 / 48** | **48 / 48** |
| Remote entry removed, relative to robot attach (median, range) | +25 ms (+8 to +45) on failed moves | −21 ms (−98 to +15) | −48 ms (−91 to −18) | −294 ms (−421 to −251) | −521 ms (−782 to −447) |
| IP learned after attach (median, range) | — | 6 ms (2–249) | 7 ms (4–22) | 7 ms (2–24) | 7 ms (3–64) |
| Ping loss avg / max | — / 100% | 8% / 100% | 6% / 12% | 7% / 13% | 7% / 13% |
| Longest silence, median / max | — / 10.0 s | 0.32 / 10.0 s | 0.28 / 0.39 s | 0.46 / 0.65 s | 0.71 / 1.03 s |
| leaf5 Type-2 routes during moves (median, of 18) | 15 | 18 | **18** | **18** | **18** |
| BGP UPDATEs per move | 54.2 | 59.6 | 60.0 | 60.0 | 60.0 |
| Convergence median / p95 | 0.35 / 0.55 s | 0.32 / 0.42 s | 0.37 / 0.43 s | 0.63 / 0.73 s | 0.87 / 1.12 s |

(Arrival is measured from the old leaf's MAC deletion in `events.csv`, which
is comparable across runs. The test's own `detach_s`/`attach_s` timestamps
are taken at different points with and without a delay, so their difference
isn't.)

- **From 0.05 s up, every move started with the blocking entry and none
  failed.** The entry was always gone before the robot attached, so its ARP
  arrived with nothing in the way and its IP was learned within a few ms.
- **At 0.025 s the margin ran out once.** Arrival moved to 140 ms (median)
  against withdraws of 116–167 ms, so the two still overlapped on a few
  moves. One move (id 40, robot8 leaf4 → leaf1) lost the race: its withdraw
  took 136 ms, slower than usual, while the robot arrived early (124 ms). It
  missed the IP, lost 100% of pings and was silent for its whole 10 s stay,
  exactly like the failures in `stress_separate`.
- **0.05 s was enough, but only just.** The delay shifted the robot's arrival
  by about the delay itself (169 ms against 115 ms), which put it after every
  withdraw in that run (slowest 144 ms). The closest move had the entry gone
  only 18 ms before the robot attached. One run, at one load: a slower
  withdraw would eat that margin.
- **Every move had the entry because none missed.** With no misses, nothing
  cleared the robots' entries between moves (the reverse of the
  next-move-always-succeeds pattern above).
- **The cost is a fixed outage instead of the race, and it scales with the
  delay.** The robot is off the network for the delay: longest silence
  medians were 0.32, 0.28, 0.46 and 0.71 s (0.025, 0.05, 0.3, 0.5 s). At 0.05 s that's no worse than a
  converged move without a delay, while removing the up-to-10 s outages.
  Convergence and reachability gap include the delay because both are
  measured from the move start.
- **No sequence bumps** (`robots_seq_counts_moves` = 0 in all four): the
  withdraw always arrived first, so the new leaf never saw the robot as remote
  when learning it.
- **Not a fix.** The delay only helps break-before-make, and only because
  unplugging the old port starts the withdraw, which a real warehouse wouldn't
  do. It confirms the cause; zebra and the kernel are unchanged.

### Withdraw latency against robot arrival

The race comes down to two times, both measured from the moment the old leaf
deletes the robot's MAC (from `events.csv`):

- **Withdraw latency:** until the new leaf drops its remote IP entry for the
  robot (`Deleted <ip> … proto zebra`). This covers zebra and bgpd on the old
  leaf, both spines, and bgpd and zebra on the new leaf.
- **Robot arrival:** until the robot attaches to the new leaf (its ARP follows
  within a few ms).

| Run | Moves measured | Withdraw latency median / p95 (min–max) | Robot arrival median (min–max) |
|---|---|---|---|
| `stress_separate` | 37 | 122 / 149 ms (113–164) | 115 ms (89–268) |
| `stress_shared` | 32 | 125 / 136 ms (111–145) | 107 ms (77–279) |
| `stress_delay_0.025s` | 47 | 121 / 144 ms (116–167) | 140 ms (119–221) |
| `stress_delay_0.05s` | 48 | 122 / 136 ms (114–144) | 169 ms (145–233) |
| `stress_delay_0.3s` | 48 | 123 / 155 ms (113–192) | 420 ms (390–534) |
| `stress_delay_0.5s` | 48 | 129 / 169 ms (116–176) | 661 ms (591–959) |

("Moves measured" are the moves where the new leaf held a remote entry, so
there was a withdraw to observe.)

- **The withdraw takes a steady ~120–130 ms** in every run, with a narrow
  spread, and it didn't drift over the course of a run (medians by thirds of
  each run: 120–136 ms).
- **With no delay, the robot reappears at about the same time** (~107–115 ms
  median), so the two overlap and either can come first. That's why the race
  was lost on 14 of 37 such moves in `stress_separate`.
- **With 0.05 s or more of delay, the robot arrived after every withdraw in
  its run,** so the race was never lost. At 0.05 s the margin was small
  (arrival 145–233 ms against withdraws up to 144 ms); at 0.025 s it ran out
  once (below).
- **The withdraw latency was the same on moves that learned the IP and moves
  that missed it** (`stress_separate`: 124 against 122 ms median). What
  decided each move was when the robot arrived, not a slow withdraw.
- **All six runs used the same load** (8 robots, 0.8 moves/s), so this
  doesn't yet show whether the withdraw slows down with more moves. That
  needs runs with more robots or a shorter `MV_INT`.

### Race margin per move

Per move, the **race margin** is the time from the new leaf dropping its
remote entry to the robot attaching (positive: the withdraw won; negative:
the robot got there first). Only moves where the new leaf held a remote entry
have one.

| Run | `ATTACH_DELAY` | Moves with a margin | Negative margins | Smallest margin | Median margin | IP missed |
|---|---|---|---|---|---|---|
| `stress_separate` | 0 | 37 | 24 | −61 ms | −6 ms | 14 |
| `stress_delay_0.025s` | 0.025 s | 47 | 3 | −15 ms | +21 ms | 1 |
| `stress_delay_0.05s` | 0.05 s | 48 | 0 | +18 ms | +48 ms | 0 |
| `stress_delay_0.3s` | 0.3 s | 48 | 0 | +251 ms | +294 ms | 0 |
| `stress_delay_0.5s` | 0.5 s | 48 | 0 | +447 ms | +521 ms | 0 |

- **A negative margin doesn't always mean a miss.** The robot's ARP goes out a
  few ms after the test's attach timestamp, so a margin just below zero can
  still be won (id 24 in the 0.025 s run, −5 ms, learned the IP). A lost race
  can also recover later (id 28, −15 ms, learned it ~250 ms later, as 5 moves
  did in `stress_separate`). Misses are a subset of negative margins.
- **The threshold sits between +25 and +50 ms of extra delay** at this load:
  the margin distribution moves up by about the delay, and the race stops
  being lost once its low end clears zero. Medians alone would hide this; the
  smallest margin and the count of negative ones show it.

## Other findings

- **Controller on the robots' subnet.** With `CTRLER_SUBNET=shared`,
  convergence was faster (0.27 s against 0.35 s median) because leaf5's check
  is its MAC table, which updates before its VRF `/32`. leaf5 still installs
  robot `/32` routes in VRF500 even though it has the subnet locally.
- **VM stall in `stress_shared`.** The eight worst moves (ids 24–31, one per
  robot, 17–24% loss with ~1 s gaps) all overlap ~39–40 s into the run, where
  the test's own move loop stalled (move 32 started 0.83 s late, against 1–5
  ms normally). Fabric event counts in that window were normal.
- **BGP UPDATEs per move follow the miss rate:** 60.0 in the delay runs with no
  misses and 59.6 in the 0.025 s run (one miss), 54.2 in `stress_separate` (29% missed), 51.7 in `stress_shared`
  (42% missed). A move that misses the IP never sends its MAC+IP route, so it
  costs fewer UPDATEs; a lower UPDATEs-per-move figure here means more
  failures, not better efficiency. leaf5 sent as many UPDATEs as each robot
  leaf (260 in `stress_separate`) though it originates no robot routes. A
  likely reason is leaves passing each robot route back up to the other spine,
  which rejects it as an AS-path loop; not confirmed.
- **Route sampler load.** One polling round (3 vtysh commands × 5 leaves)
  took about 1.2 s and repeated every ~2.2 s, so the leaves' bgpd was queried
  about half the time. bgpd runs `show` commands on the same main thread that
  processes updates (it starts only I/O and keepalive pthreads,
  `bgpd/bgpd.c:9693-9694`), so the sampler could delay withdraws. All six
  runs had it on, so its effect is unknown.

## Move-outage test with realistic roaming (one run)

`test_evpn_capstone_move_outage.py`:
one robot alternating leaf1 ↔ leaf2, 4 moves 15 s apart, robot-side "radio"
so both access ports stay up (the old leaf only gives the robot up when the
new leaf's higher-sequence route arrives), 10 ms probes, VXLAN data-plane
learning off, and its ARP workaround turned off (`MOVE_OUTAGE_REARP_COUNT=0`).
Results in `~/packet_captures/bbm/move_outage`. This is a different test from the
stress test, run once, so it's supporting evidence rather than one of the
stress runs above.

| Move | Outage (fabric part) | Instructions missed | New leaf learned the IP? | leaf5 `/32` afterwards |
|---|---|---|---|---|
| 1 leaf1 → leaf2 | 152 ms (133) | 1 | yes, +391 ms | via leaf2 at +582 ms |
| 2 leaf2 → leaf1 | 276 ms (248) | 2 | **no** | **withdrawn**, not replaced |
| 3 leaf1 → leaf2 | not counted (leaf5 had no `/32` at the start) | 1 | via leftover entry | via leaf2 at +363 ms |
| 4 leaf2 → leaf1 | 199 ms (142) | 2 | **no** | **withdrawn**, not replaced |

- **Every counted move had an outage over the 100 ms budget.** It lasted
  until the old leaf heard, through EVPN, that the robot's MAC had moved
  (132–226 ms after the new leaf learned it). Until then leaf5 still sent the
  robot's traffic to the old leaf. This is the problem the test was built to
  show, and it's separate from the IP-learning failure.
- **Moves to leaf1 lost the robot's IP, as predicted for this move style.**
  leaf1 held zebra's remote `NOARP` copy of the robot's IP (it had replaced
  leaf1's own entry during move 1), so the robot's ARP was ignored. leaf1
  never advertised MAC+IP, and leaf5 lost the `/32`.
- **The failure was hidden by the old leaf.** Traffic kept flowing after
  leaf5 fell back to the `/24` route. Of leaves 1–4, only leaf2 (the old leaf)
  still had a usable ARP entry for the robot (its own kernel-learned one), so
  the controller's flow must have been reaching leaf2, which then bridged it
  over VXLAN to leaf1. That's inferred from the ARP-table events, not
  captured. It's also temporary: leaf2's entry eventually went `FAILED`,
  because its reachability probes reach the robot but the replies go to the
  anycast gateway MAC on the robot's own leaf.
- **Moves to leaf2 kept or recovered the IP.** In move 1, leaf2 learned it
  ~60 ms after leaf5 fell back to the `/24` route, consistent with leaf2
  resolving the robot itself once the controller's flow reached it. In move
  3, leaf2 still had its own entry from move 1, which zebra reactivated (the
  case zebra handles), so leaf5 had the `/32` back at +363 ms.
- **Sequence numbers rose on every move** (1, 2, 3, 4), as expected when the
  new leaf still has the robot as remote when it learns it. Duplicate
  detection didn't trip (4 moves, under the default 5-in-180-s limit).

### Same test with re-ARPs (`MOVE_OUTAGE_REARP_COUNT=29`)

Same settings, but after each move the robot re-sends its ARP 29 more times,
~100 ms apart (results in `~/packet_captures/bbm/move_outage_rearp_29`).

| Move | Outage (fabric part) | Instructions missed | New leaf's blocking entry removed | IP learned | leaf5 `/32` via new leaf |
|---|---|---|---|---|---|
| 1 leaf1 → leaf2 | 161 ms (164) | 2 | +307 ms | +371 ms | +597 ms |
| 2 leaf2 → leaf1 | 256 ms (205) | 3 | +425 ms | +503 ms | +866 ms |
| 3 leaf1 → leaf2 | 230 ms (176) | 2 | +391 ms | +452 ms | +695 ms |
| 4 leaf2 → leaf1 | 234 ms (181) | 2 | +422 ms | +503 ms | +722 ms |

- **Every move learned the IP, in both directions,** and leaf5 had the `/32`
  back 0.6–0.9 s after each move. All four moves were counted.
- **The robot's first ARP was still ignored every time.** The new leaf held
  zebra's remote `NOARP` entry until the old leaf's withdraw removed it
  (+307–425 ms); the IP was learned 61–80 ms later, i.e. from the next re-ARP
  (or, in move 1, the leaf resolving the robot itself). So the re-ARPs don't
  stop the race; they make sure an ARP arrives after it's over.
- **Without re-ARPs, moves to leaf2 only "worked" because moves to leaf1
  failed.** Here every move advertises MAC+IP, so every new leaf holds zebra's
  copy of the robot's IP (e.g. leaf2's own entry was replaced at +694 ms in
  move 2), and every first ARP is blocked. In the run without re-ARPs, leaf1
  never advertised MAC+IP, so leaf2 kept its own entry and zebra could
  reactivate it.
- **The per-move outage is unchanged:** 161–256 ms, 2–3 instructions missed,
  against 152–276 ms and 1–2 without re-ARPs. It still ends when the old leaf
  learns, through EVPN, that the MAC has moved (+193–301 ms); traffic then
  goes through the old leaf until leaf5's `/32` moves. Re-ARPs fix the lost
  IP, not the outage.
- **Side effect:** the re-ARPs are broadcast to every leaf, so leaf3 and leaf4
  briefly learn the robot's IP themselves on every move (kernel `STALE`,
  then replaced by zebra's remote copy). zebra keeps those entries inactive
  because the MAC isn't local there, but it still raises their local sequence
  number (leaf3/leaf4 show local 2–5 against remote 1–4). Nothing is
  advertised from them.

## Make-before-break (`stress_mbb`)

One run, same settings as `stress_separate` except `MV_MODE=mbb` and
`PING_INT=0.02` (pings every 20 ms instead of 200 ms). Results in
`~/packet_captures/mbb/stress_mbb`.

| | `stress_separate` (bbm) | `stress_mbb` (mbb) |
|---|---|---|
| Moves converged | 34 / 48 | 25 / 48 |
| New leaf never learned the IP | 14 / 48 | **24 / 48** |
| Missed, when the new leaf held a remote entry at move start | 14 / 37 | **24 / 28** |
| Missed, when it didn't | 0 / 11 | 0 / 20 |
| Robots whose sequence number rose on every move | 1 / 8 | **8 / 8** (all end at 6) |
| Longest silence on moves that learned the IP (median / max) | 0.30 / 2.23 s | **0.17 / 0.30 s** |
| Longest silence on moves that missed it (median) | 9.9 s | 7.9 s |
| BGP UPDATEs per move | 54.2 | 58.8 |

**Sequence numbers rise on every move, as predicted.** The new leaf still
holds the robot's MAC as remote when it learns it locally, so zebra advertises
"remote + 1" every time (`zebra/zebra_evpn_mac.c:2284`). All leaves agreed at
the end (`sequence_mismatches` = 0).

**The IP-learning failure is close to deterministic.** When the new leaf held
a remote `NOARP` entry for the robot, 24 of 28 moves missed the IP (86%,
against 38% in break-before-make). The robot's ARP goes out right after it
joins the new leaf (~72 ms), and the old leaf hasn't withdrawn yet (its port
only goes down at ~148 ms), so the entry is always still in the way. The 4
exceptions learned the IP 45–85 ms after their entry was removed (+0.29–0.40
s), from a later ARP, not by winning the race. With no remote entry, all 20
moves learned it.

**Moves alternate.** Every robot shows the pattern missed, learned, missed,
learned…: after a miss the next move learned the IP 20/20 times (the miss
clears the robot's entries everywhere), and after a learned move the next one
missed 18/20 times (the learned move reinstalls them).

**The per-move outage got shorter but didn't go away.** On moves that learned
the IP, the longest silence was 165 ms (median, max 300 ms), against 152–276 ms
in the move-outage test; two moves had only ~40 ms. The robot stays reachable
on the old link until that link goes down (~148 ms), but EVPN takes ~130–230
ms to tell the old leaf (move-outage test), so traffic sent to the old leaf in
between is still lost. A longer overlap should shrink this further; the stress
test has no setting for the overlap yet (it's fixed by the time the link
commands take).

**Note on ping loss at 20 ms pings:** loss reads ~14% even on moves that
worked, while their longest silence is only ~1.6% of the window. The test
counts expected pings as window ÷ `PING_INT`, so if `ping -i 0.02` sends
slower than every 20 ms the shortfall shows up as loss. Use longest silence,
not ping loss, for this run.

**How this test's make-before-break differs from real roaming:** the old
leaf's port goes down ~76 ms after the new link comes up, which also starts
the old leaf's withdraw. With an access point that stays up, the old leaf
would only withdraw once the new leaf's route arrived.

### Make-before-break in the move-outage test (0.5 s overlap)

`test_evpn_capstone_move_outage.py` with `MOVE_OUTAGE_MODE=mbb`,
`MOVE_OUTAGE_MBB_OVERLAP=0.5`, default 30 re-ARPs, everything else as before
(realistic roaming: both access ports stay up). One run of 4 moves, in
`~/packet_captures/mbb/move_outage_mbb_0.5s`. The robot joined the new link
at +40–68 ms and left the old one at +570–601 ms (overlap 520–532 ms).

| Move | Outage | Instructions missed | Old leaf took the MAC back during the overlap? | Final sequence |
|---|---|---|---|---|
| 1 leaf1 → leaf2 | **154 ms** (+552 to +706) | 1 | **yes**, +373 ms | 3 |
| 2 leaf2 → leaf1 | **0** | 0 | no | 4 |
| 3 leaf1 → leaf2 | 18 ms (+374 to +392) | 1 | **yes**, +393 ms | 7 (duplicate flagged) |
| 4 leaf2 → leaf1 | **0**\* | 0 | no | 8 (duplicate flagged) |

\*One probe failed at +14.995 s, at the very end of the window, so the test
marks move 4 "never recovered"; that's an artefact of the window edge, not an
outage.

**The overlap removes the per-move outage when nothing goes wrong.** Moves 2
and 4 lost no instructions: the robot was still on the old link while EVPN
moved its MAC (old leaf updated at +222–224 ms, well inside the 0.5 s
overlap). Compare 152–276 ms per move with break-before-make.

**But being on both links makes the old leaf take the robot back.** In moves 1
and 3 (leaf1 → leaf2), the sequence in move 1 was:

1. +40 ms: leaf2 learns the robot's MAC; +184 ms: leaf1 points it at leaf2.
2. +306 ms: leaf1's MAC+IP withdraw reaches leaf2 and clears its remote IP
   entry; +352 ms: leaf5 withdraws the `/32` and falls back to the subnet
   route.
3. +364 ms: leaf2 learns the robot's IP by ARPing for it. That ARP is a
   broadcast in VNI 1000, so it also reaches leaf1, which floods it out its
   access port, where the robot's old link is still on.
4. **+373 ms: the robot answers on its old link too, so leaf1 learns its MAC
   back on its port** and advertises it with a higher sequence number.
5. +508 ms: leaf2 hears that and hands the robot back to leaf1; +534 ms: the
   robot's next frame on the new link makes leaf2 take it again (another
   higher sequence number).
6. +552–570 ms: the old link goes off **while leaf1 still thinks the robot is
   on its port**, so traffic through leaf1 is dropped, until leaf2's newer
   route reaches leaf1 at +702 ms. Outage 154 ms.

Move 3 shows the same flip-flop (leaf1 at +393 ms, leaf2 at +548 ms); its
outage was only 18 ms, around leaf5's `/32` withdrawal, but the flip still
happened. Moves 2 and 4 (leaf2 → leaf1) didn't flip: there, leaf2 still had
its own ARP entry for the robot, so no leaf had to ARP for it (consistent with
the controller's traffic reaching leaf2 under the subnet route; inferred, not
captured).

**Consequences of the flip-flop:**
- Two extra sequence bumps per flip (final 3, 4, 7, 8 instead of 1–4).
- Extra MAC moves count towards duplicate detection, which uses FRR's
  defaults in this test (5 moves in 180 s): the robot was flagged duplicate
  on leaf1 and leaf2 from move 3. By default that's only a warning, so
  traffic kept flowing.
- An outage when the old link drops while the old leaf has just taken the
  robot back.

**IP learning:** with re-ARPs on, every move learned the IP (+364 to +736
ms) and leaf5 had the `/32` back at +939–1104 ms.

### Make-before-break, 10 moves with duplicate detection off

Same test and settings as the previous section (`MOVE_OUTAGE_MODE=mbb`,
0.5 s overlap, 30 re-ARPs, one robot, leaf1 ↔ leaf2), plus
`MOVE_OUTAGE_DAD=off` and `MOVE_OUTAGE_MOVES=10`. One run, in
`~/packet_captures/mbb/move_outage_mbb_dad_off_10mv`. Baseline: 0 of 78
instructions missed. The robot joined the new link at +15–93 ms and left the
old one at +547–640 ms (overlap 509–565 ms).

| Moves | Outage | Instructions missed | Old leaf took the MAC back? | Sequence bumps per move |
|---|---|---|---|---|
| 1, 3, 5, 7, 9 (leaf1 → leaf2) | **145, 143, 119, 104, 173 ms** | 1, 1, 1, 2, 1 | **yes, every time** (+372 to +465 ms) | 3 |
| 2, 4, 6, 8, 10 (leaf2 → leaf1) | **0** | 0 | never | 1 |

Move 8 is marked "never recovered" by the test because of one failed probe at
+14.997 s, at the very end of its window. That's the same window-edge
artefact as move 4 of the previous run, not an outage. The test now waits
100 ms after each window before judging its probes, so later runs shouldn't
show this.

**The direction decides it, 10 out of 10.** The earlier 4-move run showed the
same split; this run shows it every time over 5 moves each way. Every
leaf1 → leaf2 move flip-flops and is over the 100 ms budget. No
leaf2 → leaf1 move does.

**Duplicate detection off works as intended.** The robot's MAC moved 20 times
in about 150 s: local sequence after each move was 3, 4, 7, 8, 11, 12, 15, 16,
19, 20. That's +3 per flip-flop move (new leaf, old leaf back, new leaf again)
and +1 per clean move. No leaf flagged it as a duplicate (`isDuplicate`
false in every snapshot). With the defaults (5 moves in 180 s,
`bgpd/bgp_evpn_private.h:377-378`) the 5th move comes during move 3,
as in the previous run, where it was flagged from move 3.

**Who sends the ARP that the old link answers.** In every flip-flop move,
leaf2 (the new leaf) learns the robot's IP as `REACHABLE` 4–29 ms after leaf5
withdraws the robot's `/32` (+355–435 ms). `REACHABLE` means leaf2 sent an
ARP itself and got a reply. An entry made from someone else's ARP shows as
`STALE`, as in the clean moves. leaf1 relearns the MAC on its own port within
12 ms of that: +380, +465, +393, +389 and +372 ms. So leaf2 ARPs for the
robot as soon as traffic for it arrives and it has no entry. Its remote entry
was removed at about +300 ms by leaf1's MAC+IP withdraw. That ARP is
flooded in VNI 1000, so it also comes out of leaf1's access port. There the
robot is still on, and it answers.

**Why only leaf1 → leaf2.** After leaf5 drops the `/32`, the controller's
traffic follows the `45.0.0.0/24` subnet route. It apparently always lands on
leaf2:
- In leaf1 → leaf2 moves leaf2 is the new leaf. It has just lost its remote
  entry and has no local one yet, so it ARPs.
- In leaf2 → leaf1 moves leaf2 is the old leaf. It still has its own ARP
  entry for the robot, replaced only at +830–887 ms, and forwards to leaf1
  over VXLAN, so nobody ARPs and there's no outage.
This is inferred from which leaf ARPs. The subnet route's next-hop group
(`nhid 28` on leaf5) isn't recorded in the logs, so the leaf it hashes to
hasn't been checked directly.

**After the flip, leaf5 routes to the old leaf for a while.** In every
flip-flop move leaf5 installs the `/32` via **leaf1** (+676 to +790 ms),
withdraws it 85–137 ms later, and only then routes it via leaf2 (+967 to
+1109 ms). That's leaf1's MAC+IP route from the flip, superseded once leaf2
relearns the IP.

**The test adds part of this: re-ARPs start only after the overlap.** In the
test's robot agent (`move_outage_traffic.py`, `run_agent`), mbb sends one ARP
when it joins the new link, waits out the overlap, drops the old link, and
only then starts the re-ARPs. The first ARP is always ignored by the new
leaf, because it still holds zebra's `NOARP` copy of the robot's IP (problem
1). So from about +300 ms, when that copy is removed, to the first re-ARP,
the new leaf has no entry for the robot's IP. The first re-ARP comes at
+701–749 ms in the clean moves, 140–154 ms after the old link went off. That
gap is when leaf2 has to ARP. A robot that kept re-ARPing during the overlap
might close it before traffic reaches leaf2. That's a prediction; it hasn't
been run.

**Side effect of the flooded re-ARPs:** leaf3 and leaf4 briefly learn the
robot's IP as a local `STALE` entry from the robot's flooded ARP, which asks
for the anycast gateway that every leaf owns. zebra replaces it with its
remote copy about 100 ms later. No effect on traffic was seen.

### Repeat of the 10-move run, with the window-edge fix

Same settings as the previous section (`mode: mbb`, 0.5 s overlap,
30 re-ARPs, DAD off, 10 moves, one robot, leaf1 ↔ leaf2, per `settings` in
`results.json`). It is the first run with the fix that waits one budget
after each window before judging its probes (step 36). The robot agent
(`move_outage_traffic.py`) is unchanged since the previous run, so re-ARPs
still start only after the overlap. The test file was also edited before
this run. It's untracked, so what else changed can't be diffed. One run, in
`~/packet_captures/mbb/move_outage`. Baseline: 0 of 74 instructions missed.
The robot joined the new link at +36–91 ms and left the old one at
+554–661 ms (overlap 518–589 ms).

| Moves | Outage | Instructions missed | Old leaf relearned the MAC on its port | Sequence bumps per move |
|---|---|---|---|---|
| 1, 3, 5, 7, 9 (leaf1 → leaf2) | **117, 91, 150, 110, 184 ms** | 1 each | **yes, every time** (+423 to +439 ms) | 3 |
| 2, 4, 6, 8, 10 (leaf2 → leaf1) | **0** | 0 | never | 1 |

- **The previous run is reproduced.** The direction split held for 10 out
  of 10 moves again, with the same mechanism. leaf2 resolves the robot's IP
  (`REACHABLE`, +424 to +439 ms) right after leaf5 withdraws the `/32`
  (+399 to +431 ms). leaf1 relearns the MAC on its own port within 1.5 ms of
  that, in either order (moves 5 and 7 log leaf1 first). That fits one ARP
  exchange in which the robot answers on both links. leaf2 hands the robot
  back (+544 to +586 ms), then takes it again. The old link goes off while
  leaf1 still holds it, and the outage starts within 5 ms of that.
- **Outages, both runs together:** 91–184 ms on the ten leaf1 → leaf2 moves
  (median 131 ms). 9 of 10 were over the 100 ms budget, and each move missed
  1 instruction, 2 in one move. This run: 91–184 ms; previous: 104–173 ms.
- **The window-edge fix works.** Every move was judged recovered. The
  earlier runs had one false "never recovered" each.
- **leaf5 still routes to the old leaf for a while after each flip:**
  `/32` via leaf1 at +719 to +795 ms, withdrawn 98–254 ms later, then via
  leaf2 at +1054 to +1280 ms.
- **Sequence numbers:** leaf2's local sequence after the leaf1 → leaf2 moves
  was 3, 7, 11, 15, 19 (+3 per flip-flop move), and +1 on each move back.
  No duplicate flags (DAD off).
- **The IP was learned on every move:** +424 to +439 ms on moves to leaf2,
  +678 to +844 ms on moves to leaf1.

### Robot silent on its old link during the overlap (`MOVE_OUTAGE_MBB_OLD_TX=off`)

Same settings as the two 10-move runs above (`mode: mbb`, 0.5 s overlap,
30 re-ARPs, DAD off, 10 moves, one robot, leaf1 ↔ leaf2), plus
`mbb_old_tx: off`: during the overlap the robot sends nothing on its old
link but still receives there (step 40). One run, in
`~/packet_captures/mbb/move_outage_oldtx_off`. Baseline: 0 of 80
instructions missed. Overlap 509–570 ms.

| Moves | Flip-flop | Sequence per move | Outage | When |
|---|---|---|---|---|
| 1, 3, 5, 7, 9 (leaf1 → leaf2) | **none** | **+1** (leaf2 local 1, 3, 5, 7, 9) | 9, 33, 17, 23, 37 ms | at the start of the move only |
| 2, 4, 6, 8, 10 (leaf2 → leaf1) | none | +1 | 13, 38, 24, 36, 68 ms | at the start of the move only |

- **The flip-flop is gone.** Sequence numbers rose by exactly 1 per move,
  against +3 on every leaf1 → leaf2 move in the two runs with the old link
  open (10 of 10 moves). That confirms the robot's replies on its old link
  as the cause. It matches lostone's bond-based MBB, which never
  flip-flopped ([teammate_repos_mbb.md](teammate_repos_mbb.md)).
- **No outage when the old link goes off.** The 91–184 ms outages of the
  leaf1 → leaf2 moves are gone. On every move the only failed probes fall
  in one window at the start of the move.
- **That start-of-move outage was caused by the test.** It began right
  after the switch started (+16 to +45 ms) and ended at the robot's
  `t_on`, within about 10 ms (move 7: 20 ms). The agent dropped the old
  link's egress in the first `tc` call, but the robot's default route still
  pointed out the old link until the `ip` call finished, so its replies
  were dropped for that long (9–68 ms; 2 instructions missed in total, none
  over budget). A bond switches transmit in one step. The agent now drops
  the old link's egress only after the IP, route and first ARP have moved
  (step 41). This run's outage figures shouldn't be used as the fabric's.
- **The IP was learned on every move**, with no flip to slow it down. On
  moves to leaf2: IP at +306 to +518 ms, leaf5 `/32` via leaf2 at +474 to
  +704 ms (+1054 to +1280 ms in the previous run). On moves to leaf1: IP at
  +657 to +780 ms, `/32` at +853 to +1008 ms (about the same as before).
- No sign of leaf1's own entry failing early. On move 1, leaf1 swapped its
  local entry for zebra's remote copy at +422 ms, as in the earlier runs.
- **This run's raw files are gone.** The rerun below was saved into the same
  folder, and the earlier top-level files are no longer there. The figures
  above survive only in this doc and step 40.

### Robot silent on its old link, with the command order fixed

Same settings again (`mbb`, 0.5 s overlap, 30 re-ARPs, DAD off, 10 moves,
`mbb_old_tx: off`), run after the agent fix in step 41. Now the robot's IP,
default route and first ARP move to the new link before the old link stops
sending. One run, saved in
`~/packet_captures/mbb/move_outage_oldtx_off/bgp_evpn_capstone.test_evpn_capstone_move_outage/`.
Baseline: 0 of 74 instructions missed. The robot joined the new link at
+39 to +97 ms and left the old one at +586 to +662 ms (overlap 511–584 ms).

| Moves | Outage | Probes failed | Instructions missed | Flip-flop | Sequence |
|---|---|---|---|---|---|
| 1, 3, 5, 7, 9 (leaf1 → leaf2) | **0, 7, 0, 0, 0 ms** | 0, 1, 0, 0, 0 | 0 | none | +1 |
| 2, 4, 6, 8, 10 (leaf2 → leaf1) | **0** | 0 | 0 | none | +1 |

- **Make-before-break worked with no outage on 9 of 10 moves,** in both
  directions. Across the 10 moves, 1 of about 14,200 probes failed and no
  instruction was missed. The new leaf's local sequence was 1, 2, …, 10
  (+1 per move), and no leaf flagged a duplicate. Only the new leaf ever
  learned the robot's MAC on its port.
- **The start-of-move outage of the previous run is gone,** which confirms
  it came from the agent's command order.
- **The one failed probe (move 3, +428 ms, 7 ms) came from the fabric.**
  leaf5 withdrew the robot's `/32` at +424.0 ms and fell back to the subnet
  route. The controller's traffic then reached leaf2, whose remote entry for
  the robot had been removed at +362.9 ms (the old leaf's MAC+IP withdraw).
  leaf2 had to ARP for the robot (`REACHABLE` at +435.5 ms), and one probe
  was lost in that gap. This is the IP-learning problem's knock-on: the
  robot's first ARP was ignored while zebra's `NOARP` entry was in place.
  On every leaf1 → leaf2 move leaf2 resolved the robot 5.5–16.6 ms after the
  `/32` was withdrawn; only move 3 lost a probe in that window.
- **On moves to leaf1, the IP came from a later ARP:** 300–351 ms after
  leaf5 withdrew the `/32` (+709 to +775 ms), with no loss. As in earlier
  runs, the controller's traffic presumably kept going through leaf2, which
  still had its own entry (inferred; leaf5's subnet-route next hop isn't
  recorded).
- **leaf5 had the `/32` back via the new leaf** at +589 to +661 ms on moves
  to leaf2 and +895 to +987 ms on moves to leaf1.
- One run of 10 moves with one robot. Repeats, an overlap sweep and more
  robots are still to do.

### Robot silent on its old link, 50 moves

Same settings as the previous section, with 50 moves instead of 10
(`results.json` `settings`: `mbb`, 0.5 s overlap, `mbb_old_tx: off`,
30 re-ARPs at 0.1 s, DAD off, 15 s gap, one robot, leaf1 ↔ leaf2). The test
and agent are unchanged since that run. One run, in
`~/packet_captures/mbb/move_outage_50mv`. Baseline: 0 of 76 instructions
missed. The robot joined the new link at +18 to +131 ms and left the old one
at +546 to +710 ms (overlap 511–657 ms).

| Moves | Moves with loss | Outage on those moves | Probes failed | Instructions missed | Flip-flop | Sequence |
|---|---|---|---|---|---|---|
| 25 × leaf1 → leaf2 | 5 (moves 5, 17, 31, 33, 43) | 9.3, 2.0, 10.1, 8.6, 7.9 ms | 1 each | 0 | none | +1 |
| 25 × leaf2 → leaf1 | 1 (move 18, see below) | 493.9 ms as computed; a test artefact | 1 | 0 | none | +1 |

- **The no-outage result holds over 50 moves.** 6 of 71,752 probes failed
  and 0 of 7,177 instructions were missed. After every move the new leaf's
  local sequence equalled the move number (1 … 50) and every other leaf's
  remote sequence matched. No leaf flagged a duplicate.
- **The leaf1 → leaf2 losses are the same knock-on as move 3 of the previous
  run.** Each lost exactly one probe, sent 2.4–46 ms after leaf5 withdrew the
  `/32` and answered again just before leaf2 learned the robot's IP as
  `REACHABLE` (leaf2 ARPed for it itself). leaf2 learned it as `REACHABLE`
  on all 25 leaf1 → leaf2 moves, 4.0–55.6 ms after the withdrawal. So the
  window opens on every such move, and a probe was lost in it on 5 of 25
  (20%). How long the window lasted didn't predict the loss: losses came at
  13.4–55.6 ms, and moves with 41.7 and 48.2 ms lost nothing.
- **Move 18's 494 ms is not a fabric outage.** The one failed probe was sent
  at +4,071.8 ms, and the next probe the controller sent was at
  +4,565.7 ms. The test counts the outage from failed probe to next good
  probe (`_analyze`, `test_evpn_capstone_move_outage.py:1105-1131`). By
  then the fabric had settled: leaf5 had the `/32` via leaf1 at +1,062.6 ms,
  and no kernel event about the robot was logged between +1,062.6 and
  +6,434.7 ms. The move window holds 1,377 probes against 1,396–1,468 in the
  other moves, so about 60 probes (≈0.5 s at 10 ms) were never sent.
  The stream sender skips missed slots instead of catching up
  (`move_outage_traffic.py:76-79`). So the controller's sender stalled for
  about 0.5 s. The failed probe was probably answered but read late, after
  that stall. That's inferred; per-probe raw data isn't saved, so it can't
  be checked.
- **The direction asymmetry is unchanged.** leaf2 → leaf1 moves learned
  the IP 214–407 ms after the withdrawal, as `STALE` from a flooded ARP,
  with no fabric loss. As in earlier runs, the controller's traffic
  presumably kept going through leaf2, which still had its own entry
  (inferred, not captured).
- One run, one robot, 15 s gap. The gap and robot count are still untested
  at this setting.

### Robot silent on its old link, 50 moves at a 5 s gap

Same as the previous section, but with `MOVE_OUTAGE_GAP=5` and
`MOVE_OUTAGE_REPLAY_SLOWDOWN=1` (no slow-motion replay, which would not
fit in 5 s). `results.json` `settings`: `gap_s: 5.0`, everything else
unchanged. One run, in `~/packet_captures/mbb/move_outage_50mv_5s`.
Baseline: 0 of 79 instructions missed. Moves started 5.11–5.23 s apart
(mean 5.15 s). The robot joined the new link at +15 to +109 ms and left the
old one at +528 to +648 ms (overlap 508–572 ms).

| Moves | Moves with loss | Outage on those moves | Probes failed | Instructions missed | Flip-flop | Sequence |
|---|---|---|---|---|---|---|
| 25 × leaf1 → leaf2 | 4 (moves 15, 25, 27, 29) | 11.0, 11.7, 7.2, 11.3 ms | 1 each | 0 | none | +1 |
| 25 × leaf2 → leaf1 | 0 | – | 0 | 0 | none | +1 |

- **Moving three times as often changed nothing measurable.** 4 of 23,865
  probes failed and 0 of 2,384 instructions were missed. After every move
  the new leaf's local sequence equalled the move number (1 … 50), every
  other leaf's remote sequence matched, and no leaf flagged a duplicate.
- **The losses are the same knock-on as at 15 s:** 4 of 25 leaf1 → leaf2
  moves (16%), against 5 of 25 (20%) at 15 s. In each one, the lost probe
  was sent after leaf5 withdrew the `/32`, and probes got through again just
  before leaf2 learned the robot's IP.
- **No sender stall like move 18 of the 15 s run.** No failed probe falls
  outside the withdrawal-to-IP-learned window.
- **One slow handover with no loss (move 2, leaf2 → leaf1).** The MAC moved
  as usual (all leaves pointed it at leaf1 by +176 ms). But at +340 ms leaf5
  re-installed the `/32` via **leaf2**, the old leaf, with a new next-hop
  ID. The old leaf's IP entries were removed only at +3,262 ms, and leaf5
  withdrew the `/32` at +3,313 ms and had it via leaf1 at +3,419 ms. The
  test's EVPN snapshot at about +2 s confirms the in-between state: the MAC
  was local on leaf1 with sequence 2, and leaf5's `/32` pointed at
  10.0.0.2 ("Last update 00:00:02 ago"). Traffic kept flowing, presumably
  leaf5 → leaf2 → VXLAN → leaf1, since leaf2's MAC entry pointed at leaf1.
  Every other leaf2 → leaf1 move had the withdrawal at +302 to +526 ms. No
  move in the earlier runs (10, 10, 10 and 50 moves) had it later than
  1 s. Why leaf2 kept advertising its MAC+IP route for about 3 s isn't
  known: the leaves' FRR logs only show the snapshot's vtysh commands (no
  BGP or zebra debugs were on).
- One run, one robot. More robots, and gaps short enough for moves to
  overlap, are still untested. The re-ARPs start only after the old link
  goes off (`move_outage_traffic.py`, `run_agent`), so they end about 3 s
  after that: +3.53 to +3.65 s in this run and +3.55 to +3.71 s at 15 s.
  Below about 4 s, a move starts while the previous move's re-ARPs are
  still running. The test can't go below about 2 s plus the EVPN snapshot
  time with one robot either, because `_run_move` always sleeps 2 s
  (`REPLAY_AFTER`) and then takes the snapshot before the next move can
  start.

### Table updates per move, against the 35,000/s limit

*Superseded limit: the lead later said the limit is 25,000/s and applies to the
routing table only. See the "Limit update" paragraph at the top. The
percentages in this and the following sections use the earlier 35,000/s
reading.*

Counted from the `ip monitor` and `bridge monitor` logs each leaf already
saves (`move_outage/leafN_ip.log`, `leafN_fdb.log`), split into per-move
windows. No new run. These logs repeat one change as several notifications
(for example the bridge and VXLAN copies of a MAC entry, and FDB entries in
both monitors), so each entry is counted only when its value changes:

- **Route:** an add or delete of the robot's `/32` in VRF table 500.
- **Neighbor:** the robot's IP entry being removed, or becoming local or
  remote. Reachability-only state changes aren't counted.
- **MAC:** the robot's MAC changing location (local port or remote VTEP).
- **VTEP next hop:** a `10.0.0.x` entry on `br500` being added or removed.

Updates per move, 50 moves, robot silent on its old link, 15 s gap (the 5 s
gap gave the same averages to within 0.02):

| Leaf | Route | Neighbor | MAC | VTEP next hop | Route + neighbor + MAC | All four |
|---|---|---|---|---|---|---|
| leaf1, leaf2 (in the move) | 1.00 | 1.5 | 1.00 | 1.0 | 3.5 | 4.5 |
| leaf3, leaf4 (bystanders) | 2.00 | 2.50 | 1.00 | 1.98 | **5.50** | **7.48** |
| leaf5 (L3 only) | 2.00 | 0 | 0 | 0 | 2.00 | 2.00 |

Against the limit, for a bystander leaf, at the large warehouse's assumed
2,500 moves per second (5,000 access points, 50,000 robots, 3 moves per
robot per minute; see the target-scale table in
[reproduction_next_steps.md](reproduction_next_steps.md)):

| What counts as a modification | Per move | Updates/s at 2,500 moves/s | Share of 35,000 | Moves/s at the limit |
|---|---|---|---|---|
| Routes only | 2 | 5,000 | 14% | 17,500 |
| Route + neighbor + MAC | 5.5 | 13,750 | 39% | 6,364 |
| All four | 7.48 | 18,700 | 53% | 4,679 |
| All four, worst single move seen (5 s run) | 9 | 22,500 | 64% | 3,889 |
| All four, **robot still sending on its old link** (10-move run, leaf4) | 13.4 | 33,500 | **96%** | 2,612 |
| Same, worst single move | 20 | 50,000 | **143%** | 1,750 |

- **The flip-flop is the main threat to the limit.** Keeping the robot silent
  on its old link cuts a bystander's average from 13.4 to 7.48 updates per
  move. The flip-flop figures come from one 10-move run.
- **A move is not one update.** Each bystander deletes the `/32` and adds it
  back (2 changes) rather than replacing it in one.

What these numbers can't yet show:
- **What the 35,000 counts is undefined here.** Linux table notifications are
  not the same as hardware writes. The lead should confirm which rows apply.
- **VTEP next-hop churn is probably inflated.** The robot is the only host
  using its VTEP in VRF 500, so that state is torn down and rebuilt on each
  move. With other robots on the same leaf it would likely stay. That's
  untested.
- **Next-hop objects aren't counted.** The monitors don't include
  `ip monitor nexthop`, though routes change `nhid`.
- **BGP messages and packets per move aren't recorded.** There are no packet
  captures or BGP counters in these runs. The test now has counters for BGP
  UPDATEs, next-hop objects and ARP (step 45), but no run has used them yet.
- **One robot, five leaves.** Scaling to 2,500 moves/s assumes every leaf
  handles every move, moves are evenly spread (no bursts), and the count per
  move doesn't change with more robots.

### Counts with 5 robots (first run with the counters)

Settings from `results.json`: `mbb`, 0.5 s overlap, `mbb_old_tx: off`,
30 re-ARPs, DAD off, 5 robots, 20 moves each (100 moves), each robot moving
every 5 s and staggered by 1 s. One run, in
`~/packet_captures/mbb/move_counts_5robots_probe_stream_cut`. Every robot's sequence rose by
1 per move, and no leaf flagged a duplicate.

Table changes per move:

| Leaf | Route | Neighbor | MAC | VTEP next hop | Next-hop objects | Route + neighbor + MAC | Worst move |
|---|---|---|---|---|---|---|---|
| leaf1 | 1.04 | 1.48 | 1.00 | 0 | 0.01 | 3.52 | 5 |
| leaf2 | 1.01 | 1.47 | 1.00 | 0 | 0.01 | 3.48 | 5 |
| leaf3 | 2.02 | 2.67 | 1.00 | 0 | 0.01 | **5.69** | 7 |
| leaf4 | 2.03 | 2.66 | 1.00 | 0 | 0.01 | **5.69** | 7 |
| leaf5 | 2.05 | 0 | 0 | 0 | 0.01 | 2.05 | 3 |

Against the 35,000/s limit at the large warehouse's assumed 2,500 moves/s:

| What counts as a modification | Per move (busiest leaf) | Updates/s | Share | Moves/s at the limit |
|---|---|---|---|---|
| Routes only | 2.05 | 5,125 | 15% | 17,073 |
| Route + neighbor + MAC | 5.69 | 14,225 | 41% | 6,151 |
| Everything counted | 5.70 | 14,250 | 41% | 6,140 |
| Every move at this run's worst (route + neighbor + MAC) | 7 | 17,500 | 50% | 5,000 |

- **The VTEP next-hop churn came from having one robot.** It was 1.98 per
  move on a bystander with one robot and 0 with five. The 53% figure from the
  one-robot runs overstated the load, and about 41% is the better estimate.
- **Next-hop objects barely change** (0.01 per move).
- **BGP UPDATE messages per move:** each leaf sent 6.10 and received 6.09;
  each spine received 15.25 and sent 15.20–15.25. Leaf totals match spine
  totals (3,050 sent by leaves, 3,050 received by spines; 3,045 sent by
  spines, 3,045 received by leaves). No UPDATEs were seen in the baseline.
  leaf5 has no robots but sends as many as leaf1. Those are most likely
  routes relayed from one spine to the other, which the receiving spine
  would drop because both are AS 65000 (`spine1/frr.conf:8`,
  `spine2/frr.conf:8`). Confirming it needs a capture of the UPDATEs.
- **ARP amplification:** the robots sent 32.67 ARPs per move, of which 31
  are the test's configured ARPs. Each one led to **5.87 VXLAN packets** into
  the fabric and **12.9 frames** out of robot access ports. The second figure
  includes ports whose robot's radio is off. The absolute ARP count is a test
  setting; the multipliers are the useful part. They fit 3 flood copies plus
  3 gateway replies from other leaves, and 9 other robot ports plus 4 gateway
  replies, but that breakdown is inferred.

**New finding: which leaf the subnet route picks decides which robots lose
traffic.**

| Robots | Moves the probes fully covered | Moves with loss | Moves where leaf4 used its entry for the robot |
|---|---|---|---|
| robot1, robot2, robot4 | 56 | 0 | 0 |
| robot3, robot5 | 36 | 36 | 36 |

**The run failed at the end** (`robot4 move 19: no probes were sent`, in
`exec.log`). Each robot's probe stream had a fixed 120 s duration, but the
counter snapshots pushed the first move to 23.5 s after the streams started.
The streams stopped partway through the last moves: 8 moves (robot3–5 move 19,
all robots' move 20) had no probes at or after the move, and robot1 and robot2
move 19 had partial windows. The table above leaves those 8 out. The results
were saved before the failing assert. Table and BGP counts don't depend on
the probes. Counts driven by traffic do: leaf ARP requests and leaf4's
`DELAY` entries are missing for those 8 moves. The test now runs the streams
until teardown.

Every covered move matches: a move lost instructions exactly when leaf4, a bystander,
put its entry for that robot into `DELAY`, meaning it had just used it to
forward traffic. The likely path is that once leaf5 withdraws the `/32`, its
subnet route hashes robot3's and robot5's traffic to leaf4, which has no entry
for the robot until it hears a flooded ARP. Robots 1, 2 and 4 instead land on
leaf1 or leaf2 (their only `REACHABLE` entries in most moves). leaf5's subnet
next-hop group and the ARP exchange on leaf4 aren't captured, so the hash and
the reason leaf4 can't resolve the robot are inferred. **This corrects the
earlier reading that the subnet route "always lands on leaf2":** that held
only for robot1's address. The one-robot runs couldn't show this case. How
many probes are lost per move depends on timing, so only the pattern of which
moves are affected is evidence.

**Working hypothesis (step 46), not yet shown.** Three facts come from the
saved run and test: leaf5's subnet route has a four-member next-hop group
(`id 28 group 29/30/31/32`); every leaf's SVI shares one anycast gateway IP
and MAC; and leaf4 sent 111 more VXLAN ARP packets than leaf3, which equals
37 lossy moves × 3 flood copies. The hypothesis is that leaf4's ARP request
carries the shared MAC, so the robot's reply stops at the robot's own leaf
and never reaches leaf4. leaf4 can then only learn the robot from a later
flooded ARP. The test now has counters that can confirm or rule this out: it
predicts robot replies at the access ports and **0** of them arriving over
VXLAN.

### 5 robots again, with the gateway ARP counters

Same settings as the previous section, after the probe-stream fix. One run, in
`~/packet_captures/mbb/move_counts_5robots_gwarp`. It passed: every move had
probes (at least 467), the baseline missed none, sequence rose by 1 per move,
and no leaf flagged a duplicate.

- **Counts repeat the previous run:** busiest leaf 2.00 route changes and 5.65
  route + neighbor + MAC changes per move (14% and 40% of the limit at 2,500
  moves/s), worst move 6. VTEP next-hop and next-hop object changes were 0.
  BGP: 6.00 UPDATE messages sent and received per leaf per move, 15.00 per
  spine. ARP per move is within 0.6 of the previous run.
- **Loss by robot:** robot3 and robot5 lost traffic on **20 of 20** moves
  each; robots 1, 2 and 4 on **0 of 20** each. It's the same robots as the
  previous run.
- **leaf5's subnet route is a four-way split across leaf1–leaf4:**
  `ip nexthop show` on leaf5 has `id 34 group 35/36/37/38`, with 35–38 via
  10.0.0.1–10.0.0.4. This confirms the earlier inference.
- **leaf4 asked for the robot and never got an answer.** Leaves' own ARP
  requests, whole run:

| Leaf | robot1 | robot2 | robot3 | robot4 | robot5 | `REACHABLE` entries for those robots afterwards |
|---|---|---|---|---|---|---|
| leaf1 | 0 | 10 | 2 | 0 | 3 | robot2 10, robot3 2, robot5 2 |
| leaf2 | 10 | 0 | 0 | 10 | 0 | robot1 10, robot4 11 |
| leaf3 | 0 | 0 | 0 | 0 | 0 | – |
| leaf4 | 0 | 0 | **20** | 0 | **20** | **none** (only 20 + 20 `DELAY`) |

  leaf4 sent exactly one ARP request per move, only for the two robots that
  lost traffic. `REACHABLE` means a leaf got a reply to its own ARP. leaf1
  and leaf2, asking for robots attached to themselves, got one almost every
  time. leaf4 got none in 40 requests. It only learned the robot later, as a
  `DELAY` entry from one of the robot's flooded ARPs. The VXLAN-side counter
  saw **0** ARP replies to the gateway MAC arriving at any leaf.
- **Still open: did the robot reply, and where did the reply go?** The counter
  for robot replies at the access ports read 0 everywhere, even though leaf1
  and leaf2 clearly got replies. It was broken: it sat behind the port's
  all-ARP counter, whose `action ok` ends classification. All counting
  filters now use `action continue` (checked on a veth pair). A rerun can
  show whether robots reply to leaf4's requests at their own leaf's port.

So the evidence now shows the mechanism up to the last step. Fallback traffic
lands on leaf4; leaf4 ARPs for the robot from the shared gateway address;
nothing comes back to leaf4. That the robot's own leaf keeps the reply,
because it owns the same MAC, is still inferred.

**Rerun with the fixed reply counter** (`~/packet_captures/mbb/move_counts_5robots`,
passed, same settings). Table, BGP and ARP counts were the same as the run
before to within 0.05 per move. Robots 3 and 5 again lost traffic on 20 of 20
moves each, and robots 1, 2 and 4 on 0 of 20. leaf4 again sent exactly 20 + 20
requests for robots 3 and 5 and got no `REACHABLE` entry.

| | leaf1's robot ports | leaf2's robot ports |
|---|---|---|
| Robot ARP replies to the gateway MAC (measured) | **33** | **41** |
| Replies to the leaf's own requests (leaf1: robot2 10; leaf2: robot1 10, robot4 10) | 10 | 20 |
| Replies to leaf4's requests, if the robot answered each one at its current leaf (robots 3 and 5 were on each leaf after 10 of their 20 moves each) | 20 | 20 |
| Left over | 3 | 1 |

Replies to the gateway MAC that crossed VXLAN to any leaf: **0**.

**The mechanism is shown.** The robots did answer leaf4: the measured replies
match the requests to within 4. The extra 4 are probably replies to unicast
reachability checks, which don't leave the leaf and so aren't in the request
counter; that's inferred. Each reply was addressed to the gateway MAC and
entered the robot's own leaf, and none of them left that leaf over VXLAN. So
leaf4 never got its answers. The counters are per leaf, not per robot, so the
20/20 split of leaf4's replies is matched by the totals rather than seen
directly. What exactly the robot's leaf does with the reply (hands it to its
own SVI, or drops it) isn't measured. Either way, the result is that a
bystander leaf can't resolve a robot behind another leaf while every leaf
shares the gateway's IP and MAC.

### VXLAN data-plane learning on (5 robots)

Same settings as the gateway-ARP runs, with `VXLAN_LEARNING=on` (`results.json`:
`vxlan_learning: true`), in `test_evpn_capstone_move_counts.py`. One run,
passed, in `~/packet_captures/mbb/move_counts_5robots_learning_on`.

- **The counts didn't change.** The busiest leaf (leaf3) made 2.00 route
  changes and 5.65 route + neighbor + MAC changes per move, the same as with
  learning off. BGP was 6.00 UPDATEs per leaf and 15.00 per spine. VXLAN
  ARP copies from leaf1 and leaf2 rose by about 1 per move (64.4 against
  63.3).
- **The loss pattern didn't change.** Robots 3 and 5 lost traffic on 20 of 20
  moves each, and robots 1, 2 and 4 on 0 of 20. leaf4 sent the same 20 + 20
  ARP requests and got no replies (0 crossed VXLAN). Data-plane learning
  tells a leaf which port a MAC is behind; it doesn't help a leaf learn which
  MAC an IP has, which is what fails on leaf4.
- **The old leaf writes the robot's MAC twice.** On leaf1 and leaf2, each
  move where the leaf was the old leaf shows a data-plane entry
  (`dev vni1000 master br1000`, no `extern_learn`) followed by EVPN's
  `extern_learn` entry (50 data-plane entries on each). With learning off
  there were none. leaf3 and leaf4, whose entries were already EVPN's
  `extern_learn` ones, had none either. `move_counters.py` only counts a
  change of location, so this second write wasn't in its MAC column at
  first. It now counts a rewrite by a different writer too. Recounted, leaf1
  and leaf2 make 1.50 MAC and about 3.98 route + neighbor + MAC changes per
  move with learning on, against 1.00 and 3.48 with it off. The busiest leaf
  (leaf3, 5.65) and the share of the limit (40%) don't change. Recounts of
  the learning-off runs are unchanged.

### Prototype: zebra keeps the IP when only the MAC moved (step 55, zebra half)

A change in `zebra_evpn_rem_macip_del` (`zebra/zebra_evpn.c`): when the old
leaf withdraws a robot's MAC+IP route but the robot's MAC already points at
another leaf, zebra keeps the remote neighbor entry instead of deleting it.
Not upstream; no timer; switched by `#ifdef CAPSTONE_KEEP_MOVED_NEIGH` (on).
One run with the baseline's settings (MBB, 5 robots, 20 moves each, learning
off), passed, in
`~/packet_captures/mbb/move_counts_5robots_zebra_keep_neigh_entry`. Baseline:
`move_counts_5robots` (stock FRR; the tree had no other FRR
changes).

| Per move | Stock | zebra change |
|---|---|---|
| leaf3, leaf4: route / neighbor / MAC | 2.00 / 2.65 / 1.00 | 2.00 / **0** / 1.00 |
| leaf3, leaf4: total (worst move) | 5.65 (6) | **3.00** (3) |
| leaf1, leaf2: total | 3.48 / 3.47 | 3.45 / 3.47 |
| leaf5: total | 2.00 | 2.00 |
| Robots losing traffic | robots 3 and 5, every move | **1 move in 100** (robot3 move 6, a different case) |
| leaf4 ARP requests for robots | 40 (20 + 20), none answered | **0** |
| BGP UPDATEs per leaf / spine | 6.00 / 15.00 | 6.00 / 15.00 |

- **Leaves the robot isn't on make no neighbor changes at all.** leaf3's and
  leaf4's monitor logs show no event for any robot IP during the 100 moves,
  only deletes at teardown. The expected one update per move, when the new
  leaf advertises MAC+IP, left no visible kernel change.
- **The fallback traffic loss is gone.** leaf5 still drops and re-adds the
  `/32` (2 route changes per move), so traffic still falls back to the subnet
  route and still lands on leaf4 for robots 3 and 5. But leaf4 now keeps its
  entry for the robot, so it doesn't need to ARP; it bridges the traffic to
  the robot's new leaf.
- **One move lost traffic in a different way.** In robot3's move 6 (11 of 488
  probes, 1 instruction), leaf5 never withdrew the `/32`, the only such move
  in 700 five-robot moves so far: the new leaf (leaf1) advertised the robot's
  IP early, and leaf5 replaced the route in one change. Meanwhile leaf2
  routed the `/32` to leaf1 (+280.7 ms) while leaf1 still routed it to leaf2
  (deleted at +387.0 ms), so traffic looped between them; the loss ran from
  +286 to +401 ms. Why leaf1 advertised early, and whether the zebra change
  played a part, isn't known: the change only acts where the robot's MAC is
  remote, and zebra debugging was off.
- **Busiest leaf in this lab:** leaf2 at 3.47 per move (25% of the limit at
  2,500 moves/s), down from 5.65 (40%). In a fabric with many access points,
  nearly every move is one where a given leaf isn't the robot's old or new
  leaf, so the 3.00 per move on leaf3/leaf4 (21%) is the figure that scales.
- **Still to do:** the bgpd half, to turn the route's delete-and-add into one
  update (leaf3, leaf4 and leaf5: 2 → 1). zebra debugging was off, so the
  new code's log line wasn't captured; the evidence is the change in
  behaviour.

### 9 leaves and 10 robots, zebra change on (step 47)

`LEAVES=9 ROBOTS=10`, 20 moves each (200 moves), MBB, learning off, with
`CAPSTONE_KEEP_MOVED_NEIGH` on. One run, passed, in
`~/packet_captures/mbb/move_counts_9leaves_10robots_zebra_keep_neigh_entry`.
Robots still move between leaf1 and leaf2, so 6 of the 8 robot-VNI leaves
(leaf3, 4, 6, 7, 8, 9) never have a robot attached. leaf5's subnet route
spreads over all 8 (`group 28/29/30/39/63/74/98/99`).

Stock run with the same settings (`#define` off):
`~/packet_captures/mbb/move_counts_9leaves_10robots`, passed.

| Per move | 5 leaves, zebra change | 9 leaves, stock | 9 leaves, zebra change |
|---|---|---|---|
| Leaves without robots: route / neighbor / MAC | 2.00 / 0 / 1.00 | 2.02–2.04 / 2.88 / 1.00 | 2.00–2.01 / 0 / 1.00 |
| Leaves without robots: total (worst move) | 3.00 (3) | 5.91–5.92 (7) | 3.00–3.01 (4) |
| leaf1 / leaf2 | 3.45 / 3.47 | 3.48 / 3.48 | 3.47 / 3.48 |
| leaf5 | 2.00 | 2.04 | 2.01 |
| BGP UPDATEs per leaf / spine | 6.00 / 15.00 | 6.04 / 27.18 | 6.04 / 27.18 |
| ARP requests from leaves without robots (whole run) | 0 | 159, none answered | 0 |
| Robots losing traffic | – | **9 of 10, every move** | none (1 loop-case move) |
| Moves with loss | 1 of 100 | 180 of 200 | 1 of 200 |

- **The cost per leaf doesn't grow with the fabric.** Each of the 6 leaves
  without robots made the same 3 changes per move as leaf3 and leaf4 did with
  5 leaves. Only the spines' BGP load grew, because each spine now talks to
  9 leaves.
- **Stock FRR loses traffic for 9 of 10 robots; the zebra change for none.**
  With stock FRR, leaf3 (robots 1, 4, 6, 9), leaf4 (8), leaf6 (7, 10) and
  leaf8 (3, 5) each ARPed once per move for the robots whose fallback landed
  on them, and got no answer. Only robot2, whose fallback lands on leaf1,
  was unaffected. With the change, none of those leaves ever ARPed. The
  prediction was about 6 in 8; the hash put only 1 of 10 on an attached leaf.
- **The loop case came back.** The only lossy move, robot3 move 12 (leaf2 →
  leaf1, 11 probes, 1 instruction, +191 to +305 ms), is again a move where
  leaf5 never withdrew the `/32` and the new leaf advertised the robot's IP
  early. It's the same pattern as robot3 move 6 in the 5-robot zebra run.
  The stock 9-leaf run had one too (robot1 move 11, leaf1 → leaf2, 10
  probes), so it's an existing FRR race, not caused by the change.

### Scaling ladder, stock FRR (step 58)

`scale_ladder.sh stock`, zebra change off, 9 leaves (the run started before
the switch to 5), MBB, DAD off, robot behaviour as agreed realistic (one ARP
on joining the new leaf, old link silent during the overlap). Results were in
`tests/topotests/bgp_evpn_capstone/scale_runs/stock_*`; all steps passed.
The next stock ladder run replaced those raw files, so the figures below are
the record. Step numbers follow the current five-step ladder.

| Step | Moves | Lost traffic | Never recovered | Started without leaf5's `/32` | Extra seq bumps | Route changes per move, leaf without robots |
|---|---|---|---|---|---|---|
| 1. 10 robots, 5 s | 200 | 189 | 90 | 99 | 0 | 1.50 |
| 2. 20 robots, 5 s | 400 | 372 | 176 | 197 | 0 | 1.57 |
| 3. 20 robots, 3 s | 400 | 375 | 178 | 198 | 0 | 1.52 |
| 4. 10 robots, 60 moves | 600 | 568 | 270 | 299 | 0 | 1.51 |
| 5. 32 robots, 3 s | 640 | 622 | 308 | 312 | 0 | 1.54 |

Step 5's real gap can't be checked (the raw files are gone). The same harness
ran the shared-subnet ladder's 32-robot, 3 s step at a median 9.2 s between a
robot's moves, so this step may also have run slower than 3 s.

- **Mobility falls apart without re-ARPs.** When the robot sends only its one
  ARP on joining the new leaf, about half of all moves never recover before
  the robot moves again. For most robots it alternates: a move to the other
  leaf leaves leaf5 without the robot's `/32` (robot1's move 1: withdrawn at
  +355.5 ms, not back by the end of the window, 452 of 486 probes lost), and
  the move back starts without the `/32` but recovers (robot1's move 2: leaf5
  routes the `/32` to leaf1 at +306.4 ms). Robots whose fallback traffic lands
  on a leaf they're attached to are mostly unaffected. The share doesn't grow
  with robots, move rate or moves per robot: it's the IP-learning problem
  plus the anycast ARP problem, not load.
- **Why, inferred:** the robot's only ARP reaches the new leaf while it still
  holds zebra's `NOARP` copy, so it's ignored, and nothing else teaches the new
  leaf the IP; on the way back, the previous leaf still has its own entry. A
  real robot would stay unreachable until it next ARPs.
- **Against 25,000 routing-table changes per second per router:** about 1.5
  changes per move on a leaf without robots (stuck moves never add the `/32`
  back), so about 3,900 per second (15%) at 2,500 moves/s, worst move 4
  (10,000/s, 40%). Mobility falls apart through reachability, not through the
  routing-table limit.
- **Removed from the ladder (context only, not evidence):** this run also had
  a step with the robot answering ARP on its old link during the overlap
  (`MBB_OLD_TX=on`, 30 re-ARPs). The user ruled that forced, undesired
  behaviour out of the tests. For the record: the MAC flip-flopped on 180 of
  200 moves, every move recovered, and leaves without robots made 4.00
  routing-table changes per move (worst 6).

### Scaling ladder, controller-initiated moves, stock FRR, 5 leaves (steps 58 and 59)

`scale_ladder.sh stock` with `test_evpn_capstone_ctrlr_mv_init.py`: the
controller sends each robot its move command over the network (3 attempts,
1 s apart), and a robot that gets no command stays where it is. Zebra change
off, 5 leaves, MBB, DAD off, robot behaviour as agreed realistic (one ARP on
joining the new leaf, old link silent during the overlap, no traffic of its
own). Results in `tests/topotests/bgp_evpn_capstone/scale_runs/stock_*`; all
steps passed. Step numbers follow the current five-step ladder.

| Step | Moves | Commands lost | Never recovered | Robots stuck by the end | Never got another command after the first loss | Route changes per move, leaf without robots |
|---|---|---|---|---|---|---|
| 1. 10 robots, 5 s | 200 | 114 | 120 | 6 of 10 | all 6 | 0.63 |
| 2. 20 robots, 5 s | 400 | 230 | 245 | 15 of 20 | all 15 | 0.62 |
| 3. 20 robots, 3 s | 400 | 270 | 284 | 16 of 20 | all 16 | 0.47 |
| 4. 10 robots, 60 moves | 600 | 429 | 439 | 9 of 10 | all 9 | 0.42 |
| 5. 32 robots, 3 s | 640 | 585 | 614 | **32 of 32** | all 32 | 0.11 |

Step 5's real gap can't be checked (the raw files are gone). The same harness
ran the shared-subnet ladder's 32-robot, 3 s step at a median 9.2 s between a
robot's moves, so this step may also have run slower than 3 s.

- **Mobility stops for good.** Once a move leaves a robot unreachable (the
  `/32` withdrawn and not re-learned, as in the harness-driven ladder), the
  controller's next command can't reach it. The robot stays on its leaf, still
  unreachable, and no later command gets through: none of the stuck robots
  ever got another command through. Example, step 5, robot1: moves 1–3 fine;
  move 4 (leaf2 → leaf1) delivered, but leaf5 withdrew the `/32` at +312.5 ms
  and it never came back; move 5's command was lost after 3 attempts, and so
  was every one after it.
- **It gets worse with more robots, more moves and faster moves:** 6 of 10
  robots stuck after 20 moves, 9 of 10 after 60, 15–16 of 20, and all 32 of
  32 at 3 s, most of them at their second move. With harness-driven moves
  the same failure was temporary (the robot recovered by moving back); here
  it's permanent, because moving needs the network that has lost the robot.
- Routing-table changes per move fall (0.11–0.63 on a leaf without robots)
  because stuck robots stop moving. Mobility falls apart through
  reachability well before the routing-table limit comes into play.
- **Removed from the ladder (context only, not evidence):** the run also had
  the forced old-link step (`MBB_OLD_TX=on`, 30 re-ARPs), since ruled out as
  undesired behaviour. For the record: the MAC flip-flopped on 133 of 200
  moves, no command was lost, and leaves without robots made 3.77
  routing-table changes per move (worst 7).
- **Caveats:** the robot sends one ARP on joining and no traffic of its own,
  which the user confirmed as the realistic robot for now; a robot that sent
  its own traffic might be found again. The folders in `scale_runs/` use the
  five-step names (`stock_1_…` to `stock_5_…`); the old-link step is in
  `stock_context_oldtx_on_10r_gap5`. Why a few robots that had moved fine got stuck later
  (for example robot1 at move 18 with 20 robots) isn't analyzed yet. The
  9-leaf, harness-driven stock results above were replaced in `scale_runs/`
  by this run; their figures are kept in the section above.

### Scaling ladder, realistic settings, controller on the robots' subnet (steps 60 and 61)

`scale_ladder.sh stock`: stock FRR, 5 leaves, controller-initiated moves, the
controller at 45.0.0.51 on the robots' subnet, the robot an active-backup bond
(one IP, one ARP table), one ARP per move, old link silent during the overlap.
All five steps passed. Raw files are replaced by the next run; these figures
are the record.

| Step | Moves | Commands lost / retried | Never recovered | Moves that lost traffic | Route / route+neighbor+MAC per move, busiest leaf (worst move) |
|---|---|---|---|---|---|
| 1. 10 robots, 5 s | 200 | 0 / 0 | 0 | 11 (1–2 probes each) | 1.50 / 3.95 (2 / 5) |
| 2. 20 robots, 5 s | 400 | 0 / 0 | 0 | 33 (1–3) | 1.54 / 4.02 (3 / 7) |
| 3. 20 robots, 3 s | 400 | 0 / 0 | 0 | 33 (1–2) | 1.55 / 4.02 (3 / 7) |
| 4. 10 robots, 60 moves | 600 | 0 / 0 | 0 | 21 (1) | 1.50 / 3.98 (2 / 5) |
| 5. 32 robots, 3 s set (ran at a median 9.2 s per robot) | 640 | 0 / 0 | 0 | 49 (1) | 1.62 / 4.18 (3 / 7) |

- **With the controller on the robots' subnet, mobility doesn't fall apart.**
  No robot got stuck, every move command got through on the first attempt,
  and every move recovered, up to 32 robots (step 5 was set to a 3 s gap, but
  the harness kept up only with about 9.2 s between a robot's moves, from the
  robots' command logs; steps 1–4 held their gaps). Compare the
  separate-subnet ladder above, where up to 32 of 32 robots got stuck: the
  difference is that bridged traffic only needs the MAC route, which arrives on
  every move, while routed traffic needs the robot's IP.
- **Brief losses on 3.5–8.3% of moves come from the order the leaves apply
  the MAC update (inferred).** Each lost 1–3 probes, around +60 to +230 ms,
  when the MAC route reaches the leaves. 138 of the 147 lossy moves had the old
  leaf switch the robot's MAC before leaf5; when leaf5 switched first, moves
  almost never lost anything. Likely: leaf5 still sends to the old leaf, which
  already points the MAC back out the VXLAN port the frame arrived on, and the
  bridge won't send it back out. Not captured; how often the race goes each way
  depends on timing, so the rate isn't a carry-over figure.
- **The IP-learning problem persists, but doesn't hurt bridged traffic.** The
  new leaf learned the robot's IP on 5 of 200 moves (step 1) and 72 of 640
  (step 5), so leaf5 withdraws the robot's `/32` on about half the moves.
  Routed traffic from another subnet would hit that, as in the
  separate-subnet ladder.
- Routing-table load is about 1.5–1.6 changes per move on the busiest leaf
  (worst move 3): about 15–16% of 25,000/s per router at 2,500 moves/s.

### 100 robots, one move each every 12 s, stock FRR (ladder step `1_100r`)

`scale_ladder.sh stock 5 5` (run as step 5 of the old ladder; now step 1, `1_100r`): stock FRR, the realistic settings (5 leaves,
controller-initiated moves, controller on the robots' subnet, bonded robot,
one ARP per move, old link silent during the overlap, DAD off), 100 robots,
20 moves each, one move per robot every 12 s: 2,000 moves, about 8 per second
across the fabric. All four tests passed. The run held its rate: a robot's
moves were 11.76–12.24 s apart (median 12.00 s), and every move started within
0.23 s of its schedule. With the robots standing still, none of the 204,733
baseline probes failed (100 per second per robot, p99 round trip at most
1.5 ms). No move command was lost or needed a retry.

The 5.65-per-move table (step 55, zebra half, above), with this run added:

| Per move | Stock, 5 robots | zebra change, 5 robots | **Stock, 100 robots, 12 s** |
|---|---|---|---|
| Leaves without robots: route / neighbor / MAC | 2.00 / 2.65 / 1.00 (leaf3, leaf4) | 2.00 / 0 / 1.00 | **1.61 / 1.54 / 1.00** (leaf3, leaf4, leaf5) |
| Leaves without robots: total (worst move) | 5.65 (6) | 3.00 (3) | **4.15 (8)** |
| leaf1, leaf2: total | 3.48 / 3.47 | 3.45 / 3.47 | **3.01 / 3.00** (worst 7) |
| leaf5: total | 2.00 (routes only: controller on its own subnet) | 2.00 | **4.15** (a robot-VNI leaf without robots here) |
| Routing table, busiest leaf, at 4,167 moves/s against 25,000/s per router | 8,333/s, 33% | 8,333/s, 33% | **6,729/s, 27%**; worst move 4 changes (16,667/s, 67%) |
| Moves losing traffic | 40 of 100 (every move of robots 3 and 5) | 1 of 100 | **112 of 2,000 (5.6%)**: 110 lost 1 probe, 2 lost 2; none left the robot unreachable |
| Leaves' own ARP requests for robots | 40 (leaf4), none answered | 0 | **0** |
| BGP UPDATEs sent per move, per leaf / per spine | 6.00 / 15.00 | 6.00 / 15.00 | **5.35–6.06 / 15.13** |

- **Not a pure scale-up.** The 5-robot columns come from the move-counts test
  (the harness starts each move), with the controller on its own subnet, a
  5 s gap and 30 re-ARPs per move. The new column uses the realistic settings
  listed above.
- **The lower total on leaves without robots isn't FRR doing better.** With
  30 re-ARPs the new leaf relearned the robot's IP on every move, so the `/32`
  was deleted and added back every time (2.00). With one ARP per move, on
  about half the moves the old leaf's withdrawal deletes the `/32` and the new
  leaf doesn't advertise the IP again during that move: leaf3 logged 0.54
  deletes and 1.05 additions or replacements of robot routes per move. That's
  the IP-learning problem again; bridged traffic from the controller doesn't
  need the `/32`, routed traffic would.
- **Per-move cost hardly changes with scale.** 10 robots at 5 s (ladder
  step 1, above) cost 1.50 route and 3.95 route + neighbor + MAC changes per
  move on the busiest leaf; 100 robots at 12 s cost 1.61 and 4.15, with the
  worst move up from 5 to 8. The load on a router grows with the move rate,
  not with the cost of each move.
- **Mobility still holds with the controller on the robots' subnet.** 5.6% of
  moves lost 1–2 probes, in line with 3.5–8.3% at 10–32 robots; no robot was
  stranded. These losses come from the old leaf applying the MAC update
  before leaf5: in 111 of the 112 losing moves the old leaf re-pointed the
  robot's MAC first (see the 60-move section below for both runs).
- At the large warehouse's rate (4,167 moves/s), the busiest leaf's routing
  table averages 27% of the 25,000/s limit; a run of worst-case moves would
  reach 67%.
- ARP flooding grows with the robots: 102 ARP packets reached robot ports per
  move on leaf1 and leaf2 (12 at 10 robots), since each robot's ARP request is
  broadcast to every robot on the subnet.

### 100 robots, 60 moves each, stock FRR (ladder step `3_100r_60moves`)

`scale_ladder.sh stock 3 3`: the same settings as `1_100r` above, but 60
moves per robot: 6,000 moves over 12 minutes. All four tests passed. The
probes were ICMP echo, answered by each robot's kernel (`1_100r` used UDP
probes echoed by a process on each robot; the change was made to cut the
harness's own CPU load, see step 60 in the next-steps file). The run held its
rate: every move started within 0.07 s of its schedule, none more than 0.6 s
late. The baseline lost none of 315,330 probes (100 per second per robot).
The pause detector saw two pauses of the whole VM during the moves (117 and
132 ms); the 190 moves whose windows overlapped one are counted apart below.
The VM averaged 3.15 of 6 cores busy, with at least 1.24 GB of memory
available and 0.08 GB of swap in use. FRR's daemons used 0.02 cores each.

| Per move | `1_100r`: 20 moves each | **`3_100r_60moves`: 60 moves each** |
|---|---|---|
| Leaves without robots: route / neighbor / MAC | 1.61 / 1.54 / 1.00 | **1.60 / 1.57 / 1.00** (leaf3; leaf4, leaf5 1.59 / 1.57 / 1.00) |
| Leaves without robots: total (worst move) | 4.15 (8) | **4.17 (9)** |
| leaf1, leaf2: total (worst move) | 3.01 / 3.00 (7) | **3.00 / 3.00 (7)** |
| Routing table, busiest leaf, at 4,167 moves/s against 25,000/s per router | 6,729/s, 27%; worst move 4 (67%) | **6,658/s, 27%; worst move 5 (20,833/s, 83%)** |
| Moves losing traffic | 112 of 2,000 (5.6%) | **477 of 5,810 without a VM pause (8.2%)**: 466 lost 1 probe, 10 lost 2, 1 lost 3; 8 more of the 190 paused moves |
| Never recovered, started without leaf5's `/32`, didn't move, duplicate, extra sequence bump, command lost | 0 | **0** |
| Longest outage | 25.2 ms | **20.8 ms** |
| Leaves' own ARP requests for robots | 0 | **0** |
| BGP UPDATEs sent per move, per leaf / per spine | 5.35–6.06 / 15.13 | **5.37–6.10 / 15.24** |
| ARP packets to robot ports per move, leaf1 / leaf2 | 102.34 / 102.32 | **102.43 / 102.44** |

- **Nothing builds up over a long run.** The share of moves losing a probe
  stayed between 7.6% and 9.4% in every block of 10 moves (1–10: 8.5%,
  11–20: 8.0%, 21–30: 7.7%, 31–40: 7.6%, 41–50: 9.4%, 51–60: 8.0%). The
  per-move table changes match the 20-move run to within 0.03.
- **The worst move rose to 5 routing-table changes** (83% of the limit if
  every move at 4,167 moves/s were that bad). With three times the moves,
  there were more chances for a rare worst case.
- **The share of moves losing a probe varies between runs with the same
  settings:** 5.6% (`1_100r`, UDP probes), 6.0% (the first 1,882 moves of an
  earlier, stopped run of this step with ICMP probes, VM 1.9 cores busy) and
  8.2% here (VM 3.15 cores busy). The next point explains what decides it.

**Why moves lose a probe: the old leaf re-points the robot's MAC before
leaf5 does.** Every losing move's outage starts within 0–5 ms before leaf5's
kernel shows the robot's MAC pointing at the new leaf (all 112 in `1_100r`,
all 477 here). Comparing, per move, when the old leaf and leaf5 re-point the
MAC (kernel monitor timestamps):

| | `1_100r` | `3_100r_60moves` |
|---|---|---|
| Losing moves where the old leaf re-pointed first | 111 of 112 (99%) | 467 of 477 (98%) |
| Clean moves where the old leaf re-pointed first | 663 of 1,888 (35%) | 2,324 of 5,333 (44%) |
| Loss share when the old leaf re-pointed first | 14.3% | 16.7% |
| Loss share when leaf5 re-pointed first | 0.1% | 0.3% |
| Old leaf's lead over leaf5 in losing moves (median) | 1.1 ms | 2.3 ms |

So a probe is lost when leaf5 still sends it to the old leaf, but the old
leaf has already moved the robot's MAC to the new leaf. The kernel source
shows why the old leaf drops the probe instead of passing it on to the new
leaf. In Linux v6.8 (`net/bridge/br_forward.c`; the VM runs Ubuntu's
6.8.0-138 build, whose patches weren't checked), `should_deliver()` refuses
a port when `skb->dev == p->dev`, that is, the frame would leave by the port
it arrived on, unless that port has hairpin mode. `br_forward()` then frees
the frame with `kfree_skb()`. In `br_input.c`, a known unicast destination
goes to `br_forward()` with `local_rcv` false unless the bridge device is
promiscuous. On the old leaf, the probe arrives on `vni1000` and the robot's
MAC now points at `vni1000` (towards the new leaf's VTEP), so it's dropped.
The test never sets hairpin mode on the VXLAN ports.

Packet captures confirm it per probe (step 62). The run had 10 robots and 30
moves each, with the same realistic settings and ICMP probes, and tcpdump on
leaf1, leaf2 and leaf5. 11 of the 291 moves without a VM pause lost traffic
(3.8%), 13 probes in all. Every one of the 13:
- left leaf5 over VXLAN towards the robot's old leaf;
- arrived at the old leaf on `vni1000` between 0.3 ms before and 1.8 ms
  after the old leaf's kernel logged the re-point. The two arrivals just
  before it are within the delay between the change and its monitor line;
- then left the old leaf by no interface: not to the robot's port, not back
  into VXLAN.

As a control, all 11 probes that reached the old leaf over VXLAN within 1 s
after the re-point left by no interface, and none was passed on. Every probe
the old leaf received after re-pointing the MAC was dropped there.

How often it costs a probe depends on how far apart the leaves
apply the update, which on this VM depends on scheduling. That's consistent
with the higher share in the busier run (old leaf first in 48% of moves,
median lead 2.3 ms in losing moves, against 39% and 1.1 ms). Each loss was
short: one 10 ms probe in 466 of the 477 losing moves. (The rerun on 8 CPUs
below had half the load and a slightly higher share, so mean load doesn't
explain it; short bursts of load do line up with the longest leads.)

**Classification: not test-side, but not an FRR bug either.** Kept in this
doc as a limitation of an FRR + Linux EVPN fabric, not as an FRR defect (the
user's decision, after the capture run).
- **Not test-side.** The probe is lost in the fabric's data plane, while
  leaf5 and the old leaf disagree about where the robot is. The harness only
  observes it: the lost probes are judged on kernel timestamps, the rate
  held, and moves overlapping a VM pause are counted apart. The probes stand
  in for the controller's real traffic to the robot, which would be lost the
  same way. Changing the test to avoid it would hide a real loss.
- **What FRR contributes:** each leaf's FRR applies the same EVPN update on
  its own, with nothing ordering the remote leaves. FRR does this as EVPN
  intends (RFC 7432 §15, MAC Mobility: the higher sequence number wins at
  every leaf independently; it doesn't order the leaves).
- **What drops the probe:** the Linux kernel bridge on the old leaf, not FRR
  code (above).
- **So it's a limitation of an FRR + Linux EVPN fabric, rather than an FRR
  defect.** It's a real, small mobility cost: one 10 ms probe in about 8% of
  moves.
- **The rate doesn't carry over to real hardware.** On this VM every router
  shares one machine's CPUs, so how far apart the leaves apply an update
  partly reflects scheduling. On separate routers it would depend on BGP
  propagation and each router's load instead.

### 100 robots, 60 moves each: rerun on 8 CPUs

`scale_ladder.sh stock 3 3` again, with the same settings, after the VM went
from 6 to 8 CPUs (`cpu.txt` header, `nproc`). All four tests passed. The rate
held: the latest move started 0.73 s late, and 2 of 6,000 moves were more than
0.6 s late (1% allowed). The baseline lost none of 210,427 probes. There were
no VM pauses, so all 6,000 moves count. The VM averaged 1.76 busy cores during
the moves (3.15 in the first run), with at least 2.72 GB available and no
swap. Full write-up: [step3_rerun_100r_60moves.md](step3_rerun_100r_60moves.md).

| Per move | First run (6 CPUs) | **Rerun (8 CPUs)** |
|---|---|---|
| Moves losing traffic | 477 of 5,810 (8.2%) | **523 of 6,000 (8.7%)** |
| Probes lost per losing move | 1: 466, 2: 10, 3: 1 | **1: 465, 2: 36, 3: 12, 4: 6, 5: 4** |
| Longest outage | 20.8 ms | **74.9 ms** (budget 100 ms) |
| Never recovered, stranded, didn't move, duplicate, extra sequence bump, command lost | 0 | **0** |
| Losing moves with the old leaf first | 467 of 477 (98%) | **517 of 523 (99%)** |
| Loss share, old leaf first / leaf5 first | 16.7% / 0.3% | **17.7% / 0.2%** |
| Old leaf's lead in losing moves: median / 90th percentile / max | 2.4 / 7.7 / 22.2 ms | **4.6 / 14.6 / 72.0 ms** |
| Moves with a lead over 10 ms | 22 | **129** |
| Routing table, busiest leaf, at 4,167 moves/s against 25,000/s | 27%; worst move 5 (83%) | **27%; worst move 5 (83%)** |
| Route + neighbor + MAC, leaves without robots / leaf1, leaf2 | 4.16–4.17 / 3.00 | **4.15–4.16 / 3.00–3.01** |
| New leaf learned the IP / leaf5 withdrew the `/32` (of 6,000) | 993 / 3,099 | **989 / 3,180** |

- **The loss share reproduces:** 8.2% and 8.7% with the same settings on
  different VM sizes (8.7% at 150 robots too).
- **The mechanism is the same, and loss tracks the old leaf's lead.** The
  outage starts at the old leaf's re-point (median 0.9 ms after it) and lasts
  about as long as its lead (outage minus lead: median 5.8 ms). The chance of
  losing a probe rises with the lead on the same curve in both runs: about 4%
  under 0.5 ms, 7–9% at 0.5–1 ms, 14–16% at 1–2 ms, 27–30% at 2–5 ms, 56% at
  5–10 ms, and 77–100% over 10 ms.
- **Mean VM load doesn't predict the loss share.** This run had about half
  the load and no pauses, yet a slightly higher share. This weakens the
  reading above that the higher share in the busier run came from load. The
  long leads, and the moves losing 3 or more probes, cluster in two short
  bursts (16:07:53–16:08:08 and 16:09:12–16:09:21 UTC). In those bursts the
  VM went to 4.7–6.5 busy cores, much of it not charged to any visible
  process, and the 1-second sampler ran up to 2.5 s apart, but no pause of
  100 ms or more was detected. So short bursts, not average load, lengthen the
  worst outages here (inferred from two windows; what caused the bursts isn't
  known).
- **No build-up:** 6.7–10.4% per block of 10 moves, highest in the first.
- **Open:** in both runs an old leaf of leaf2 loses more often than leaf1
  (10.3% against 7.2% here) because leaf2 re-points before leaf5 more often
  (54% against 43%). Not looked at.

### 150 robots, 20 moves each, stock FRR (ladder step `2_150r`)

`scale_ladder.sh stock 2 2`: the same settings with 150 robots (the test's
cap), 20 moves each, ICMP probes: 3,000 moves, 12.5 per second across the
fabric. All four tests passed. The rate held: every move started within 0.86 s
of its schedule (3 s allowed), and 4 of 3,000 started more than 0.6 s late
(1% allowed). The baseline lost none of 578,101 probes.

**This run was short of memory, so read the losses with that in mind.** The
VM started the baseline with 1.11 GB available and 1.44 GB of swap already in
use, and swapped out 472 MB during the moves (lowest available 0.87 GB, swap
up to 1.81 GB). It never crossed the low-memory stop (500 MB available, or
over 10 MB/s of swap-out for 3 samples running). The pause detector saw 4 VM
pauses (100, 116, 830 and 179 ms). The 830 ms one, at 17:09:12 UTC, came as
the VM started swapping back in (3.7–6.5 MB/s for the next 30 s), so it was
probably swapping rather than the host. The 299 moves that overlapped a pause
are counted apart. Private memory, by kind of process: `mutini.py` 1,069 MB,
robot agents 1,008 MB, commanders 990 MB, the test 247 MB, and FRR's daemons
190 MB in all. The harness's per-robot helpers take nearly all of it. FRR's
daemons used 0.02 cores each.

| Per move | 100 robots, 60 moves | **150 robots, 20 moves** |
|---|---|---|
| Leaves without robots: route / neighbor / MAC (total, worst) | 1.60 / 1.57 / 1.00 (4.17, 9) | **1.56 / 1.56 / 1.00 (4.12, 8)** |
| leaf1, leaf2: total (worst) | 3.00 / 3.00 (7) | **3.00 / 3.01 (6)** |
| Routing table, busiest leaf, at 4,167 moves/s against 25,000/s per router | 6,658/s, 27%; worst move 83% | **6,514/s, 26%; worst move 3 (12,500/s, 50%)** |
| Moves losing traffic, without a VM pause | 477 of 5,810 (8.2%) | **235 of 2,701 (8.7%)**: 226 lost 1 probe, 8 lost 2, 1 lost 4; 29 more of the 299 paused moves |
| Never recovered, started without leaf5's `/32`, didn't move, duplicate, extra sequence bump, command lost | 0 | **0** |
| Longest outage, moves without a pause | 20.8 ms | **27.0 ms** (84.5 ms in a paused move) |
| BGP UPDATEs sent per move, per leaf / per spine | 5.37–6.10 / 15.24 | **5.17–6.07 / 15.17** |
| ARP packets to robot ports per move, leaf1 / leaf2 | 102.4 / 102.4 | **152.4 / 152.4** |

- **Per-move cost doesn't change from 100 to 150 robots.** Route, neighbor
  and MAC changes per move stay within 0.05, and the UPDATEs per move are the
  same. As at lower scales, a router's load grows with the move rate, not
  with the cost of each move.
- **The share of moves losing a probe doesn't grow with the robots either:**
  8.7% here, against 8.2% at 100 robots. The 13.4% seen in an earlier, stopped
  150-robot run came from the VM being 86% busy with the harness's own probe
  traffic (UDP probes with one echo process per robot), not from the robots.
- **Same cause as at 100 robots.** In 230 of the 235 losing moves (98%) the
  old leaf re-pointed the robot's MAC before leaf5. The loss share was 16.4%
  when the old leaf went first (230 of 1,406) and 0.4% when leaf5 did (5 of
  1,295). Every losing move's outage started within 0–7 ms before leaf5's
  update, except one.
- **Swapping raised the loss share.** Moves that started while the VM was
  swapping back in (17:09:11–17:09:40 UTC) lost a probe 13.9% of the time
  (48 of 345), against 8.7% over the run. That fits the cause above: a
  slowed VM spreads out when the leaves apply the same update.
- **No build-up within the run:** by block of 5 moves, 10.1%, 9.7%, 8.7% and
  6.5%.
- **ARP flooding grows with the robots:** 152 ARP packets reached robot ports
  per move on leaf1 and leaf2 (102 at 100 robots), since each robot's ARP is
  broadcast to every robot on the subnet.

### What triggers table changes, and what FRR batches today

From the step 1 logs of the ladder above (robot1, moves 5 and 6; times from
the radio switch) and from reading bgpd and zebra. Every mechanism cited below
is also in upstream FRR master, at different line numbers.

**Which packets cause which changes:**

| Packet | Where it lands | Table change | Seen in |
|---|---|---|---|
| The robot's first frame on its new port | New leaf | MAC becomes local | Move 5: leaf2 learned the MAC at +8.4 ms, before the robot's ARP at +8.9 ms |
| The robot's ARP for its gateway | New leaf | Neighbor learned as local, only if zebra's remote `NOARP` copy isn't there (the IP-learning problem) | Move 5: copy present, nothing learned. Move 6: leaf1 learned the IP and advertised it |
| The same ARP, flooded over VXLAN (ARP suppression is off) | Every other leaf | A local `STALE` neighbor entry, only when the leaf has no entry for the robot | Move 6: leaf3 at +8.0 ms. Move 5 (entry present): no change. 1.0–1.3 VXLAN ARP copies per move on leaf3–5 |
| BGP UPDATE: Type-2 MAC route with the new sequence number, from the new leaf | Every other leaf | MAC points at the new leaf. On the old leaf this turns its local MAC remote, which leads to the next row | 1.00 MAC changes per move on every leaf |
| BGP UPDATE: the old leaf withdraws its MAC+IP route | Every other leaf | Neighbor deleted, `/32` deleted from table 500 | Move 5: neighbors at about +238 ms, routes at +288 ms |
| BGP UPDATE: Type-2 MAC+IP route from the new leaf (only when it learned the IP) | Every other leaf | Remote neighbor installed, `/32` added | Move 6: leaf3 wrote the `/32` at +178.1 ms and again at +276.5 ms |

So every routing-table change, the table the 25,000/s limit is stated for,
comes from a BGP UPDATE.

**What can be batched today:**

| Step | Batching | Code |
|---|---|---|
| New leaf's zebra tells bgpd about a MAC or MAC+IP | None: one message each | `zebra/zebra_evpn_mac.c:998`–1043 |
| bgpd to its peers | Routes waiting for the same peers share one UPDATE only if all their attributes are identical; waiting withdrawals can always share. A route updated again before it's sent replaces its queued copy | `bgpd/bgp_updgrp_packet.c:711`–953, 1038; `bgpd/bgp_updgrp_adv.c:523`, 646 |
| bgpd hands received routes to zebra | Queued one entry per route, up to 1,000 per pass; a route that changes while queued sends only its last state. Each route is still its own message, though zebra could read several from one | `bgpd/bgp_zebra.c:1860`, 2096–2150; `bgpd/bgp_evpn.c:1217`–1276; `zebra/zebra_vxlan.c:4520` |
| zebra writes MAC and neighbor entries to the kernel | Each queued separately, never merged. Netlink packs many into one system call: fewer calls, same number of table changes | `zebra/zebra_dplane.c:4786`; `zebra/kernel_netlink.c:1562` |
| zebra writes routes to the kernel | A prefix is queued once, so repeated changes to one `/32` before zebra processes it become one write | `zebra/zebra_rib.c:3284` |

Two things limit UPDATE packing for robots:
- **Every Type-2 route carries its own MAC's mobility sequence number**
  (`bgpd/bgp_evpn.c:2331`). MAC-only and MAC+IP routes also carry different
  communities. Two robots share an UPDATE only if all of these match.
- **bgpd doesn't wait.** The advertisement interval defaults to 0 for eBGP and
  iBGP (`bgpd/bgpd.h:2542`), so bgpd sends on the next pass of its event loop
  (`bgpd/bgp_fsm.c:1153`). The coalescing timer only applies when a session
  comes up (`bgpd/bgp_updgrp_adv.c:1141`). Only routes queued in the same pass
  get packed.

**What this means for the limit:**
- **Packing messages doesn't reduce table changes.** Each robot's `/32`,
  neighbor and MAC are separate entries, so N moves cost each leaf at least N
  changes, however many routes each UPDATE carries.
- **Only merging changes to the same entry would.** FRR does that only while a
  change is still queued (bgpd's queue to zebra, zebra's route queue), and not
  for MAC or neighbor entries. A robot's changes arrive about 100 ms apart, so
  they don't merge: both of leaf3's `/32` writes in move 6 reached the kernel.

**Not confirmed:** leaves 3–5 have no robots but each sent 6 UPDATEs per move,
as many as leaf1 and leaf2. FRR stops a leaf sending a route to a peer whose AS
is already in the route's path only if `sender-as-path-loop-detection` is
configured (`bgpd/bgp_route.c:2711`), and our configs don't set it. So these
are likely relays back to the other spine (step 12), but this run had no BGP
update debugs or capture to check. Either way they're messages, not table
changes. Routes per UPDATE haven't been measured (steps 13 and 15).

## Second problem: the per-move outage

Separate from the IP-learning failure, every move in the move-outage test cost
more than the 100 ms budget, whether or not the IP was learned. Counted moves
from both runs:

| Run, move | Robot off the air | New leaf learns MAC → old leaf updated | Traffic back at | Outage | Instructions missed |
|---|---|---|---|---|---|
| no re-ARP, 1 | 34 ms | 132 ms | +167 ms | 152 ms | 1 |
| no re-ARP, 2 | 84 ms | 227 ms | +332 ms | 276 ms | 2 |
| no re-ARP, 4 | 78 ms | 141 ms | +220 ms | 199 ms | 2 |
| re-ARP 29, 1 | 35 ms | 157 ms | +199 ms | 161 ms | 2 |
| re-ARP 29, 2 | 75 ms | 187 ms | +280 ms | 256 ms | 3 |
| re-ARP 29, 3 | 72 ms | 173 ms | +248 ms | 230 ms | 2 |
| re-ARP 29, 4 | 121 ms | 171 ms | +302 ms | 234 ms | 2 |

("Traffic back at" and the old leaf's update are both measured from the radio
switch. Move 3 of the no-re-ARP run isn't counted: leaf5 had already lost the
`/32`.)

**What happens:**
1. The robot goes off the air (22–121 ms here, while it switches).
2. The new leaf learns the robot's MAC from its first frame and advertises it
   with a higher mobility sequence number.
3. Meanwhile leaf5 still routes the controller's traffic to the **old** leaf,
   which still has the robot's MAC on its access port (the port stays up), so
   the traffic is dropped there.
4. The old leaf receives the new route (132–227 ms after step 2), points the
   robot's MAC at the new leaf, and forwards the traffic on over VXLAN.
   **Traffic came back within 0–18 ms of this step on every counted move.**
5. leaf5's `/32` moves to the new leaf later (0.6–0.9 s after the move, with
   re-ARPs), which changes the path but doesn't end the outage.

**What it means:**
- The outage is EVPN's normal convergence time for a MAC move in this fabric:
  one MAC route from the new leaf, through both spines, to the old leaf.
  It isn't caused by the IP-learning bug, and re-ARPs don't shorten it
  (152–276 ms without, 161–256 ms with).
- It exceeds a 100 ms instruction budget on every move. (The 100 ms
  instruction rate and budget come from the move-outage and warehouse tests,
  not from `project_proposal.md`, which doesn't give an instruction rate.)
- **Relevance to make-before-break:** if the robot stays reachable on the old
  access point until the old leaf has the update, the controller's traffic
  can still be delivered through the old leaf during steps 2–4, so this
  outage could largely disappear. That's a prediction, not a measurement; it
  depends on how long the robot keeps the old link. The same move style is
  predicted to lose the IP-learning race whenever the new leaf holds a
  remote entry (see "What decides the race").
- The stress test can't measure this outage well: its pings are 200 ms apart
  by default, coarser than the outage. `PING_INT` can be lowered (minimum
  0.01 s).

## Was it caused by the test?

The failing code path (above) involves no test code. Each harness choice:

| Harness choice | Effect |
|---|---|
| Kernel monitors (`bridge`/`ip monitor`) | Listen to netlink only; can't change state |
| Visualizer | Only posts link changes to the visualizer server during moves; never contacts routers |
| Route sampler | Read-only, but may delay bgpd's processing (above); **no sampler-off run yet** |
| Router configs | Checked-in, identical apart from the DAD line (and leaf5's identity-swapped copy of leaf1 in shared mode) |
| `DAD=off` | Not on the IP-learning path; **not yet tested with DAD on** |
| Robot moves its IP to a fresh interface | Forces an ARP on every move, which *helps*; a real robot roaming on one NIC may not ARP at all (not tested) |
| Old leaf's port goes down (bbm) | *Helps*: starts the withdraw early, which a real warehouse wouldn't do |
| Robot reattaches in ~70–90 ms | Affects how often the race is won, not whether it can be lost |

**Why it may not have been reported:** in `stress_separate`, 71% of moves
converged, so a single-move test will usually pass. The team's original
single-move test (`test_evpn_capstone_mobility.py`) also waits up to 90 s for
leaf5's `/32` after its move (`count=90, wait=1`), which would give a failed
move time to recover. Same-subnet traffic or MAC-only checks never show it.

## Evidence from other teams' branches

Full review: [teammate_repos_review.md](teammate_repos_review.md); the
make-before-break part, compared with our MBB runs, is in
[teammate_repos_mbb.md](teammate_repos_mbb.md). Their
harnesses differ from ours, so these are supporting results, not part of
the stress-run evidence above.

- **Independent confirmation.** guna's single-robot break-before-make study
  (20 matched trials, `week5-ip-relearning-causal/`) found the same chain:
  zebra's `NOARP` entry, the ignored ARP, the withdraw, the lost `/32`. One
  gateway ARP right after the move recovered 1 of 5 runs, the same as no ARP.
  One ARP after 3 s, or four ARPs 250 ms apart, recovered 5 of 5.
- **A zebra patch exists, and it didn't fix this.** yifan, zv1 and lostone
  carry the same change: `zebra_evpn_rem_neigh_install()` no longer calls
  `dplane_rem_neigh_add()`. It isn't in upstream master. It leaves
  `zebra_evpn_neigh_uninstall()` (`zebra/zebra_evpn_neigh.c:801`) in place,
  and the kernel deletes an entry by address whoever created it (Linux v6.8,
  `net/core/neighbour.c:1941-1952`). In lostone's MBB runs, 6 of 96 moves
  missed the IP both without the patch (11-17) and with it (11-18). With the
  patch, the new leaf already had a kernel `STALE` entry from the robot's
  flooded gateway ARPs. The robot's ARP raised no netlink event, and the old
  leaf's withdraw deleted the entry.
- **Other harnesses hide the race.** lostone's BBM waits 50 ms between links
  (our `stress_delay_0.05s` setting, no misses). In its MBB, 84 of 96 moves
  had the robot's MAC move start ~285 ms before the deliberate ARP, from a
  frame that wasn't identified. Only first moves were blocked.
- **The anycast explanation needs checking.** guna traced two probes during
  a missing `/32` that went to a non-local leaf (leaf3). One was lost. The
  other was bridged to the robot's leaf and answered.
- **Make-before-break, other harnesses:** guna saw the new leaf's sequence
  reach 3 in 8 of 10 MBB-250/500 runs, and the `/32` missing in 9 MBB runs,
  with leaf5 resolving to leaf3. lostone saw 162 duplicate flags in each MBB
  run and none in 5 of its 6 BBM runs. Neither established the cause.
- **lostone's bond-based MBB never flip-flopped.** In both runs (96 moves
  each), lostone's FDB logs show the old leaf never relearned the robot's MAC
  during the overlap, and sequence numbers rose by 1 per move. Its robot
  transmits only on the new link. guna's robot keeps transmitting on the old
  link, and its sequence reached 3 more often as the overlap grew, as in our
  flip-flop. This points to the robot's old-link replies as the cause of our
  flip-flop (inference; not captured).

## Caveats

- **Seen with FRR on a Linux dataplane.** The failure depends on how the
  kernel treats zebra's `NOARP` entries and on zebra leaving remote entries in
  place, which zebra's own code marks as "TBD". Other platforms may handle ARP
  for remote hosts differently, so this is an FRR limitation in this setup
  rather than a flaw in the EVPN protocol.
- **Six runs, one each** (four of them `ATTACH_DELAY` controls). All are
  break-before-make, 8 robots, 10 s, with the sampler on. Run-to-run spread, move-rate effects, make-before-break and
  sampler-off behaviour are all unmeasured.
- **Moves are emulated.** A move is a veth link change in about 70–90 ms,
  with no real Wi-Fi roaming, on one VM shared by every node.
- **The robots are artificially regular.** Each sends one ping on attach and
  otherwise only answers the controller.

## Relation to the RFCs

- **RFC 7432 §15 (MAC Mobility, in the base EVPN standard):** MAC mobility sequence numbers only resolve competing
  routes for the *MAC*. Here the MAC converges; the IP is what's lost.
- **RFC 9721 §6.8** (Mobility Convergence, in Extended Mobility Procedures for
  EVPN-IRB; optional): when a leaf learns a host's MAC locally and
  "has a prior remote MAC-IP host route for this MAC address, an ARP/NDP probe
  MAY be triggered … to learn the MAC-IP address as a local adjacency". That
  is the case zebra leaves as "TBD". On Linux, zebra would also have to
  replace its `NOARP` entry first (netlink updates are admin,
  `net/core/neighbour.c:1959`), or the probe's reply would be ignored too.

## Next steps

1. **Repeat runs** of each setting, with the visualizer and sampler off, for
   spread and to rule the sampler out.
2. **Repeat the threshold delays:** 0.025 s missed once and 0.05 s didn't,
   with as little as 18 ms to spare. Repeat both a few times to get a miss
   rate rather than a single count, and under load (next item). Consider
   adding the per-move race margin as a column in `moves.csv`.
3. **Withdraw latency under load:** measure it with more robots (40, 100) or a
   shorter `MV_INT`, and add it as a per-move column in `moves.csv`.
4. **Make-before-break runs**, to test the prediction above.
5. **`DAD=on` run**, to rule it out.
6. **Manual reproduction on the original topology**
   (`--topology-only test_evpn_capstone_mobility.py`, move the robot by hand,
   check that the new leaf still shows `NOARP proto zebra` after the robot
   ARPs).
7. **Scale toward the small warehouse:** 40, then 100 robots on the same 4
   robot leaves.
8. **Confirm the anycast explanation** for lost traffic with a capture on a
   non-local leaf during a failed move, and the wasted UPDATEs with
   `debug bgp updates` on leaf5.
9. **Improvement path:** implement the RFC 9721 §6.8 probe (optional ARP probe from the
   new leaf to relearn a moved host's IP) in zebra's "TBD"
   branch and measure it with the stress test (`ip_not_learned` should drop
   to about 0 without any delay).

## Reproducing

From `~/frr/tests/topotests/bgp_evpn_capstone` inside the frr-dev container:

```bash
sudo -E NUM_ROBOTS=8 MV_COUNT=6 MV_INT=10 MV_MODE=bbm VIS=on ROUTE_SAMPLER=on python3 -m pytest -s test_evpn_capstone_mobility_stress.py
```

Add `CTRLER_SUBNET=shared` for `stress_shared`, or `ATTACH_DELAY=0.025`,
`0.05`, `0.3` or `0.5` for the delay runs. Results are in
`/tmp/topotests/bgp_evpn_capstone.test_evpn_capstone_mobility_stress/stress/`:
`moves.csv` (per move), `events.csv` (raw timeline), `sequence.csv`,
`final_state.txt`, `route_samples.csv` and `summary.json`.

Move-outage test, make-before-break (from the same directory):

```bash
sudo -E MODE=mbb python3 -m pytest -s test_evpn_capstone_move_outage.py
```

Each run also writes `counts.txt` (table changes, BGP UPDATEs and ARP
packets per move; routing-table changes against the 25,000/s limit; and, in
the move-counts test, moves that lost traffic, never recovered, or started
without leaf5's `/32`). To recount the table
changes of a saved run:

```
TZ=UTC python3 move_counters.py <run>/move_outage
```

Settings have no prefix in either test. Earlier sections of this file write
them as `MOVE_OUTAGE_<NAME>`, the names used when those runs were made; both
tests now read them as `<NAME>` (e.g. `MOVE_OUTAGE_ROBOTS` is now `ROBOTS`).

`test_evpn_capstone_move_counts.py` is the same test with names that fit
the counts (settings without a prefix, e.g. `ROBOTS=5 LEAVES=9`; results in
`move_counts/`).

`scale_ladder.sh` (move-counts test) runs a ladder of heavier settings and
saves each step to `scale_runs/<step>/`, replaced by the next run of that
step whatever its label (the results are kept as records in these docs, not
as raw files): `sudo -E bash scale_ladder.sh stock`.

`LEAVES=N` sets the number of leaves (default 5, leaf5 included;
added leaves are leaf6, leaf7, … configured like leaf3).

Options: `MBB_OVERLAP` (default 0.5 s), `MBB_OLD_TX`
(`on` by default; `off` stops the robot sending on its old link during the
overlap, though it still receives there), `REARP_COUNT`
(default 30), `MOVES` (moves per robot, default 4),
`DAD=off` (adds `no dup-addr-detection` so more than 4 moves can
run), and `ROBOTS=N` (robots spread over leaf1 and leaf2, moves
staggered across `GAP`). Results are in
`/tmp/topotests/bgp_evpn_capstone.test_evpn_capstone_move_outage/move_outage/`:
`results.json` and one timeline per move.
