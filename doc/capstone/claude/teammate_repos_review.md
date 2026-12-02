# Other Teams' Branches: What Helps the Reproduction

A review of five other capstone branches for anything that bears on the
IP-learning problem in
[mobility_reproduction_findings.md](mobility_reproduction_findings.md).
Each branch was fetched and diffed against its merge-base with this fork's
`master`. Run data the teams committed was re-analysed where it could answer
one of our questions.

The make-before-break findings, compared with our own MBB results, are in
[teammate_repos_mbb.md](teammate_repos_mbb.md).

| Branch | Tip reviewed | Short name used here |
|---|---|---|
| `AruruGunabhiram/frr` `dev/guna-experiments` | `bcdc42238f` (2026-11-10) | guna |
| `Th3LostOne/frrouting-capstone` `capstone` | `63766a70d7` (2026-11-18) | lostone |
| `vanshp968/frr-capstone_project` `dev/vanshpatel.evpn_mobility` | `088a2f7706` (2026-10-18) | vansh |
| `Zongrui-Liu/capstone` `dev/yifansun` | `27685106bf` (2026-11-17) | yifan |
| `Zongrui-Liu/capstone` `capstone_v1` | `a6b37c8f7e` (2026-11-12) | zv1 |

## Summary

1. **Three branches change zebra so that it no longer installs remote host IPs
   in the kernel.** yifan, zv1 and lostone carry the same patch to
   `zebra_evpn_rem_neigh_install()`. That is the function that creates the
   `NOARP` entry that blocks the robot's ARP. yifan's runbook calls it "the
   supervisor's FRR C patch". It isn't in upstream FRR master.
2. **The patch didn't stop the failure in the one before/after pair we have.**
   lostone ran its MBB test once without the patch and once with it. Both
   runs missed the IP on 6 of 96 moves, the same 6 moves (each robot's first
   move). With the patch the failure happens a different way: zebra's delete
   on the old leaf's withdraw removes the new leaf's *kernel-learned* entry.
   That is the risk zebra's "TBD" comment names.
3. **guna confirmed the same `NOARP` mechanism on its own** (single robot,
   break-before-make, 20 matched trials). It also measured what extra ARPs do:
   one immediate ARP didn't help, while one ARP after 3 s, or four ARPs
   250 ms apart, recovered every run.
4. **lostone's break-before-make test waits 50 ms between links**, the delay
   that hid the race in every move of our `stress_delay_0.05s` run. Its
   make-before-break test usually starts the MAC move about 285 ms before the
   robot's deliberate ARP, which works the same way.
5. **Packet paths from guna partly contradict our anycast explanation for the
   lost traffic.** One probe sent to a non-local leaf was delivered.

## 1. The zebra patch (yifan, zv1, lostone)

### What it changes

All three branches add the identical change to
`zebra/zebra_evpn_neigh.c` (the diffs hash the same). In yifan it's commit
`9a26a5e5de` ("Fix EVPN remote neighbor learning behavior", 2026-11-12). In zv1
it's part of `a6b37c8f7e` (2026-11-12) and in lostone part of `63766a70d7`
(2026-11-18). `zebra_evpn_rem_neigh_install()` (`zebra/zebra_evpn_neigh.c:96`
in this fork) keeps marking the neighbor active in zebra but no longer calls
`dplane_rem_neigh_add()`. The kernel never gets the `extern_learn NOARP proto
zebra` entry, so nothing on the new leaf can block the robot's ARP.

The patch's comment says the L3VNI next-hop entries are unaffected. That
checks out: they're installed through `_nh_install()` / `zl3vni_nh_install()`
(`zebra/zebra_vxlan.c:1738`, `:1765`), not through this function. The comment
also says remote L2VNI entries "are used for kernel ARP/ND suppression".
That's a reason to keep them in general, but it doesn't apply to this
topology: nothing in `test_evpn_capstone.py` sets `neigh_suppress` on the
bridge ports.

