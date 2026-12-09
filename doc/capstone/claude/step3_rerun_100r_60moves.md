# Ladder Step 3 Rerun: 100 Robots, 60 Moves Each (Stock FRR)

Command: `sudo -E bash scale_ladder.sh stock 3 3`, run inside frr-dev. This is
a rerun of ladder step `3_100r_60moves`, which was first recorded in
[mobility_reproduction_findings.md](mobility_reproduction_findings.md)
("100 robots, 60 moves each"). The first run's raw data is still in git
(commit `a3c7be96a1`) and is the comparison throughout. The numbers below
come from `scale_runs/3_100r_60moves/` (`run_info.txt`, `ctrlr_mv_init/counts.txt`,
`results.json`, `cpu.txt`, `pauses.txt`) and `scale_runs/3_100r_60moves.pytest.log`.
The per-move analysis was done on `results.json`. Run on the first run's data,
the same script gives the figures already recorded in the docs (467 of 477
losing moves with the old leaf first, a 2.3 ms median lead, the same blocks of
10 moves), so the two runs are compared the same way.

## Setup

Same settings as the first run (`run_info.txt`): make-before-break, duplicate
address detection off, 5 leaves and 2 spines, the controller on the robots'
subnet (`CTRLER_SUBNET=shared`), one ARP per move (`REARP_COUNT=0`), old link
silent during the 500 ms overlap (`MBB_OLD_TX=off`), one move per robot every
12 s (`GAP=12`), ICMP probes at 100/s per robot. That's 100 robots × 60 moves
= 6,000 moves over about 12.5 minutes.

One thing differs: **the VM now has 8 CPUs**. The first run's `cpu.txt`
header says "6-CPU VM", this one's says "8-CPU VM", and `nproc` now gives 8.
Memory is unchanged (7 GB).

## What happened

**The run is valid.** All four tests passed (`4 passed in 1167.51s`).
- **Rate held:** the mean move started 4.7 ms late and the latest 0.73 s late
  (3 s allowed). 2 of 6,000 moves were more than 0.6 s late (1% allowed).
  Probe replies were read at most 1.00 s after their window closed (99% within
  0.18 s). That doesn't change any result, since losses are judged on kernel
  arrival times.
- **Baseline clean:** 0 of 210,427 probes lost with the robots standing still.
- **No VM pauses:** `pauses.txt` is empty (no 10 ms sleep woke 100 ms or more
  late), so all 6,000 moves count. The first run excluded 190 moves.
- **The VM was much less loaded:** 1.76 cores busy on average during the moves
  (of 8), against 3.15 (of 6) in the first run. At least 2.72 GB was
  available and no swap was used (first run: 1.24 GB, 78 MB swapped out). FRR's
  daemons averaged 0.02–0.03 cores each. The probe senders took 0.38 cores
  each and the test process 0.35.

## Results

| | First run (6 CPUs) | **This rerun (8 CPUs)** |
|---|---|---|
| Moves judged | 5,810 (190 excluded for VM pauses) | **6,000 (none excluded)** |
| Moves losing traffic | 477 (8.2%) | **523 (8.7%)** |
| Probes lost per losing move | 1: 466, 2: 10, 3: 1 | **1: 465, 2: 36, 3: 12, 4: 6, 5: 4** |
| Longest outage | 20.8 ms | **74.9 ms** (budget 100 ms) |
| Never recovered, stranded, didn't move, duplicate, extra sequence bump, command lost or retried | 0 | **0** |
| Losing moves where the old leaf re-pointed the MAC before leaf5 | 467 of 477 (97.9%) | **517 of 523 (98.9%)** |
| Loss share, old leaf first / leaf5 first | 16.7% / 0.33% | **17.7% / 0.19%** |
| Moves where the old leaf went first | 48.0% | **48.7%** |
| Old leaf's lead over leaf5 in losing moves: median / 90th pct / max | 2.4 / 7.7 / 22.2 ms | **4.6 / 14.6 / 72.0 ms** |
| Moves where the old leaf led by more than 10 ms | 22 | **129** |
| Routing-table changes, busiest leaf, at 4,167 moves/s against 25,000/s | 27%, worst move 5 (83%) | **27%, worst move 5 (83%)** |
| Route + neighbor + MAC changes per move, leaves without robots / leaf1–2 | 4.16–4.17 / 3.00 | **4.15–4.16 / 3.00–3.01** |
| BGP UPDATEs sent per move, leaf / spine | 5.37–6.10 / 15.24 | **5.34–6.04 / 15.11** |
| ARP packets to robot ports per move, leaf1 / leaf2 | 102.4 / 102.4 | **102.4 / 102.4** |
| New leaf learned the robot's IP / leaf5 withdrew the `/32` | 993 / 3,099 of 6,000 | **989 / 3,180 of 6,000** |

