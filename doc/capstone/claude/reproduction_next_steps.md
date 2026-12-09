# Next Steps: Reproducing the Mobility Problem

"Reproduce the problem" means showing, with measurements, that EVPN's existing
mobility handling breaks down as robot movement approaches warehouse levels.
Nothing is being fixed yet. The goal is to answer the problem statement's
question, "are existing mechanisms sufficient?", with evidence of where and
how they degrade.

Results so far: [mobility_reproduction_findings.md](mobility_reproduction_findings.md).

This plan is append-only. Steps are never removed or rewritten: when a
step's status changes it gets a **Status** line (done, dropped or superseded,
with the result or reason), so earlier ideas and approaches that didn't work
stay on record. Step numbers are fixed IDs, in the order the steps were added.

Steps are grouped by move style, in this order: **make-before-break** (the
current focus), **common** (applies to both, or to the problem in general),
then **break-before-make**. Within each group they are sorted by the status
in brackets: **in progress** first (including partly done, built or option
added), then **proposed** (including open), then **done** (including
analysed, and **dropped** steps, each with the reason it isn't worth
pursuing). Within each status, newest at the top. When a step's status
changes, move it to its new place. The original plan's steps 1–10 are merged
into the groups like any other step (all in common); in that plan, steps 3–5
were the minimum convincing reproduction and steps 6–9 tied it to the
proposal's warehouse sizes. The
reference sections it was written with (target scale, the DAD decision), and
the list of realistic settings for the runs, are at the bottom of the file.

## Steps

### Make-before-break

62\. **Confirm where the old leaf drops the lost probes** **[Done: every
lost probe dropped at the old leaf; kept as a limitation, not an FRR
defect]**. The ladder (step 60) found that a move loses a probe
almost only when the robot's old leaf re-points the robot's MAC before leaf5
(98–99% of losing moves, at 100 and 150 robots). Kernel source, Linux v6.8:
`should_deliver()` in `net/bridge/br_forward.c` won't send a frame out the
bridge port it arrived on (unless the port has hairpin mode, which the test
never sets), and `br_forward()` then frees it with `kfree_skb()`. So a probe
that reaches the old leaf over VXLAN after the re-point should be dropped
there. To check this per probe in a run: `CAPTURE=on` in
`test_evpn_capstone_ctrlr_mv_init.py` runs `tcpdump -i any -p -y LINUX_SLL2`
(ICMP and VXLAN only) on leaf1, leaf2 and leaf5 during the moves. The test
now records which probes failed in each move (`failed_seqs`). The new
`capture_check.py` then follows each lost probe and writes
`capture_check.txt`: where leaf5 sent it, whether it reached the old leaf
over VXLAN and how long after the re-point, and whether it left the old leaf
by any interface. As a control, it also checks every probe that reached the
old leaf over VXLAN within 1 s after the re-point, lost or not. Checked:
- On hand-built captures, a probe arriving at the old leaf after the
  re-point and leaving by no interface comes out as "dropped at the old
  leaf".
- Inside frr-dev, in a throwaway network namespace, a real tcpdump capture
  of the ICMP probes parses correctly, and requests going out of a veth show
  as outgoing (100 of 100) and replies coming in as incoming.

