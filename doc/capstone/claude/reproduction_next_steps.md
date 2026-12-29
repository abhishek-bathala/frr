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
then **break-before-make**. Within each group they are in chronological
order, **newest at the top**; a new step goes at the top of its group. The
original plan (steps 1–10) is the oldest part of the common group. The
reference sections it was written with (target scale, the DAD decision) are
at the bottom of the file.

## Steps

### Make-before-break (newest first)

55\. **Explain the late instructions in the fleet runs (1, 3, 21 and 6 at
8, 40, 100 and 100 robots)** **[Done; all in the controller program,
none in the fabric]**. Asked for: how the late ones happened, and why the
100-robot repeat had 6 against 21.
- **End of run (1, 3, 2, 2):** HOLDs from the controller's last loop. Their
  ACKs waited while it sent END three times with 50 ms sleeps. This is a
  harness artifact.
- **Slow controller loops (19 and 4):** the single-threaded controller
  reads ACKs only between loops. Loops of 94–117 ms (three in `final_100`)
  against 79–98 ms (`final_100r`) decided the count against the 100 ms
  deadline. Same settings, zebra and harness: run-to-run noise.
- Details: findings, fleet section, "Where the late ones came from".
- **Open:**
  - read ACKs before the END sends, to remove the end-of-run artifact;
  - find what slows the controller's sends about every 31 s (needs
    finer-grained sampling than 0.5 s).

52\. **Sort the issues into "before the fix" and "came with the fix"**
**[Done; one issue is caused by the fix's code, two existed before and are
only exposed by it]**. Asked for: explain the issues before the zebra fix
and the new issues that came with it.
- **Before the fix (stock zebra):** the new leaf ignores the robot's ARP
  because its entry is zebra's `extern_learn NOARP` copy, so the IP isn't
  relearned and leaf5 loses the `/32`. Stock zebra has no action for
  remote neighbors when a MAC becomes local ("The action for remote
  neighbors is TBD", local `zebra/zebra_evpn_neigh.c:901` before the fix;
  upstream master b9b4e8d9bd, line 923).
- **Caused by the fix's code:** after a failed probe whose remote route was
  withdrawn meanwhile, a `FAILED proto zebra` kernel entry is left behind.
  Seen on leaf3 for 45.0.0.22 (`no_arp_reply`), still there in the next
  scenario's start snapshot 7 s later
  (`~/packet_captures/mbb/probe_failure_fix/control_leaf3_neigh.txt`).
- **Existed before, exposed by the fix:**
  - leaf5's two-leaf `/32` split: 11, 14 and 11 times in stock runs B, C
    and C2; 64 of 64 moves in D, D2 and D3;
  - on the saturated 100-robot run, 28 `/32` withdraws even though the new
    leaf had learned the IP 123–1,184 ms earlier: its MAC+IP route reached
    leaf5 after the old leaf's withdraw (cause not traced).
- **Not exercised:** the "probe fails, put the remote copy back" path. In
  every failure test the old leaf's withdraw arrived mid-probe.
- **Open:** whether to clean up the leftover `FAILED` entry in zebra; why
  the MAC+IP route was that late on the saturated machine.

51\. **Scale the fleet test to 40 and 100 robots, same leaves and
controller, with the zebra fix** **[Done; mobility works at 100 robots,
0 instructions lost on the final harness; the test needed fixing first]**.
Asked for: keep leaf1–leaf4 and the controller on leaf5, run 40 then 100
robots, and if mobility isn't normal, measure the missed instructions and
when and where they start.
- **Topology:** `FLEET_ROBOTS` adds robots `rbt009`… (45.0.0.(100+N),
  homes round-robin), each wired to all four robot leaves. Every robot
  still moves every 10 s: 4 moves/s at 40 robots and 10 at 100; 400 and
  1,000 instructions/s.
- **Added to the test:**
  - kernel receive timestamps, which split each round trip into network
    legs and time waiting for a program;
  - a per-second timeline of misses against moves in flight and machine
    load, with the first miss of each kind;
  - leaf5's `/32` state when each instruction was sent, with nexthop
    groups resolved;
  - per-hop packet trace (`FLEET_TRACE=on`, `dumpcap` on leaf5 and
    leaf1–leaf4);
  - machine load and drop counters;
  - an end-of-run state snapshot for the audit, plus a post-run neighbor
    monitor for aging.
- **Test problems found and fixed, in order:**
  - the controller's two Python threads competed for the interpreter lock:
    ACKs waited a median 146 ms in its socket at 40 robots. Now one thread;
  - the VM's desktop (VS Code, GNOME Shell) took CPU: the experiment now
    runs at higher priority (`FLEET_NICE`);
  - Python garbage-collector pauses: the collector is now off in the
    agents;
  - silent robots aged out before the run started: robots are now
    re-announced;
  - the analysis window of each robot's last move ran past the end of the
    run and counted post-run aging as withdrawals: it now ends there.
- **Status:** final harness (8 / 40 / 100 / 100 again): 0 / 0 / 0 / 0
  lost. Late: 1 / 3 / 21 / 6, all waiting in the controller program.
  All moves probed and relearned. `/32` never withdrawn. Audit clean.
  Runs in `~/packet_captures/mbb/fleet_scale/`; details in
  fleet_mobility_results.md Part 10.
