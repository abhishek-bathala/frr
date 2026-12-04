# Fleet Mobility Test: What Happens When the Controller Drives Every Move

This explains
[test_evpn_capstone_fleet_mobility.py](../../../tests/topotests/bgp_evpn_capstone/test_evpn_capstone_fleet_mobility.py)
and what its runs showed. In it, all 8 hosts of the original Capstone fabric
are robots. They move between leaf1–leaf4 only when the controller tells them
to, make-before-break, and the controller only sends to robots whose position
it knows. The test measures whether each instruction reaches its robot.

Runs:

| Run | Saved in | Min stay | Notes |
|---|---|---|---|
| A | `~/packet_captures/mbb/fleet_8x8_no_minstay/` | none | The run analysed in Parts 3–5. Its monitor files lack the start-of-run snapshot (fixed later) |
| B | `~/packet_captures/mbb/fleet_8x8_minstay_10s/` | 10 s | See Part 6 |
| C | `~/packet_captures/mbb/fleet_8x8_minstay_10s_rep2/` | 10 s | Repeat of B; its ARP capture was cut short and isn't kept |
| C2 | `~/packet_captures/mbb/fleet_8x8_minstay_10s_arpcap/` | 10 s | Repeat of B with ARP capture; see Part 7 |
| D | `~/packet_captures/mbb/fleet_8x8_minstay_10s_probefix/` | 10 s | As C2, with the zebra fix; see Part 8 |
| D2, D3 | `~/packet_captures/mbb/fleet_8x8_minstay_10s_probefix_D2/`, `_D3/` | 10 s | Repeats of D, with the end-of-run audit; see Part 9 |

Both are single runs. Line numbers refer to the checkout at the time of
writing and may drift.

## Part 1: The test

**Fabric.** The original one from
[test_evpn_capstone.py](../../../tests/topotests/bgp_evpn_capstone/test_evpn_capstone.py),
imported, not copied. Changes on top of it:

- **Wiring.** Each of host11–host42 keeps its original link to its home
  leaf and gets one link to each other robot leaf: 32 access links. Every
  access port stays up and bridged, like an access point that stays up when
  a robot drives away.
- **Radio.** A `tc` drop filter on the robot's side of each link decides
  which access point the robot can hear. At the start only the home link's
  radio is on.
- **The controller** (20.0.0.51 behind leaf5) can't move: only leaf5 has
  VNI 2000. It reaches the robots by routing over the L3VNI (VRF500).