Run small, since the captures cost CPU and disk: 10 robots, 30 moves.
Classification so far: not test-side (the loss is in the fabric's data plane
and the harness only observes it), but not an FRR defect either. FRR applies
the update at each leaf independently, as RFC 7432 §15 (MAC Mobility: every
leaf independently takes the higher sequence number) intends, and the Linux
bridge drops the frame. The user decides after the capture run whether this
stays in the findings as a limitation of an FRR + Linux EVPN fabric or comes
out.
**Status: capture run done.** 10 robots, 30 moves, realistic settings, ICMP
probes, `CAPTURE=on`. All four tests passed. The rate held (every move within
0.07 s, none late), and there was one VM pause during the moves (133 ms; its
9 moves lost nothing). 11 of the 291 moves without a pause lost traffic
(3.8%), 13 probes in all. `capture_check.txt`: all 13 left leaf5 towards the
robot's old leaf. They arrived there on `vni1000` from 0.3 ms before to
1.8 ms after the old leaf logged the re-point, and left by no interface. In
the control, 11 of 11 probes arriving at the old leaf within 1 s after the
re-point left by no interface. This confirms the kernel-source reading:
the old leaf's bridge drops a probe it would have to send back out
`vni1000`. Recorded in the findings doc ("100 robots, 60 moves each",
mechanism paragraph). Per-move counts at 10 robots: leaves without robots
4.03, routing table 26% (worst move 50%). Test-side note: this run was
started with pytest directly, so the log folder wasn't cleared first. The
`robot1xx_cmd_agent.log` files in it are left over from the 150-robot run;
the results are this run's own (written 17:35 UTC). Waiting on the user's
keep-or-drop decision.
**Status: decision (the user's):** keep it in the findings doc as a
limitation of an FRR + Linux EVPN fabric, not as an FRR defect.

**[Done; used in the shared-subnet stock ladder (step 60)]**. A real robot
roaming on one radio has one IP and one ARP table. In
`test_evpn_capstone_ctrlr_mv_init.py` the robot's two links are now slaves of
an active-backup bond (`bond0`), which holds the robot's MAC, IP, default
route and ARP table. Bond settings: `all_slaves_active 1` (it receives on
both links while both radios are on, so it keeps hearing the old access point
during the make-before-break overlap), `num_grat_arp 0` and `num_unsol_na 0`
(no ARPs of its own when the active link changes; the robot's one ARP per move
comes from the agent), `miimon 100`. The radio is still the `tc` drop filters
on each link. A move in `move_outage_traffic.py` (`_roam_bonded`, used when
the links are bond slaves): radio on at the new link, switch the bond's
active link to it, send the one ARP, and after the overlap radio off on the
old link. No IP moves; the bond only ever sends on its active link, so
`MBB_OLD_TX` has no effect with it. Robots without a bond (the move-counts and
move-outage tests) move as before. Checked in a network namespace with the
agent's own code: during the overlap the bond's active link is the new one,
the agent's ARP and the robot's ARP for 45.0.0.51 leave only by the new link,
an ARP reply for 45.0.0.51 arriving on the old link completes the robot's
entry on the bond, the robot's data then leaves by the new link, and a packet
for the robot arriving on the old link is received; after the overlap both
drop filters are on the old link. The bonding module loads in a namespace on
this VM. Not yet run in the topology.
**Status: done.** Used in every step of the shared-subnet stock ladder
(step 60): every move command got through on the first attempt, and moves
lost at most 3 probes.

60\. **Controller on the robots' subnet in the controller-initiated test**
**[Done; stock ladder run: no robot stuck, 1–3 probes lost on 5–8% of moves]**. In the runs so far
the controller is on its own subnet (20.0.0.51 behind leaf5), so its traffic
to the robots is routed by IP: it needs leaf5's `/32` for the robot, or falls
back to the subnet route, and the receiving leaf needs an IP → MAC entry.
That's where the stuck robots come from (step 58). The stress test showed that
only routed traffic loses packets (step 16). New `CTRLER_SUBNET=shared` in
`test_evpn_capstone_ctrlr_mv_init.py`, as in the stress test: leaf5 also runs
the robots' VNI 1000 (anycast gateway 45.0.0.1, config generated from leaf3's
with leaf5's hostname, AS 65015 and 10.0.0.5), and the controller is
45.0.0.51 on the robots' subnet, so its traffic is bridged by MAC. In that
mode leaf5 follows the robot by its MAC entry instead of its `/32`, waits for
the robot's MAC (not the `/32`) at start-up, and is counted like the other
robot-VNI leaves. `started_without_32` then means leaf5 didn't point the
robot's MAC at its old leaf. `results.json` records `controller_subnet` and
`controller_addr`. The default, `separate`, is unchanged. Checked offline:
the file compiles; `separate` builds the same leaf5 settings and config as
before; `shared` gives leaf5 VNI 1000 and the controller 45.0.0.51, and
leaf5's config differs from leaf3's only in its identity (plus
`no dup-addr-detection` with `DAD=off`). Not yet run. Prediction: robots
don't get stuck, since moving needs only the MAC route, which every move
delivers.
For the shared subnet, the robot agent (`move_outage_traffic.py`) removes the
robot's address from its old link together with the old link's egress drop
(`MBB_OLD_TX=off`), so the robot's replies to a controller on its own subnet
leave by the new link during the overlap, while it still receives on the old
link (topotest turns reverse-path filtering off for its hosts,
`lib/topotest.py:1459-1461`). Checked in a network namespace with the agent's
own move code.
**Status:** the user chose the shared subnet as the realistic setting, so it's
now the default in `test_evpn_capstone_ctrlr_mv_init.py` and in
`scale_ladder.sh`; `CTRLER_SUBNET=separate` gives the earlier setup.
**Status: done.** Stock ladder, `sudo -E bash scale_ladder.sh stock`, zebra
change off, all realistic settings (shared subnet, bonded robot, one ARP per
move, old link silent, 5 leaves); all five steps passed.

| Step | Moves | Commands lost | Retries needed | Never recovered | Moves that lost traffic | Probes lost per lossy move |
|---|---|---|---|---|---|---|
| 1. 10 robots, 5 s | 200 | 0 | 0 | 0 | 11 (5.5%) | 1–2 |
| 2. 20 robots, 5 s | 400 | 0 | 0 | 0 | 33 (8.3%) | 1–3 |
| 3. 20 robots, 3 s | 400 | 0 | 0 | 0 | 33 (8.3%) | 1–2 |
| 4. 10 robots, 60 moves | 600 | 0 | 0 | 0 | 21 (3.5%) | 1 |
| 5. 32 robots, 3 s | 640 | 0 | 0 | 0 | 49 (7.7%) | 1 |

- No robot got stuck and every command got through first time: with the
  controller on the robots' subnet its traffic is bridged by MAC, and the MAC
  route arrives on every move.
- The small losses are FRR/EVPN-side, inferred: 138 of the 147 lossy moves
  had the robot's old leaf apply the new MAC route before leaf5 did. In that
  window leaf5 still sends to the old leaf, which already points the MAC back
  out its VXLAN port, and a Linux bridge doesn't send a frame back out the
  port it came in on. Not captured directly.
- The IP-learning problem is still there: the new leaf learned the robot's IP
  on only 5 of 200 moves (step 1) and 72 of 640 (step 5), so leaf5's `/32` is
  withdrawn on about half the moves. Bridged traffic doesn't use it; routed
  traffic would.
- Routing-table changes per move on the busiest leaf: 1.50–1.62 (worst move
  2–3); route + neighbor + MAC 3.95–4.18 (worst 5–7). At 2,500 moves/s that's
  about 15–16% of 25,000/s per router.
**Status:** robot cap raised from 32 to 150 in the controller-initiated and
move-counts tests (robot k is 45.0.0.(99+k), so addresses run out after 155).
Nothing else limits the robot count in the code; the VM (6 cores, 7 GB) is
the practical limit, and at 100 robots the controller runs 100 probe streams
at 100 probes/s each. Any loss from the VM running short is test-side.
**Status:** new figures from the user: 1 move per robot every 12 s and 25,000
route updates/s per router. At 50,000 robots that's about 4,170 moves/s
fabric-wide, so `move_counters.py` now projects at `50000 / 12` instead of
2,500 moves/s; shares of the limit in earlier write-ups (at 2,500) are about
40% low. Recounting the realistic ladder's step 5 with it: 1.59 route changes
per move on the busiest leaf, 6,615/s, 26% of the limit; worst move 3,
12,500/s, 50%.
**Status:** the user wants these figures to hold for all future tests. `GAP`
now defaults to 12 in the controller-initiated and move-counts tests, and
`scale_ladder.sh` fixes `GAP=12` for every step. With the move rate fixed, the
ladder scales robots and moves only: `1_10r`, `2_20r`, `3_32r` (20 moves
each), `4_10r_60moves`, `5_100r`. Checked with a stand-in for pytest that each
step passes `GAP=12` and the right robots and moves. Earlier ladder steps used
5 s and 3 s gaps; their results stay on record above.
**Status:** next run, stock only (the user's choice): ladder step `5_100r`
alone (`sudo -E bash scale_ladder.sh stock 5 5`; 100 robots, 20 moves each,
one move per robot every 12 s), to add a scaled stock column to the findings
doc's 5.65-per-move table (step 55, zebra half). The 5.65 came from the
move-counts test with the controller on a separate subnet, so the new column
also changes test and subnet, not just scale. No zebra-change column is
planned. The checkout's zebra build is stock (the change's log string isn't
in `zebra/.libs/zebra`); the copy installed in the container isn't checked.
**Status:** to hold one move per robot every 12 s at 100 robots, the
controller-initiated test now runs every robot's probe stream from one
controller process (`move_outage_traffic.py multistream`, with kernel arrival
timestamps and a forced 64 MB receive buffer), sends each monitor line only
to the robot it names, takes EVPN state from one shared poll (every 2.7 s)
instead of 8 vtysh commands per move, ends each move window 1 s before the
robot's next move, and stops the run if a move starts more than 0.6 s late or
the probe results lag more than 0.5 s. `scale_ladder.sh` clears the topotest
log folder before each step, so a step can't keep an older run's files.
**Status: step `5_100r` done** (stock, all four tests passed, rate held:
median 12.00 s between a robot's moves, every move within 0.23 s of
schedule; baseline 0 of 204,733 probes failed). 2,000 moves: no robot
stranded, no command lost or retried, 112 moves (5.6%) lost 1–2 probes.
Leaves without robots (leaf3–5): 1.61 route, 1.54 neighbor, 1.00 MAC changes
per move, 4.15 in all (worst move 8); leaf1 and leaf2 3.01 and 3.00.
Routing table on the busiest leaf: 27% of 25,000/s at 4,167 moves/s, 67% at
the worst move. Recorded in the findings doc with the scaled 5.65 table ("100
robots, one move each every 12 s").
**Status:** correction to the stock ladder table above: step 5 (32 robots)
was set to a 3 s gap but ran at a median 9.2 s between a robot's moves (from
the robots' command logs in `scale_runs/5_rearp0_32r_gap3`); steps 1–4 held
their gaps (5.1–5.2 s and 3.2 s). The findings doc's row now says so.
**Status:** ladder restructured (the user's choice): per-move counts barely
change between 10 robots (1.50 route, 3.95 route + neighbor + MAC on the
busiest leaf) and 100 (1.61, 4.15), so the low steps were dropped. Steps now:
`1_100r` (100 robots, 20 moves; the run recorded above as `5_100r`),
`2_150r` (150 robots, the test's cap, 20 moves) and `3_100r_60moves`
(100 robots, 60 moves each, to see whether problems build up over a long
run). All at one move per robot every 12 s with the realistic settings.
Checked with a stand-in for pytest that each step passes the right robots,
moves and `GAP=12`; nothing in the test limits 150 robots (port names up to
12 characters, addresses 45.0.0.100–249, 150 distinct MACs). Next run:
`sudo -E bash scale_ladder.sh stock 2 3`.
**Status:** steps 2 and 3 ran but the harness couldn't keep up (test-side, no
results): one probe process sends at most about 10,000 probes/s on the VM
(150 robots got 64 of their 100 probes/s), and in step 3 something outside
the test's load slowed the whole VM from about move 6. The test now sends the
probes from one process per 50 robots (`PROBE_GROUP`; 150 robots ran at 100
probes/s each in a local check, about 0.4 of a core per process), stops the
run if the probe rate falls under 90% in the baseline or in any move window,
and writes `ctrlr_mv_init/cpu.txt`: CPU use every second for the whole VM,
the cores used outside what the test can see, and the busiest processes by
node, with a summary per phase. Rerun: `sudo -E bash scale_ladder.sh stock 2 3`,
with nothing else heavy running on the VM.
**Status:** reran steps 2 and 3. The probe rates held (99–100 probes/s per
robot at 150 robots), but both stopped when probe replies weren't read within
0.5 s (150 robots at move 6, 100 robots × 60 at move 31). No results; this is
test-side. `cpu.txt` showed the probe traffic itself loading the VM: during
the moves it was 5.14 of 6 cores busy at 150 robots (4.02 at 100). That was the
probe senders 1.55, the 150 Python echo processes about 1.5, the test process
0.47, and 1.43 not charged to any process, while each FRR daemon used
0.01–0.02. Moves that lost a probe rose with that load (5.6% at 100 robots,
7.6% in the long run, 13.4% at 150), so at that load the loss can't be put
down to FRR. Decision (the user's choice): keep 100 probes/s but send ICMP
echo requests, which the robot's kernel answers, so no echo process runs on
the robots (`PROBE_PROTO=icmp`, the new default; `udp` gives the earlier
probes). Each probe process attaches a kernel filter so it reads only its own
replies. Late replies no longer stop the run: their kernel arrival times make
the result the same whenever they're read, so the harness waits for them (up
to 5 s), records the wait per move (`probe_read_lag_s`), and leaves it to the
pace check to stop the run if the waiting delays a move. `cpu.txt` now shows
softirq separately, and its "outside" column is renamed "unattributed":
interrupt work on an otherwise idle CPU, plus processes outside the
container. Checked locally in a user and network namespace: two ICMP probe
processes each read only their own replies (24,980 of 24,990 probes
answered); the filter passes 5 of 5 replies with the process's own ICMP id
and 0 with another; and 150 robots in 3 processes got 99.9–100.0 probes/s each
with no echo process. Rerun: `sudo -E bash scale_ladder.sh stock 2 3`.
**Status:** the 150-robot rerun with ICMP probes froze the VM, which had to
be powered off (test-side or the VM; not FRR, no results). The baseline had
passed (150 robots at 100 probes/s, 0 failed), and the VM froze about 14 s
into the moves phase, before any robot moved, while the test read its
counters at the start of the moves. Each FRR daemon used 0.02 cores just
before. The last CPU sample (01:42:27 UTC) jumped to 5.66 of 6 cores busy,
4.24 of them not charged to any process the test could see. The frozen
boot's kernel log has no out-of-memory kill, soft lockup or hung task. User
space starved (`rtkit-daemon`: "canary thread is apparently starving" at
20:43:11 local), and the kernel was still logging at 21:16. Nothing recorded
memory, so memory pressure fits but isn't established; the UDP run with 150
more processes didn't freeze. Test changes:
- `cpu.txt` now logs the VM's available memory, swap in use and swap
  traffic every second, and private memory by kind of process every 10 s.
- The run stops cleanly if available memory falls under 500 MB
  (`MEM_MIN_MB`) or swap-out stays over 10 MB/s for 3 samples
  (`SWAPOUT_MAX_MBPS`). It kills the probe processes first, stops the robots
  at their next move, then tears down as usual, so the logs survive.
- The test drops each robot's probe data once its window is judged. Kept
  for the whole run, 100 robots × 60 moves would hold several GB in the test
  process.

Checked locally: memory lines and the by-kind breakdown appear; the stop
fired once with its reason when the limit was set above available memory;
pruning kept about 30 probes per robot in memory, with each new window still
complete (100 of 100 answered). Next run: step 3 (100 robots, 60 moves) first
with other apps on the VM closed, `sudo -E bash scale_ladder.sh stock 3 3`,
then step 2 (`stock 2 2`).
**Status:** step 3 rerun (ICMP probes, memory logging). It ran 18 moves per
robot on time, all within 0.04 s of schedule. At move 19, robots 76–81 started
0.4–0.7 s late at the same moment, and the run stopped (test-side, no
results). The VM was 2 of 6 cores busy, with 2.9 GB available and no swap.
At that moment the 1-second CPU sample came 1.47 s after the one before, the
VM's busy time fell to 0.89 cores, and every process, the separate probe
processes included, got about half its usual CPU. So the whole VM stopped
running for about 0.7 s, most likely paused by its host; VirtualBox reports
no steal time, so this can't be proven from inside. Private memory at 100
robots: `mutini.py` 733 MB, robot agents 668 MB, commanders 656 MB, the test
121 MB, all FRR daemons under 200 MB. The stopped run's timelines also show
6.0% of moves losing a probe (112 of 1,882) with the VM 1.9 cores busy,
against 5.6% in the UDP 100-robot run at 4.0 cores, so at 100 robots the VM
load doesn't explain the loss. Decision (the user's choice): tolerate and
flag short VM pauses. Test changes:
- A move may start up to 3 s late (`PACE_MAX_LATE`). The run still stops if
  more than 1% of its moves start more than 0.6 s late (`PACE_LATE_SHARE`).
- A heartbeat process (`move_outage_traffic.py heartbeat`) logs every 10 ms
  sleep that wakes 100 ms or more late to `pauses.txt`. Each move whose
  window overlaps one is flagged (`vm_pauses`, a line in its timeline).
- `counts.txt` counts paused moves' lost probes apart (`lost_in_pause`,
  not in `lost_traffic`), and such moves are exempt from the probe-rate
  stop.

Checked locally: a heartbeat suspended for 0.5 s was reported as a 569 ms
pause, the overlap lookup found it only in windows that cover it, and the
counts split a paused move's loss from an unpaused one. Next run:
`sudo -E bash scale_ladder.sh stock 3 3`, then `stock 2 2`.
**Status: step `3_100r_60moves` done** (stock, ICMP probes, all four tests
passed). The rate held: every move started within 0.07 s of schedule, none
more than 0.6 s late. The baseline lost 0 of 315,330 probes. There were two
VM pauses during the moves (117 and 132 ms), and the 190 moves they overlapped
are counted apart. Memory never dropped below 1.24 GB available. Of 6,000
moves, nothing was stranded, lost or flagged. 477 of the 5,810 moves without
a pause (8.2%) lost a probe, 466 of them only one, and the share stayed at
7.6–9.4% in every block of 10 moves, so nothing builds up over 12 minutes.
Per-move table changes match the 20-move run (leaves without robots 4.17,
leaf1 and leaf2 3.00); the routing table's worst move was 5 (83% of the limit
at 4,167 moves/s). New finding (FRR-side): the lost probes come from the old
leaf re-pointing the robot's MAC before leaf5. Loss share is 14–17% of moves
when the old leaf goes first and 0.1–0.3% when leaf5 does, in both 100-robot
runs. Recorded in the findings doc ("100 robots, 60 moves each"). Next run:
step 2, `sudo -E bash scale_ladder.sh stock 2 2`.
**Status: step `2_150r` done** (stock, ICMP probes, all four tests passed).
The rate held: every move started within 0.86 s, and 4 of 3,000 were more
than 0.6 s late. The baseline lost 0 of 578,101 probes. Caveat: the VM was
short of memory. It started the baseline with 1.11 GB available and 1.44 GB
of swap in use, swapped out 472 MB during the moves, and the 830 ms VM pause
came as it started swapping back in. The low-memory stop didn't fire (lowest
available 0.87 GB). Per move: leaves without robots 4.12, leaf1 and leaf2
3.00–3.01, routing table 26% at 4,167 moves/s (worst move 3, 50%). Nothing
was stranded, lost or flagged. 235 of the 2,701 moves without a pause (8.7%)
lost a probe, the same share as at 100 robots (8.2%). That closes the open
question from the stopped runs: the earlier 13.4% at 150 robots came from VM
load, not from the robots. Same cause as at 100 robots: the old leaf went
first in 98% of losing moves, and moves during the swapping lost a probe
13.9% of the time. The harness's per-robot helpers (`mutini.py`, agents,
commanders) hold about 3 GB at 150 robots; FRR's daemons hold 190 MB. The
ladder (steps 1–3) is complete. Recorded in the findings doc ("150 robots,
20 moves each").
**Status:** step 2 rerun (`stock 2 2`, now on an 8-CPU VM): not valid, no
results. With no robot moving, all 150 robots lost 97% of their baseline
probes (463,463 of 478,346), so `test_baseline_no_moves` and
`test_move_summary` failed (`exit: 1`). The controller couldn't reach the
robots before any move started. Not analysed further. It overwrote
`scale_runs/2_150r/`; the valid run is still in git (`a3c7be96a1`).
**Status: step `3_100r_60moves` rerun done** (`stock 3 3`, stock, same
settings; all four tests passed). The VM now has 8 CPUs (`cpu.txt` header,
`nproc`), up from 6. No VM pauses, so all 6,000 moves count. The rate held
(latest move 0.73 s late, 2 of 6,000 over 0.6 s), and the baseline lost 0 of
210,427 probes. The VM averaged 1.76 busy cores in the moves (3.15 in the
first run). 523 of 6,000 moves lost traffic (8.7%, against 8.2%). 58 lost 2–5
probes (11 before), and the longest outage was 74.9 ms (20.8 ms before;
budget 100 ms). Nothing stranded, lost or flagged. Same mechanism: in 517 of
523 losing moves (98.9%) the old leaf re-pointed the MAC first; the loss
share was 17.7% when the old leaf went first and 0.19% when leaf5 did. The
outage starts at the old leaf's re-point (median +0.9 ms) and lasts about as
long as its lead. The chance of loss rises with the lead (4% under 0.5 ms,
56% at 5–10 ms, 77% over 10 ms), on the same curve as the first run. What
changed is the tail: 129 moves had a lead over 10 ms (22 before), clustered
in two short bursts of 4.7–6.5 busy cores (16:07:53–16:08:08 and
16:09:12–16:09:21 UTC) that the heartbeat didn't flag as pauses. So the mean
VM load doesn't predict the loss share; short bursts lengthen the worst
outages (inferred from two windows; the bursts' cause is unattributed in
`cpu.txt`). Per-move table changes unchanged (busiest leaf routing table 27%
at 4,167 moves/s, worst move 83%). No build-up: 6.7–10.4% per block of 10
moves. Open: an old leaf of leaf2 loses more than leaf1 (10.3% against 7.2%) in
both runs, not looked at. Write-up:
[step3_rerun_100r_60moves.md](step3_rerun_100r_60moves.md); recorded in the
findings doc ("100 robots, 60 moves each: rerun on 8 CPUs").

59\. **Copy of the move-counts test where the controller starts each move**
**[Built; checked offline, not yet run in the topology]**. In the move-counts
test the harness starts every move through a local pipe to the robot's agent,
so a robot moves on schedule even when the fabric can't reach it. A real fleet
manager sends move orders over the network, so an unreachable robot would also
miss its next order. `test_evpn_capstone_ctrlr_mv_init.py` (results in
`ctrlr_mv_init/`) is the same test except:
- the robot runs `cmd_agent` (new in `move_outage_traffic.py`), which listens
  on UDP 5556 for "MV <id> roam ..." and ACKs after moving; a repeated id
  (lost ACK) is ACKed again without moving again;
- the controller runs one `commander` per robot, which sends the command
  through the fabric and retries up to `CMD_ATTEMPTS` (default 3) times,
  `CMD_TIMEOUT` (default 1 s) apart;
- if no ACK comes back, the move is recorded with `"command": {"delivered":
  false}`, the robot stays where it was, and its next move tries the same
  leaves again. `move_counters.py` counts these as `command_lost`, and the
  EVPN snapshot then shows the move as `didnt_move`.
The shared agent code was refactored so the original stdin agent behaves as
before (same commands, same output line at the same point). Checked in a
user network namespace with veth pairs: a command moved the IP, route and
`tc` filters to the new link; a repeated id got the same ACK without a
second move; an unreachable target gave LOST after 3 attempts; the stdin
agent still works. Not yet run in the topology.
**Status:** from the user: this is now the main test in general, not just for
the scaling runs. Of the two, a controller sending move instructions to the
robots is the more realistic scenario; the move-counts test is out of date.
`scale_ladder.sh` already runs it by default.

58\. **Scale up to show whether mobility stops without the zebra change**
**[In progress, priority 1; stock shown failing: with controller-initiated moves, robots get stuck for good (32 of 32 at 32 robots); zebra comparison still to do]**. Advised to show that,
without the change, mobility stops as moves or robots increase. So far it
doesn't: every move in every run recovered before the robot's next move, even
in stock FRR (which loses traffic during most moves at 9 leaves, step 47).
Plan, each setting run with stock FRR and with the zebra change:
- A. more robots at 9 leaves, 5 s per robot: `ROBOTS` = 10, 20, 32;
- B. robots that send no extra ARPs after a move (`REARP_COUNT=0`), 10 robots,
  9 leaves: the most likely way for the new leaf never to learn the IP, so
  leaf5's `/32` never returns (seen once before in break-before-make); this
  also allows shorter gaps;
- C. more moves per robot: `MOVES` = 20 to 60 at 10 robots.
Evidence of mobility stopping: in stock FRR, moves never recovered or moves
starting without leaf5's `/32`, rising with robots, move rate or no re-ARPs,
and zero with the change. If stock still recovers every move, the claim stays
"traffic is lost on most moves". Limits: 32-robot cap in the test, VM with
6 cores and 7 GB (try 20 robots before 32), and recovery is judged before
each robot's next move, so it depends on the gap.
**Status:** `move_counters.py` now reports, per robot and in total, moves that
lost traffic, never recovered, or started without leaf5's `/32`; the
move-counts test passes these into `counts.txt`. Checked by recounting the
saved 9-leaf stock run (200 moves, 180 lost traffic, 0 never recovered, 0
started without the `/32`). No scaling runs yet.
**Status:** "falls apart" defined as any of: robots don't move (`didnt_move`:
the new leaf doesn't hold the MAC as local, or two leaves do), don't come
back (`never_recovered`, `started_without_32`), or routing-table changes
above 25,000/s. `move_counters.py` now also counts `didnt_move`, `duplicate`
and `extra_seq` (sequence raised by more than 1, the flip-flop sign); checked
on saved runs (the old flip-flop run shows 4 moves with extra bumps; the
9-leaf stock run shows none). The 25,000/s criterion can't be reached
directly: the simulation runs at most about 32 robots ÷ 3 s ≈ 10 moves/s, and
per-second rates in it depend on timing. It's judged by projection instead:
routing-table changes per move × moves/s, so the report's "limit at N
moves/s" is the fabric move rate at which a leaf would pass 25,000/s (about
12,300 moves/s at 2.04 per move; about 6,900 at the 3.6 per move seen in the
old flip-flop run). New `scale_ladder.sh` runs six steps in order of risk and
saves each to `scale_runs/<label>_<step>/`: no re-ARPs with 10 robots;
old link answering (flip-flop) with 10 robots; no re-ARPs with 20 robots at
5 s and 3 s; 60 moves per robot; 32 robots at 3 s. Checked with a dry run (the
settings each step passes); not yet run in the topology.
**Status:** the user rebuilt FRR with the zebra change off. Checked: the
`#define CAPSTONE_KEEP_MOVED_NEIGH` line in `zebra/zebra_evpn.c` is commented
out, and the built `zebra/zebra_evpn.o` and `zebra/.libs/zebra` don't contain
the change's debug string ("Keep remote neigh"), while a neighbouring stock
string is there. The binary installed in the container can't be checked from
outside it. Also clarified: the 25,000/s limit is per router (each leaf or
spine), not for the whole network. The counts were already per leaf: every
leaf with the robot VNI handles every move, so a leaf's rate is its changes
per move × the fabric's move rate. Spines carry no VRF in their configs, so
no robot `/32` should reach their routing table, but they aren't monitored,
so that's inferred, not measured.
**Status:** for now, don't increase the number of spines or leaves (the user's
instruction). Keep the ladder at its 9 leaves and 2 spines, and scale robots,
move rate and moves per robot instead, to give the best chance of pushing a
router past 25,000 routing-table changes per second.
**Status:** correction from the user: keep the checked-in 5 leaves and 2
spines, not 9. Only the number of robots and the move rate are scaled, and
robots' moves may overlap. `scale_ladder.sh` now uses `LEAVES=5`.
**Status:** stock ladder run by the user, `scale_runs/stock_*`, all six steps
passed. It started before the switch to 5 leaves, so every step used
`LEAVES=9`. Zebra change off (checked above).

