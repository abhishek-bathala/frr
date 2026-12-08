# The IP Mobility Problem: What and Why

This is the main problem found by
`tests/topotests/bgp_evpn_capstone/test_evpn_capstone_mobility_stress.py`.
It describes FRR on the lab's Linux dataplane. Numbers come from the runs
`stress_separate` and `stress_shared` (8 robots, break-before-make, one move
every 10 s per robot), with the `stress_delay_*` runs as controls; data and analysis are in
[mobility_reproduction_findings.md](mobility_reproduction_findings.md), and
the steps of a single move are in [move_breakdown.md](move_breakdown.md).

## What

When a robot moves to a new leaf, the fabric sometimes learns the robot's
**MAC** at the new location but never its **IP**:

- The MAC converges on every leaf, in about 0.28 s (median).
- The new leaf never advertises the robot's MAC+IP route. Once the old leaf
  withdraws its own, no leaf advertises the robot's IP, and the controller's
  leaf (leaf5) loses the robot's `/32` route.
- Traffic routed to the robot is then mostly lost: those moves lost 61% of
  the controller's pings on average, with a median longest silence of 9.9 s
  against a 10 s stay at the leaf.
- **How often:** 14 of 48 moves (29%) in `stress_separate`; the IP was missed
  on 20 of 48 moves (42%) in `stress_shared`.
- **Who it affects:** only traffic that's *routed* to the robot, such as the
  controller on its own subnet as in the checked-in topology. In
  `stress_shared`, with the controller on the robots' subnet, its traffic is
  switched on the MAC and saw no extra loss. The fabric's state is still
  wrong either way.

## Why

Three behaviours combine, each confirmed in the source (this fork, upstream
FRR master, and Linux v6.8):

1. **Every leaf already holds the robot's IP as a remote entry.** When a
   leaf learns a host's MAC+IP route from another leaf, zebra installs the IP
   in the kernel as `NOARP` plus `NTF_EXT_LEARNED`
   (`zebra/zebra_dplane.c:5973`, `zebra/zebra_evpn_neigh.c:110`). Every robot
   leaf imports VNI 1000, so the leaf the robot moves to already has this
   entry.
2. **The kernel won't let the robot's ARP change that entry.** A received
   ARP updates the sender's entry without the admin flag, and the kernel
   ignores non-admin updates to `NOARP` entries (`net/ipv4/arp.c:849`,
   `net/core/neighbour.c:1320-1322`). The new leaf learns the robot's MAC
   from its frames, but the robot's IP is never learned locally, so only a
   MAC route is advertised.
3. **zebra doesn't deal with the remote entry when the MAC becomes local.**
   It processes only local IP entries and leaves remote ones alone on
   purpose: "The action for remote neighbors is TBD"
   (`zebra/zebra_evpn_neigh.c:883` onward). That comment dates from the 2018
   extended-mobility commit `f07e1c99d6` and is unchanged in upstream master
   today.

**The race:** the remote entry only disappears when the old leaf's withdraw
arrives. If the robot's first ARP reaches the new leaf before that, the IP is
lost.

- **Measured (break-before-make):** every miss happened on a move where the
  new leaf held a remote entry, and no move without one missed. On the moves
  that missed, the entry was removed 8–68 ms after the robot attached.
- **Expected (make-before-break, not yet measured):** the old leaf doesn't
  withdraw until after the robot has arrived, so the race would be lost
  whenever the new leaf has the entry. A real warehouse likely looks like
  this to the fabric, since access points stay connected.

**Confirmed by a control:** keeping the robot off the network slightly longer
between leaves (`ATTACH_DELAY` of 0.05, 0.3 or 0.5 s in `stress_delay_0.05s`,
`stress_delay_0.3s` and `stress_delay_0.5s`), so the withdraw always arrives
first, removed the problem: 0 of 48 moves missed the IP in each run. The
withdraw takes a steady ~120 ms (median) to reach the new leaf, about the
same time the robot normally takes to reappear, which is why the race is
close.

**What the standard says:** RFC 9721 (Extended Mobility Procedures for
EVPN-IRB: mobility rules for fabrics that both route and switch) describes
the fix in §6.8 (Mobility Convergence): an optional ARP probe from the new
leaf to confirm the host's IP whenever its MAC becomes local. FRR doesn't implement it.

## Why it matters for the project

- **It answers the proposal's question.** EVPN mobility as implemented in FRR
  on Linux isn't sufficient for frequent robot moves: in `stress_separate`,
  29% of moves left routed traffic unable to reach the robot for most of its
  stay.
- **It isn't caused by our test.** The mechanism is in FRR and kernel code,
  and the harness choices either don't touch it or make the outcome better
  than a real warehouse would.
- **Why it may not have been reported:** 71% of moves converged in
  `stress_separate`, so single-move tests usually pass; the original test
  waits up to 90 s for the `/32`; and same-subnet traffic or MAC-only checks
  never show it.
- **It points to a concrete improvement:** implement the RFC 9721 §6.8 probe (the optional ARP probe
  above) in zebra,
  replacing the `NOARP` entry and then confirming the IP with the host. The
  stress test can measure the result directly (`ip_not_learned`, ping loss on
  failed moves).

## Not yet verified

- **Only two runs, one setting each** (break-before-make, 8 robots, 10 s,
  sampler on). No repeats, make-before-break, sampler-off or move-rate runs
  yet.

- **The manual reproduction on the original topology.**
- **A run with duplicate address detection on.**
- **How a real robot ARPs after a roam**, which depends on its OS and driver.
- **Whether real load makes it worse.**