- **Found along the way:**
  - during every move, leaf5 splits the robot's `/32` over the old and new
    leaf (bgpd compares the MAC-mobility sequence only in the EVPN table).
    On a saturated machine that window outlasted the 0.5 s overlap, and 48
    of 66 lost instructions fell in it;
  - on this VM's kernel one neighbor table serves every namespace, so
    robots silent for over about a minute lose their IP once it holds 128
    entries.
- **Open:**
  - where those 66 were dropped (that run had no trace);
  - where the fabric itself starts missing (above 100 robots or faster
    moves; not run);
  - whether to shorten the two-leaf window or size the overlap to it.

46\. **Start again from the original topology: every host is a robot, and
the controller drives the moves** **[Done; two runs saved, see
fleet_mobility_results.md]**. Decision: go back to the original fabric of `test_evpn_capstone.py`
and make all 8 VNI 1000 hosts (host11–host42) robots, instead of building
on the stress and move-outage tests (those aren't in this checkout, and
their runs aren't on this machine). The controller can't move: only leaf5
has VNI 2000. New test `test_evpn_capstone_fleet_mobility.py` plus
`fleet_agent.py`; `test_evpn_capstone.py` is imported, not changed.
- **Wiring:** each host keeps its original link to its home leaf and gets
  a link to each other robot leaf (32 access links). Every access port
  stays up and bridged. A `tc` "radio" on the host side of each link
  decides which access point the robot can hear.
- **Moves:** make-before-break only (radio on at the new link, IP and
  default route moved, one ping to the gateway, `FLEET_OVERLAP` 0.5 s on
  both links, radio off at the old link). Round-robin leaf1 → leaf2 →
  leaf3 → leaf4, staggered across `FLEET_MOVE_INTERVAL` (default 10 s per
  robot, 0.8 moves/s fabric-wide), `FLEET_MOVES` 8. `FLEET_OLD_TX=off`
  stops the robot transmitting on its old link once its IP has moved.
  DAD off by default (`FLEET_DAD`).
- **Instructions:** the controller sends each robot a HOLD every 0.1 s and
  a MOVE when its next move is due, but only while it knows the robot's
  position. It sends nothing before the robot's first POSITION report, and
  nothing between a MOVE and the POSITION report for that move. Robots
  move only on a MOVE, ACK every instruction, and repeat POSITION until
  the controller confirms it. A MOVE is resent every 0.1 s until ACKed.
  Missed = no ACK within 100 ms (`FLEET_DEADLINE`).
- **Measured:** per instruction (on time, late, no reply, lost, and the
  link it arrived on); per move (MOVE attempts, time to POSITION, time
  from POSITION to the first on-time instruction); fabric timeline per
  move from kernel monitors (new leaf MAC, old leaf update, flip-flop,
  zebra's `NOARP` copy on the new leaf, IP learned, leaf5 `/32`); `tc`
  counters per robot on leaf5 and on every robot leaf's L3VNI, L2VNI and
  access ports; final EVPN state.

Check run (4 moves at 6 s, not saved, so not evidence): 0 of 407 baseline
HOLDs missed. After moves, robots whose new leaf still held zebra's
`NOARP` copy were often unreachable for tens of seconds (host12: 32 s),
with the MOVE resent up to 419 times. The counters put the loss on the
leaf that leaf5's subnet route sent the traffic to: 615 instructions for
host12 arrived at leaf4 and none left it, while leaf4's entry for
45.0.0.12 went `FAILED` every ~3 s. No flip-flop was seen. A likely
reason (inference, not traced): the controller sends nothing while a robot
is in transit, so no traffic makes a leaf ARP for it during the overlap.
**Status:** second check run at the defaults (8 robots × 8 moves at 10 s,
0.5 s overlap, old-link tx on, DAD off). Results are only in the
container's `/tmp/topotests/` (overwritten by the next run), not in
`~/packet_captures/`, so not evidence yet:
- baseline: 0 of 803 HOLDs missed;
- the controller hit its time cap (136 s instead of ~105 s), because robots
  became unreachable and their next MOVE wasn't ACKed; only 3 of 8 robots
  finished all 8 moves (host11 finished 1);
- the new leaf's state when the robot arrived decided the outcome. With no
  zebra `NOARP` copy of the robot's IP, 12 of 12 moves had an on-time
  instruction 0.7–4.7 ms after POSITION, and leaf5's `/32` followed. With
  the copy, 14 of 38 moves were reached within 1 s (through the subnet
  route, with leaf5's `/32` withdrawn). 15 of 38 were unreachable for
  21.0–47.0 s, and 9 of 38 weren't reached again before the run ended;
- MOVEs: 33 of 55 first attempts ACKed on time; 6,623 resends to
  unreachable robots;
- the counters again put the loss on the leaf the subnet route chose. For
  example, all 1,318 datagrams to host11 arrived at leaf1, and 1,132 of
  them never left it;
- no flip-flop; at the end, leaf5 had no `/32` for host11 and host42.
Next, each to be agreed first: save a run to `~/packet_captures/mbb/`;
repeat for spread; `FLEET_OLD_TX=off`; a fix or workaround for the IP
relearn (step 18), measured with this test.
**Correction (re-analysis of the same run's raw logs):**
- "Reached" above counted only on-time instructions. Instructions held by
  a leaf while it resolved the robot arrive late (239 late in the run), so
  some robots counted as never reached did get through. The test now also
  records the first instruction delivered at all (`first_rx_*`).
- Re-counted by first delivery, the 38 moves with the copy split by the
  leaf leaf5's subnet route sends that robot's traffic to (fixed per
  robot: the multipath hash is L3, `fib_multipath_hash_policy` 0):
  - that leaf is the new leaf: 10 of 10 delivered within ms;
  - it is the old leaf: 4 of 4 delivered within ms, but only while the old
    leaf's own entry lasts (host11: `FAILED` at +9.1 s, then nothing got
    through for the remaining 115 s, 1,120 MOVE attempts);
  - it is another leaf: 0 of 24 within 1 s; 17 after 18.7–47.0 s, and
    7 not before the run ended (6 of those had under 20 s left).
  No-copy moves: 12 of 12 delivered within ms.
- The controller sends an overdue MOVE as soon as the POSITION arrives.
  After an outage this made 14 of 50 moves start only ~0.6 s after the
  robot's previous move, before the new leaf's advertisement could spread.
  8 of the 12 no-copy moves follow one of these. That's a test artefact.
  Proposed: a minimum stay at each leaf before the next MOVE.
- The start-of-run snapshot is now written into each monitor file.
**Status: done.** The run above is saved as
`~/packet_captures/mbb/fleet_8x8_no_minstay/` (run A). A minimum stay was
added (`FLEET_MIN_STAY`, default `FLEET_MOVE_INTERVAL`) and the defaults
rerun with `FLEET_STRAND=90`: `~/packet_captures/mbb/fleet_8x8_minstay_10s/`
(run B). 0 of 807 baseline HOLDs missed. No catch-up moves (shortest gap
10.6 s), and 7 of 8 robots finished all 8 moves. The run-A pattern held for
all 57 moves:
- no zebra copy on the new leaf: 11 of 11 delivered within ms;
- copy, and the robot's hashed leaf is the new leaf: 14 of 14 within ms;
- copy, hashed leaf is the old leaf: 15 of 15 within ms, until the old
  leaf's own entry failed (3 broke while the robot stayed; host11 never
  recovered);
- copy, another leaf: 17 of 17 delivered only after 18.8–43.9 s.
Write-up with the explanation and analogy:
[fleet_mobility_results.md](fleet_mobility_results.md). Open, each to be
agreed first: capture the ARP exchange to confirm the anycast-reply
explanation; monitor the robot's neighbor table to confirm the recovery
trigger; record each robot's hashed leaf directly; `FLEET_OLD_TX=off`;
measure a zebra fix for the IP relearn (step 18) with this test.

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

38\. **Collected the make-before-break parts of the branch review** **[Done (write-up); runs open]** into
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

35\. **Make-before-break, 10 moves, duplicate detection off** **[Analysed]**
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

34\. **Move-outage test: duplicate address detection and robot-count options.** **[Partly done; robot option not run]**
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

33\. **Decision: the move-outage test is the main tool for make-before-break;
the stress test is on hold.** **[In progress]** The outage test models make-before-break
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

32\. **Make-before-break MAC flip-flop.** **[Open]** In the first make-before-break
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

31\. **Make-before-break option in the move-outage test.** **[Built; first run done]** Added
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

17\. **Manual reproduction on the original topology** **[Open]**
(`--topology-only test_evpn_capstone_mobility.py`, move the robot by hand
make-before-break, check that the new leaf still shows `NOARP proto zebra`
after the robot ARPs), to show the failure without the stress test.
**Status: open.**

### Common (newest first)

56\. **Assess ways to cut controller instructions and per-leaf entries**
**[Done as analysis, nothing run; 4 experiments proposed]**. Asked for: the
factors affected, the impact on mobility and whether each idea is the best
one, for these ideas:
- several data planes;
- leaves keeping only local neighbor entries;
- more controllers or spines;
- grouping robots so only the current and adjacent leaves know them;
- anything else.

Write-up: [scaling_options.md](scaling_options.md).
- **Main findings:**
  - HOLDs are 99.2% of instructions at 8, 40 and 100 robots. The 100 ms
    rate is a test setting, not in the proposal.
  - Only per-leaf route-target import (adjacent leaves only) cuts per-leaf
    state by orders of magnitude, and FRR supports it
    (`bgpd/bgp_evpn_vty.c:7347`, `:7782`).
  - But a non-adjacent move would advertise the robot at sequence 0 and go
    stale (`zebra/zebra_evpn_mac.c:2285-2287`, `bgpd/bgp_route.c:1177`).
  - FRR has no RT Constraint (RFC 4684, Constrained Route Distribution:
    routes sent only to peers that import their route target), so leaves
    still receive everything unless the spines filter with route-maps.
  - Dropping remote neighbor entries isn't recommended: it breaks the fix's
    probe and the `/24` fallback, and doesn't reduce BGP or zebra work.
  - More spines add capacity, not scale.
  - More controllers are needed: the controller is the first bottleneck.
- **Proposed experiments, each to be agreed first:**
  - a HOLD-interval sweep (`FLEET_INSTRUCTION_INTERVAL`);
  - neighborhood route targets on leaf1–4, with one non-adjacent move;
  - a zebra short-memory probe for the break-before-make window;
  - the anycast gateway on a macvlan as in FRR's docs.

54\. **Extrapolate to the large warehouse (50,000 robots) with the fix**
**[Done as a projection, not a run; CPU runs out first, at a few thousand
robots in this VM]**. Asked for: what would happen at 50,000 robots with
the fix, which issues it would hit, and why they'd be issues in the
fabric. Target: the large warehouse in "Target scale" below (5,000
leaves, 2,500 moves/s).
- **Basis:**
  - per-move daemon CPU from `final_008`/`040`/`100`/`100r`, flat from
    8 to 100 robots: spine bgpd 4–6 ms, robot-leaf bgpd and zebra about
    3.5 ms each;
  - the break-before-make rates from `bbm_008_fix` and `bbm_040_fix`;
  - the ARP-flooding formulas;
  - a new kernel neighbor-table test (scripts in
    `~/packet_captures/extrapolation_50k/`).
- **Result:**
  1. bgpd runs out of CPU at about 3,300–5,000 robots (one core at
     170–250 moves/s). The target needs about 9–15 CPUs per daemon.
  2. Break-before-make at 2,500 moves/s: about 2,000 lost instructions/s
     and about 7 stranded robots/s (one event; 95% range 0.17–37/s).
     Make-before-break doesn't have the stranding window
     (`zebra/zebra_evpn_mac.c:2364-2370`).
  3. Each move's gateway ARP becomes 4,999 underlay copies plus 4,999
     replies.
  4. The fix's probe fails ("No buffer space available") when a leaf's
     neighbor table is full and the withdraw came first. This only
     happens with more local robots than the limit (1024 in this VM).
     zebra's `extern_learn` copies don't count toward the limit.
  5. The simulation can't reach 50,000: the `/24` caps it at 154 robots,
     and memory would be about 750 GB.

  Details: findings, "Extrapolation to 50,000 robots".
- **Open:**
  - measure where the per-move CPU stops being flat (more robots or a
    faster move interval, up to the `/24`'s 154 robots);
  - how spine cost grows with peer count;
  - whether topotest's `gc_thresh3` setting should be applied on the VM
    host;
  - ARP per move in make-before-break.
- **Update:** asked whether instruction volume would be the problem at
  50,000 robots.
  - Instructions grow linearly: 9.5 per robot per second, so about 475,000/s
    plus ACKs, about 0.7 Gbit/s each way through leaf5 and the controller
    (estimate).
  - At 100 robots the network legs stayed at p99 under 1 ms with 0 lost.
    The controller program strained first.
  - Kernel softirq time grew with the traffic: 0.8%, 2.8% and 6.4% of the
    VM.
  - Convergence tails grew while medians stayed flat.
  - Details in the findings' extrapolation section, items 5 and 6.

50\. **Validate the zebra fix: repeat runs, probe failures, and a wider
audit** **[Done; fix repeatable, one minor leftover found]**.
Added to the fleet test:
- per move: when every robot leaf pointed the MAC at the new leaf;
  kernel-learned `FAILED` entries for the robot; whether the fix's probe
  ran and how it ended;
- round-trip-time percentiles;
- a new `test_fleet_audit`: kernel neighbor entries and zebra's ARP cache
  on every robot leaf; leaf5's EVPN routes (exactly one MAC and one MAC+IP
  route per robot, from its current leaf, mobility sequence = moves made);
  FRR error codes in every router's zebra and bgpd logs.
New `test_evpn_capstone_probe_failure.py`, run with stock and with the fix
(`~/packet_captures/mbb/probe_failure_{stock,fix}/`):
- `ip_changed` (host12 → leaf2 as 45.0.0.112): both builds learn .112 and
  remove .12. With the fix, leaf2 probed .12 at +41 ms; no answer; the
  probe failed at +3.09 s. **.12 was never advertised by leaf2.**
- `no_arp_reply` (host22 → leaf3, `arp_ignore=8`): both builds end with
  the IP unadvertised. With the fix: probe +34 ms, failed +3.11 s, never
  advertised.
- `control` (host32 → leaf4, normal move): stock **lost the IP**; the fix's
  probe was answered in 0.6 ms, and leaf5's `/32` moved from leaf3 to
  leaf4 without being withdrawn.
- In both failure cases the old leaf's withdraw arrived mid-probe
  (~0.3 s), so the "probe fails, then reinstall the remote copy" path was
  not exercised.
- **Leftover:** after a failed probe the new leaf keeps a
  `FAILED proto zebra` kernel entry that zebra no longer tracks. It's
  never advertised and is harmless in these tests, but it is stale state
  the stock build doesn't leave.
- Both builds leave an inactive local zebra entry and a kernel entry on the
  old leaf for an IP the robot gave up (`ip_changed`). That's existing
  behaviour, not the fix.
Repeat fleet runs with the fix, D2 and D3
(`fleet_8x8_minstay_10s_probefix_D2/_D3`), same settings as D. All six
runs were re-analysed with the same code
(`comparison_stock_B_C_C2_vs_fix_D_D2_D3.json`):
- fix runs D, D2, D3: 0 instructions missed each; 64/64 moves; 0 resends;
  0 late; leaf5's `/32` never withdrawn; IP learned 15–78 ms after
  radio-on on every move (probe answered `REACHABLE` 192/192); 0
  kernel-learned `FAILED` entries; first instruction after POSITION
  delivered within 10 ms on every move;
- stock runs B, C, C2: 7,656–8,397 missed, 4,911–5,511 resends, 241–264
  `FAILED` entries, 17 moves each with the first instruction more than 1 s
  late or never;
- audit (D2, D3): 0 problems. The only FRR error codes are
  `failed to retrieve link settings` and ETHTOOL `Operation not supported`
  at zebra start-up, from interface speed queries
  (`zebra/if_netlink.c:279`). Stock zebra logs the same counts in the
  original bring-up test;
- differences between runs: stock run C was slow from its baseline (31% of
  baseline round trips over 5 ms, against 0.1–3.6% elsewhere), which
  explains its slower MAC learning (median 105 ms) and old-leaf update
  (238 ms). Fix run D had more round trips over 5 ms during moves (3.0%,
  max 29 ms) than D2/D3 (0.2–0.3%), spread over every robot and leaf, with
  a clean baseline: machine load, not the fabric; D2/D3 didn't repeat it.
  The old leaf's fastest update is 131 ms with the fix against 87 ms in
  stock (median 136–139 ms in all runs). In stock the fast ones are moves
  where the new leaf sent only a MAC route; the likely reason is that with
  the fix it also sends MAC+IP. Not traced.
Possible next steps, each to be agreed first: clean up the leftover
`FAILED` entry; break-before-make moves with the fix; more robots; DAD on.

49\. **Fix the IP relearn in zebra: probe a remote neighbor when its MAC
becomes local** **[Works; repeated in 3 runs and probe-failure tests
(step 50); uncommitted]**.
This is step 18's improvement path (RFC 9721 §6.8, Mobility Convergence:
optional ARP probe from the new leaf to relearn a moved host's IP), chosen
after step 47. Change, 85 lines in `zebra/` (uncommitted):
- in the "TBD" branch of
  `zebra_evpn_process_neigh_on_local_mac_change()`, a remote neighbor on
  a MAC that has just become local gets its kernel entry replaced, same
  MAC, with an unconfirmed `PROBE` entry without `extern_learn` (new
  `dplane_neigh_probe()`), and is flagged `ZEBRA_NEIGH_PROBING`. The kernel
  then probes the host;
- `zebra_vxlan_handle_kernel_neigh_update()` ignores the kernel's report
  of that `PROBE` entry, so nothing is advertised before the host answers.
  On `REACHABLE`/`STALE`/`DELAY` the existing remote-to-local path
  (`zebra_evpn_local_neigh_update()`) advertises MAC+IP;
- if the probe fails, the existing delete path re-installs the remote
  entry (stock behaviour);
- if the old leaf's withdraw arrives mid-probe, zebra drops its remote
  state but leaves the probe entry, so the kernel can still learn the host
  (the "deleting a just-learnt local neighbor" risk in the code's comment).
Checked by hand in two namespaces first: replacing an
`extern_learn NOARP proto zebra` entry with `nud probe` made the kernel
send a unicast ARP to the known MAC within 5 ms, and the answer made it
`REACHABLE` without `extern_learn`.
**Status:** the first install crashed zebra at startup on every router
(`SIGSEGV` in `zprivs_preinit()`, run D aborted, nothing measured). Cause:
the installed FRR was built with different configure options
(`--enable-dev-build --enable-gcov --enable-grpc ...`) from this repo's
build directory, so the new zebra didn't match the installed `libfrr`.
Stock zebra restored. Rebuilding in a separate copy
(`/home/frr/frr-fixbuild` in `frr-dev`) with the installed options.
**Status:** rebuilt there with the installed FRR's configure options and
installed (zebra only). The original bring-up test passed (8/8, no core).
Run D, same settings as runs B/C2 plus ARP capture
(`~/packet_captures/mbb/fleet_8x8_minstay_10s_probefix/`, patch included):
- 0 of 7,576 instructions missed (stock runs B, C, C2: 7,682, 8,397 and
  7,656 missed after moves started); all 64 moves done; 0 MOVE resends;
  the controller finished in 99 s instead of hitting its time limit;
- every move started with zebra's `NOARP` copy on the new leaf, yet the
  new leaf learned the IP 17–78 ms after radio-on; leaf5's `/32` was never
  withdrawn and pointed at the new leaf 286–365 ms after radio-on;
- every robot reached 0–6 ms after its POSITION; host11, stuck in runs A
  and B, finished all 8 moves;
- final state consistent: all robots local on their final leaf, sequence
  8 everywhere, leaf5's `/32` right for all 8, no duplicates, no flip-flop;
- packet trace, host12 move 1: arrival ARP at +18.7 ms, leaf2's entry
  `PROBE proto zebra` at +21.0 ms, leaf2's unicast probe and the robot's
  reply at ~+22 ms, entry `REACHABLE` at +21.8 ms (the two recorders'
  clocks differ by under 1 ms).
One run. Stock zebra stays backed up in `frr-dev` at
`/root/frr-stock-backup/zebra`.
**Status:** regression checks with the patched zebra, all passed, no core
dumps: `test_evpn_capstone.py` (8 passed),
`test_evpn_capstone_mobility.py` (1 passed), and FRR's own
`bgp_evpn_vxlan_topo1` (17 passed, 2 skipped), `bgp_evpn_mh` (10 passed),
`bgp_evpn_vxlan_svd_topo1` (12 passed, 1 skipped) and
`bgp_evpn_vxlan_macvrf_soo_topo1` (10 passed, 1 skipped). The skips are
environmental (memory-leak reporting off; a `brief` show option not built
into this bgpd). Afterwards the stock zebra was put back as the installed
default; the patched one is kept at `/root/frr-probefix/zebra` in
`frr-dev`. Not yet done: repeat runs with the fix; a probe-failure case
(host gone or changed IP) to check the fallback; break-before-make.

48\. **Experiment 1: capture ARP during stranded moves** **[Done; both
explanations confirmed]** New `fleet_arp_capture.py` (raw socket, every
ARP frame on every interface of a namespace, both directions) and
`FLEET_ARP_CAPTURE=on` in the fleet test. Stock FRR, run C2
(`~/packet_captures/mbb/fleet_8x8_minstay_10s_arpcap/`). The first try (run
C) lost its capture after 19 s because the output went to a pipe the test
only read at the end; the monitors now write straight to files, and run C
is kept as a repeat without its ARP files
(`fleet_8x8_minstay_10s_rep2/`). host12 move 1 (leaf1 → leaf2, hashed leaf
leaf4, stranded 28.2 s):
- leaf4 asked "who has 45.0.0.12?" 28 times, from 45.0.0.1 and the
  anycast MAC, flooded to every leaf;
- host12 answered 31 times, always out its link to leaf2, addressed to
  the anycast MAC; all 31 ended at leaf2's own `br1000`, none went into
  the fabric, and leaf4 never received one. **The dropped anycast reply
  is confirmed.**
- recovery at +28.79 s: host12 sent a unicast ARP request to its gateway
  (its own cache re-check), leaf2 answered it, and leaf2's entry for the
  robot appeared as `STALE` in the same millisecond. **The recovery
  trigger is confirmed.**

47\. **Classify the fleet test's problems: test, FRR, topology or EVPN?**
**[Done (analysis); experiments proposed]** Checked against this checkout,
upstream FRR master (`dc3accf1ae`, 2026-12-03), FRR's docs and FRR's issue
tracker:
- **New leaf doesn't relearn the IP (zebra's `NOARP` copy blocks the
  robot's ARP): FRR gap, known upstream.** The "remote neighbors is TBD"
  comment is at `zebra/zebra_evpn_neigh.c:901` here and `:923` upstream.
  Upstream issue #14156 ("EVPN VM Mobility - question to replace NOARP
  neighbor", open since 2023, reopened 2025) is the same mechanism. An FRR
  contributor there says `NOARP` entries can't be updated by ARP and lists
  the zebra changes a fix would need. Base EVPN mobility (RFC 7432 §15, MAC
  Mobility: sequence numbers decide where a MAC is) covers only the MAC.
  The IP case is RFC 9721 §6.8 (Mobility Convergence: optional ARP probe
  to relearn a moved host's IP), which FRR doesn't do for remote entries.
- **Only the robot's own leaf can resolve it: topology plus a known
  upstream issue.** Our leaves put the anycast IP and MAC directly on
  br1000 (`test_evpn_capstone.py:291-294`), with no per-leaf address.
  FRR's docs put the anycast gateway on a macvlan device with a local FDB
  entry, and let the SVI keep its own MAC (`doc/user/evpn.rst:1043-1083`).
  Upstream issue #22078 (open) reports the same drop with the docs'
  setup: a remote VTEP's ARP reaches the host, and the reply to the
  anycast MAC is dropped by the host's own VTEP. The reporter's setup
  worked with open PR #22030 plus `arp_accept=1` on the anycast interface
  (per the thread; not tested here). Our leaves have
  `br1000.arp_accept = 0` (ip_relearning_root_cause.md).
- **Fallback to the `/24` and the hashed leaf: normal routing** for this
  topology (every robot leaf advertises the subnet). It only matters
  because of the two problems above.
- **Robot silent after its position is confirmed (host11 never
  recovered): partly the test.** The test robot only sends when spoken
  to. A robot sending its own traffic would likely recover after 20–50 s
  (`arp(7)` timers), which is still far over 100 ms.
- **Test-only, already fixed or not a network problem:** catch-up moves
  (fixed by `FLEET_MIN_STAY`), the "reached = on time only" metric (fixed),
  the hashed leaf inferred from counters (measurement only).
Proposed experiments, each to be agreed first: capture ARP on the robot's
leaf and the asking leaf during a stranded move (confirm the drop); a
topology variant following FRR's anycast-gateway docs, with and without
`arp_accept=1`; a robot-side neighbor monitor (confirm the recovery
trigger); then a zebra fix (step 18) and/or PR #22030.

45\. **Measure ARP flooding at 10 robot leaves and 50 robots** **[Done; one
run. Per-request flooding grows with the fabric: 9 copies, 49 host
deliveries, 10 gateway replies, exactly leaves − 1, robots − 1 and leaves]**.
Asks whether step 44's flooding gets worse or stays the same at a larger
size. New test `test_evpn_capstone_arp_flooding_scaled.py`. It has 2 spines
and 10 robot leaves × 5 robots (robot01–robot50), plus leaf11 for the
controller (VNI 2000). Sizes are set with `ARP_SCALE_ROBOT_LEAVES` and
`ARP_SCALE_ROBOTS_PER_LEAF`.
- The original dataplane setup is reused.
- Each router's `frr.conf` is generated from the original leaf1, leaf5 and
  spine1 files, changing only the per-router values.
- The test first regenerates leaf2–4, leaf5 and spine2 and asserts they are
  identical to the repo files.

Supporting changes:
- The counters and scenarios moved to `arp_flood_meter.py`, shared by both
  ARP tests.
- `arp_flood_tool.py` now uses raw sockets instead of scapy. It builds the
  same frames byte for byte, but costs 0.09 s and 11 MB per process instead
  of about 4.8 s and 69 MB, so 50 senders can run at once.
- Rates are now also measured over the sending time (`*_per_traffic_s`), not
  only over the whole window.

The 4-leaf test was rerun after the refactor (15/15 passed,
`~/packet_captures/arp_flooding/rerun_shared_meter/`). Every flooding
number matched step 44's run exactly; idle was 0 ARPs this time instead of
1.

**Status: done (one run).** `~/packet_captures/arp_flooding/scaled_10x5/`,
16/16 passed:
- the flood list holds 9 remote VTEPs on every robot leaf;
- in every scenario each request got 9.0 copies and 49.0 host deliveries;
  each gateway request got 10.0 replies;
- 0 frames reached leaf11;
- rate run, with each robot sending ~10 requests/s as in step 44:
  - the busiest robot received 472 requests/s, up from 70;
  - the robot leaves received 4,567 frames/s from the fabric, up from 309;
  - the robots received 23,618 requests/s in total, up from 561;
  - the underlay estimate rose from 278 kB to 4.27 MB.
- Not explained: robots answered only 39% (host to host) and 51% (rate) of
  the requests for their own IP. The leaf counters show every request was
  delivered to the robot ports, and at 4 leaves every request was answered.
  The host's `/proc/net/softnet_stat` shows 0 backlog drops on all CPUs, so
  it isn't the per-CPU backlog. Cause not found.

Possible next runs, each to be agreed first:
- a rerun with robot-side diagnostics (interface drop counters and ARP
  statistics in a robot) to find where the replies are lost;
- a third size, to check the formulas beyond two points;
- the `neigh_suppress on` comparison from step 44.

44\. **Measure ARP flooding in the original fabric** **[Done; first run.
Every flooded request: 3 copies, 7 host deliveries; gateway ARPs get 4
replies]**. New test `test_evpn_capstone_arp_flooding.py` (plus sender
`arp_flood_tool.py`). It imports the original fabric and bring-up checks
from `test_evpn_capstone.py`, leaves the fabric unchanged (`neigh_suppress`
off), and counts ARP with `tc` on each leaf's VXLAN device and host ports
across seven scenarios: idle, host to host, gateway, gratuitous, unknown
target, kernel retries for an unknown target, and an 80 requests/s rate
run. Comes from issue 5 in
[warehouse_scale_and_physical_issues.md](warehouse_scale_and_physical_issues.md).
**Status: done (one run).** `~/packet_captures/arp_flooding/baseline/`:
- every request entering the fabric arrived at all 3 remote leaves (the
  head-end replication flood list) and was delivered to all 7 other robot
  ports, in every scenario, including the 784-request rate run;
- each gateway request got 4 replies, 1 from the local leaf and 3 over
  the fabric from the remote leaves' anycast SVIs;
- one failed kernel resolution flooded 3 requests (`mcast_solicit` 3);
- 0 frames reached leaf5 (VNI 2000); background over 10 s idle was 1
  ARP, local to leaf5;
- the VXLAN bridge ports have `learning on`, though FRR's docs say it
  should be off (`doc/user/evpn.rst:571-574`).
Possible next runs, each to be agreed first: repeat the run; add a
`neigh_suppress on` mode to measure ARP/ND suppression (the kernel's
answer-locally function) against this baseline; more robots per leaf to
check that host deliveries grow with robots in the VNI.
**Update:** "repeat the run" is done: the rerun after the code moved to
`arp_flood_meter.py` matched every flooding number. "More robots" is done
in step 45: deliveries grew to robots − 1 (49), and copies to leaves − 1
(9). The `neigh_suppress on` comparison is still open.
Correction: the learning citation above should read
`doc/user/evpn.rst:572-575`.

37\. **Reviewed five other teams' branches** **[Done (review); follow-ups open]** (guna, lostone, vansh, yifan,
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

20\. **Visualizer and route sampler off.** **[Open]** All valid runs had both on. Repeat
the main settings with both off to rule out the sampler, which queries
bgpd on the thread that processes withdraws. **Status: open.**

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

16\. **Compare the controller on its own subnet against the robots' subnet** **[Done]**
(`CTRLER_SUBNET`).
**Status: done** (`stress_separate`, `stress_shared`). The IP is missed
either way, but only routed traffic loses packets.

15\. **Concurrent moves** **[Proposed, not built]** (`MOVE_BURST`: groups of robots moving at the same
instant), with a BGP capture to count routes per UPDATE, to see whether
batching changes UPDATEs per move. **Status: proposed, not built.**

14\. **Control-plane load metric:** **[Proposed, not built]** sample `bgpd`/`zebra` CPU and memory during
runs, for the proposal's "control-plane load" metric. **Status: proposed,
not built.**

13\. **Packet-capture option** **[Proposed, not built]** (`CAPTURE=1`: BGP on the spine links, VXLAN,
ARP on robot ports), needed for steps 12 and 15. **Status: proposed, not
built.**

12\. **Confirm the anycast explanation for lost traffic** with a packet capture
on a non-local leaf during a failed move, and **confirm the wasted
UPDATEs** **[Open]** (leaves echoing robot routes back to the other spine) with
`debug bgp updates` on leaf5. **Status: open.**

11\. **Investigate the IP-learning failure.** **[Done]**
**Status: done.** The stress test showed moves where the fabric learns the
robot's MAC but not its IP. Root cause confirmed in FRR and Linux source:
zebra's remote `NOARP` ARP entries, the kernel ignoring ARP for them, and
zebra's "TBD" for remote entries when a MAC becomes local. See
[ip_mobility_problem.md](ip_mobility_problem.md).

#### Original plan (oldest)

The first version of the plan, steps 1–10, kept in its original order.

1. **Write a measurable problem statement.** **[Open]** Turn the proposal into something
   testable, for example: "At the proposal's small-warehouse load (100 robots,
   several moves per robot per minute, on the lab's 4 access points), and when
   extrapolated to the large-warehouse scale, EVPN MAC mobility produces
   rising BGP update load, longer convergence and reachability gaps, and stale
   or inconsistent location state." Confirm this
   framing with whoever assigned the task, since it defines what done means.

   **Status: open.** Not yet confirmed with whoever assigned the task.
   The runs so far found a more specific problem than this framing expected:
   the new leaf failing to learn a moved robot's IP (see step 11).

2. **Make sure the current single-move test passes.** **[Open]** Get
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

3. **Build a stress test.** **[Done]** Write one parameterised test,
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

4. **Get a slow baseline.** **[Open]** One robot, one move every 60 s, about 20 moves.
   Everything should look healthy here, and every later run is compared
   against it.

   ```bash
   cd ~/frr/tests/topotests && sudo -E MV_COUNT=20 MV_INT=60 python3 -m pytest -s bgp_evpn_capstone/test_evpn_capstone_mobility_stress.py
   ```

   **Status: open.** Earlier single-robot runs were disregarded
   (parameters not saved); no valid baseline run yet.

5. **Increase move rate.** **[Open]** Run one robot at 30, 20, 15, 10 and 5 s intervals.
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

6. **Scale up to the small warehouse.** **[Open]** Keep the 4 robot leaves and the 20 s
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

7. **Check sequence-number consistency.** **[Partly done]** After each move, snapshot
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

8. **Repeat runs and plot.** **[Open]** Do 3–5 runs per setting and report median and
   spread. Plot each metric against move rate and robot count, and mark where
   things break: convergence longer than the gap between moves, update rate
   or CPU saturating, sequence inconsistencies appearing.

   **Status: open.** One run per setting so far.

9. **Extrapolate to the large warehouse.** **[Open]** Fit how each metric grew with
   robot count across stages A–C and project to 50,000 robots at
   3 moves/min. Estimate the effect of 5,000 leaves separately from the
   per-leaf numbers, since the leaf count is fixed in the lab. State the
   projected per-leaf update rate, route-table size and control-plane CPU,
   and whether they exceed what a leaf handled in the lab. Say clearly that
   this is a projection, not a measurement.

   **Status: open.** Needs step 6 first.

10. **Write it up** **[In progress]** under `doc/capstone/claude/`:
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

Steps 3–5 are the minimum convincing reproduction. Steps 6–9 tie it to the
proposal's warehouse sizes.

### Break-before-make (newest first)

53\. **Break-before-make in the fleet test, 8 then 40 robots** **[Done;
stock zebra strands every robot, the fix leaves about one lost instruction
per move and one stranded robot at 40; runs open]**. Asked for: the fleet
test's measurements (instructions delivered and missed, packet trace) with
break-before-make moves, 8 robots first, then 40.
- **Built:** `FLEET_MOVE_MODE=bbm` and `FLEET_BBM_GAP` (default 0.05 s) in
  `test_evpn_capstone_fleet_mobility.py`. In `fleet_agent.py`, a bbm move
  (radio off at the old leaf, DISASSOC, gap, radio on at the new one,
  POSITION) and an `ap` program on each robot leaf that deletes the robot's
  neighbor entry and bridge MAC on DISASSOC, as the warehouse test's bbm
  mode does. Per move it adds the gap, when the old leaf dropped the robot,
  the race margin and leaf5's withdraw time from the break. mbb runs are
  unchanged.
- **Runs** (`~/packet_captures/bbm/fleet_scale/`, gap 60 ms median, trace
  on, DAD off): `bbm_008_stock`, `bbm_008_fix`, `bbm_040_stock`,
  `bbm_040_fix`.
- **Result:** the robot beat the old leaf's ~120 ms withdraw on all 448
  moves.
  - Stock: 13 of 64 and 57 of 320 moves done; 87.5% and 88.0% of
    instructions lost; no robot finished.
  - Fix: 64 of 64 moves done at 8 robots, 54 of 7,568 lost. At 40 robots,
    314 of 320 done and 1,882 lost, 1,633 of them to host32, stranded on
    one move where the withdraw beat the probe.
  - With the fix, leaf5 still lost the `/32` for ~75 ms on almost every
    move, and the old leaf sent the first HOLD to a leftover VXLAN entry.
  - Make-before-break with the fix lost none
    ([findings](mobility_reproduction_findings.md#break-before-make-fleet-8-and-40-robots)).
- **Open:**
  - a gap sweep (e.g. 0.15, 0.3 s) to find where the robot stops winning
    the race in the fleet;
  - why the old leaf's VXLAN entry for the robot's MAC survives the move
    onto that leaf;
  - the fix's window when the withdraw reaches zebra before the local MAC;
  - repeat runs.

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

23\. **Delay control at 0.3 s** **[Done]** (`stress_delay_0.3s`). **Status: done.** 0 of
48 moves missed the IP; the remote entry was gone 251–421 ms before the robot
attached. Outage per move ~0.46 s (median longest silence), against ~0.71 s
at 0.5 s.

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