| Step | Moves | Lost traffic | Never recovered | Started without `/32` | Extra seq bumps |
|---|---|---|---|---|---|
| 1 no re-ARPs, 10 robots, 5 s | 200 | 189 | **90** | **99** | 0 |
| 2 old link answers, 10 robots | 200 | 189 | 0 | 0 | **180** |
| 3 no re-ARPs, 20 robots, 5 s | 400 | 372 | **176** | **197** | 0 |
| 4 no re-ARPs, 20 robots, 3 s | 400 | 375 | **178** | **198** | 0 |
| 5 no re-ARPs, 10 robots, 60 moves | 600 | 568 | **270** | **299** | 0 |
| 6 no re-ARPs, 32 robots, 3 s | 640 | 622 | **308** | **312** | 0 |

- **Without re-ARPs, mobility breaks on about every other move.** For most
  robots the moves alternate: one never recovers (leaf5 withdraws the `/32`
  and never gets it back within the robot's window; robot1's move 1 lost 452
  of 486 probes), and the next, back to the previous leaf, starts without the
  `/32` but recovers. Robots whose fallback lands on a leaf they're attached
  to (robot2 at 10 robots) don't get stuck. The share stays about the same
  as robots, move rate and moves per robot grow, so it's structural, not
  load. No move had `didnt_move` or a duplicate flag.
- **Inferred, not checked per move:** the new leaf never learns the robot's
  IP because the robot's only ARP arrives while the new leaf still holds
  zebra's `NOARP` copy, and the robot sends no more; moving back works because
  the previous leaf still has its own entry for the robot. A real robot stays
  unreachable until it next ARPs, which the test doesn't model.
- **Old link answering (step 2):** the MAC flip-flops on 180 of 200 moves,
  but every move recovers.
- **Routing-table changes per router, per move** (leaves without robots):
  about 1.5 without re-ARPs (stuck moves never add the `/32` back), 4.0 with
  the flip-flop (worst move 6). At 2,500 moves/s that's 3,750–10,000 per
  second per leaf (15–40% of 25,000), and 15,000 (60%) at the flip-flop's
  worst move. A leaf would pass 25,000/s at about 6,250 moves/s with the
  flip-flop (4,170 at its worst move). Spines aren't monitored.
- The script printed a syntax error after step 6: I edited `scale_ladder.sh`
  (the switch to 5 leaves) while it was running, and bash reads scripts as it
  goes. All six steps had finished; the current file passes `bash -n`.
- `scale_runs/` is 416 MB, owned by root, inside the checkout; not committed.
Next: the same ladder with the zebra change, and the stock ladder at 5 leaves.
**Status:** at the user's request, `scale_ladder.sh` now runs the
controller-initiated test (`test_evpn_capstone_ctrlr_mv_init.py`, step 59) by
default; `TEST=move_counts` runs the move-counts test. Counts are read from
`scale_runs/<label>_<step>/ctrlr_mv_init/counts.txt`. A step whose folder
already exists is now skipped rather than overwritten, so the 9-leaf stock
results above must be moved out of `scale_runs/` before rerunning with the
same label. Checked with a dry run (test name, settings, skip and bad `TEST`
value); not yet run.
**Status:** correction from the user: steps should overwrite earlier results,
since each run is analyzed and written up first. The skip was removed; a
step again replaces `scale_runs/<label>_<step>/`. The 9-leaf stock run's raw
files will be replaced by the next stock ladder run; its figures stay above
and in the findings doc.
**Status:** stock ladder with the controller-initiated test, 5 leaves, all six
steps passed (`scale_runs/stock_*`, replacing the 9-leaf run). Without
re-ARPs, robots that become unreachable never get another move command, so
they stop moving for good: 6 of 10 robots stuck after 20 moves, 9 of 10 after
60, 15 of 20 (5 s) and 16 of 20 (3 s), and 32 of 32 with 32 robots at 3 s. None
of the stuck robots ever got another command through. Commands lost: 114,
230, 270, 429 and 585. The old-link (flip-flop) step lost no commands and had
the highest routing-table load, 3.77 per move on a leaf without robots (worst
7): about 38% of 25,000/s per router at 2,500 moves/s, 70% at the worst move.
Details in the findings doc. Next: the same ladder with the zebra change.
**Status:** new rule from the user: tests must match realistic or ideal
conditions, and be stressed only by scale (robots, move rate, moves per
robot), never by forcing undesired behaviour. So the old-link step
(`MBB_OLD_TX=on`, a robot answering ARP on its old link during the overlap)
was removed from `scale_ladder.sh`, and the ladder is now five steps:
no re-ARPs with 10 robots at 5 s, 20 robots at 5 s, 20 robots at 3 s, 10
robots with 60 moves, and 32 robots at 3 s (the step numbers in the
`scale_runs/stock_*` folders from the last run are one higher from step 3 on).
The user confirmed what counts as realistic for the robot: one ARP when it
joins the new leaf and no more (`REARP_COUNT=0`; the earlier 30 re-ARPs were
a test workaround), and no robot-initiated traffic for now. The old-link
step's results stay on record above as context, not as part of the
degradation evidence.
**Status:** the findings doc's two scaling-ladder tables now use the five-step
numbering and leave the old-link step out; its figures are kept there as a
context note. The folders in `scale_runs/` still use the six-step names
until they're renamed (they're owned by root, so that needs `sudo`).
**Status:** renamed by the user: `scale_runs/stock_1_…` to `stock_5_…` now match
the five-step ladder, and the old-link step is in
`stock_context_oldtx_on_10r_gap5`.
**Status:** new rule from the user: keep the ladder's data as records in the
docs, not as raw files; reruns overwrite the stored data. `scale_ladder.sh`
now writes each step to `scale_runs/<step>/` whatever the label (for example
`scale_runs/1_rearp0_10r_gap5/`), so any later run of that step replaces it,
and records the label, test, settings and `CTRLER_SUBNET` in
`scale_runs/<step>/run_info.txt`. Settings in the environment still reach
every step. Checked with a stand-in for pytest: a second run with another
label replaced step 1, and `CTRLER_SUBNET=shared` reached the test. Each run
has to be written up here and in the findings doc before the next one. The
stock 5-leaf results are already recorded (findings doc, "Scaling ladder,
controller-initiated moves"). The old-style folders `scale_runs/stock_*`
(including `stock_context_oldtx_on_10r_gap5`) and the 9-leaf copy in
`~/packet_captures/mbb/scale_ladder_stock_9leaves` aren't touched by the new
names; they're owned by root, so removing them needs `sudo`.
**Status:** the 32-robot, 3 s steps of the two ladders above (harness-driven
9 leaves, and controller-initiated with the controller on its own subnet)
may not have run at 3 s: the same harness ran the shared-subnet ladder's
32-robot, 3 s step at a median 9.2 s between a robot's moves (step 60). Their
raw files are gone, so their real gap can't be checked; the findings doc
notes this under both tables.

47\. **The number of leaves may change** **[Done; 9 leaves stock and with the zebra change: stock loses traffic for 9 of 10 robots, zebra change for none]**. The user
confirmed that leaves can change, not just robots. This supersedes "The
topology is fixed" in the target-scale section below. The reason is step 46:
fallback traffic for a robot that lands on a leaf the robot isn't attached
to is lost, so the exposure should grow with the number of bystander leaves.
Likely next run: add bystander leaves (configured like leaf3 and leaf4), keep
robots roaming between leaf1 and leaf2, and count which robots and moves
lose traffic and the table changes per leaf. Not yet built or run.
**Status: option added.** `MOVE_OUTAGE_LEAVES` sets the number of leaves,
leaf5 (the controller's) included; the default is 5, the checked-in fabric,
and the range is 3–64. Fewer drops leaf4, then leaf3. More adds leaf6,
leaf7, …, each with a config generated from leaf3's (hostname, AS
65010 + N, loopback/router-id/RD 10.0.0.N). The spines' configs are
regenerated with one fabric neighbor per leaf. Robots still roam between
leaf1 and leaf2, so how many robot-VNI leaves the robots aren't attached to
follows from the leaf count. `move_counters.py` now reads whichever leaf logs
exist. Checked offline: generated configs for 3, 5 and 8 leaves differ from
the checked-in ones only where intended; the default 5-leaf run with DAD on
uses the checked-in files unchanged; recounting a saved run gives the same
table. Not yet run in the topology. Prediction from step 46: the share of
robots that lose traffic is about (robot-VNI leaves − 2) ÷ (robot-VNI
leaves), assuming the fallback hash spreads robots evenly.
**Status:** first run, with step 55's zebra change switched on:
`~/packet_captures/mbb/move_counts_9leaves_10robots_zebra_keep_neigh_entry`
(`LEAVES=9 ROBOTS=10`, 20 moves each, MBB, learning off; passed).
- leaf5's subnet route now spreads over all 8 robot-VNI leaves (`group
  28/29/30/39/63/74/98/99`).
- The 6 leaves no robot is attached to (leaf3, 4, 6, 7, 8, 9) each made
  3.00–3.01 changes per move (route 2, neighbor 0, MAC 1), the same as leaf3
  and leaf4 with 5 leaves. leaf1/leaf2 3.47/3.48, leaf5 2.01. Worst move 4.
- BGP: 6.04 UPDATEs per leaf per move (as before); 27.18 per spine (15.00
  with 5 leaves), since each spine now serves 9 leaves.
- None of those 6 leaves sent an ARP request for any robot. 199 of 200 moves
  lost nothing. The one lossy move (robot3 move 12, leaf2 → leaf1) is the
  same loop case as robot3 move 6 in the 5-robot zebra run (step 55).
- Without the stock 9-leaf run, the prediction that stock FRR would lose
  traffic for most robots here (about 6 in 8) is still untested.
**Status: done.** Stock 9-leaf run, same settings, `#define` commented out:
`~/packet_captures/mbb/move_counts_9leaves_10robots` (passed).
- **9 of 10 robots lost traffic on every move** (180 of 200 moves, 427
  instructions missed). Only robot2, whose fallback lands on leaf1, lost
  nothing. The prediction was about 6 in 8; the hash happened to put only
  1 of 10 robots on a leaf it's attached to (robot2 on leaf1). leaf3 (robots
  1, 4, 6, 9), leaf4 (8), leaf6 (7, 10) and leaf8 (3, 5) each sent one ARP
  request per move for their robots, and 0 replies crossed VXLAN.
- Leaves without robots: 5.91–5.92 changes per move (route 2.02–2.04,
  neighbor 2.88, MAC 1.00), worst move 7, against 3.00 with the zebra change.
  leaf1/leaf2 3.48, leaf5 2.04. BGP the same as with the change (6.04 per
  leaf, 27.18 per spine).