Where it came from: yifan's
`tests/topotests/bgp_evpn_capstone/FRR_EVPN_Capstone_Command_Runbook.md`
line 9 says "The supervisor's FRR C patch must already be built and installed
in the container". No author or source is recorded beyond that. Upstream FRR
master (`08ff38211f`, 2026-11-19) still calls `dplane_rem_neigh_add()` in this
function (line 115) and still has the "TBD" comment (line 924).

### What it leaves in place

zebra still deletes the IP from the kernel when a remote MAC+IP route is
withdrawn. `zebra_evpn_neigh_uninstall()` (`zebra/zebra_evpn_neigh.c:801`)
sends `dplane_rem_neigh_delete()` for any neighbor zebra holds as remote. The
patch doesn't touch it. The kernel removes the entry by address and device,
whoever created it: `neigh_delete()` looks it up, sets it `FAILED` with the
admin flag and removes it (Linux v6.8, `net/core/neighbour.c:1941-1952`). So
if the new leaf's kernel has its own entry for the robot, but zebra still has
the robot as remote, the old leaf's withdraw deletes that entry. That is what
the "TBD" comment warns of: "the kernel may accidentally end up deleting a
just-learnt local neighbor".

### What lostone's runs show

lostone's MBB test was run on 2026-11-17 and again on 2026-11-18, with the
same settings: 6 robots, 96 moves, a 0.5 s hold after the learning ARP, and
leaf1–3. Its kernel neighbor logs (`leafN-neigh.jsonl`) show which zebra was
running. The 11-17 run has `NOARP proto zebra` entries for the robots on
every robot leaf (64–96 lines per leaf). The 11-18 run has none, so the
patched zebra was running.

The per-move results below come from those logs. The new leaf is counted as
blocked if its last entry for the robot's IP before the learning ARP was
zebra's `NOARP` entry. It's counted as having learned the IP if its kernel
logged an entry without `proto zebra` before the robot's next move.

| | 11-17, unpatched | 11-18, patched |
|---|---|---|
| Moves where the new leaf held zebra's `NOARP` entry at the ARP | 6 | 0 |
| IP never learned | **6** (all 6 blocked moves) | **6** |
| Which moves | batch 1, one per robot | batch 1, one per robot |
| IP learned on the other 90, after the ARP | 7–34 ms (median 15) | 2–42 ms (median 12) |

The patched run's batch-1 misses, for host11 (leaf1 → leaf2):