- **Duplicate address detection is off** (`no dup-addr-detection`, added to
  a copy of each leaf's `frr.conf`), as in the earlier reproduction runs.

**A move** (make-before-break): radio on at the new link; the robot's IP and
default route move there; one ping to the gateway; 0.5 s on both links;
radio off at the old link; then the robot reports its position.

**Schedule.** 8 moves per robot, round-robin leaf1 → leaf2 → leaf3 → leaf4,
one every 10 s per robot, with the robots staggered so the fabric sees
0.8 moves/s. Run B also makes a robot stay at least 10 s after its position
report before its next move.

## Part 2: The messages

Every message is one UDP datagram carrying compact JSON
([fleet_agent.py](../../../tests/topotests/bgp_evpn_capstone/fleet_agent.py)).
Instructions go from 20.0.0.51 port 7001 to the robot's port 7000.

| Message | Direction | Meaning | Example |
|---|---|---|---|
| HOLD | controller → robot, every 100 ms | "Stay where you are." | `{"type":"HOLD","robot":"host11","seq":42,"known_moves":2,"at":"leaf3","t_sent":…}` |
| MOVE | controller → robot, when due; resent every 100 ms until ACKed | "Go to leaf4." | `{"type":"MOVE","robot":"host11","seq":43,"known_moves":2,"move_no":3,"from":"leaf3","to":"leaf4","attempt":1,"t_sent":…}` |
| END | controller → robot | "The run is over." | `{"type":"END","robot":"host11","seq":…,"t_sent":…}` |
| ACK | robot → controller | "I got instruction 43." | `{"type":"ACK","robot":"host11","seq":43,"at":"leaf3","t_rx":…}` |
| POSITION | robot → controller | "I finished move 3; I'm at leaf4." | `{"type":"POSITION","robot":"host11","move_no":3,"at":"leaf4","t_sent":…}` |

Rules:

- The controller sends nothing to a robot until the robot reports its
  position, and nothing between a MOVE and the POSITION for that move.
- A robot moves only when a MOVE arrives.
- The robot repeats POSITION every 100 ms until an instruction shows the
  controller has it (`known_moves`).
- An instruction is **missed** if no ACK comes back within 100 ms. Each one is
  classed as on time, late, no reply, or lost (the robot never got it).

## Part 3: Background needed for the results

### How leaf5 finds a robot: the `/32` and the `/24`

The controller is on another subnet, so leaf5 routes every instruction
using its VRF500 table. That table has two kinds of route to a robot:

| Route | Where it comes from | Example from run A |
|---|---|---|
| `/32` per robot | The MAC+IP route of the leaf that has the robot's IP in its own neighbor table. Next hop: that leaf's VTEP | `45.0.0.32 nhid 58 via 10.0.0.3` (leaf3) |
| `45.0.0.0/24` | Every robot leaf advertises its subnet (`redistribute connected` and `advertise ipv4 unicast` in each leaf's `frr.conf`, lines 40 and 47). Four next hops, one per robot leaf | `45.0.0.0/24 nhid 45`, next hops via 10.0.0.1, .2, .3 and .4 (run B's start-of-run snapshot) |

- The most specific route wins, so while a `/32` exists, instructions go to
  that leaf.
- "leaf5's route points at the new leaf" means the `/32` exists with the
  new leaf's VTEP as next hop. The new leaf can only create it once it has
  the robot's IP in its own neighbor table.
- With no `/32`, leaf5 uses the `/24` and picks one of the four leaves with
  a hash of source and destination IP (`fib_multipath_hash_policy` 0, the
  kernel default; nothing in topotest or this test changes it). Every
  instruction to a given robot has the same source and destination, so it
  always lands on the same leaf, the robot's **hashed leaf**. The counters
  show this: all 1,318 instructions to host11 arrived at leaf1, and 1,179 of
  host12's at leaf4.
- How the hashed leaf was identified: the leaf where most of the robot's
  instructions arrived (vni500 ingress counter). The test doesn't record it
  directly. Every robot had the same hashed leaf in both runs: host11 leaf1,
  host12 leaf4, host21 leaf1, host22 leaf2, host31 leaf2, host32 leaf4,
  host41 leaf2, host42 leaf1. One exception to the method: in run B host41's
  arrivals were split (leaf4 1,099, leaf2 808) because it spent long stays
  at leaf4 with a `/32` pointing there. Its hashed leaf is leaf2, as in run
  A (963 arrivals), and with leaf2 all its moves fit the pattern.

### What a leaf needs to deliver an instruction

The leaf that receives the instruction needs a neighbor entry "45.0.0.x is
MAC y". With one, its bridge sends the packet to the robot: out its own
access port, or over VXLAN to the robot's leaf. Without one, it asks "who
has 45.0.0.x?" (ARP) and holds the packet until it hears back.

### Three facts behind every result

- **Fact A: the `/32` disappears after many moves.** If the new leaf still
  holds zebra's copy of the robot's IP (an `extern_learn NOARP` entry
  installed from another leaf's route), the kernel ignores the robot's
  arrival ARP, so the new leaf learns the MAC but not the IP. When the old
  leaf sees the new leaf's higher sequence number, it withdraws its MAC+IP
  route. Every leaf deletes zebra's copy, nobody advertises the IP, and
  leaf5 drops the `/32`. This is the root cause in
  [ip_relearning_root_cause.md](ip_relearning_root_cause.md).
- **Fact B: only the robot's own leaf can successfully ask for it.** A leaf
  asks from the anycast gateway address, which every leaf owns (same IP and
  MAC). The robot's reply is addressed to that MAC, so it goes into the leaf
  the robot is attached to. That leaf takes the reply as its own. If it
  didn't ask, it ignores it, and the leaf that asked never hears back. Every
  log line fits this: askers that weren't the robot's leaf always ended
  `FAILED`, and the robot's own leaf always got `REACHABLE`. Confirmed by
  packet capture in run C2 (Part 7).
- **Fact C: a robot only introduces itself to its leaf when it has a reason
  to:** on arrival (its gateway ping), and when its own entry for the
  gateway expires while it is sending something. Per `arp(7)`, an entry is
  valid for a random 15–45 s (`base_reachable_time` 30 s), and the re-check
  starts 5 s after it is next used (`delay_first_probe_time` 5, read in a
  fresh namespace in `frr-dev`). That re-check is an ARP request to its own
  leaf, which then writes the robot down.

### The analogy

| Network | Analogy |
|---|---|
| leaf1–leaf4 | Four loading docks, each with a clerk |
| Controller and leaf5 | A dispatcher whose notes go through the office mailroom |
| leaf5's `/32` | An exact entry in the mailroom's book: "Robot 12 → Dock 1" |
| leaf5's `/24` and the hash | One general entry: "anyone named 45.0.0.x → one of Docks 1–4", picked by a fixed rule from the name |
| A leaf's own neighbor entry | The clerk's own note, written after meeting the robot |
| zebra's `NOARP` copy | A stamped note from head office ("Robot 12 is at Dock 1"). The clerk may not overwrite it, even while the robot stands there introducing itself |
| MAC+IP route | A dock phoning the mailroom: "Robot 12 is at my dock". Only done with an own note |
| Anycast gateway | Every clerk has the same title. A robot answers "to the dock clerk", and the clerk at its own dock hears it |

## Part 4: Results of run A

50 moves completed before the controller hit its time limit (136 s instead of
about 105 s). Instructions while nothing moved: 0 of 803 missed.

The outcome of a move depended on two things: whether the new leaf still held
zebra's copy when the robot arrived, and which leaf is the robot's hashed
leaf. "Delivered" means the robot received the first instruction sent after
its POSITION report, on time or late.

| # | New leaf had zebra's copy? | Hashed leaf | Moves | First instruction after POSITION delivered |
|---|---|---|---|---|
| 1 | no | – | 12 | 12 within a few ms |
| 2 | yes | the new leaf | 10 | 10 within a few ms |
| 3 | yes | the old leaf | 4 | 4 within a few ms, but only for a few seconds (host11) |
| 4 | yes | another leaf | 24 | none within 1 s; 17 after 18.7–47.0 s; 7 not before the run ended (6 of those had under 20 s left) |

Other figures:

- 239 instructions arrived late: a leaf held them while it resolved the robot.
- 6,623 MOVE resends, nearly all to robots that couldn't be reached.
- No MAC flip-flop: the old leaf never took a robot's MAC back.
- At the end, leaf5 had no `/32` for host11 or host42.

### Outcome 1: no copy

The robot's arrival ping is learned at once, the new leaf advertises MAC+IP,
and leaf5's `/32` points at it 0.2–1.0 s after the radio came on, where
measured (some robots moved on before it did). In the
analogy, the robot says "I'm Robot 22" at Dock 3, and the clerk writes it
down and phones the mailroom.

### Outcome 2: copy, and the hashed leaf is the new leaf

host32, leaf3 → leaf4, hashed leaf leaf4:

| ms after MOVE | What happened | Why |
|---|---|---|
| +67 | Radio on at leaf4 | |
| +187 | Gateway ping; leaf4 learns the MAC, not the IP | zebra's copy (Fact A) |
| +423 | leaf4 deletes the copy | leaf3 withdrew its MAC+IP route |
| +470 | leaf5 deletes the `/32` | nobody advertises the IP |
| +800 | POSITION reaches the controller | nothing was sent during the move |
| +802.1 | First HOLD, sent to leaf4 | no `/32`; hashed leaf |
| +802.5 | leaf4 asks, the reply comes back to leaf4, entry `REACHABLE`; HOLD ACKed in 0.8 ms | the asker is the robot's own leaf (Fact B) |
| +977 | leaf5: `/32` via leaf4 | leaf4 now advertises MAC+IP |

Analogy: the robot's introduction was ignored because of the stamped note.
Head office then erased it. The first note for the robot went to Dock 4 by
the rule. Dock 4 called out, and the robot's answer "to the dock clerk"
reached Dock 4's own clerk.

### Outcome 3: copy, and the hashed leaf is the old leaf

host11, leaf1 → leaf2, hashed leaf leaf1:

| s after MOVE | What happened | Why |
|---|---|---|
| +0.4 | leaf2 deletes its copy; leaf1 keeps its own entry, now `STALE` | leaf1 learned it while the robot was there, and a `STALE` entry is still usable |
| +0.73 | POSITION reaches the controller; HOLDs land on leaf1 | hashed leaf |
| 0.7–9 | Delivered: leaf1 → VXLAN → leaf2 → robot | counters: 84 bridged out of leaf1, 84 into leaf2, 84 to the robot's link at leaf2, 84 received |
| +6.0 | leaf1's entry goes to `PROBE` | Linux re-checks a `STALE` entry 5 s after it is used |
| +9.0 | Last instruction the robot received | |
| +9.1 | leaf1's entry `FAILED`, then again every ~3 s | its check's reply went into leaf2 (Fact B) |
| 9–125 | Nothing delivered; MOVE 2 sent 1,120 times, never ACKed | 1,132 instructions arrived at leaf1 and went nowhere |

Why it never recovered: the robot's POSITION was confirmed at +0.7 s, so the
robot stopped repeating it. After +9 s it received nothing, so it sent no
ACKs. A silent robot never re-checks its gateway (Fact C), so leaf2 never
learned it. The robot whose first instructions got through ended up stuck
longest.

Analogy: Dock 1 kept forwarding mail from its own old note. After a few
seconds it phoned to double-check, the answer reached Dock 2's clerk, and
Dock 1 crossed the robot out. The robot, already told "got your position",
waited quietly.

### Outcome 4: copy, and the hashed leaf is another leaf

host12, leaf1 → leaf2, hashed leaf leaf4 (which never had the robot):

| s after MOVE | What happened | Why |
|---|---|---|
| +0.45 | leaf2 and leaf4 delete their copies | old leaf's withdraw |
| +0.48 | leaf5 deletes the `/32` | |
| +0.66 | POSITION reaches the controller; HOLDs go to leaf4 | hashed leaf |
| from +0.66 | leaf4 asks, never hears back: `FAILED` every ~3 s | reply goes into leaf2 (Fact B) |
| meanwhile | The robot repeats POSITION every 100 ms | no instruction confirmed it |
| +45.2 | leaf2 gets its own entry (`STALE`); instructions get through | the robot re-checked its gateway (Fact C) |

Counters: 1,179 instructions arrived at leaf4 and 1,155 never left it.

The recovery trigger: in run A the new leaf's own entry first appeared
21.5–50.9 s after the move in these cases. That fits the 20–50 s window
from Fact C, and a `STALE` entry is what an ARP request from the robot
creates. Run C2's packet capture confirmed it for host12 (Part 7).

Analogy: the rule always sends Robot 12's mail to Dock 4. Dock 4 calls out;
the robot's answer goes to Dock 2's clerk, who ignores it. The robot, unsure
it was heard, keeps saying "I'm here". When its own "where's my clerk?" note
expires, it asks Dock 2 directly, and Dock 2 writes it down.

### In one sentence

After these moves, the leaf that has to find the robot is chosen by a hash,
and only the robot's own leaf can find it. Delivery works when the hash picks
the new leaf, briefly when it picks the old leaf, and otherwise not until the
robot speaks up again by itself.

### Why the controller can be informed while the path back is broken

The POSITION report travels robot → new leaf → leaf5 → controller, using
routes to the controller. It doesn't need the robot's `/32`. So the
controller can know where a robot is while every instruction to it is lost.
That's what happened in every outcome 4 move.

## Part 5: Problems found in run A's analysis and test

- **"Reached" first counted only on-time instructions.** A leaf that has to
  resolve the robot holds the packet, so the first one through can be late.
  The test now also records the first delivered instruction.
- **Catch-up moves.** The controller sent an overdue MOVE as soon as the
  POSITION arrived. After an outage this made 14 of 50 moves start only
  ~0.6 s after the previous one, before the new leaf's advertisement could
  spread. 8 of the 12 outcome-1 moves came right after one. Run B adds a
  minimum stay.
- **The start-of-run snapshot** (neighbor, bridge and route tables) wasn't
  written to the monitor files. It is now.

## Part 6: Run B (10 s minimum stay)

Same settings as run A, plus a 10 s minimum stay after each POSITION
report, and `FLEET_STRAND=90` so robots that got stuck had more time to
finish their moves. 57 moves; the controller hit its time limit (197 s),
held up only by host11. 7 of 8 robots finished all 8 moves. The shortest
time between one robot's moves was 10.6 s, so the catch-up moves are gone.

Instructions while nothing moved: 0 of 807 missed.

| # | New leaf had zebra's copy? | Hashed leaf | Moves | First instruction after POSITION delivered |
|---|---|---|---|---|
| 1 | no | – | 11 | 11 within a few ms; leaf5's `/32` via the new leaf 290–327 ms after radio-on |
| 2 | yes | the new leaf | 14 | 14 within a few ms |
| 3 | yes | the old leaf | 15 | 15 within a few ms (see below for later) |
| 4 | yes | another leaf | 17 | none within 1 s; all 17 after 18.8–43.9 s |

- **The pattern from run A held for every move.**
- **Outcome 3 lasts only while the old leaf's own entry does.** In 12 of 15
  moves the robot moved on (10 s later) before it broke. In 3 it broke and
  nothing got through again before the run ended: host11 move 1 at +8.6 s
  (176 s with nothing, 1,703 MOVE attempts), host21 move 8 at +13.4 s and
  host31 move 8 at +28.2 s. The last two are last moves, where the robot
  stayed until the run ended.
- **More moves had zebra's copy:** 46 of 57, against 38 of 50 in run A.
  Likely reason (inference): without the catch-up moves, a robot's new leaf
  usually has time to advertise its IP before the robot leaves, so the next
  leaf it visits holds a copy.
- 229 instructions arrived late, and there were 5,202 MOVE resends.
- No MAC flip-flop. At the end leaf5 had no `/32` for host11, host12,
  host21 or host31.

The catch-up moves in run A didn't change its conclusion: run B, without
them, shows the same pattern. Run B is the cleaner measurement.

## Part 7: ARP capture (run C2): Facts B and C confirmed

Run C2 repeats run B's settings with every ARP frame recorded on leaf1–4
and on every robot (`FLEET_ARP_CAPTURE=on`), saved in
`~/packet_captures/mbb/fleet_8x8_minstay_10s_arpcap/`. Every robot had the
same hashed leaf as in runs A and B, and the outcomes followed the same
pattern.

host12, move 1 (leaf1 → leaf2, hashed leaf leaf4, unreachable for 28.2 s),
times from the controller receiving its POSITION:

| ms | Where | Frame |
|---|---|---|
| +1.7 | leaf4 → everywhere | "who has 45.0.0.12? tell 45.0.0.1", from the anycast MAC, broadcast, flooded to every leaf |
| +2.7 | host12, link to leaf2 | receives it, replies "45.0.0.12 is at …:12" to the anycast MAC |
| +3.7 | leaf2 | receives the reply on host12's port and delivers it to its own `br1000`. Nothing goes back into the fabric |
| +1015 | leaf4 | asks again; same result |

Over the whole 28.2 s: leaf4 asked 28 times, host12 answered 31 times, and
every answer ended at leaf2's `br1000`. leaf4 never received one. **Fact
B is confirmed.**

At +28.79 s host12 sent a unicast ARP request to its gateway (its own
cache re-check). leaf2 answered, and in the same millisecond its entry for
45.0.0.12 appeared as `STALE`. **Fact C's recovery trigger is confirmed.**

## Part 8: Run D, with the zebra fix

The fix (step 49 in [reproduction_next_steps.md](reproduction_next_steps.md))
fills zebra's "TBD" for remote neighbors. When a MAC becomes local, zebra
replaces the stamped `NOARP` copy of each IP on that MAC with an
unconfirmed `PROBE` entry for the same MAC. The new leaf then checks with
the robot itself (RFC 9721 §6.8, Mobility Convergence: an optional probe
from the new leaf to relearn a moved host's IP). Nothing is advertised
until the robot answers. If it doesn't answer, the stamped copy comes back.

In the analogy: when a robot's face shows up at Dock 2 and Dock 2 has a
stamped note for that face, the clerk now peels the stamp off and asks the
robot "are you Robot 12?". The robot answers to the dock clerk, which is
Dock 2's own clerk this time because Dock 2 asked. So Dock 2 writes its own
note and phones the mailroom. The mailroom's exact entry moves to Dock 2
before it is ever erased, so no note goes through the general rule.

Same settings as runs B and C2, in
`~/packet_captures/mbb/fleet_8x8_minstay_10s_probefix/`:

| | Run B (stock) | Run C (stock) | Run C2 (stock) | Run D (fix) |
|---|---|---|---|---|
| Baseline HOLDs missed | 0 / 807 | 0 / 806 | 0 / 805 | 0 / 807 |
| Instructions missed after moves started | 7,682 / 14,370 | 8,397 / 14,221 | 7,656 / 14,438 | **0 / 6,769** |
| Robots that finished all 8 moves | 7 / 8 | 7 / 8 | 6 / 8 | **8 / 8** |
| MOVE resends | 5,202 | 4,911 | 5,511 | **0** |
| Controller | hit its time limit (195 s) | same | same | **finished (99 s)** |
| New leaf learned the IP after radio-on | often never, or after 18–51 s | same | same | **17–78 ms, every move** |
| leaf5's `/32` | withdrawn on most moves | same | same | **never withdrawn; via the new leaf at 286–365 ms** |

(The stock runs sent about twice as many instructions because they ran
twice as long, mostly MOVE resends to unreachable robots.)

Every move in run D started with zebra's copy on the new leaf, which is
the case that failed in the stock runs. Packet trace for host12's first move,
from its radio coming on at leaf2:

| ms | What |
|---|---|
| +18.7 | host12's arrival ARP reaches leaf2 (stock zebra: ignored here) |
| +21.0 | leaf2's entry becomes `PROBE proto zebra` (zebra's replacement) |
| +21.8 | entry `REACHABLE` |
| ~+22 | leaf2's unicast probe to host12's MAC, and host12's reply |

The probe frames are stamped about 0.3 ms after the `REACHABLE` event
because the ARP recorder and the kernel monitor read the clock at
different points.

## Part 9: Repeats and probe failures

### Six runs side by side

Three stock runs (B, C, C2) and three with the fix (D, D2, D3), with the same
settings, re-analysed with the same code. D2 and D3 also ran the new
end-of-run audit. Times in ms; ranges are min/median/max.

| | B | C | C2 | D | D2 | D3 |
|---|---|---|---|---|---|---|
| zebra | stock | stock | stock | fix | fix | fix |
| Missed after moves started | 7,682 | 8,397 | 7,656 | **0** | **0** | **0** |
| Late (ACK over 100 ms) | 229 | 241 | 226 | 0 | 0 | 0 |
| Moves done (robots with all 8) | 57 (7) | 63 (7) | 55 (6) | 64 (8) | 64 (8) | 64 (8) |
| MOVE resends | 5,202 | 4,911 | 5,511 | 0 | 0 | 0 |
| Run length | 195 s (time limit) | 195 s | 195 s | 99 s | 99 s | 99 s |
| New leaf learned the IP | 42 of 57 moves, 15/600/45,826 | 47 of 63 | 42 of 55 | 64 of 64, 16/20/78 | 64 of 64, 15/20/28 | 64 of 64, 15/19/45 |
| leaf5's `/32` withdrawn | 46 moves | 50 | 44 | **0** | **0** | **0** |
| leaf5's `/32` via the new leaf | 290/720/37,298 | 289/770/52,554 | 244/738/50,272 | 285/294/365 | 285/295/335 | 287/294/332 |
| First instruction after POSITION | over 1 s on 17 moves | 17 | 17 | all ≤ 8 | all ≤ 10 | all ≤ 8 |
| Kernel `FAILED` entries for robots | 248 | 264 | 241 | 0 | 0 | 0 |
| New leaf learned the MAC | 15/17/53 | 14/105/343 | 16/18/69 | 15/19/72 | 14/18/24 | 14/18/28 |
| Every other leaf pointed at the new leaf | 88/137/196 | 88/238/768 | 88/137/204 | 132/139/211 | 131/138/178 | 132/137/172 |
| Round trip during moves, p50 / p99 / max | 0.7 / 1,251 / 2,658 | 0.9 / 1,560 / 3,092 | 0.8 / 1,409 / 2,776 | 0.8 / 13 / 29 | 0.8 / 2.0 / 13 | 0.7 / 2.2 / 19 |
| MAC flip-flops | 0 | 0 | 0 | 0 | 0 | 0 |
| Audit problems (end of run) | – | – | – | – | 0 | 0 |

What differs, and why:

- **Stock against fix.** Every difference in delivery comes from the
  relearn. The stock runs lose leaf5's `/32` on most moves and strand 17
  moves each. The fix runs never lose it.
- **Run C was slow throughout.** 31% of its baseline round trips (nothing
  moving yet) took over 5 ms, against 0.1–3.6% in the other runs. The
  machine was slower during that run, and it shows in its MAC learning
  (median 105 ms) and fabric updates (median 238 ms). Not a fabric effect.
- **Run D's tail.** 3.0% of round trips during moves were over 5 ms (max
  29 ms), against 0.2–0.3% in D2 and D3. Its baseline was clean. The slow
  ones are spread over every robot, every leaf and the whole run, often
  several robots at once: machine load, not mobility. All were on time.
- **Old-leaf update, fastest case.** 87–115 ms on about a dozen stock moves,
  never under 131 ms with the fix; the medians are the same. The stock fast
  cases are moves where the new leaf sent only a MAC route (it couldn't
  learn the IP). With the fix it also sends MAC+IP a few ms later. That is
  the likely reason, not traced. The slowest fix case (211 ms) is well
  inside the 0.5 s overlap, so it costs nothing.

### Audit (D2, D3)

For every robot, on every robot leaf: the right kernel entry (learned on
its current leaf, zebra's remote copy elsewhere), the right zebra ARP-cache
entry, exactly one MAC route and one MAC+IP route at leaf5 from its current
leaf, with mobility sequence 8 (= moves made). **0 problems in both runs.**

The only FRR error codes in the logs are `failed to retrieve link settings`
and ETHTOOL `Operation not supported`, at zebra start-up, before any move.
They come from interface speed queries (`zebra/if_netlink.c:279`) on
interfaces that have no speed, and stock zebra logs the same counts.

### Probe failures

`test_evpn_capstone_probe_failure.py`, three single moves, run with stock
and with the fix:

| Scenario | Stock | Fix |
|---|---|---|
| `ip_changed`: host12 → leaf2 as 45.0.0.112 | .112 learned via leaf2; .12 gone | Same. leaf2 probed .12 at +41 ms; no answer; failed at +3.09 s; **.12 never advertised by leaf2** |
| `no_arp_reply`: host22 → leaf3, robot ignores ARP | IP unadvertised | Same. Probe +34 ms, failed +3.11 s, never advertised |
| `control`: host32 → leaf4, normal | **IP lost** | Probe answered in 0.6 ms; `/32` moved from leaf3 to leaf4 at +426 ms without being withdrawn |

In the analogy: when the robot at Dock 2 doesn't answer "are you
Robot 12?", the clerk doesn't write anything down and doesn't phone the
mailroom. No wrong note is ever sent.

Findings:

- **The fix never advertised an IP the robot didn't confirm.**
- **One leftover with the fix:** after a failed probe, the new leaf keeps
  a `FAILED proto zebra` kernel entry that zebra no longer tracks. It's
  never advertised, and an ARP from the host would update it normally, but
  it is stale state the stock build doesn't leave.
- In both failure cases the old leaf's withdraw arrived mid-probe (~0.3 s,
  before the ~3.1 s failure). The "probe fails, then put the remote copy
  back" path didn't run, as expected for a real move.
- **Existing behaviour, both builds:** after `ip_changed` the *old* leaf
  keeps an inactive local entry (zebra and kernel) for the IP the robot
  gave up. Not advertised.

## Part 10: 40 and 100 robots, with the fix

Same fabric: leaf1–leaf4 for robots, leaf5 for the controller, two
spines. `FLEET_ROBOTS` adds robots `rbt009`…`rbtNNN` (45.0.0.(100+NNN),
homes round-robin over leaf1–leaf4), each wired to all four robot leaves
like the original eight. Every robot still moves every 10 s, so the fabric
sees 0.8, 4 and 10 moves/s at 8, 40 and 100 robots, and the controller
sends 80, 400 and 1,000 HOLDs/s. All runs use the fix. Saved in
`~/packet_captures/mbb/fleet_scale/` (one `summary.json` per run,
`comparison.json` for all of them).

### Result on the final test harness

| | 8 robots | 40 robots | 100 robots | 100 robots (repeat) |
|---|---|---|---|---|
| Instructions sent | 7,579 | 38,255 | 95,712 | 95,842 |
| Lost | **0** | **0** | **0** | **0** |
| Late (ACK over 100 ms) | 1 | 3 | 21 | 6 |
| ...of which the network was too slow | 0 | 0 | 0 | 0 |
| Moves done / MOVE resends | 64 / 0 | 320 / 0 | 800 / 0 | 800 / 0 |
| New leaf probed and learned the IP | 64/64 | 320/320 | 800/800 | 800/800 |
| leaf5's `/32` withdrawn | 0 | 0 | 0 | 0 |
| leaf5's `/32` on the new leaf at POSITION | 64/64 | 320/320 | 800/800 | 800/800 |
| IP learned, median / p95 / max (ms) | 19 / 27 / 33 | 21 / 32 / 54 | 23 / 49 / 110 | 23 / 51 / 192 |
| `/32` via the new leaf only (ms) | 291 / 296 / 321 | 292 / 312 / 371 | 290 / 327 / 496 | 289 / 332 / 539 |
| Round trip during moves p50 / p99 / max (ms) | 0.6 / 2.5 / 153 | 0.6 / 6.9 / 170 | 0.7 / 17 / 202 | 0.6 / 15 / 178 |
| Network legs only, max (ms) | 7.6 | 9.7 | 18.9 | 17.1 |
| Packet trace: instructions seen / routed into one leaf | 7,579 / all | 38,255 / all | 95,712 / all | 95,842 / all |
| Audit problems at the end of the run | 0 | 0 | 0 | 0 |
| Machine busy during moves (mean) | 7% | 16% | 31% | 32% |

**Mobility works the same at 100 robots as at 8.** Every move went through
the probe, every `/32` moved straight to the new leaf, nothing was lost, and
the audit found nothing wrong. Convergence medians don't move with scale;
the tails grow (`/32` max 321 → 539 ms).

**Where misses start.** Every late instruction in these runs is a program
delay, not a network one. Each round trip is split at kernel receive
timestamps (`SO_TIMESTAMPNS`) into the network legs and the time the
datagram waited in a socket for a program to run. All 31 late ones waited
in the controller's socket (96–201 ms) while the network legs were under
19 ms. The first one: at 8 and 40 robots at the very end (t = 88–89 s,
nothing moving); at 100 robots at t = 15.9 s, with 7 moves in flight and
the machine 46% busy. Nothing in the fabric started dropping instructions.

### How the test got there: earlier runs and the fixes

The first runs at 40 and 100 robots looked much worse. Each time, the
cause was the test or the VM, and the test was fixed:

| Run | Harness | VM | Missed | Lost | Why |
|---|---|---|---|---|---|
| 40 robots, 1st | two-thread controller | slow | 2,174 / 36,814 | 1 | controller starved |
| 40 robots, 2nd | same | slow | 1,434 / 37,593 | 0 | same |
| 40 robots, 3rd | + kernel timestamps, priority | slow | 1,668 / 37,684 | 0 | **all 1,668 program side**: 1,665 waited in the controller's socket, median 146 ms; first miss in the baseline, 9.8 s before any move |
| 40 robots, 4th | + one-thread controller | fast | 1 / 38,285 | 0 | one controller pause |
| 100 robots, 1st | same | slow | 22,398 / 45,465 | 66 | machine saturated (below) |
| 100 robots, 2nd | + GC off, re-announce | – | – | – | start-state check failed: a robot aged out (below) |

The fixes, in order:

- **Kernel receive timestamps** on the robot and the controller, so every
  round trip splits into network legs and program waits.
- **Priority** (`FLEET_NICE`, default −10; controller −15). The VM also
  runs a desktop. Measured from the VM side, VS Code used 1.1–2.6 CPUs and
  GNOME Shell about 0.9 CPU during the slow runs.
- **One-thread controller.** The receiver and sender threads competed for
  Python's interpreter lock, so ACKs sat in the socket (median 146 ms at 40
  robots).
