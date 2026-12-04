# Warehouse Scale and Physical Issues

What could go wrong when EVPN MAC mobility runs at the large-warehouse scale
from the [project proposal](../project_proposal.md): 5,000 access points,
50,000 robots, and robots moving "several times per minute". It has two
parts:

1. [Scale issues](#part-1-scale-issues): what happens in FRR at that scale.
2. [Physical issues](#part-2-physical-issues): what a real warehouse does
   to the network that the lab doesn't model.

This is an analysis, not a measurement. Claims about FRR are tied to source
lines or to measured results in
[mobility_reproduction_findings.md](mobility_reproduction_findings.md).
Anything projected or inferred is marked as such. Physical claims come from
web sources, mostly vendor material, and are listed at the end.

Source line numbers refer to the checkout on branch
`dev/sanjeeveasparan-identifying-problem`.

## Part 1: Scale issues

### The scale this implies

- At 3 moves per minute, the rate step 9 of
  [reproduction_next_steps.md](reproduction_next_steps.md) uses, 50,000
  robots make **about 2,500 moves/s across the fabric**.
- The stress runs used **0.8 moves/s** fabric-wide (8 robots, one move every
  10 s each; [findings Setup](mobility_reproduction_findings.md#setup)), so
  the large warehouse is roughly 3,000× the lab's move rate.
- The proposal doesn't say how the 5,000 access points map to leaves, so the
  leaf count is unknown. Several issues below get worse as it grows.

### 1. Duplicate address detection treats normal roaming as a fault

- FRR's default is duplicate address detection (DAD) on, flagging a MAC after
  5 moves in 180 s
  ([bgp_evpn_private.h:377-378](../../../bgpd/bgp_evpn_private.h#L377-L378),
  [bgp_evpn.c:8573-8584](../../../bgpd/bgp_evpn.c#L8573-L8584)).
- That threshold works out to 1.67 moves/min. At 3 moves/min every robot gets
  flagged after its fifth move, about 80 s in. The warehouse test's docstring
  expects the same at 5 moves/min
  ([test_evpn_capstone_warehouse.py:73-76](../../../tests/topotests/bgp_evpn_capstone/test_evpn_capstone_warehouse.py#L73-L76)).
- What happens after a flag depends on the action:
  - **Freeze:** zebra stops sending the MAC's local updates to BGP and stops
    installing its remote updates
    ([zebra_evpn_mac.c:469-490](../../../zebra/zebra_evpn_mac.c#L469-L490)).
    The robot becomes unreachable at its new location.
  - **Warning only (the default):** a robot stays flagged until someone clears
    it, because auto-recovery only starts when freeze and a freeze time are
    both set
    ([zebra_evpn_mac.c:571-589](../../../zebra/zebra_evpn_mac.c#L571-L589)).
- The lab runs `no dup-addr-detection` per the customer decision
  ([findings Setup](mobility_reproduction_findings.md#setup)). The cost is
  losing protection against real duplicate MACs or loops across the whole
  warehouse.

### 2. The IP-learning race gets more chances to happen

- The cause is already confirmed: zebra installs remote host IPs in the
  kernel as `NOARP` entries, and doesn't touch them when the MAC becomes
  local. Both comments still say so
  ([zebra_evpn_neigh.c:901](../../../zebra/zebra_evpn_neigh.c#L901),
  [:939](../../../zebra/zebra_evpn_neigh.c#L939)).
- Whether a move loses the IP depends on whether the old leaf's withdraw
  (~120 ms median) reaches the new leaf before the robot does
  ([findings summary](mobility_reproduction_findings.md)).
- *Inference, not measured:* more load on bgpd and zebra would likely delay
  withdraws and so widen the race.
- **Make-before-break (MBB):**
  - In `stress_mbb` the IP was missed on 24 of 48 moves.
  - With the robot silent on its old link, the remaining symptom was a single
    lost probe on some leaf1 → leaf2 moves, the knock-on effect of the same
    race.
  - *Projection:* at 2,500 moves/s, even a small per-move rate adds up to a
    steady background of affected robots.

### 3. Each leaf has to process the whole fabric's moves

- If all robots share one Layer 2 segment (VNI), as in the lab (`vni 1000` in
  [leaf1/frr.conf](../../../tests/topotests/bgp_evpn_capstone/leaf1/frr.conf)),
  every leaf imports every robot's routes. That means every leaf sees every
  move: about 2,500 moves/s, each a MAC route and a MAC+IP route that are
  added on the new leaf and withdrawn from the old one.
- bgpd does route processing and `show` commands on one main thread. It only
  starts I/O and keepalive threads
  ([bgpd.c:9693-9694](../../../bgpd/bgpd.c#L9693-L9694)), so a burst of
  updates queues up behind everything else.
- The eBGP and iBGP advertisement interval defaults are both 0
  ([bgpd.h:2542-2543](../../../bgpd/bgpd.h#L2542-L2543)). Updates go out
  right away, with no batching or damping of churn.
- The lab measured ~60 BGP UPDATEs per move with 5 leaves. Leaf5 sent as many
  UPDATEs as each robot leaf, possibly from routes echoed back to the other
  spine. That echo is unconfirmed (step 12 in
  [reproduction_next_steps.md](reproduction_next_steps.md)); if it's real, it
  grows with the number of leaves.
- Measuring control-plane CPU is only proposed (step 14).

### 4. Table sizes in the kernel and in FRR

- In one shared segment, each leaf holds up to 50,000 remote MACs and 50,000
  remote IPs. zebra installs the IPs as `NOARP` and externally-learned
  (`NTF_EXT_LEARNED`) entries
  ([rt_netlink.c:4471-4487](../../../zebra/rt_netlink.c#L4471-L4487)).
- The kernel's neighbor-table hard limit on the lab VM is 1024:
  `sysctl net.ipv4.neigh.default.gc_thresh3` returned 1024 on kernel
  7.0.0-43-generic.
- **Unverified:** whether zebra's externally-learned entries count toward that
  limit. The kernel source isn't in this checkout. Treat it as untested until
  a leaf is loaded with more than 1024 remote IPs.

### 5. ARP flooding

- The lab bridges don't turn on ARP suppression: `_setup_leaf_dataplane`
  sets no `neigh_suppress`
  ([test_evpn_capstone.py:272-315](../../../tests/topotests/bgp_evpn_capstone/test_evpn_capstone.py#L272-L315)).
  So every robot ARP is flooded to every remote leaf in the segment.
- 50,000 robots ARPing on every move would add up across the fabric. The
  more leaves there are, the more copies each flooded packet needs.
- *Inference from the MBB result, not measured at scale:* the MBB flip-flop
  was caused by the robot answering a flooded ARP on its old link. More
  flooding means more chances for that.
- **Measured in the lab** (`test_evpn_capstone_arp_flooding.py`, one run;
  [findings](mobility_reproduction_findings.md#arp-flooding-test_evpn_capstone_arp_floodingpy)):
  every request was copied to all 3 remote robot leaves and delivered to all
  7 other robots. A request for the anycast gateway got 4 replies, one from
  each robot leaf's SVI.
- **Measured at a second size** (`test_evpn_capstone_arp_flooding_scaled.py`,
  10 robot leaves, 50 robots, one run;
  [findings](mobility_reproduction_findings.md#arp-flooding-at-10-robot-leaves-and-50-robots)):
  9 copies, 49 deliveries and 10 gateway replies per request, exactly robot
  leaves − 1, robots − 1 and robot leaves. At the same per-robot ARP rate,
  the busiest robot received 472 requests/s instead of 70.

### 6. Sequence-number edge cases

These relate to RFC 7432 §15 (MAC Mobility, in the base EVPN standard: a
sequence number in each MAC route, so the newest location wins).

- **Equal sequence numbers:** the leaf with the lower IP wins, regardless of
  where the robot actually is
  ([bgp_route.c:1220-1243](../../../bgpd/bgp_route.c#L1220-L1243)). This
  matters for MBB overlaps where both leaves claim the robot before seeing
  each other's route.
- **Sticky MACs:** a sticky MAC always wins
  ([bgp_route.c:1106-1127](../../../bgpd/bgp_route.c#L1106-L1127)), so it
  can't be used to stabilise mobile robots.
- **Wraparound:** not a concern. The comparison is a plain 32-bit `>`
  ([bgp_route.c:1177](../../../bgpd/bgp_route.c#L1177)), and 2³² moves at 3
  a minute would take about 2,700 years per robot.

## Part 2: Physical issues

The physical facts below come from a web search, and almost all of it is
vendor material with no independent measurements. Treat the figures as
claims. How each one affects the network comes from the lab tests and FRR
code.

### 7. How long a roam takes varies widely

**What sources say:**
- With 802.11r (the IEEE Wi-Fi fast-roaming standard), handovers are claimed
  under ~50 ms, and other client-side "rapid roaming" under ~150 ms [4][5].
- Moxa says a client "typically" takes 3–5 s to recover from a roam [6].
- A US patent describes an AGV taking ~8 s just to scan channels [7].
- 802.11r support is reported as patchy on robots and unavailable in some
  network setups [1].

**Why it matters here:** the BBM stress data shows the IP-learning race
depends on the robot's gap.
- The old leaf's withdraw takes ~120 ms (median). An extra ~50 ms of delay
  won the race on every move, and an extra 25 ms still lost once in 48 moves
  ([findings summary](mobility_reproduction_findings.md)).
- So a fast 802.11r roam (<50 ms) lands right where the IP gets missed. A
  slow roam avoids the race but turns into a seconds-long outage.
- This comes from 8-robot BBM runs, not real Wi-Fi.

### 8. The robot just drives out of range

- In a real roam, the old access point usually isn't told that the robot
  left. The warehouse test's default `silent` mode models this: the old
  leaf's port stays up, and it keeps the robot's MAC until EVPN reports the
  move
  ([test_evpn_capstone_warehouse.py:40-52](../../../tests/topotests/bgp_evpn_capstone/test_evpn_capstone_warehouse.py#L40-L52)).
- In the move-outage runs, this is the case where every move lost traffic
  for 152–276 ms while the old leaf waited for EVPN
  ([findings summary](mobility_reproduction_findings.md)).

### 9. The radio environment changes all the time

**What sources say:**
- Stock is "the single largest variable in the RF environment, and it moves
  every day" [1], and dead zones "shift and change as inventory levels
  fluctuate" [3].
- Metal racks and dense inventory weaken the signal, and moving pallets cause
  shadowing and roaming problems [2].
- A robot's own load or metal cage changes its radio profile each time it
  picks something up or turns [1].
- Robots often carry a single-antenna (1×1) radio mounted low in a steel
  chassis. Measured signal has been reported 12–20 dB below predicted [1].

**Why it matters here:** expect short dropouts where the robot doesn't
actually move, and roams to whichever access point happens to be strongest,
not the next one along.
- `test_signal_dropouts` models the dropouts
  ([test_evpn_capstone_warehouse.py:91-93](../../../tests/topotests/bgp_evpn_capstone/test_evpn_capstone_warehouse.py#L91-L93)).
- In `bbm` mode the leaf treats each dropout as a departure, so a dropout
  costs a full withdraw and re-advertise even though the robot never moved.

### 10. Bouncing between two access points

- **Unverified:** no source on this ("ping-pong" roaming at the edge of
  coverage) was found, so how often it happens is unknown.
- If it does, each bounce is a real move to EVPN: a sequence-number bump, a
  set of route updates, and one more count toward duplicate detection's
  5 moves in 180 s
  ([bgp_evpn_private.h:377-378](../../../bgpd/bgp_evpn_private.h#L377-L378),
  counted in
  [zebra_evpn_mac.c:496-542](../../../zebra/zebra_evpn_mac.c#L496-L542)). A
  robot parked on a cell edge could get flagged as a duplicate without going
  anywhere.
- It's also the setting for the MBB flip-flop, where the robot answered on
  the old link and the sequence number jumped by 3.

### 11. Many robots moving at once

- **Inference, no source:** shift changes, a convoy crossing between areas,
  or an access point rebooting would push many robots to roam in the same
  instant. That's a burst, not the steady 2,500 moves/s worked out in
  [The scale this implies](#the-scale-this-implies).
- Step 15 (concurrent moves) in
  [reproduction_next_steps.md](reproduction_next_steps.md) would measure it,
  but it's proposed and not built.

## What the lab doesn't cover

- Moves are traffic-control (`tc`) drop filters or virtual link changes.
  There's no real Wi-Fi, scanning, signal loss or interference
  ([findings Caveats](mobility_reproduction_findings.md#caveats)).
- The only physical setting the lab can vary is the roam gap
  (`WAREHOUSE_ROAM_GAPS` in
  [test_evpn_capstone_warehouse.py:295-298](../../../tests/topotests/bgp_evpn_capstone/test_evpn_capstone_warehouse.py#L295-L298)).
- Behaviour above 8 robots, the access point to leaf layout, and control-plane
  CPU are all unmeasured. Steps 6 (scale to the small warehouse) and 9
  (extrapolate to the large one) in
  [reproduction_next_steps.md](reproduction_next_steps.md) are still open.

## Possible next run (proposed, not run)

Sweep the roam gap across the range the sources report: ~50 ms (802.11r),
~150 ms (rapid roaming) and 3–5 s (slow recovery). That would show where real
roaming lands relative to the IP-learning race. It's a BBM-mode setting, so
for MBB work it's context rather than direct evidence.

## Sources

Mostly vendor or trade material; the figures are claims, not independent
measurements.

1. [electronicsforu: Designing reliable Wi-Fi for automated warehouses](https://www.electronicsforu.com/special/designing-reliable-wi-fi-for-automated-warehouses-supporting-amrs-scanners-and-industrial-iot)
2. [HPE Aruba warehouse design guide](https://arubanetworking.hpe.com/techdocs/aos/wifi-design-deploy/design-guides/warehouse/)
3. [Purple: WiFi for warehouses](https://www.purple.ai/en-us/blogs/wifi-for-warehouses)
4. [ISA: Implementing rapid roaming technology](https://www.isa.org/intech-home/2022/june-2022/departments/implementing-rapid-roaming-technology)
5. [automation.com: Implementing rapid roaming technology](https://www.automation.com/article/implementing-rapid-roaming-technology)
6. [Moxa newsletter, Feb 2019](https://event.moxa.com/newsletter/connection/2019/02/feat_01.html)
7. [USPTO patent: Intelligent roaming in AGV application](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/6332077)