- The loop case from step 57 happened here too (robot1 move 11, leaf1 →
  leaf2, no `/32` withdraw on leaf5, 10 probes lost), so it isn't caused by
  the zebra change.

57\. **Explain the loop case seen with the zebra change** **[Proposed; also seen
with stock FRR, so not caused by the change; needs a debug setting]**. Twice (robot3 move 6 in the 5-robot zebra run,
robot3 move 12 in the 9-leaf run), leaf5 never withdrew the robot's `/32`:
the new leaf advertised its IP early, and for about 100 ms the old leaf
routed the `/32` to the new leaf while the new leaf still routed it back,
so traffic looped and 11 probes were lost. Both were robot3, leaf2 → leaf1,
with the zebra change on; 400 stock five-robot moves never showed it. Add a
test setting that turns on `debug zebra vxlan` and `debug bgp zebra` on the
leaves, rerun with the zebra change, and find out why the new leaf advertised
early and whether the change was involved. Do this before step 55's bgpd
half, which touches the same `/32` routes.
**Status:** the stock 9-leaf run (step 47) had one move like this too
(robot1 move 11, leaf1 → leaf2), so it's an existing FRR race, not the zebra
change. Still worth explaining before the bgpd half, which touches the same
routes, but no longer a reason to doubt the zebra change.