Share of moves losing a probe, by block of 10 moves per robot: 10.4%, 9.7%,
8.8%, 6.7%, 8.3%, 8.4%.

## Issues found

### 1. The known loss mechanism, confirmed again on a different VM size

The loss is the same one found before (findings doc, "Why moves lose a probe",
and next-steps step 62): leaf5 still sends the probe to the robot's old leaf,
but the old leaf has already re-pointed the robot's MAC at the new leaf. The
old leaf's Linux bridge then won't send the frame back out `vni1000`, the
port it came in on, and drops it (`should_deliver()` in
`net/bridge/br_forward.c`, confirmed per probe with captures in step 62).
What this rerun adds:
- **The outage starts when the old leaf re-points.** In losing moves, the
  outage started a median 0.9 ms after the old leaf's kernel re-pointed the
  MAC (5th–95th percentile: −0.7 to 7.2 ms).
- **The outage lasts about as long as the old leaf's lead.** Outage minus
  lead: median 5.8 ms, 10th–90th percentile −1.0 to 9.9 ms. The longest
  outages match the longest leads (robot70 move 21: 72.0 ms lead, 68.9 ms
  outage; robot46 move 28: 56.3 ms lead, 68.4 ms outage).
- **The chance of losing a probe rises steadily with the lead, and the curve
  is the same in both runs:**

  | Old leaf's lead over leaf5 | First run | This rerun |
  |---|---|---|
  | 0–0.5 ms | 4.8% | 4.2% |
  | 0.5–1 ms | 8.8% | 7.2% |
  | 1–2 ms | 15.5% | 13.6% |
  | 2–5 ms | 29.7% | 27.2% |
  | 5–10 ms | 56.1% | 55.6% |
  | over 10 ms | 100% (22 moves) | 76.7% (129 moves) |

  So what sets the loss share is how often, and by how much, the old leaf gets
  ahead of leaf5. Each lead carries the same risk in both runs.

Classification is unchanged: not test-side, and not an FRR defect. It's kept
in the findings doc as a limitation of an FRR + Linux EVPN fabric (the user's
decision after step 62). FRR applies the update at each leaf independently,
as RFC 7432 §15 (MAC Mobility: every leaf independently takes the higher
sequence number) intends, and the drop is in the kernel bridge.

### 2. More multi-probe losses and longer outages, despite a quieter VM

58 moves lost 2–5 probes (11 in the first run), and the longest outage rose
from 20.8 to 74.9 ms. That's still inside the 100 ms budget, but it's the
closest any move in this test has come. The long leads cluster in two short
windows:
- **16:07:53–16:08:08 UTC (moves 21–22):** 5 moves lost 3 or more probes,
  among them robot70 (72 ms lead). The CPU sample at 16:07:55.84 jumped to
  4.77 busy cores (from about 2), 1.66 s after the sample before.
- **16:09:12–16:09:21 UTC (move 28):** 6 moves lost 3 or more probes. The VM
  went to 4.7–6.5 busy cores for about 9 s, with up to 3.97 cores not charged
  to any process the test can see. The test process took up to 1.73 cores,
  zebra and bgpd 0.1–0.16 cores each (against 0.02–0.03 on average), and the
  1-second sampler ran 1.0–2.5 s apart. The two moves that started more than
  0.6 s late (robot70 and robot74, move 28) are in this window.

The heartbeat didn't flag either window as a VM pause, so the VM kept
running. It was briefly overloaded, which is a different thing. What started
the bursts isn't known: `cpu.txt` doesn't attribute most of the extra load.
The test process's own share went up, and so did FRR's, but most of it was
"unattributed" (interrupt work, or processes outside the container).

### 3. The IP-learning problem is still there (unchanged)