- **Python's garbage collector off in the agents.** Its full passes over
  the growing logs paused the controller for 100+ ms.
- **Robots re-announced** before the run and on start-state retries
  (next section).

**Slow and fast VM periods.** The same work cost very different CPU time
from run to run: bgpd used 0.48–0.50 CPU for 320 moves in the slow 40-robot
runs and 0.10 in the fast one. In the slow periods GNOME Shell was busy too
(0.84–0.95 CPU against 0.07–0.08). The cause is outside the VM and not
under the test's control. Each run records its machine load
(`fleet_load.json`, and `vm_hostwatch.jsonl` from the VM side), so the
results can be read against it.

### Silent robots age out (this VM's kernel)

After the run the robots are silent. 24 of 100 robots in one 100-robot run
had their IP removed everywhere within 52 s. The post-run neighbor
monitor shows the robot's own leaf deleting its idle `STALE` entry, then
zebra withdrawing the MAC+IP route. The same thing failed the second
100-robot attempt's start-state check: robot #93 had been silent too long
by the time the check reached it.

The mechanism, from the Linux source (`net/core/neighbour.c`, upstream
master): the periodic neighbor cleanup runs only when the table holds at
least `gc_thresh1` (128) entries, counting zebra's `extern_learn` copies.
It then deletes ordinary entries unused for `gc_stale_time` (60 s).
`extern_learn` entries are never deleted. On this VM's kernel the ARP
table is shared by every namespace. The table stats and `gc_thresh`
sysctls exist only in the root namespace, and the root namespace's stats
showed 243 entries at 40 robots and up to 555 at 100 (3 at idle). So every leaf
crossed 128 together. On real switches the count is per leaf; a leaf would
cross 128 with that many local and remote entries of its own. A robot that
talks (HOLDs every 0.1 s) never ages out.