53\. **Measure table changes with the IP-learning gap closed** **[Proposed;
needs step 18's fix]**. On a leaf the robot isn't on, 5.65 table changes per
move were measured (5-robot run, step 46). By type: the `/32` deleted (1.00)
and added back (1.00); the robot's neighbor entry removed (0.95), learned as
local from its flooded ARP (0.70) and turned back into zebra's remote entry
(1.00); the MAC's location (1.00). The robot's IP and MAC don't change in a
move, only its location, so the target is about 2 changes (route next hop and
MAC location), and 1 on leaf5 instead of 2. The deletes happen because the
old leaf withdraws the robot's MAC+IP route before the new leaf can advertise
it (the IP-learning problem). If step 18's fix lets the new leaf advertise at
once, count again and compare. It should also stop the fallback traffic loss
from step 46. Whether FRR rewrites the neighbor entry even on a clean update
is unknown.

52\. **Try ARP suppression** **[Proposed; not started]**. FRR's EVPN docs
recommend `neigh_suppress on` (with `learning off`) on VXLAN bridge ports
(`doc/user/evpn.rst:568`, example at line 623); the capstone tests don't set
it. With suppression, a leaf answers ARP from its EVPN table instead of
flooding it, so the leaves the robot isn't on may stop creating a temporary
local neighbor entry from the robot's flooded ARP (0.70 per move on leaf3 and
leaf4). Count table changes per move and the loss pattern with it on. It
might also change the leaf4 ARP problem; that's untested.
**Status:** still proposed. The ladder's step 1 logs (controller on the
robots' subnet) show the same thing: the robot's flooded ARP gave leaf3 a
local `STALE` entry whenever it had no entry for the robot (findings, "What
triggers table changes").

50\. **Idea: spread robots across more leaves** **[Proposed; for later, not
implemented]**. In the move-counts test every robot is cabled only to leaf1
and leaf2 (`ROBOT_LEAVES = ("leaf1", "leaf2")`), whatever
`MOVE_COUNTS_LEAVES` is set to. Added leaves carry the robot VNI but never
have a robot attached. Options for later: give each robot its own pair of
leaves (robot k between two of the robot-VNI leaves), or let robots roam
across several leaves. What it would change, to count:
- which leaves are a move's old and new leaf, so how table changes per move
  spread over the leaves;
- how many robots' fallback traffic lands on a leaf they aren't attached to
  (step 46);
- the access links per robot, which grow with the number of leaves it can
  reach.

48\. **Idea: all robots start on leaf1 and move from there** **[Proposed; not
started, not implemented]**. This simulates every robot starting its job at
once, for example after a reset. Today the test spreads robots across the
access points: robot k starts on leaf1 or leaf2 in turn (`home` in `_robot`,
`ROBOT_LEAVES[(k - 1) % 2]`). In this variant every robot would start on leaf1,
so the first moves all leave the same leaf together. What to count, per the
no-timing rule:
- table changes on each leaf for the whole burst (all robots' first moves),
  and the busiest leaf's total, against the 35,000/s limit. The question is
  how many robots moving at once fit under it;
- BGP UPDATE messages and ARP packets for the burst;
- which robots and moves lose traffic. Does a burst from one leaf change who
  is affected?
Open choices for when it's built: whether the robots then go on to move
normally or all move together each time, and whether to stagger their first
moves or not at all.

51\. **VXLAN data-plane learning on, against off** **[Done; same loss pattern;
old leaf's extra MAC write now counted]**.
Same settings as the last 5-robot counter run (step 46), with
`VXLAN_LEARNING=on`, in the move-counts test (its first run; it passed).
**Status: done.** `~/packet_captures/mbb/move_counts_5robots_learning_on`:
- table, BGP and ARP counts matched the learning-off run to within about
  1 ARP packet per move;
- robots 3 and 5 still lost traffic on 20 of 20 moves each; robots 1, 2 and 4
  on 0 of 20. leaf4 still sent 20 + 20 unanswered ARP requests, and 0 replies
  crossed VXLAN. Learning on doesn't help the anycast ARP problem;
- the old leaf (leaf1 or leaf2) wrote the robot's MAC twice per move:
  first a data-plane entry on `vni1000`, then EVPN's `extern_learn` entry
  over it (50 extra writes on each of leaf1 and leaf2). leaf3 and leaf4 had
  none. `move_counters.py` counts a MAC change only when its location
  changes, so it doesn't count this extra write; the table above
  understates the old leaf by about 0.5 changes per move on average. The
  busiest leaf is still leaf3.
**Status:** `move_counters.py` now also counts a MAC change when the robot's
bridge entry is rewritten by a different writer at the same location (local
port, EVPN, or the data plane). Recounting the learning-on run: leaf1 and
leaf2 make 1.50 MAC and 3.98/3.97 route + neighbor + MAC changes per move
(were 1.00 and 3.48/3.47); leaf3, leaf4 and leaf5 are unchanged. Recounts of
the learning-off runs give exactly the same tables as before. The busiest
leaf is still leaf3 at 5.65 (40% of the limit). The run's `counts.txt`
includes the new MAC count.

49\. **Copy of the move-outage test with names that fit the counts**
**[Done; settings in both tests now have no prefix; not yet run]**. The move-outage test now measures counts, not
outages, but renaming it would break every earlier command and saved run. So
the original stays as it is, and `test_evpn_capstone_move_counts.py` is a
copy with only the names changed:
- settings `MOVE_COUNTS_*` instead of `MOVE_OUTAGE_*`;
- results in `move_counts/` (configs in `move_counts_configs/`);
- logdir `/tmp/topotests/bgp_evpn_capstone.test_evpn_capstone_move_counts`;
- tests `test_moves` and `test_move_summary` instead of `test_move_outage`
  and `test_outage_verdict`;
- console tag `[counts]`.
Result keys such as `outage_ms` keep their names, because they still hold
outage figures. It shares `move_counters.py` and `move_outage_traffic.py`
with the original. A diff shows only these name changes and a new docstring
opening. The two files are separate, so a later change has to be made in
both, or one of them retired.
**Status:** at the user's request, the copy's settings no longer have a
prefix: `MOVES`, `ROBOTS`, `LEAVES`, `GAP`, `MODE`, `DAD`, `MBB_OLD_TX`,
`VXLAN_LEARNING`, and so on. Only `DAD` matches a name another capstone test
uses (the stress test), with the same meaning. The original test keeps
`MOVE_OUTAGE_*`.
**Status:** at the user's request, the original move-outage test's settings
lost their `MOVE_OUTAGE_` prefix too, so both tests read the same names.
Commands earlier in this file use `MOVE_OUTAGE_<NAME>`; today that's just
`<NAME>`.

46\. **Find out why traffic that falls back to a bystander leaf is lost**
**[Done; mechanism shown: robots reply to the shared gateway MAC, and the reply never leaves their own leaf]**. In the 5-robot run (step 45), a move lost
instructions exactly when leaf4 used its entry for the robot: 37 of 40 moves
for robots 3 and 5, 0 of 60 for robots 1, 2 and 4. To confirm: record leaf5's
subnet next-hop group and capture ARP on leaf4 during a move. Report which
robots and moves are affected, not how long the loss lasts.
**Status: in progress.** From the saved run:
- leaf5's subnet route uses next-hop group 28, with four members
  (`leaf5_nh.log`: `id 28 group 29/30/31/32`), so traffic can land on a
  bystander;
- every leaf's SVI has the same anycast gateway IP and MAC (test,
  `_setup_leaf_dataplane`);
- leaf4 never had a `REACHABLE` entry for any robot, and it sent 111 more
  VXLAN ARP packets than leaf3. That equals 37 lossy moves × 3 flood copies.
Hypothesis, not yet shown: leaf4 ARPs for the robot from the anycast MAC, the
robot replies to that MAC, and the robot's own leaf keeps the reply because
the MAC is its own too. leaf4 then waits for a flooded ARP from the robot.
The test now counts each leaf's ARP requests per robot, robot replies to the
gateway MAC at the access ports, and those replies arriving over VXLAN. It
also saves leaf5's next-hop table. The filters were checked on a veth pair,
not yet in the topology. The hypothesis predicts: leaf4 sends requests for
robots 3 and 5 only, robots send replies, and **0** replies arrive over VXLAN.
**Status: run done** (`~/packet_captures/mbb/move_counts_5robots_gwarp`, passed):
- robots 3 and 5 lost traffic on 20 of 20 moves each; robots 1, 2 and 4 on
  0 of 20;
- leaf5's subnet group is leaf1–leaf4 (`id 34 group 35/36/37/38`);
- leaf4 sent exactly 1 ARP request per move, only for robots 3 and 5 (20 + 20),
  and never got a `REACHABLE` entry for them; 0 replies to the gateway MAC
  arrived over VXLAN;
- the counter for robot replies at access ports was broken (0 everywhere, even
  for replies leaf1 and leaf2 clearly got): the all-ARP counter's
  `action ok` ended classification first.
Fixed: all counting filters use `action continue`. Next: rerun to see robot
replies to leaf4's requests at the robot's own leaf.
**Status: done.** Rerun `~/packet_captures/mbb/move_counts_5robots`
(passed, same loss pattern, counts within 0.05 per move):
- robot replies to the gateway MAC at robot ports were 33 at leaf1 and 41 at
  leaf2;
- that's 10 and 20 replies to those leaves' own requests, plus 20 and 20 to
  leaf4's, plus 3 and 1 left over (probably unicast reachability checks,
  inferred);
- 0 such replies crossed VXLAN.
So robots answer leaf4, but the answer stops at their own leaf, which has the
same gateway MAC; leaf4 waits for a flooded ARP. What the robot's leaf does
with the reply isn't measured. The counters are per leaf, so the split of
leaf4's replies comes from matching totals.

45\. **Add per-move counters to the move-outage test** **[Done; verified in a
5-robot run]**. Record what step 44 can't get from the saved logs: BGP UPDATEs
sent and received per leaf per move, next-hop object changes
(`ip monitor nexthop`), and ARP and other packets per move. Then run with
several robots, so a VTEP keeps other hosts and the VTEP next-hop count
reflects a real fabric. Needs the lead's definition of a "routing table
modification".
**Status: code added.** New `move_counters.py`, called by
`test_evpn_capstone_move_outage.py`; each run writes
`move_outage/counts.txt` and a `counters` entry in `results.json`. It counts
table changes per leaf, BGP UPDATE messages per router (spines too), and ARP
packets on robot ports and into the fabric as VXLAN copies. Other packet
types aren't counted.
Checked offline: the table counts reproduce step 44's figures from the saved
runs; the `tc` ARP filters counted correct and incorrect test frames properly
on a veth pair; `ip monitor nexthop` output parses. **Not yet run in the full
topology.** Next: 5 robots, 20 moves each, robot silent on its old link.
**Status: done.** `~/packet_captures/mbb/move_counts_5robots_probe_stream_cut` (100 moves):
- busiest leaf: 2.05 route changes and 5.69 route + neighbor + MAC changes
  per move, or 15% and 41% of the 35,000/s limit at 2,500 moves/s;
- VTEP next-hop churn fell from 1.98 per move with one robot to 0;
- each leaf sent 6.10 BGP UPDATE messages per move, and leaf and spine
  totals agree;
- each robot ARP led to 5.87 VXLAN packets and 12.9 frames out of robot ports;
- new loss pattern tied to leaf4: see step 46.
**Correction:** that run failed at its end (`robot4 move 19: no probes were
sent`), and I missed it at first. The probe streams had a fixed 120 s
duration, and the counter snapshots delayed the first move to 23.5 s after
they started, so the last 8 moves had no probes. Corrected loss figures:
robots 3 and 5 lost traffic on 36 of the 36 moves the probes covered; robots
1, 2 and 4 on 0 of 56. Fixed: the streams now run until teardown, and the
helpers' `timeout` is a generous upper bound. A rerun is needed.
Run size: 11.3 MB. Compressing the whole run gives 560 KB. The counts can be
rebuilt identically from about 0.5 MB (monitor logs and the needed
`results.json` fields). Nothing was trimmed.

44\. **Change of direction: count updates, don't measure time** **[Done; switched to counting, counters built in step 45]**. From the project lead: a
router can make at most 35,000 routing table modifications per second; don't
measure anything time-related, because simulation timing depends on the
processor; measure what carries over to a real system (such as routing table
updates or packets per robot move); focus on make-before-break, as real
networks use it. This supersedes outage milliseconds, gap sweeps and
convergence times as evidence, including the possible next runs listed
under steps 41–43 where their purpose is timing. Those results stay on
record.
**Status: first counts done**, from the logs of the saved runs: a bystander
leaf makes 2 route changes per move, 5.5 route + neighbor + MAC changes, or
7.48 including VTEP next hops. At 2,500 moves/s that's 14%, 39% or 53% of
the limit. With the robot still sending on its old link (flip-flop), it
averaged 13.4 per move (96%), with a worst move of 20 (143%). Details and
limits are in the findings doc.
**Status (reassessed):** Done. The switch to counting happened, and the counters were built and used in steps 45 and 46. Further count-based work has its own steps.

43\. **Step 42's setting at a 5 s gap** **[Done; same as at 15 s, 0
instructions missed, 1-probe loss on 4 of 25 leaf1 → leaf2 moves]**. This
is the first of step 42's possible next runs: `MOVE_OUTAGE_GAP=5
MOVE_OUTAGE_REPLAY_SLOWDOWN=1`, everything else as in step 42. At 5 s each
move still settles before the next one starts. The question is whether
moving three times as often changes the loss rate.
**Status: done.** `~/packet_captures/mbb/move_outage_50mv_5s`:
- moves started 5.11–5.23 s apart; 4 of 23,865 probes failed and 0 of
  2,384 instructions were missed; +1 sequence per move, no duplicates, no
  flip-flop;
- 4 of 25 leaf1 → leaf2 moves lost one probe in the window between leaf5's
  withdrawal and leaf2 learning the IP (5 of 25 at 15 s);
- one unexplained slow handover (move 2): the old leaf kept advertising
  the robot's MAC+IP route for about 3 s, and leaf5 routed via the old leaf
  meanwhile, with no loss. It hasn't been seen in any other run, and the
  runs don't log enough to explain it.
Possible next runs, to be agreed first: `MOVE_OUTAGE_ROBOTS` > 1; a gap
below about 3.5 s, where moves overlap (the previous move's 3 s of re-ARPs
would still be running, and the agent doesn't stop them, so decide first
whether it should);
`MOVE_OUTAGE_REARP_COUNT=0`; BGP/zebra debugs on leaf1 and leaf2 to catch
the move-2 case if it comes back.
**Correction:** the "about 3.5 s" above is too low. The re-ARPs start only
after the old link goes off, so they end at about +3.5 to +3.7 s (from
`t_old_off` + 3 s in steps 42 and 43). Moves stay independent only at a gap
of about 4 s or more. With one robot the test can't go below about 2 s plus
the EVPN snapshot time either, because `_run_move` always sleeps 2 s
(`REPLAY_AFTER`) before the snapshot. For a move per second across the
fabric, use more robots (for example 5 robots at a 5 s gap).

42\. **Repeat step 41's setting with 50 moves** **[Done; no flip-flop, 0
instructions missed, 1-probe loss on 5 of 25 leaf1 → leaf2 moves]**. This is
the first of step 41's possible next runs ("repeat this setting for
spread"), with `MOVE_OUTAGE_MOVES=50` and everything else unchanged (mbb,
0.5 s overlap, `MBB_OLD_TX=off`, DAD off, 15 s gap, one robot). The aim is
to get a rate for the small loss seen once in 10 moves, before changing
the gap or the robot count.
**Status: done.** `~/packet_captures/mbb/move_outage_50mv`:
- 6 of 71,752 probes failed and 0 of 7,177 instructions were missed;
  +1 sequence per move (1 … 50), no duplicate flags, no flip-flop;
- 5 of 25 leaf1 → leaf2 moves lost one probe (2–10 ms) while leaf2 ARPed
  for the robot after leaf5 dropped the `/32`. This is the IP-learning
  knock-on;
- move 18 (leaf2 → leaf1) shows 494 ms, but that was the controller's
  sender stalling about 0.5 s at +4.07 s, long after the fabric settled.
  It's a test artefact and isn't counted as an outage.
Possible next runs, to be agreed first: the same setting at a 5 s gap
(`MOVE_OUTAGE_GAP=5 MOVE_OUTAGE_REPLAY_SLOWDOWN=1`), `MOVE_OUTAGE_ROBOTS`
> 1, and `MOVE_OUTAGE_REARP_COUNT=0` for the IP-learning problem alone.

41\. **Fix the order in which the robot's old link goes quiet** **[Done;
verified in a run]**. In the first `MOVE_OUTAGE_MBB_OLD_TX=off` run (step 40),
the agent dropped the old link's egress before moving the robot's IP and
default route. Until the route moved, the robot's replies still left by the
old link and were dropped, giving a 9–68 ms outage at the start of every
move (it ended at `t_on`, within about 10 ms). A bond switches transmit in
one step, so this came from the test. Now the old link's egress is dropped
right after the IP, route and first ARP have moved, and the overlap still
runs 0.5 s from the ARP. The `on` setting is unchanged. Checked offline
(compile and simulated `tc` order); not yet run. Next: rerun step 40's
settings. Expected: no outage in either direction and +1 sequence per
move, or else a remaining outage that belongs to the fabric.
**Status: done.** Rerun of step 40's settings
(`~/packet_captures/mbb/move_outage_oldtx_off/bgp_evpn_capstone.test_evpn_capstone_move_outage/`):
- no outage on 9 of 10 moves and no instruction missed; +1 sequence per
  move, no flip-flop, no duplicate flags;
- the start-of-move outage is gone;
- the one failed probe (move 3, 7 ms) came while leaf2 ARPed for the robot,
  11.5 ms after leaf5 dropped the `/32`. That's a knock-on of the
  IP-learning problem, not the test.
This rerun overwrote the first `oldtx_off` run's raw files; its figures
remain in the findings doc and step 40. Possible next runs, each to be
agreed first:
- repeat this setting for spread;
- overlap sweep (0.1, 0.25, 0.5 s) with the old link silent;
- `MOVE_OUTAGE_REARP_COUNT=0` with the old link silent, for the IP-learning
  problem alone;
- `MOVE_OUTAGE_ROBOTS` > 1.

40\. **Option to stop the robot sending on its old link during the overlap**
**[Done; flip-flop gone, no outage on 9 of 10 moves after step 41]** (`MOVE_OUTAGE_MBB_OLD_TX=off`, move-outage test,
mbb only). This tests the idea from steps 32 and 38. In every leaf1 → leaf2
move so far, the robot answered leaf2's flooded ARP out its old link, so
leaf1 took the MAC back (steps 35 and 39). With `off`, the robot's agent
(`move_outage_traffic.py`) drops everything the robot sends on the old link
from the start of the overlap, but the robot still receives there. That's
like lostone's active-backup bond, which transmits only on the new link and
never flip-flopped. The drop is added in the same `tc` call that turns the
new link on, before the IP moves and the first ARP goes out. At the end of
the overlap only the receive side is closed. The default `on` behaves as
before. The setting is saved as `mbb_old_tx` in `results.json` and appears
in the verdict line. Checked offline: both files compile, and a simulated
agent run gives the expected `tc` order in both settings, with no duplicate
or missing filters over four moves. Not yet run in the container.
Expected, if the old-link replies cause the flip-flop:
- the leaf1 → leaf2 moves stop flip-flopping;
- they lose their 91–184 ms outage and drop to +1 sequence per move, like
  the leaf2 → leaf1 moves.
To watch: leaf1 gets no replies to its own ARP probes for the robot during
the overlap, so its entry may fail sooner. That's realistic for a robot
that only transmits on its new link.
**Status:** first run done (`~/packet_captures/mbb/move_outage_oldtx_off`).
No move flip-flopped (+1 sequence per move, against +3 on every leaf1 →
leaf2 move before), and nothing was lost when the old link went off. That
confirms the robot's old-link replies as the cause. Every move had a 9–68 ms
outage at its start, which came from the agent's command order (step 41).
leaf1's entry didn't fail early. Rerun needed after step 41.

39\. **Repeat of the 10-move MBB run, with the window-edge fix** **[Done]**
(`~/packet_captures/mbb/move_outage`). Same settings as step 35, with the
step 36 fix; the robot agent is unchanged. Step 35's result reproduced
exactly. Every leaf1 → leaf2 move flip-flopped: the old leaf relearned the
MAC at +423 to +439 ms, the outage was 91–184 ms with 1 instruction missed,
and +3 sequence bumps. No leaf2 → leaf1 move did (0 outage, +1). All 10 moves
were judged recovered, so the fix works. The test file was edited before
this run (untracked, so the change can't be diffed). Across both runs: 10
of 10 leaf1 → leaf2 moves flip-flopped, outage median 131 ms, 9 of 10 over
the 100 ms budget. Next, as already proposed (step 38): stop the robot
answering on its old link, and re-ARP during the overlap, each to be agreed
first.
**Status: done.**

38\. **Collected the make-before-break parts of the branch review** **[Done (write-up); 2 of 4 proposed runs done]** into
[teammate_repos_mbb.md](teammate_repos_mbb.md), plus a new check of
lostone's MBB FDB logs. The old leaf never relearned the robot's MAC during
the overlap (0 of 96 moves in each run), and sequence numbers rose by 1 per
move. lostone's robot is a bond that transmits only on the new link. guna's
robot keeps transmitting on the old link, and it shows our +3 pattern (8 of
10 runs at 250 or 500 ms overlap). Both support step 32's idea of stopping
the robot answering on its old link. Proposed MBB runs, each to be agreed
first:
- no old-link replies during the overlap (bond-like active-backup,
  `arp_ignore`/`arp_filter`, or an egress drop);
- re-ARPs during the overlap;
- `MOVE_OUTAGE_REARP_COUNT=0`;
- leaf5 subnet-route next hop per move.
**Status: done (write-up).** The runs are open.
**Status (reassessed):** Done. Two of its proposed runs were done: no old-link replies (step 40) and leaf5's subnet next hop (step 46). Re-ARPs during the overlap and `MOVE_OUTAGE_REARP_COUNT=0` weren't run.

36\. **Fix the window-edge "never recovered" artefact in the move-outage
test.** **[Done; verified in a run]** A probe sent in the last few ms of a move's window had no reply yet
when the window was judged, so it counted as failed and a clean move was
marked "never recovered" (move 8 of `move_outage_mbb_dad_off_10mv`, move 4 of
`move_outage_mbb_0.5s`). The test now waits one `BUDGET` (100 ms) after the
window closes before reading the probes, so every probe in the window gets
its full budget. The window itself is unchanged; each move starts about
100 ms later than before. Checked by compiling only; not yet run.
**Status: done.**
**Status:** verified in its first run (step 39): all 10 moves were judged
recovered, with no false "never recovered".

35\. **Make-before-break, 10 moves, duplicate detection off** **[Done (analysed); 3 of 4 proposed runs done]**
(`~/packet_captures/mbb/move_outage_mbb_dad_off_10mv`). Every leaf1 → leaf2
move flip-flopped (104–173 ms outage, +3 sequence bumps). No leaf2 → leaf1
move did (0 outage, +1). The ARP the old link answers is sent by leaf2: it
needs the robot's IP as soon as traffic arrives after leaf5 drops the `/32`,
and the subnet route apparently always lands on leaf2. The gap exists partly
because the test's robot only starts re-ARPing after the overlap. Possible
next runs, each to be agreed first:
- re-ARP during the overlap (test agent change);
- record leaf5's subnet-route next hops, to confirm it lands on leaf2;
- stop the robot answering ARP on its old link during the overlap;
- fix the window-edge "never recovered" artefact (a probe sent in the last
  `BUDGET` of a window with no reply yet is counted as failed).
**Status: analysed.**
**Status (reassessed):** Done. Three of its four proposed runs were done: leaf5's next hops (step 46), the robot silent on its old link (step 40), and the window-edge fix (step 36). Re-ARPing during the overlap wasn't tried.

34\. **Move-outage test: duplicate address detection and robot-count options.** **[Done; both options run]**
The first two extensions from step 33, in
`test_evpn_capstone_move_outage.py`:
- `MOVE_OUTAGE_DAD=off` adds `no dup-addr-detection` to each leaf's config
  (the checked-in `frr.conf`, copied to the log directory), the same way as
  the stress test's `DAD=off`, so a robot can move more than 5 times in
  180 s (RFC 7432 §15.1, MAC Duplication Issue: a MAC that moves 5 times in
  180 s is flagged as a duplicate, FRR's default) without being flagged.
- `MOVE_OUTAGE_ROBOTS=N` (1–32, default 1). Robot *k* is `45.0.0.(99+k)`,
  MAC `00:00:00:00:01:(k−1)`, starts on leaf1 or leaf2 in turn (like the
  stress test spreads robots) and moves every `MOVE_OUTAGE_GAP` seconds;
  robots are staggered evenly across the gap. Each robot has its own probe
  stream, echo responder and roam agent; one set of kernel monitors per leaf
  is shared and split by robot. The visualizer's leaf colours follow robot1,
  and the slow-motion replay only runs with one robot. With one robot the
  output files are named as before; with more, timelines are
  `robotN_moveM_timeline.txt` and `results.json` has a `robot` field per move.
Checked by compiling and offline tests (config generation, per-robot event
parsing, the staggered schedule); not yet run in the container.
**Status: implemented, waiting for the first runs.** First run done (step 35): `MOVE_OUTAGE_DAD=off` worked (20 MAC moves, no duplicate flag). `MOVE_OUTAGE_ROBOTS` not run yet.
**Status (reassessed):** Done. The robot-count option has been used in the 5-robot runs (steps 45 and 46).

33\. **Decision: the move-outage test is the main tool for make-before-break;
the stress test is on hold.** **[Done; extensions built, main tool is now the move-counts copy]** The outage test models make-before-break
realistically (both access ports stay up, so the old leaf only learns of the
move through EVPN), controls the overlap, and measures with 10 ms probes and
kernel timestamps. The stress test's `mbb` mode brings the old leaf's port
down ~76 ms after the new link comes up, which starts the withdraw early, and
its ping-loss figure is unreliable at small `PING_INT`. The stress test stays
available for scale later (many robots, four leaves); its runs stay as
background. Extensions to the outage test, in order:
- option to turn duplicate address detection off, so runs can have more than
  4 moves;
- option to add robots, distributed like the stress test;
- anything further only after agreeing it first (candidates: round-robin over
  leaf1–4, a per-move check of leaf5's `/32`, stopping the robot answering on
  its old link during the overlap).
**Status: in progress.** The first two extensions are implemented (step 34).
**Status (reassessed):** Done. Both extensions were built (step 34), and several of the candidates were done later (steps 40, 46). The main tool is now `test_evpn_capstone_move_counts.py`, the renamed copy (step 49).

32\. **Make-before-break MAC flip-flop.** **[Done; cause found and avoided in steps 40–41; overlap sweep and re-ARP=0 not run]** In the first make-before-break
move-outage run (0.5 s overlap, `~/packet_captures/mbb/move_outage_mbb_0.5s`),
moves without trouble had no outage at all (moves 2 and 4), but in moves 1
and 3 the robot answered a flooded ARP on its old link during the overlap, so
the old leaf took its MAC back, the new leaf took it again, and when the old
link dropped the old leaf still held it: a 154 ms outage in move 1, two extra
sequence bumps per flip, and duplicate detection tripped from move 3. Ideas to
test:
- stop the robot answering on the old link during the overlap (for example
  drop ARP on the old link's egress, or `arp_ignore`/`arp_filter` settings on
  the robot), and see if the flip-flop goes away;
- an overlap sweep (0.1, 0.25, 0.5, 1 s), to see how the outage and the flip
  rate depend on it;
- the same run with `MOVE_OUTAGE_REARP_COUNT=0`, for the IP-learning problem
  in make-before-break.
**Status: open.**
**Status (reassessed):** Done. The first idea was tested: with the robot silent on its old link, the flip-flop disappeared (steps 40 and 41). The overlap sweep and the `MOVE_OUTAGE_REARP_COUNT=0` run weren't done.

31\. **Make-before-break option in the move-outage test.** **[Done; used in every MBB run since]** Added
`MOVE_OUTAGE_MODE=mbb` and `MOVE_OUTAGE_MBB_OVERLAP` (default 0.5 s) to the
`test_evpn_capstone_move_outage.py` and its robot agent
(`move_outage_traffic.py`). In mbb the robot's radio comes on at the new link,
its IP, default route and first ARP move there, and only after the overlap
does the radio go off on the old link; both access ports stay up, as in the
existing mode. The test records when the old link went off
(`t_old_off`, `mbb_overlap_ms`) and treats the whole outage as the fabric's.
The checks that require an outage (every move loses probes, recovery only
after the EVPN update, worst outage over budget) are skipped in mbb, since no
outage is a possible correct result; everything is still measured. Default
`bbm` behaves as before. This gives the realistic-roaming make-before-break
case that step 30 asked for (old leaf's port stays up). **Status: built,
checked offline (agent command order in both modes; both files compile); not
yet run in the container.** Next: run it with re-ARPs on (outage only) and
with `MOVE_OUTAGE_REARP_COUNT=0` (IP-learning problem), and sweep the overlap
(e.g. 0.1, 0.25, 0.5 s).
**Status:** first run done (0.5 s overlap, re-ARPs on); see step 32.
**Status (reassessed):** Done. mbb mode has been used in every make-before-break run since (steps 32–46). Two items from its Next list weren't run: `MOVE_OUTAGE_REARP_COUNT=0` (every saved MBB run used 30 re-ARPs, per `results.json`) and the overlap sweep.

30\. **First make-before-break stress run** **[Done]** (`stress_mbb`, 8 robots,
`MV_MODE=mbb`, `PING_INT=0.02`). **Status: done.** Sequence numbers rose on
every move (8/8 robots). The IP was missed on 24/48 moves, 24 of the 28 with a
remote entry on the new leaf (near-deterministic, as predicted), with the same
missed/learned alternation. On moves that learned the IP the longest silence
was 165 ms (median), so the short overlap (~76 ms) didn't remove the outage.
Next:
- add an overlap setting to the stress test (how long the robot stays on both
  links before the old one drops) and sweep it, e.g. 0.1, 0.25, 0.5 s, to see
  whether a longer overlap removes the outage for moves that learn the IP;
- add a make-before-break mode where the old leaf's port stays up (only the
  robot's old link goes quiet), closer to real roaming;
- fix or replace the ping-loss metric at small `PING_INT` (it counts expected
  pings from `PING_INT`, so a slower send rate reads as loss).

29\. **Focus on make-before-break.** **[Done]** The user has been assigned to the
make-before-break team, so mbb is the focus until further notice. Checked:
every valid run so far is break-before-make (all six stress runs recorded
`MV_MODE=bbm`; the move-outage test turns the robot's radio off on the old
link before turning it on at the new one, with both access ports staying up).
Results are now split into `~/packet_captures/bbm/` (all existing runs,
including the two `move_outage*` runs referenced in step 28) and
`~/packet_captures/mbb/` (empty so far). Next:
- make-before-break stress runs with full parameters saved (`MV_MODE=mbb`,
  same settings as `stress_separate`), to test the prediction that the
  IP-learning race is lost whenever the new leaf holds a remote entry
  (step 22);
- measure the per-move outage for make-before-break, which is predicted to
  be much smaller because the robot stays reachable on the old link while
  EVPN converges. The stress test's default 200 ms pings are too coarse for
  this; lower `PING_INT`.
**Status: open.** The folder move itself needs `sudo` (the result folders
are root-owned).
**Status: done.** The folder split is in place: `~/packet_captures/bbm/`
holds the six stress runs and both `move_outage*` runs, and
`~/packet_captures/mbb/` holds the MBB runs. Both next items were done: the
make-before-break stress run (step 30, `stress_mbb`, full parameters in
`summary.json`) and the per-move outage under make-before-break, measured
with the move-outage test's 10 ms probes (steps 31, 32 and 35) rather than
the stress test's pings.

22\. **Make-before-break runs** **[Done]** (`MV_MODE=mbb`) with full parameters saved, to
test the prediction that the race is always lost when the new leaf holds a
remote entry. **Status: open.** Earlier mbb runs were disregarded.
**Status: done** (step 30, `stress_mbb`, parameters saved in `summary.json`).
The prediction mostly held: the IP was missed on 24 of the 28 moves where
the new leaf held a remote entry, and on none of the 20 where it didn't. The
4 exceptions learned it from a later ARP, after the entry was removed.

17\. **Manual reproduction on the original topology** **[Dropped; the NOARP problem is already shown in the move-outage runs]**
(`--topology-only test_evpn_capstone_mobility.py`, move the robot by hand
make-before-break, check that the new leaf still shows `NOARP proto zebra`
after the robot ARPs), to show the failure without the stress test.
**Status: open.**
**Status (reassessed):** Dropped. The move-outage runs already show the failure without the stress test: the robot's first ARP is ignored while the new leaf holds zebra's `NOARP` copy (findings doc). A manual run wouldn't add a count.

### Common

55\. **Idea: keep the robot's IP when its MAC moves** **[In progress; zebra half run:
bystander changes 5.65 → 3.00 per move and no lost traffic; bgpd half on hold]**. A change to how FRR handles received routes; nothing new between
leaves. Today, when the old leaf withdraws the robot's MAC+IP route, every
other leaf deletes its `/32` and neighbor entry, then adds both back when the
new leaf advertises MAC+IP. Instead, a leaf that gets that withdrawal while it
already has a newer MAC route for the same MAC from another leaf would keep
the IP and point it at the new leaf. When the new MAC+IP route arrives, the
route needs one next-hop update and the neighbor entry none, since the
robot's IP and MAC don't change. Expected on leaf3 and leaf4: about 2 changes
per move instead of 5.65 (route 1, neighbor 0, MAC 1). If leaf5 keeps the
`/32` the same way, the fallback traffic loss (step 46) should stop as well.
Risk: if the robot really changed its IP or left, the kept entry is wrong, so
it needs a time limit. A prediction from the measured breakdown, not tested.
**Status: in progress.** Done in two halves, each run on its own, against the
stock baseline `~/packet_captures/mbb/move_counts_5robots`
(5 robots, learning off: leaf3/leaf4 5.65 per move, route 2.00, neighbor
2.65, MAC 1.00; leaf5 2.00; robots 3 and 5 lose traffic on every move). The
working tree has no other FRR changes (`git diff HEAD -- bgpd zebra lib` was
empty before this).
- **zebra half, written, not yet built:** in `zebra_evpn_rem_macip_del`
  (`zebra/zebra_evpn.c`), a remote neighbor is kept when the MAC+IP delete
  comes from the VTEP the neighbor was learned from, but the MAC already
  points at a different VTEP (`mac->fwd_info.r_vtep_ip`), with the same MAC
  and no Ethernet segment. No timer. Only syntax-checked by reading: a host
  compile stops on missing libyang headers, so it has to be built in frr-dev.
  Expected: neighbor changes on leaf3/leaf4 drop from 2.65 to about 1;
  routes, leaf5 and the loss pattern unchanged.
- **bgpd half, not started:** defer the VRF `/32` uninstall until the new
  MAC+IP replaces it, with a fallback timer.
**Status:** zebra half built (inside the `#ifdef` below, switched on) and run
(`~/packet_captures/mbb/move_counts_5robots_zebra_keep_neigh_entry`, passed,
same settings as the baseline):
- leaf3 and leaf4 made **0** neighbor changes per move (baseline 2.65): their
  monitor logs show no event for any robot's IP during the moves, only the
  deletes at teardown. Route 2.00 and MAC 1.00 unchanged, so 3.00 per move
  (baseline 5.65); worst move 3 (baseline 6). That's better than the expected
  "about 1": the new leaf's MAC+IP add left no visible kernel change.