The new leaf learned the robot's IP from its ARP on only 989 of 6,000 moves
(16.5%), and leaf5 withdrew the robot's `/32` on 3,180 (53%). The controller
is on the robots' subnet, so its traffic is bridged by MAC and this costs
nothing here. Routed traffic would depend on that `/32` (the earlier
stuck-robot results with `CTRLER_SUBNET=separate`). This is the problem the
uncommitted zebra change targets. This rerun was stock FRR.

## What we can infer

1. **The ~8–9% loss share at 100 robots is reproducible.** Two runs with
   identical settings, on different VM sizes, gave 8.2% and 8.7%. Together
   with 8.7% at 150 robots (step 2's first run), the share doesn't depend on
   the robot count from 100 to 150.

2. **Average VM load doesn't predict the loss. Short bursts of load affect
   it.** This rerun had about half the average load (1.76 against 3.15 busy
   cores, on more CPUs) and no pauses, yet slightly more moves lost a probe,
   and the worst ones lost more. The findings doc says the higher share in
   the busier of the earlier runs was "consistent with" load. This rerun
   weakens that reading: mean load went down and loss didn't. What matches the
   multi-probe losses here is the long tail of the old leaf's lead (129 moves
   over 10 ms, against 22), and that tail is concentrated in two short bursts.
   That's a correlation from two windows, not a proven cause.

3. **Nothing builds up over a long run.** Over 60 moves per robot (about
   12.5 minutes), the share stayed between 6.7% and 10.4% per block of 10
   moves, with no upward trend; the first block was the highest. Per-move
   table changes match the first run to within 0.02, and UPDATE counts to
   within 0.13.
   No robot ended up stranded, with a stale entry, or flagged as a duplicate.

4. **The control-plane projection stands.** The busiest leaf's routing table
   makes 1.60 changes per move. At the large warehouse's 4,167 moves/s that's
   27% of the 25,000/s per-router limit, and 83% if every move were as bad as
   the worst (5 changes). That's the same as the first run. FRR's daemons used
   0.02–0.03 cores each. At this scale the routers' load is not what limits
   mobility.

5. **What carries over to real hardware, and what doesn't** (extrapolation,
   not measured):
   - The mechanism carries over to any FRR + Linux-bridge fabric. Each leaf
     applies the MAC update on its own. For as long as the old leaf is ahead
     of the leaf sending traffic to the robot, frames that reach the old leaf
     are dropped.
   - The rate doesn't carry over. On this VM every router shares one
     machine's CPUs, so the spread between leaves partly reflects scheduling.
     On separate routers it would depend on BGP propagation (each leaf hears
     the update through the spines) and each router's own load. The bursts
     here suggest that any router-side load spike that delays one remote leaf
     more than another would lengthen the outage.
   - The cost per move scales with traffic. The test sends one probe per
     10 ms, and with that spacing about one probe is lost per move.
     Higher-rate traffic to a moving robot would lose more packets in the same
     window. The window itself (the old leaf's lead) doesn't depend on the
     traffic.
   - The worst case is approaching the budget. Under the two bursts the
     outage reached 75 ms, against a 100 ms budget. A heavier or longer spike
     on the leaf sending to the robot (leaf5 here) could push a move over the
     budget, even though the average stays around 1 probe.

## Open points

- **Old leaf leaf2 loses more often than old leaf leaf1** (10.3% against
  7.2%), because leaf2 goes before leaf5 more often (54.3% against 43.1%). The
  first run showed the same thing (9.6% against 6.9%; 52.2% against 43.9%).
  The cause hasn't been looked at.
- **What caused the two CPU bursts** isn't known (most of the extra load was
  unattributed).

## Also noticed: step 2 was rerun today and failed

`scale_runs/2_150r/` was rewritten at 15:48 UTC today (`run_info.txt`:
stock, 150 robots, `exit: 1`). That run isn't valid. In the baseline, with no
robot moving, all 150 robots lost probes: 463,463 of 478,346 (97%). Robot1
alone missed 299 of 319 instructions. `test_baseline_no_moves` and
`test_move_summary` failed, and all 3,000 moves show as never recovered. The
controller couldn't reach the robots before any move started, so this says
nothing about mobility. Nothing in this write-up uses it, and it hasn't been
analysed further. The valid step 2 results (8.7% at 150 robots) are in git
(commit `a3c7be96a1`) and in the findings doc.