### The 100-robot run on a saturated machine

The first 100-robot run (one-thread controller, before the last fixes)
ran on a saturated VM: 92% busy during moves, load average 32. The
controller managed only 364 instructions/s of its 1,000. Of 22,332 late
instructions, 22,329 were program waits. The fabric was slower too: IP
learned median 423 ms (23 ms on the final runs) and `/32` on the new leaf
median 1,063 ms (290 ms).

That run is still the one that shows the fabric's margin:

- **leaf5 spreads a moving robot over the old and the new leaf.** When the
  new leaf's MAC+IP route arrives at leaf5 while the old leaf's is still
  there, leaf5 installs the `/32` as a nexthop group of both leaves until
  the old route is withdrawn. Every move at every scale does this (64/64,
  320/320, 793–796/800). The cause, in bgpd:
  - the MAC-mobility sequence number is compared only in the EVPN table
    (`bgpd/bgp_route.c:1096-1097`, `safi == SAFI_EVPN` and a MAC/IP
    route);
  - each EVPN path is imported into the VRF on its own
    (`bgpd/bgp_evpn.c:4862-4867`);
  - in the VRF's IPv4 table the two paths tie, and the default
    `maximum-paths` keeps both (`bgpd/bgp_mpath.c:75`).

  Upstream master (dc3accf1ae, 2026-12-03) has the same code
  (`bgp_route.c:1134-1135`, `bgp_evpn.c:5084`, `5111`).