- leaf1 and leaf2 about unchanged (3.45 and 3.47); leaf5 unchanged (2.00).
- **The fallback traffic loss is gone** (baseline: robots 3 and 5 on every
  move). leaf4 sent no ARP requests for any robot: it kept its entry for
  robots 3 and 5, so fallback traffic that landed on it was bridged to the
  new leaf. The prediction that only the bgpd half would fix the loss was
  wrong.
- **One move lost traffic for a different reason** (robot3 move 6, 11 of 488
  probes, 1 instruction). It's the only move in 700 five-robot moves where
  leaf5 never withdrew the `/32`: the new leaf (leaf1) advertised the robot's
  IP early, and leaf5 replaced the route in one change. For about 100 ms
  leaf2 already routed the `/32` to leaf1 while leaf1 still routed it back to
  leaf2 (deleted at +387 ms), so traffic looped between them. Why leaf1
  advertised early, and whether the zebra change played a part, isn't known;
  the change only acts on leaves where the robot's MAC is remote, and zebra
  debugging was off.
- BGP (6.00 per leaf, 15.00 per spine) unchanged; sequence +1 per move, no
  duplicates.
Not confirmed from logs: zebra debugging was off, so the new code's debug
line can't be seen; the evidence is the change in behaviour. Remaining
target for the bgpd half: route changes 2 → 1 on leaf3, leaf4 and leaf5.
**Status:** the zebra change is now inside `#ifdef CAPSTONE_KEEP_MOVED_NEIGH`,
defined near the top of `zebra/zebra_evpn.c` (on by default). Comment out the
`#define` and rebuild for stock behaviour. The code inside is unchanged.
**Status:** the bgpd half is on hold at the user's request. Priority 1 is
proving the problem exists without the zebra change (step 58).


12\. **Confirm the anycast explanation for lost traffic** with a packet capture
on a non-local leaf during a failed move, and **confirm the wasted
UPDATEs** **[Partly done; anycast explanation confirmed, echoed UPDATEs not]** (leaves echoing robot routes back to the other spine) with
`debug bgp updates` on leaf5. **Status: open.**
**Status (reassessed):** Partly done. The anycast explanation is confirmed by counters, without a capture (step 46). The echoed UPDATEs aren't confirmed: leaf5, which has no robots, sent as many UPDATEs per move as leaf1 (step 45), which suggests relays, but that's unchecked.
**Status (code read):** still unconfirmed, but more likely. FRR only stops a
leaf sending a route to a peer whose AS is already in the path if
`sender-as-path-loop-detection` is configured (`bgpd/bgp_route.c:2711`), and
our configs don't set it. In the ladder's step 1, leaves 3–5 each sent 6
UPDATEs per move, the same as leaf1 and leaf2. `debug bgp updates` or a
capture is still needed to confirm.

10\. **Write it up** **[In progress]** under `doc/capstone/claude/`:
   - the problem statement and target scale;
   - the setup and how a move is modelled (make-before-break or
     break-before-make);
   - the DAD decision and its trade-off;
   - the metrics and how they're measured;
   - the results and breaking points, measured at small-warehouse load;
   - the large-warehouse projection and its assumptions;
   - the RFC sections each result traces back to (RFC 7432 §15 MAC Mobility
     and §15.1 MAC Duplication Issue, from the base EVPN standard; RFC 9721
     §6.8 Mobility Convergence and §8 Duplicate Host Detection, from Extended
     Mobility Procedures for EVPN-IRB);
   - the lab's limits: one VM shares CPU across all nodes, no real Wi-Fi
     roaming delay, scale far below 5,000 access points and 50,000 robots.

   **Status: in progress.** Current write-ups:
   [mobility_reproduction_findings.md](mobility_reproduction_findings.md),
   [ip_mobility_problem.md](ip_mobility_problem.md),
   [move_breakdown.md](move_breakdown.md).

9\. **Extrapolate to the large warehouse.** **[Partly done; counts projected to 2,500 moves/s]** Fit how each metric grew with
   robot count across stages A–C and project to 50,000 robots at
   3 moves/min. Estimate the effect of 5,000 leaves separately from the
   per-leaf numbers, since the leaf count is fixed in the lab. State the
   projected per-leaf update rate, route-table size and control-plane CPU,
   and whether they exceed what a leaf handled in the lab. Say clearly that
   this is a projection, not a measurement.

   **Status: open.** Needs step 6 first.

   **Status (reassessed):** Partly done. Per-move counts are projected to the large warehouse's 2,500 moves/s against the 35,000/s limit (steps 44–46). A fit across robot counts, as planned with step 6, hasn't been done.

56\. **Idea: don't install robot neighbor entries on leaves the robot isn't
on** **[Proposed; not started]**. Three teammate branches (yifan, zv1,
lostone; step 37) carry a zebra patch that stops installing remote host IP
entries in the kernel. That would remove the neighbor changes on every leaf
except the robot's old and new ones: 1–3 per move on leaf3 and leaf4, 2.65 on
average (step 53). Trade-offs to check: a leaf with no entry has to ARP for
the robot whenever traffic reaches it, which is the case that fails on leaf4
(step 46), so this probably needs step 55 or step 18 with it. In lostone's
runs, zebra's delete removed the new leaf's own kernel-learned entry. The
patch isn't upstream. Count table changes per move and the loss pattern with
the patch applied.

