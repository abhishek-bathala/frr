# Scaling Options: Fewer Instructions, Fewer Entries per Leaf

How the fabric and the controller could be changed so that the fleet test's
design holds up at warehouse scale. Four ideas from the team are assessed,
then other ideas that came out of our runs.

Every idea is judged against what we measured, in
[mobility_reproduction_findings.md](mobility_reproduction_findings.md) and
[fleet_mobility_results.md](fleet_mobility_results.md), and against FRR's
source. **None of these options has been run.** Source line numbers are for
this checkout (branch `dev/sanjeeveasparan-identifying-problem`). Where the
upstream code was checked, it was against the local `origin/master` ref,
`168bcfed24`.

## What has to shrink, and by how much

From the 8, 40 and 100-robot fleet runs with the zebra fix
(`~/packet_captures/mbb/fleet_scale/final_*`), extrapolated to the
proposal's large warehouse: 50,000 robots on 5,000 access-point leaves, at
3 moves per robot per minute, which is 2,500 moves/s.

| Load | Measured | At 50,000 robots | What sets it |
|---|---|---|---|
| Instructions | 76 / 382 / 952 per s at 8 / 40 / 100 robots | about 475,000 per s, plus as many ACKs | one HOLD per robot every 100 ms |
| HOLDs as a share of all instructions | **99.2%** in every run | same | HOLD is a "stay where you are" sent every 100 ms |
| Controller CPU | 0.32 ms per instruction | about 150 CPUs | one controller program |
| Per-move CPU, each daemon | spine bgpd 4–6 ms; robot-leaf bgpd and zebra about 3.5 ms | 9–15 CPUs each; one core runs out at 3,300–5,000 robots | every leaf takes every robot's routes |
| Type-2 routes per leaf | 2 per robot | about 100,000 (estimate) | every leaf imports VNI 1000 and VRF500 |
| ARP copies per broadcast | leaves − 1 underlay copies, robots − 1 deliveries | 4,999 copies and 49,999 deliveries | ARP suppression off, flooding by ingress replication |

Two things put a robot's routes on every leaf:

- **The L2 side.** Every robot leaf imports route target 1000:1000 for
  VNI 1000 (`leaf1/frr.conf`, `vni 1000` block).
- **The L3 side.** A robot's MAC+IP route also carries the VRF's export RT
  (`build_evpn_route_extcomm`, `bgpd/bgp_evpn.c:1387`). Every leaf in
  VRF500 imports routes by RT match (`is_route_matching_for_vrf`,
  `bgpd/bgp_evpn.c:4095`).

So every leaf also gets every robot's `/32`.

## The rules any change has to keep

Four mobility mechanisms rely on which leaves know a robot. Each idea below
is checked against these.