- **On a fast machine the window closes in time.** It ends a median
  238–249 ms before the robot's old radio goes off, and at least 49 ms
  before it in every move of the final runs.
- **On the saturated machine it didn't.** The window outlasted the old
  radio in 334 of 800 moves (p95 by 501 ms, max 928 ms). 48 of the 66 lost
  instructions were sent while leaf5 was spreading the robot over a leaf it
  had left. 16 were sent while leaf5 pointed only at the right leaf, and 2
  while it still pointed only at the old one. leaf5's `/32` was withdrawn
  outright in 28 moves. That run had no packet trace, so where those 66
  were dropped isn't known. The traced runs lost none.

In the analogy: when the robot moves, the mailroom briefly has two exact
entries for it, the old dock and the new dock, and splits its notes
between them. That's harmless while the robot can still hear both docks.
On a busy day the old entry stays longer than the robot stays in range
of the old dock.

### What else was checked

- **Drops:** no link drops, socket buffer errors or softnet drops in any
  final run. The neighbor table never hit `gc_thresh3` (forced cleanup 0,
  table full 0).
- **Leaf counters:** every instruction entered the L3VNI once and arrived
  at exactly one leaf. In the saturated run, 4,100 instructions arrived
  at two leaves: leaf5 sent them to the old leaf, which routed them on to
  the new one.