18\. **Improvement path: implement RFC 9721 §6.8 probing in zebra** **[Open (Phase 5 candidate)]** (RFC 9721 is
Extended Mobility Procedures for EVPN-IRB; §6.8, Mobility Convergence,
describes an optional ARP probe from the new leaf to relearn a moved host's
IP). When a MAC
becomes local and a remote MAC+IP entry exists, replace the `NOARP` entry
and probe the host to confirm its IP (zebra's "TBD" branch in
`zebra_evpn_process_neigh_on_local_mac_change`). Measure with the stress
test: `ip_not_learned` should drop to about 0 without any delay.
**Status: open** (Phase 5 candidate).
- **Considered and not recommended:** advertising the remote-known MAC+IP
  immediately when the MAC becomes local, without confirming it with the
  host. It removes the race but can advertise a wrong binding if the
  host's IP or MAC changed.
**Status:** still open (Phase 5 candidate). It's now also the main way to
cut table changes per move (step 53).

15\. **Concurrent moves** **[Proposed, not built]** (`MOVE_BURST`: groups of robots moving at the same
instant), with a BGP capture to count routes per UPDATE, to see whether
batching changes UPDATEs per move. **Status: proposed, not built.**
**Status (reassessed):** Still proposed. Overlaps with step 48 (all robots start on leaf1), which is also a burst of moves.
**Status (code read):** still proposed, but the expected result is now
narrower. bgpd puts routes in one UPDATE only if all their attributes match,
and each Type-2 route carries its own MAC's mobility sequence number. With the
advertisement interval at 0, only routes queued in the same pass of bgpd's
event loop can share. Batching can cut UPDATEs, not table changes: each
robot's `/32`, neighbor and MAC are separate entries (findings, "What triggers
table changes, and what FRR batches today").

13\. **Packet-capture option** **[Proposed, not built; partly covered by the tc counters]** (`CAPTURE=1`: BGP on the spine links, VXLAN,
ARP on robot ports), needed for steps 12 and 15. **Status: proposed, not
built.**
**Status (reassessed):** Still proposed. The tc counters (steps 45 and 46) now count ARP packets without a capture. Counting routes per BGP UPDATE (step 15) and checking the echoed UPDATEs (step 12) still need one.

8\. **Repeat runs and plot.** **[Open]** Do 3–5 runs per setting and report median and
   spread. Plot each metric against move rate and robot count, and mark where
   things break: convergence longer than the gap between moves, update rate
   or CPU saturating, sequence inconsistencies appearing.

   **Status: open.** One run per setting so far.

   **Status (reassessed):** Still open. The two 5-robot counter runs agreed to within 0.05 per move (step 46), but there are no 3–5 run sets per setting yet.

6\. **Scale up to the small warehouse.** **[Open; now with the move-counts test]** Keep the 4 robot leaves and the 20 s
   interval, and grow the robot count in stages:

   | Stage | Robots | Robots per leaf | Fabric moves/s |
   |---|---|---|---|
   | A | 10 | 2.5 | 0.5 |
   | B | 40 | 10 (the proposal's ratio) | 2 |
   | C | 100 | 25 | 5 (small warehouse) |

   Then rerun stage C at 10 s (10 moves/s). Expected: updates per second grow
   with robots × move rate, and convergence time and `bgpd`/`zebra` CPU rise.
   Compare the measured per-leaf update rate and route count with the
   estimates in the target-scale table. Note where the VM itself becomes the
   limit; that's a lab limit, not necessarily an EVPN one.

   **Status: open.** All valid runs so far use 8 robots.

   **Status (reassessed):** Still open, now with the move-counts test, where leaves can also change (step 47). 100 robots needs the test's 32-robot cap raised.

54\. **Get the lead's definition of a "routing table modification"**
**[Done; routing table only, 25,000/s]**. All counts so far are Linux kernel table
changes (route, neighbor, MAC, next hop) seen by `ip`/`bridge monitor`. If the
35,000/s limit counts something else, such as hardware writes or only routes,
the share of the limit changes: 14% for routes only, 40% for route + neighbor
+ MAC (step 46). Ask which applies.
**Status: done.** The lead said the limit applies to the routing table only
(route changes, not neighbor, MAC or next-hop changes) and is 25,000/s, not
35,000/s. `move_counters.py` now compares routing-table changes with 25,000/s
and lists the other tables for reference only. From the saved 9-leaf runs, a
leaf the robot isn't attached to makes 2.04 (stock) and 2.01 (zebra change)
route changes per move, worst move 3: about 20% of the limit at 2,500 moves/s,
30% at the worst case. The zebra change doesn't reduce route changes; the
bgpd half of step 55 would (about 1 per move, 10%).
**Status:** clarification from the user: the other tables' updates (neighbor,
MAC, next hop) are still worth reducing; they're just not usually measured in
industry, which is why the stated limit is for the routing table. They stay
in the counts and reports.

37\. **Reviewed five other teams' branches** **[Done (review); follow-ups mostly covered, patch not measured]** (guna, lostone, vansh, yifan,
zv1); details in [teammate_repos_review.md](teammate_repos_review.md).
Findings:
- Three branches carry the same zebra patch: remote host IPs are no longer
  installed in the kernel, so no `NOARP` entry exists. It isn't upstream.
- lostone has one MBB run with the patch and one without. Both missed the IP
  on the same 6 of 96 moves. With the patch, zebra's delete on the old
  leaf's withdraw removed the new leaf's kernel-learned entry instead (the
  "TBD" risk).
- guna confirmed the `NOARP` mechanism on its own. One immediate ARP didn't
  help; four ARPs 250 ms apart did.
- lostone's BBM waits 50 ms between links, and its MBB usually starts the
  MAC move ~285 ms before the robot's ARP. Both hide the race.
- guna traced one probe sent to a non-local leaf that was still delivered.
Possible next runs, each to be agreed first:
- measure the patch in the stress and move-outage tests (with and without);
- record leaf5's subnet-route next hop (guna saw it resolve to an
  uninvolved leaf);
- capture on a non-local leaf to check the anycast explanation;
- try lostone's bond-based make-before-break as a cross-check.
**Status: done (review).** The follow-ups are open.
**Status (reassessed):** Done. Follow-ups: leaf5's subnet next hop was recorded and the anycast explanation checked (step 46); the bond-like robot was emulated by keeping the robot silent on its old link (step 40); the zebra patch hasn't been measured.