- **R1. The new leaf must still hold the old leaf's route when the robot
  arrives.**
  - This is what makes the move count as a move. zebra raises the sequence
    number only if the MAC is still remote:
    `loc_seq = MAX(rem_seq + 1, loc_seq)`
    (`zebra/zebra_evpn_mac.c:2285-2287`).
  - The sequence number is RFC 7432 §15 (MAC Mobility: the sequence number
    that decides which leaf's route for a MAC is current).
  - Without the old route, the robot is advertised as a new host with
    sequence 0.
- **R2. Anyone still holding the old route must also get the new one, or
  the old one has to be withdrawn.** bgpd prefers the higher sequence
  number (`bgpd/bgp_route.c:1174-1186`). A leaf that has the old route at
  sequence N and gets nothing newer keeps sending to the old leaf.
- **R3. The zebra fix needs a remote copy to probe.**
  - It probes only a neighbor that zebra still holds as remote when the MAC
    becomes local (`zebra_evpn_process_neigh_on_local_mac_change`, commit
    795c0834f8).
  - That probe is RFC 9721 §6.8 (Mobility Convergence: optional ARP probing
    to relearn a moved host's IP).
  - With no remote copy, the robot is back to relying on its own ARP.
- **R4. The controller's leaf needs a current `/32` for every robot it
  talks to.**
  - Without one it falls back to the `/24`, which hashes to one fixed leaf.
  - Only the robot's own leaf can resolve the robot: the robot's reply
    goes to the anycast gateway MAC (Fact B, confirmed by capture in run C2;
    upstream issue #22078).

## Idea 1: more than one data plane

"Data plane" here means splitting the single overlay segment, so that each
part carries only some robots. There are two ways to do that.

### 1a. One L2 segment (VNI) per zone, all in VRF500

- **Fewer entries:**
  - MAC routes, the flood list and the bridge's MAC table cover only the
    leaves and robots in that zone.
  - The `/32` host routes still reach every leaf in VRF500, because the
    MAC+IP route carries the VRF's RT. To stop that, the VRF RTs must be
    split too (idea 4).
- **Less ARP flooding:** the measured formulas apply per segment. A zone of
  L leaves and R robots costs L − 1 copies and R − 1 deliveries per
  broadcast, instead of 4,999 and 49,999.
- **Instructions:** unchanged. The controller still sends to every robot.
- **Impact on mobility:**
  - Within a zone, nothing changes.
  - Across zones the robot changes subnet, so it must change its IP. That
    is RFC 9721 §3.2's "same MAC, new IP" case (Mobility Scenarios: a host
    that keeps its MAC but gets a new IP).
  - The zebra fix already handles the old IP correctly. In the
    probe-failure test `ip_changed`, the new leaf probed the old IP, got no
    answer, and never advertised it.
  - Getting the new IP and telling the controller is outside EVPN. How long
    that takes isn't measured.
- **Verdict:** good for flooding and L2 state, if robots rarely cross
  zones. It doesn't help the per-leaf `/32` count or the controller on its
  own.

### 1b. Separate fabrics (pods) joined by super-spines

- This only shrinks per-leaf state if routes are filtered at the pod
  boundary. If one VNI is stretched across pods, every pod still needs
  every robot's routes, because of R1 and R2.
- **Verdict:** this is how 1a or idea 4 would be built at 5,000 leaves. It
  isn't a gain on its own.

## Idea 2: each leaf keeps only its local neighbor entries

What changes: zebra no longer installs remote robots' IPs in the kernel.
Three teammate branches already do this (yifan, zv1, lostone:
`zebra_evpn_rem_neigh_install()` no longer calls `dplane_rem_neigh_add()`).
Stock FRR has no setting for it: zebra installs a remote neighbor whenever
it's remote and the VNI has an SVI (`zebra/zebra_evpn_neigh.c:96-121`).

| Factor | Effect | Evidence |
|---|---|---|
| Kernel neighbor entries | fewer | — |
| Kernel hard limit (`gc_thresh3`) | **no help** | zebra's `extern_learn` copies don't count toward it: 3,000 of 3,000 added against a limit of 1024 (kernel test, `~/packet_captures/extrapolation_50k/`) |
| bgpd and zebra work per move | **unchanged** | bgpd still gets every route, and zebra still tracks every remote neighbor. Only the kernel install is skipped |
| The root cause | gone (no `NOARP` copy to block the ARP) | — |
| The zebra fix | **stops working** | it has no remote copy to probe (R3) |
| Fallback when the `/32` is missing | **gets worse** | the hashed leaf delivers only if it holds a neighbor entry for the robot. With the fix (`bbm_008_fix`), 50 of the 52 instructions sent while leaf5 had no `/32` got through. With stock zebra, where no leaf had the IP, 13,465 of 13,470 lost instructions died at the hashed leaf (`leafN:vni500:in`). Without remote copies the hashed leaf must ARP, and Fact B says it never hears back |
| Misses in practice | no better | lostone's make-before-break runs missed the IP on 6 of 96 moves both with and without the patch. With it, the old leaf's withdraw deleted the new leaf's kernel-learned entry (`zebra/zebra_evpn_neigh.c:801`, the kernel deletes by address) |

- **Verdict: not recommended.** It removes the symptom we fixed in zebra,
  but it doesn't cut the work that grows with scale (BGP and zebra). It
  also breaks the fix and the `/24` fallback.
- If kernel table size becomes the problem, raising the leaf's neighbor
  limits is the direct fix.

## Idea 3: more controllers, or more spines

### 3a. More controllers

The controller is where load showed up first:

- every late instruction in the final runs waited in the controller program;
- it needs 0.32 ms per instruction;
- every instruction goes through leaf5.

There are two ways to split the robots:

- **By robot (a hash of the robot ID).**
  - No handoff when a robot moves.
  - Each controller's load and its leaf's traffic divide by the number of
    controllers.
  - Every controller's leaf still needs every robot's `/32`, because a
    robot's route can be anywhere (R4).
- **By zone.**
  - A controller only needs the `/32`s of its zone, which fits idea 4's
    route-target import.
  - A robot crossing zones must be handed over. Today the controller learns
    a robot's position from its POSITION report, so the new zone's
    controller would take over on the first POSITION it receives.
  - That handoff is new protocol work and a new place to lose
    instructions.
- **Impact on mobility:** none on EVPN. Controllers don't move.
- **In this lab:** only leaf5 has VNI 2000 (the controller's segment), so a
  second controller on another leaf needs a topology change.
- **Verdict:** needed at any large scale. It is the only option that
  spreads the 475,000 instructions/s over several machines and leaves.

### 3b. More spines

- **Per-spine work: unchanged.** Every leaf peers with every spine
  (`leaf1/frr.conf`: `eth-spine1` and `eth-spine2`; `spine1/frr.conf`: all
  five leaves). So every spine still handles every move: 4–6 ms of bgpd per
  move.
- **Per-leaf work: more.** A leaf gets each route change once from each
  spine. At a bystander leaf we measured 4–8 UPDATE messages per move with
  2 spines (break_before_make.md, BGP churn). That count wasn't split by
  spine.
- **What it does help:** underlay capacity for the instruction traffic
  (about 0.7 Gbit/s each way through leaf5, estimated) and redundancy.
- **Filtering at the spines would help, but FRR can't do it automatically.**
  - FRR has no RT Constraint. RFC 4684 (Constrained Route Distribution: a
    peer tells its neighbors which route targets it imports, so routes are
    sent only where they're needed) has no support in bgpd.
  - Its "no bgp retain route-target all" filter applies only to the MPLS
    VPN address family (`bgpd/bgp_route.c:6309`), not EVPN.
  - Filtering would have to be static outbound route-maps on the spines,
    using `match extcommunity` (`bgpd/bgp_routemap.c:6243`).
- **Verdict:** adds capacity and resilience, not scale. Don't add spines to
  cut control-plane load.

## Idea 4: robots known only at their leaf and the adjacent leaves

What changes:

- Each leaf exports its robots' routes with its own route target (for
  example `65011:1000`).
- Each leaf imports only its own and its neighbors' RTs.
- The controller's leaf imports everything, using a wildcard such as
  `*:1000`.

FRR supports this today: per-VNI and per-VRF `route-target import` take a
list, including wildcards (`bgpd/bgp_evpn_vty.c:7347` for the VRF, `:7782`
for a VNI; the same on upstream).

| Factor | Effect |
|---|---|
| Routes and zebra entries per robot leaf | robots on that leaf and its k neighbors: 10 × (1 + k) at 10 robots per leaf, so 50 robots at k = 4 instead of 50,000 |
| Kernel MAC and neighbor entries | the same reduction |
| bgpd work per leaf | **partly reduced.** Without RT Constraint, the spines still send every route to every leaf, and bgpd still receives and stores what it doesn't import (the retain filter above is MPLS VPN only). Only import, zebra and kernel work shrink. Spine route-maps would cut the rest |
| Controller leaf | unchanged: it still imports every robot |
| ARP flooding | unchanged, unless the segment is also split (idea 1a) |

**Impact on mobility:**

- **Moves to an adjacent leaf: unchanged.** The new leaf already held the
  old leaf's route (R1, so the sequence goes up and the fix can probe). The
  old leaf gets the new leaf's route and withdraws (R2). This is the
  situation of every move in our fleet tests.
- **Moves to a non-adjacent leaf break mobility.**
  1. The new leaf has no remote entry, so it advertises the robot at
     sequence 0 (R1).
  2. The controller's leaf has the old route at sequence N, and N beats 0
     (`bgpd/bgp_route.c:1177`), so it keeps routing to the old leaf.
  3. The old leaf never imports the new leaf's route, so it never
     withdraws.
  4. If the old leaf's access port stays up, it keeps the robot's MAC
     until bridge ageing, 300 s on leaf1 (break_before_make.md, Detection).
  5. The fix has nothing to probe (R3).
- **Real roaming isn't always to the next access point.** The vendor
  sources in
  [warehouse_scale_and_physical_issues.md](warehouse_scale_and_physical_issues.md)
  (issue 9) say robots roam to whichever access point is strongest.

**Verdict:**

- It's the only EVPN-native way we found to cut per-leaf routes, zebra
  state and kernel entries by orders of magnitude.
- It's safe only if non-adjacent moves can't happen, or have a fallback.
  Possible fallbacks:
  - a wider neighborhood;
  - the robot re-announcing itself;
  - a way for the controller's leaf to notice a sequence-0 route for a MAC
    it already has at a higher sequence.
- It needs the adjacency map kept in the configs, and spine route-maps if
  bgpd load is to drop too.

## Other ideas from the runs

### Cut the instructions themselves (biggest lever, no fabric change)

- **HOLDs are 99.2% of all instructions.**
  - The 100 ms rate comes from our tests, not from the project proposal,
    which gives no instruction rate (findings, "Second problem").
  - Possible changes:
    - send a HOLD only when the plan changes;
    - let the robot hold by default;
    - lower the heartbeat rate.
  - Going from 0.1 s to 1 s cuts instructions and ACKs by 10×.
- **The ACK doubles the packets.** One ACK per instruction. A cumulative
  ACK, or folding it into the next POSITION, would halve the traffic.
- **What not to do:** per-zone multicast instead of unicast. With ingress
  replication, every broadcast or multicast frame costs leaves − 1 copies
  and reaches every robot in the segment (ARP-flooding formulas). zebra
  also supports a PIM-SM flood mode (`zebra/zebra_evpn.c:51-54`), but it
  hasn't been tested.
- **Edge controllers:** a controller per zone or leaf runs the 100 ms loop
  locally, and a central controller sends goals. Instructions then stay on
  the leaf and don't cross VXLAN. That's a change to the application, not
  the fabric.
- **Tradeoff:** a slower heartbeat means the controller notices a lost
  robot later. Today a stranded robot shows up within 100 ms.

### Close the fix's remaining window (zebra)

- In `bbm_040_fix`, host32 was stranded:
  - its ARP arrived while zebra's copy was still in place, so the kernel
    ignored it;
  - zebra then handled the old leaf's withdraw before the robot's MAC
    became local, so no probe was sent.
- The withdraw path just deletes a remote neighbor unless a probe is
  already running (`zebra_evpn_neigh_remote_uninstall`,
  `zebra/zebra_evpn_neigh.c`).
- **Option:** keep a withdrawn neighbor's IP for a short time against its
  MAC. If the MAC becomes local within that time, probe the IP. Not built.
- This only matters for break-before-make. In make-before-break the
  withdraw can't arrive first, because zebra sends the MAC to bgpd and
  queues the probe in the same function (`zebra/zebra_evpn_mac.c:2364-2370`).

### Let any leaf resolve a robot (anycast gateway)

- Fact B is why the `/24` fallback fails. Every leaf asks from the shared
  anycast address, and the robot's reply ends at its own leaf.
- Our leaves put the anycast IP and MAC straight on `br1000`. FRR's docs
  put them on a macvlan device (`doc/user/evpn.rst:1043-1083`).
- Upstream issue #22078 reports the same drop. The reporter's setup worked
  with open PR #22030 plus `arp_accept=1`, per the thread; not tested here.
- **Effect:** any `/32` gap (break-before-make, saturation) stops stranding
  robots.

### Stop leaf5 splitting a moving robot over two leaves

- During every move, leaf5 has the `/32` on both the old and the new leaf.
  bgpd compares the sequence number only in the EVPN table
  (`bgpd/bgp_route.c:1096-1097`), imports each path into the VRF on its own
  (`bgpd/bgp_evpn.c:4862-4867`), and keeps both as multipath
  (`bgpd/bgp_mpath.c:75`).
- On a saturated machine that window outlasted the 0.5 s overlap and
  carried 48 of 66 lost instructions.
- **Option:** take the sequence number into account in the VRF's best-path
  choice.
- Setting `maximum-paths 1` in the VRF instead might keep the old path
  rather than the new one. That's unverified, so test it first.

### Batch BGP updates

- The advertisement interval defaults to 0 for both eBGP and iBGP
  (`bgpd/bgpd.h:2542-2543`), so every change goes out at once.
- A non-zero interval would cut per-move work at high move rates, but it
  adds that much delay to every move. A budget of 100 ms leaves little
  room.
- Worth measuring, but not as a default.

### Smaller items

- **Neighbor-table settings on leaves.**
  - Idle robots lost their IP when the table held 128 or more entries
    (`gc_thresh1`, which counts zebra's copies) and they'd been silent
    60 s.
  - New ordinary entries stop at the 1024 limit.
  - Real leaves would need these sized to their robot count. Robots that
    send regularly avoid the idle deletion.
- **Duplicate detection: tune it, don't turn it off.**
  - `dup-addr-detection max-moves N time M` exists.
  - The defaults (5 moves in 180 s, `bgpd/bgp_evpn_private.h:377-378`) flag
    normal roaming.
  - A threshold above the robots' move rate keeps loop protection.
- **Controller on the robots' subnet.**
  - In `stress_shared`, the IP was missed on 20 of 48 moves, but the
    controller lost nothing: its traffic was bridged by MAC, which
    converged every time.
  - It doesn't shrink any table. It's a robustness option.
- **Break-before-make needs a longer gap, or the robot re-ARPing.**
  - In the warehouse runs the race flipped between a 60 ms and a 180 ms
    gap.
  - In guna's runs, four ARPs 250 ms apart recovered every move.

## Summary

| Idea | Controller load | Per-leaf state | Mobility | Recommendation |
|---|---|---|---|---|
| 1a. Zone VNIs | – | L2 state and flooding ↓; `/32`s unchanged | IP change across zones | only if zone crossings are rare |
| 1b. Pods | – | only with filtering | – | a way to build 1a or 4 |
| 2. Local entries only | – | kernel only, not the hard limit | breaks the fix and the fallback | **no** |
| 3a. More controllers | ÷ number of controllers | – | none (by robot); handoff (by zone) | **yes** |
| 3b. More spines | – | per-leaf updates ↑ | none | capacity only |
| 4. Neighborhood RTs | – | ↓ by orders of magnitude | non-adjacent moves go stale | **yes, with a fallback**; test first |
| Fewer HOLDs and ACKs | ↓ up to 10× and more | – | none | **yes, first**; check the requirement |
| Zebra short-memory probe | – | – | closes the break-before-make window | worth building |
| Anycast gateway per docs or PR #22030 | – | – | makes the `/24` fallback work | worth testing |
| Sequence-aware VRF choice | – | – | removes the two-leaf split | worth investigating |

There's no single best option. The largest measured cost, 99.2% of
instructions, can be cut without touching the fabric (fewer HOLDs and ACKs,
more controllers). The per-leaf state needs neighborhood route targets, and
those are only safe once non-adjacent moves are handled.

## Possible experiments (each to be agreed first)

1. **HOLD interval sweep** at 100 robots (`FLEET_INSTRUCTION_INTERVAL` 0.1,
   0.5 and 1 s, which already exists). Measure controller CPU, leaf5
   traffic and whether any mobility metric changes.
2. **Neighborhood route targets on the 4 robot leaves.**
   - Each leaf exports its own RT and imports its own plus its two ring
     neighbors'. leaf5 imports `*:1000` and `*:500`.
   - The current round-robin moves are all adjacent. Add one jump move
     (leaf1 → leaf3) to measure the stale-sequence case.
3. **Zebra short-memory probe** for the break-before-make window, measured
   with the break-before-make fleet test at 40 robots.
4. **Anycast gateway on a macvlan** following `doc/user/evpn.rst`, with and
   without `arp_accept=1`, in the stock break-before-make fleet run.
   Measure whether stranded robots recover.