| Time after move start | Event (patched run) |
|---|---|
| −1.100 s | leaf2, leaf3, leaf4: `45.0.0.11 … STALE` (the robot's ARP for the gateway, flooded in VNI 1000, reaches every leaf) |
| +0.347 s | robot's learning ARP on leaf2 (`send_start`); leaf2 logs no neighbor event for `45.0.0.11` |
| +0.348 s | leaf2 learns the robot's MAC on its port |
| +0.538 s | leaf2, leaf3, leaf4: `45.0.0.11 … FAILED` → `Deleted` (no `proto zebra`: these were the kernel's own entries) |
| — | leaf2 never relearns the IP during this move |

Without the patch these leaves would have held zebra's `NOARP` copy, which
replaced the `STALE` entries at −1.374 s in the unpatched run. With the
patch, the kernel kept its own `STALE` entry. The robot's ARP produced no
netlink event, so zebra presumably never saw a local neighbor and still had
the robot as remote. The old leaf's withdraw then deleted the entry. The
event order is from the logs. The zebra reasoning fits the source above but
wasn't traced with zebra debugs.

**What this means for us:** in this harness the patch moved the failure
rather than removing it. The robot must still ARP after the old leaf's
withdraw, unless the new leaf has no entry for the robot at all. With the
patch, every leaf picks up a `STALE` entry from each flooded gateway ARP, so
the new leaf usually has one. That's one harness and one run each. It's
untested in our stress and move-outage tests.

## 2. lostone's multi-robot BBM and MBB tests

`multiple_robot_movement - BBM/` and `multiple_robot_movement - MBB/`: six
robots (two each on leaf1–3) follow home → next → third → next → home. leaf4
only observes. There are no controller pings. Checks run 2 s after each batch.

**BBM waits 50 ms between links.** `BREAK_S = 0.05` in
`test_multiple_robot_movement.py:34`, and every saved run records `break_s:
0.05`. That's the `ATTACH_DELAY` at which our `stress_delay_0.05s` run never
lost the race. Their analyser's estimate of MAC+IP advertisements, from the
spine captures, still came up short in two of six runs: 42/48 on 11-13 and
89/96 on 11-17. The other four runs were 48/48 or 96/96. The BBM runs have
no kernel neighbor logs, so per-move causes can't be checked.

**MBB uses a Linux bond** per robot (active-backup, `all_slaves_active 1`,
`num_grat_arp 0`, `test_mbb_multiple_movement.py:56`). The robot keeps one
netdev and IP, the new cable becomes the active slave, one Scapy ARP for the
gateway is sent, and the old cable is removed at least `MBB_OVERLAP_S` (0.5 s)
later. This models make-before-break differently from our move-outage test,
which moves the IP between two interfaces.

**An early frame usually starts the MAC move before the deliberate ARP.**
From the FDB logs (both MBB runs, same pattern):

| Batches | Moves | New leaf learns the robot's MAC |
|---|---|---|
| 1–2 | 12 | at the learning ARP (within 20 ms) |
| 3–16 | 84 | ~285 ms **before** the learning ARP (median) |

The early frame isn't an ARP (the leaf ARP captures show only the deliberate
one at +6.798 s for host11's move 3, against the MAC learned at +6.514 s).
What it is wasn't identified, because only ARP was captured. In batches 3–16
the new leaf's entry for the robot was deleted 176–241 ms (median 215 ms)
after the MAC became local there. That is the new leaf advertising the MAC,
the old leaf withdrawing MAC+IP, and the withdraw reaching the new leaf. It
happens before the ARP, which then learns the IP. Like our `ATTACH_DELAY`,
this hides the race. Batch 1 was the only batch with an entry in place at
the ARP, and it missed every time. Batch 2 had no entry because batch 1's
misses had cleared it.

**Data point for us:** for make-before-break, ~215 ms from the new leaf
learning the MAC to the withdraw clearing its entry (90 moves per run). Our
move-outage test measured 132–227 ms for just the first leg (new leaf learns
→ old leaf updated).

**Duplicate flags only in MBB:** 162 at checkpoints in both MBB runs, 0 in
every BBM run except one (7). It looks like our make-before-break flip-flop,
but their report doesn't establish the cause. Their analyser counts
advertisements from any originating leaf, so a flip back to the old leaf
would also count towards "advertise MAC/IP".

## 3. guna: independent causal study and BBM-vs-MBB

### `doc/capstone/experiment-results/week5-ip-relearning-causal/` (commit `f8fad0e962`, 2026-11-03)

Single robot (host11), leaf1 → leaf2, break-before-make, DAD on (defaults),
10 Hz controller probes, five fresh topologies per condition. It has
netlink listeners, captures and router logs. Its decision: "CAUSAL MECHANISM
PARTIALLY SUPPORTED". The same `NOARP` → ignored ARP → withdraw → `/32` lost
chain as ours, with each step rated separately in `hypothesis-status.csv`.

| Condition (n = 5 each) | Probe losses per run | Runs with leaf2 local IP and leaf5 `/32` via leaf2 |
|---|---|---|
| No deliberate ARP after the move | 68, 69, 1, 76, 70 | 1 / 5 |
| One gateway ARP right away | 67, 70, 1, 75, 70 | 1 / 5 |
| One gateway ARP after 3 s | 1, 18, 19, 19, 18 | 5 / 5 (one recovered before the ARP was sent) |
| Four gateway ARPs at 0 / 250 / 500 / 750 ms | 0, 1, 0, 1, 1 | 5 / 5 |

Where it agrees with us: an ARP sent while the `NOARP` entry exists does
nothing. One sent after the withdraw relearns the IP. That matches our
re-ARP move-outage run. Like us, they had a run that recovered with no
deliberate ARP (`raw-delayed-01`). Our findings also leave those late learns
unexplained.

**Packet paths (relevant to our unconfirmed anycast explanation):**
`controller-packet-paths.csv` traces two probes during a missing `/32`. One
went leaf5 → leaf3 (not the robot's leaf) and wasn't seen again. The other
also went to leaf3, which bridged it over VNI 1000 to leaf2, and the robot
replied. So traffic sent to a non-local leaf isn't always lost. Our
explanation (the non-local leaf can't resolve the robot because the ARP
reply goes to the anycast gateway MAC) can't be the whole story, at least
while that leaf still has an entry for the robot. They didn't establish where
the lost probe was dropped.

### `phase1-bbm-vs-mbb/`

Single robot, dual attachment by a second veth with the same MAC and a raw
GARP, five trials each of BBM and MBB with 100, 250 and 500 ms overlap. All
state comes from sequential CLI snapshots, not netlink. In three MBB-250
runs and five MBB-500 runs the new leaf's sequence number reached 3. That's
the same +3 pattern as our flip-flop moves, though they didn't establish the
cause. The `/32` was sampled absent in 4/5 MBB-100 and 5/5 MBB-500 runs,
each time with leaf5's lookup resolving to leaf3 (`10.0.0.3`), a leaf that
wasn't involved in the move. We inferred that leaf5's subnet route lands on
leaf2 in our move-outage test. Their data shows it can land on another leaf,
so recording the next hop per move, as planned, is worth doing.

## 4. yifan and zv1: identity rotation with GARP

Both move robots differently from us: robots don't change cables. Each
fixed host port takes on another robot's IP and MAC (yifan's
`ring_mobility.py`, a 4- or 8-robot clockwise rotation; zv1's
`evpn_capture_mobility.py`, pair swaps). Both rely on the patch above. The
default trigger is kernel GARP (`arp_notify=1` on the hosts) instead of a
ping to the gateway. That needs `arp_accept=1` on the leaves' `br1000`
(`CAPSTONE_LEAF_ARP_ACCEPT=1`).

The kernel source confirms why. A GARP (sender = target = the robot's IP) is
not an ARP for one of the leaf's own addresses, so it only reaches the
generic update at the end of `arp_process()`. There a missing entry is
created only if `arp_accept` allows it (Linux v6.8, `net/ipv4/arp.c:432-450`
and `:888-910`). An existing entry is updated through `neigh_update()`
without the admin flag (`:932-933`), so zebra's `NOARP` entry would block a
GARP just as it blocks an ordinary ARP. Our findings already say this.

zv1's alternative trigger, `two_gateway_arps`, sends one gateway ARP, waits
at least 0.5 s, then sends a second. That's the same workaround as our
re-ARPs, but zv1 also runs it with the patch installed.

Useful tooling there: yifan's `verify_auto_macip.py` checks, from captures,
that the expected new leaf originated MAC+IP with its own RD after a move.
That is close to our `ip_not_learned`, but measured from BGP instead of the
kernel.

## 5. vansh

`mobility_moves.py` (October) moves host11 once by moving its veth to leaf2
and waiting for pings. There's nothing here on the IP-learning problem.

## Suggested follow-ups (to be agreed first)

- **Measure the patch in our tests** rather than adopt it: the stress test
  (bbm and mbb) and the move-outage test, with and without it, comparing
  `ip_not_learned` and the per-move outage. lostone's pair predicts misses
  will remain whenever the new leaf already has a kernel entry for the robot
  when its ARP arrives.
- **Record leaf5's subnet-route next hop per move** (already step 35's idea).
  guna saw it resolve to a leaf that took no part in the move.
- **Capture on a non-local leaf during a failed move** (our next step 8).
  guna's two traces show both outcomes, so the anycast explanation needs a
  direct check.
- **Use lostone's bond model** as a cross-check of make-before-break without
  moving the IP between interfaces. Find what its early frame is before
  comparing outage figures.