28\. **Add the move-outage test.** **[Done; run twice]**
`test_evpn_capstone_move_outage.py` and `move_outage_traffic.py`, plus matching
`templates/index.html` and `visualizer_server.py` changes (new visualizer
events), added to the working tree. It
measures the outage on moves that work, with realistic roaming (robot-side
radio, both access ports stay up), 10 ms probes, kernel-timestamped events and
VXLAN data-plane learning off by default. It works around the IP-learning
problem by having the robot send 30 extra ARPs after each move. Plan: run it
as-is for the per-move outage; then, once a zebra fix for the IP-learning
problem (step 18) is built, run it with `MOVE_OUTAGE_REARP_COUNT=0` as a
realistic-roaming check of the fix. **Status: files copied (not committed); not yet run here.**
**Status:** run once with `MOVE_OUTAGE_REARP_COUNT=0` (4 moves, leaf1 ↔ leaf2,
standard zebra; results in `~/packet_captures/move_outage`). Every counted
move lost 1–2 instructions (130–250 ms of fabric outage, over the 100 ms
budget). Both leaf2 → leaf1 moves also lost the robot's IP (no `/32` on
leaf5), but traffic kept flowing through the old leaf, which still had its
own ARP entry for the robot. See the findings doc.
**Status:** run again with `MOVE_OUTAGE_REARP_COUNT=29`
(`~/packet_captures/move_outage_rearp_29`). Every move learned the IP (from a
re-ARP 61–80 ms after the old leaf's withdraw cleared the blocking entry) and
leaf5 had the `/32` back within 0.6–0.9 s. The per-move outage stayed at
161–256 ms (2–3 instructions missed), so re-ARPs fix the lost IP but not the
outage.

20\. **Visualizer and route sampler off.** **[Dropped; a timing concern, and the route sampler is stress-test only]** All valid runs had both on. Repeat
the main settings with both off to rule out the sampler, which queries
bgpd on the thread that processes withdraws. **Status: open.**
**Status (reassessed):** Dropped. The worry was that the route sampler slows bgpd's handling of withdraws, which is a timing effect. Under the count-only direction (step 44) timing isn't evidence, and the sampler belongs to the stress test, which is on hold (step 33).

16\. **Compare the controller on its own subnet against the robots' subnet** **[Done]**
(`CTRLER_SUBNET`).
**Status: done** (`stress_separate`, `stress_shared`). The IP is missed
either way, but only routed traffic loses packets.

14\. **Control-plane load metric:** **[Dropped; CPU load is processor-dependent]** sample `bgpd`/`zebra` CPU and memory during
runs, for the proposal's "control-plane load" metric. **Status: proposed,
not built.**
**Status (reassessed):** Dropped. CPU and memory use depend on the processor, like timing, so per the lead's direction (step 44) they can't carry over to a real system.

11\. **Investigate the IP-learning failure.** **[Done]**
**Status: done.** The stress test showed moves where the fabric learns the
robot's MAC but not its IP. Root cause confirmed in FRR and Linux source:
zebra's remote `NOARP` ARP entries, the kernel ignoring ARP for them, and
zebra's "TBD" for remote entries when a MAC becomes local. See
[ip_mobility_problem.md](ip_mobility_problem.md).

7\. **Check sequence-number consistency.** **[Done; per-move snapshots in the move-outage and move-counts tests]** After each move, snapshot
   `show evpn mac vni 1000 mac <mac> json` on every leaf. Flag moves where the
   sequence number didn't rise by exactly one, leaves still showing an old
   VTEP after convergence, and any time two leaves claim the robot at once.
   Rapid back-and-forth moves (faster than convergence) are the most likely
   trigger.

   **Status: partly done.** The stress test checks sequence numbers at
   the end of each run (`sequence.csv`): 0 mismatches in all valid runs.
   Per-move snapshots aren't implemented. Finding: in break-before-make the
   sequence number often doesn't rise on a move, because the old route is
   already withdrawn when the new leaf learns the MAC (valid under RFC 7432 §15, the base EVPN standard's MAC mobility
   rules).

   **Status (reassessed):** Done. The move-outage test, and its move-counts copy, snapshot every leaf's EVPN entry for the robot after each move. Runs in steps 42, 43, 45 and 46 had sequence +1 per move and no duplicate flags.

5\. **Increase move rate.** **[Dropped; move rate didn't change the counts]** Run one robot at 30, 20, 15, 10 and 5 s intervals.
   20 s is the assumed warehouse rate (3/min); 10 s (6/min) is the top of
   "several times per minute".
   - With DAD off: watch convergence time and reachability gap as the
     interval approaches the convergence time.
   - One run with DAD on (defaults): DAD should trip around move 5 once the
     interval drops below 36 s (5 moves in 180 s). This is the evidence for
     the DAD decision above.

   **Status: open.** An earlier move-rate sweep (8 robots, 20/10/5 s)
   was disregarded because its parameters weren't saved; it needs redoing.
   The DAD-on run hasn't been done. Note from the code: zebra only counts a
   move for DAD when the new leaf still has the MAC as remote
   (`zebra/zebra_evpn_mac.c:2284`), which break-before-make moves often avoid,
   so "DAD trips around move 5" may not hold in bbm.

   **Status (reassessed):** Dropped. This is a move-rate sweep measuring convergence time, which is timing (step 44). The 5 s against 15 s comparison (step 43) found the same counts per move, and the DAD-on run isn't needed because DAD stays off (DAD decision below).

4\. **Get a slow baseline.** **[Dropped; stress-test convergence timing]** One robot, one move every 60 s, about 20 moves.
   Everything should look healthy here, and every later run is compared
   against it.

   ```bash
   cd ~/frr/tests/topotests && sudo -E MV_COUNT=20 MV_INT=60 python3 -m pytest -s bgp_evpn_capstone/test_evpn_capstone_mobility_stress.py
   ```

   **Status: open.** Earlier single-robot runs were disregarded
   (parameters not saved); no valid baseline run yet.

   **Status (reassessed):** Dropped. This is a stress-test convergence-time baseline. Timing isn't evidence any more (step 44), and the stress test is on hold (step 33). The move-counts test has its own no-move baseline.

3\. **Build a stress test.** **[Done]** Write one parameterised test,
   `test_evpn_capstone_mobility_stress.py`, based on the existing one:
   - **Robots:** leaf1–4 (all on L2VNI 1000) are the four "access points",
     using the checked-in topology and configs. Each robot is cabled to all
     four, with one link live at a time.
   - **Parameters** (environment variables): `MV_INT`, `MV_COUNT`,
     `NUM_ROBOTS`, move order (round-robin or random), `DAD=on|off`. No
     topology parameters. With many robots, start their moves at staggered times so
     the fabric sees a steady rate (e.g. 100 robots every 20 s = 5 moves/s),
     not all at once.
   - **Metrics**, written to a CSV per move in `tgen.logdir`:
     - convergence time: robot disconnect until every leaf has the new
       location (MAC local on the new leaf, remote via the new VTEP on the
       others, `/32` via the new VTEP on leaf5);
     - EVPN UPDATE messages per move;
     - MAC mobility sequence number on each leaf;
     - DAD trips (for runs with DAD on).
   - **Reachability:** a background ping from `controller` to each robot every
     100–200 ms, to measure the reachability gap.
   - Use timestamped `bridge monitor fdb` and `ip monitor route vrf VRF500` on
     each leaf rather than polling vtysh, which adds hundreds of ms of error.
     All namespaces share the VM clock, so timestamps compare directly.

   **Status: done** (not committed).
   `test_evpn_capstone_mobility_stress.py` exists. Differences from the plan
   above:
   - **Parameters as built:** `NUM_ROBOTS`, `MV_COUNT`, `MV_INT`, `MV_ORDER`,
     `MV_MODE` (bbm/mbb), `LEARN`, `DAD`, `PING_INT`, `CONVERGE_TIMEOUT`,
     `SEED`, `VIS`, `ROUTE_SAMPLER`, `CTRLER_SUBNET`, `ATTACH_DELAY`.
   - **Metrics added:** ping loss and longest silence per move, `ip_learn_s`
     (when the new leaf learned the robot's IP), a raw `events.csv` timeline,
     `final_state.txt`, `route_samples.csv`.
   - **UPDATE counts** are per router over the whole run (FRR's counters), not
     per move. Measured: 52–60 UPDATEs per move fabric-wide, far more than the
     "about 8 per leaf" estimate in the target-scale section.
   - **Sequence numbers** are checked at the end of the run, not after every
     move (see step 7).

2\. **Make sure the current single-move test passes.** **[Dropped; the move-counts test replaced it as the starting point]** Get
   `tests/topotests/bgp_evpn_capstone/test_evpn_capstone_mobility.py` passing
   reliably first, and settle any uncommitted changes so the starting point is
   fixed.

   ```bash
   cd ~/frr/tests/topotests && sudo -E python3 -m pytest -s bgp_evpn_capstone/test_evpn_capstone_mobility.py
   ```

   **Status: open.** The test exists and runs, but
   `test_evpn_capstone_mobility.py` still has uncommitted changes in the
   working copy, so the starting point isn't fixed yet. The committed version
   moves make-before-break and waits up to 90 s for leaf5's `/32`
   (`count=90`), which would hide the IP-learning failure (see step 11).

   **Status (reassessed):** Dropped. The move-counts test (step 49) is now the main tool, so getting the original single-move test passing no longer fixes the starting point.

1\. **Write a measurable problem statement.** **[Done; the project lead's direction is the confirmed problem statement]** Turn the proposal into something
   testable, for example: "At the proposal's small-warehouse load (100 robots,
   several moves per robot per minute, on the lab's 4 access points), and when
   extrapolated to the large-warehouse scale, EVPN MAC mobility produces
   rising BGP update load, longer convergence and reachability gaps, and stale
   or inconsistent location state." Confirm this
   framing with whoever assigned the task, since it defines what done means.

   **Status: open.** Not yet confirmed with whoever assigned the task.
   The runs so far found a more specific problem than this framing expected:
   the new leaf failing to learn a moved robot's IP (see step 11).

   **Status (reassessed):** Done. The project lead's direction fixes what is measured: table changes per robot move against a 35,000/s router limit, counts not timing, make-before-break (step 44).

### Break-before-make

24\. **Withdraw latency vs robot arrival under load.** **[Partly done]** The withdraw latency
(old leaf deletes the robot's MAC → new leaf drops its remote IP entry) can be
measured from `events.csv`. In all four valid runs it was a steady ~120–130 ms
median (111–192 ms), the same as the time the robot normally takes to
reappear (~107–115 ms), which explains why the race is close. Next: add it as
a per-move column in `moves.csv` and measure it with more robots or a shorter
`MV_INT`, to see whether load stretches it. As an improvement target it's
limited: a faster withdraw narrows the race in break-before-make but can't
help make-before-break, where the withdraw only starts after the robot
arrives. **Status: partly done** (measured offline for the valid runs; no
column yet; all runs at the same load).

21\. **`ATTACH_DELAY` sweep** **[Partly done]** (0.1, 0.2, 0.3 s) to find the smallest gap that
avoids the race, i.e. how long the withdraw actually takes. **Status:
open.**
**Status: partly done.** 0.3 s also avoided the race (step 23). The
robot arrives ~0.12–0.16 s after the delay setting (measured from the old
leaf deleting its MAC), so 0.1 s would put arrival at ~0.22 s, just past the
slowest withdraw seen (192 ms, step 24): possibly enough, with little margin.
0.1 s and 0.2 s runs are still open.
**Status:** 0.05 s also avoided the race (step 25), so 0.1 s and 0.2 s
would add little; the open question is how small the margin can get (step
25).

26\. **Delay control at 0.025 s** (`stress_delay_0.025s`) and **per-move race
margin.** **[Done]** **Status: done.** 1 of 48 moves missed the IP (id 40: the withdraw
took 136 ms while the robot arrived after 124 ms), with 3 moves showing a
negative margin (new leaf's entry removed after the robot attached). Together
with step 25 this puts the threshold between +25 and +50 ms of extra delay at
this load. The race margin (entry removed → robot attached, per move) and the
count of negative margins turned out to be the clearest view of the race;
proposed as a `moves.csv` column. Next: repeat 0.025 s and 0.05 s to get miss
rates rather than single counts.

25\. **Delay control at 0.05 s** **[Done]** (`stress_delay_0.05s`). **Status: done.** 0 of
48 moves missed the IP. The delay shifted the robot's arrival to 169 ms
(median, after the old leaf deleted its MAC) against withdraws of 114–144 ms,
so it always lost the race to the withdraw, but with as little as 18 ms to
spare. Outage per move ~0.28 s (median longest silence), no worse than a
converged move without a delay. Next: repeat at 0.05 s and try 0.02 s, and
under load, to see how often that margin runs out.

23\. **Delay control at 0.3 s** **[Done]** (`stress_delay_0.3s`). **Status: done.** 0 of
48 moves missed the IP; the remote entry was gone 251–421 ms before the robot
attached. Outage per move ~0.46 s (median longest silence), against ~0.71 s
at 0.5 s.

19\. **`ATTACH_DELAY` control: keep the robot off the network long enough for
the withdraw to arrive.** **[Done]**
**Status: done** (`stress_delay`, 0.5 s). 0 of 48 moves missed the IP,
which confirms the race as the cause. Not a fix: it relies on the old port
going down, which a real warehouse wouldn't do.
**Status:** the run's folder is now `stress_delay_0.5s`.

## Target scale: the proposal's example warehouses

The proposal gives two example sizes and a move rate. These set the target
for the reproduction:

| | Small warehouse | Large warehouse |
|---|---|---|
| Access points (leaves) | 10 | 5,000 |
| Robots | 100 | 50,000 |
| Robots per access point | 10 | 10 |
| Moves per robot per minute | 3 (assumed) | 3 (assumed) |
| Moves per second, whole fabric | 5 | 2,500 |
| Route changes received per leaf per second (estimate) | ~40 | ~20,000 |
| Type-2 routes per leaf (estimate) | ~200 | ~100,000 |

How the numbers are derived:

- **Move rate:** the proposal says robots move "several times per minute".
  3/min (one move every 20 s) is the working assumption. Sweep 1–6/min
  (60 s to 10 s intervals) to cover "several".
- **Route changes per move:** the new leaf advertises 2 Type-2 routes (MAC
  and MAC+IP) and the old leaf withdraws 2. Each leaf receives each change
  from both spines, so it handles about 8 per move. Confirm this in step 3
  before relying on the per-leaf estimate.
- **Routes per leaf:** 2 Type-2 routes per robot, assuming every leaf imports
  the single robot VNI (1000), as in the current topology.

How the lab uses them:

- **The topology is fixed.** Every test uses the checked-in fabric: 2 spines,
  leaf1–4 as the robot access points, leaf5 for the controller. Only the
  number of robots varies.
  **Superseded (step 47):** leaves can change too.
- **Small warehouse: match it by robot count, not access-point count.** Run
  100 robots on the 4 robot leaves (25 per leaf). That matches the small
  warehouse's robot count, fabric-wide move rate (5/s at 3 moves/min) and
  Type-2 routes per leaf (every leaf imports VNI 1000). It doesn't match the
  access-point count: 4 instead of 10, so each update reaches fewer leaves.
- **Large warehouse: extrapolate.** It can't run on one VM. Measure how each
  metric scales from 1 to 100 robots, then project to 50,000 robots at
  3 moves/min. The effect of more leaves can't be measured in this topology,
  so estimate it from the measured per-leaf numbers (e.g. updates per move
  scale with the number of leaves that import the VNI) and say it's an
  estimate.
- **Cost of 100 robots:** every robot is cabled to all 4 robot leaves, so
  100 robots is 400 access links. Setup will be slow but should work; measure
  it in the first large run.

## Decision: duplicate address detection (DAD) is off

Per customer direction, DAD is disabled for the reproduction runs.

- **What it protects against:** duplicate MACs or IPs (cloned images, mistyped
  static IPs, swapped NICs), layer-2 loops that make a MAC flap and flood the
  fabric with BGP updates, and spoofed addresses (RFC 9721 §9, Security Considerations of
  Extended Mobility Procedures for EVPN-IRB, which covers mobility spoofing).
- **What we give up:** all of the above go undetected. This is acceptable if
  robot addresses are centrally assigned. A loop could still cause an update
  storm with nothing to stop it.
- **Scope:** FRR configures DAD once per EVPN instance
  (`bgpd/bgp_evpn_vty.c:4119`). Disabling it covers every host, including the
  controller. It can't be disabled for robots only without a code change.
- **Config:** on each leaf, under the default BGP instance (the one with
  `advertise-all-vni`):

  ```
  router bgp 6501N
   address-family l2vpn evpn
    no dup-addr-detection
  ```

  Verify with `show evpn` on each leaf. `show running-config` should list
  `no dup-addr-detection`.
- **Handling:** make DAD a test setting (`DAD=on|off`, default `off`) rather
  than a hard-coded change, and keep one run with defaults as evidence of why
  disabling was needed (see step 5).
  **Status:** `DAD=on|off` is implemented (default off); the run with
  defaults hasn't been done yet.
- **Follow-up:** without DAD nothing watches for unusual move rates. A per-MAC
  move-rate alarm (monitoring path) or sticky MACs for fixed devices like the
  controller would cover the loop and duplicate cases.

## Realistic scenario: settings for the reproduction runs

The settings and scenario choices that make a run as close to a real warehouse
as this lab can get. Runs that show the problem should use these and be
stressed only by scale. Each entry says where it comes from, so confirmed
choices can be told apart from test defaults nobody has ruled on yet.

### Confirmed

| Area | Realistic setting | How to set it | Decided by |
|---|---|---|---|
| Who starts a move | The controller sends each robot a move command over the network; a robot the fabric can't reach also misses its next command | `test_evpn_capstone_ctrlr_mv_init.py` (the main test) | User |
| Controller's subnet | The robots' subnet: the controller is 45.0.0.51, leaf5 also runs the robots' VNI 1000, so the controller's traffic to the robots is bridged by MAC | `CTRLER_SUBNET=shared` (the test's default) | User |
| Topology | The checked-in fabric: 5 leaves (leaf1–4 with the robot network, leaf5 for the controller) and 2 spines. Don't change the number of leaves or spines | `LEAVES=5` (the default) | User |
| What to scale | Only the number of robots and the number of moves per robot; the move rate stays at the realistic one below. Moves may overlap | `ROBOTS`, `MOVES` | User |
| Move rate per robot | One move every 12 s (5 per minute). For the large warehouse's 50,000 robots that's about 4,170 moves/s across the fabric, more than the 2,500 moves/s assumed so far (3 per minute) | `GAP=12` (the default in the tests and fixed in `scale_ladder.sh`) | User |
| Router limit | 25,000 route updates per second per router (routing table) | `move_counters.py` (`ROUTER_LIMIT = 25000`, projected at 50,000 ÷ 12 ≈ 4,167 moves/s) | User (project lead's figure) |
| Move style | Make-before-break: the robot joins the new access point before leaving the old one | `MODE=mbb` | Project lead (real networks are set up this way) |
| Robot during the overlap | Silent on its old link: it still receives there but sends nothing | `MBB_OLD_TX=off` | User (no forced undesired behaviour) |
| Robot's interface | One IP and one ARP table: an active-backup bond over its two links, receiving on both while both radios are on, sending only on the active one, no ARPs of its own on a link change | Built into `test_evpn_capstone_ctrlr_mv_init.py` (step 61) | User |
| Robot ARPs | One ARP when it joins the new leaf, and no more | `REARP_COUNT=0` | User |
| Robot's own traffic | None for now: it only answers what it's sent | (the test's robot) | User |
| Duplicate address detection | Off | `DAD=off` | Customer direction (DAD decision below) |
| FRR | Stock FRR when showing the problem: the zebra change switched off | `//#define CAPSTONE_KEEP_MOVED_NEIGH` in `zebra/zebra_evpn.c`, then rebuild | User (priority 1: prove the problem) |
| What to measure | Counts per move, never time. Routing-table changes against the limit of 25,000 per second per router; other tables reported as real work too | `counts.txt` from `move_counters.py` | Project lead |
| Robot addressing | A robot keeps its IP when it roams | (the test's robot) | User (agreed assumption) |
| Not allowed | Forcing undesired behaviour or combinations of it to make things fail, such as a robot answering ARP on its old link (`MBB_OLD_TX=on`) | | User |

### Test defaults not ruled on yet

| Setting | Current value | Question |
|---|---|---|
| Robot's MAC across access points | The same MAC on both links | Does a real robot keep one MAC, or have one per radio? |
| Make-before-break overlap | `MBB_OVERLAP=0.5` s | How long does a real robot stay on both access points? |
| VXLAN data-plane learning | Off (`VXLAN_LEARNING=off`, EVPN only), as FRR's EVPN docs recommend | Confirm it matches the real fabric |
| Move-command retries | `CMD_ATTEMPTS=3`, `CMD_TIMEOUT=1` s | How does the real fleet manager retry? |
| Robot count | Up to 150 (the test's cap; addresses run out at 155) | The large warehouse has 50,000; the lab can't run that many, and the VM is the practical limit |

### Example

From `~/frr/tests/topotests/bgp_evpn_capstone/` in frr-dev:

```bash
sudo -E MODE=mbb DAD=off MBB_OLD_TX=off REARP_COUNT=0 CTRLER_SUBNET=shared LEAVES=5 ROBOTS=20 GAP=12 MOVES=20 REPLAY_SLOWDOWN=1 python3 -m pytest -s test_evpn_capstone_ctrlr_mv_init.py
```

`scale_ladder.sh` uses these settings for all its steps (`CTRLER_SUBNET`
defaults to `shared`, `GAP` is 12), and varies only `ROBOTS` and `MOVES`:
10, 20, 32 and 100 robots with 20 moves each, and 10 robots with 60 moves.