- **Logs:** the same start-up `failed to retrieve link settings` error
  codes as every earlier run; nothing else; no core files.

## Caveats

- Parts 4–9: one setting (8 robots, 10 s moves, make-before-break, DAD
  off), run three times with stock zebra and three times with the fix;
  one VM.
- Part 10: 40 robots once and 100 robots twice on the final harness, plus
  the earlier harness runs; one VM whose speed varies with load outside
  it. Only the 8-, 40- and 100-robot steps were run. Where misses would
  start in the fabric itself (above 100 robots or faster moves) is not
  known.
- `ret_net` (robot → controller network leg) reads slightly negative:
  the robot reads the clock after its send returns, and the kernel has
  already delivered the datagram by then. Treat it as about 0.
- The hashed leaf is inferred from counters, not recorded by the test.
- The ARP recorder also lists frames arriving on a robot's radio-off links:
  it sees them before the `tc` radio filter drops them. The robot never
  replied on those links.
- The robot sends one ping on arrival and otherwise only answers the
  controller. A real robot may send more, which would make it re-learned
  sooner (Fact C).

## Reproducing

From `~/frr/tests/topotests/bgp_evpn_capstone` inside the `frr-dev`
container:

```bash
sudo -E python3 -m pytest -s -v test_evpn_capstone_fleet_mobility.py
```

Settings (environment variables) are listed in the test's docstring. Results
are in
`/tmp/topotests/bgp_evpn_capstone.test_evpn_capstone_fleet_mobility/fleet/`:
`fleet_results.json`, `fleet_moves.csv`, the controller and robot logs, and
the monitor output. Each run overwrites them.

The scale runs in Part 10 (zebra with the fix installed):

```bash
sudo -E FLEET_ROBOTS=100 FLEET_STRAND=90 FLEET_TRACE=on python3 -m pytest -s -v test_evpn_capstone_fleet_mobility.py
```

`FLEET_TRACE=on` adds `trace_<node>.pcapng` (about 150 MB at 100 robots).
`reanalyze2.py` in `~/packet_captures/mbb/fleet_scale/` re-runs the
analysis on a saved run.
