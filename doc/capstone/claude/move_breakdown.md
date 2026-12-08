# Anatomy of a Single Robot Move

This walks through one move in
`tests/topotests/bgp_evpn_capstone/test_evpn_capstone_mobility_stress.py`,
from the test's link changes to every leaf agreeing on the robot's new
location. It describes FRR on the lab's Linux dataplane.

Timings are medians from the `stress_separate` run (8 robots,
break-before-make, one move every 10 s per robot), measured from the move
start (`t0`). "Seen in `events.csv`" shows the raw monitor line for each
step. Results and analysis are in
[mobility_reproduction_findings.md](mobility_reproduction_findings.md).

## 1. Test actions (the "physical" move)

| # | When | What happens | Recorded as |
|---|---|---|---|
| 1 | 0 | Test registers the move: expected end state on every leaf | `t0`, `schedule_lag_s` |
| 2 | ~0.05 s | **Old leaf unplugs the robot:** the robot's port is removed from `br1000` and brought down | `detach_s` |
| 3 | after 2 | **New leaf plugs the robot in:** the port is added to `br1000` and brought up. With `ATTACH_DELAY`, the robot first stays off the network for that long | |
| 4 | ~0.14 s | **Robot switches interfaces:** IP and default route move to the new link, then it pings the gateway, which sends an ARP | `attach_s` |

## 2. Old leaf gives the robot up

| # | When | What happens | Seen in `events.csv` |
|---|---|---|---|
| 5 | ~+0.02 s | Kernel deletes the robot's MAC from the old leaf's bridge table | `Deleted <mac> dev eth-robotN` |
| 6 | soon after | zebra sees the MAC gone and tells bgpd; bgpd withdraws the robot's MAC route. The ARP entry for the robot goes inactive, so the MAC+IP route is withdrawn too. | (BGP, not logged) |
| 7 | ~+0.14–0.2 s | The withdraw crosses both spines; the other leaves drop their remote IP entry for the robot | `<ip> dev br1000 FAILED proto zebra`, then `Deleted …` |

## 3. New leaf learns the robot (the race)

| # | When | What happens | Seen in `events.csv` |
|---|---|---|---|
| 8 | ~+0.12 s | **MAC learned:** the robot's first frame is seen on the new port, and the kernel learns its MAC locally | `<mac> dev eth-robotN master br1000` on the new leaf |
| 9 | ~attach | **The robot's ARP reaches the new leaf. This is the deciding moment:** | |
| | | **Won:** step 7 already removed the new leaf's remote entry for the robot's IP (or there was none), so the kernel learns the IP locally | `<ip> ... STALE` on the new leaf, 2–29 ms after attach |
| | | **Lost:** the remote `NOARP` entry is still there (it went 8–45 ms after attach in the failed moves), so the kernel ignores the ARP | no `STALE` on the new leaf |
| 10 | soon after | zebra tells bgpd about the local MAC, plus the local IP if step 9 was won. bgpd advertises the **MAC route**, plus the **MAC+IP route** if the IP was learned. | |

## 4. Rest of the fabric updates

| # | When | What happens | Seen in `events.csv` |
|---|---|---|---|
| 11 | ~+0.21 s | **leaf5** removes the robot's `/32` via the old VTEP | `Deleted <ip> ... via <old VTEP>` |
| 12 | by ~+0.28 s | **Other robot leaves** (including the old one) point the robot's MAC at the new leaf's VTEP | `<mac> dev vni1000 dst <new VTEP>` |
| 13 | ~+0.35 s | **If MAC+IP was advertised:** the other leaves reinstall a remote IP entry pointing at the new leaf, and leaf5 installs the `/32` via the new VTEP | `<ip> ... extern_learn NOARP proto zebra`; `<ip> ... via <new VTEP>` |

## 5. Checkpoints that decide the result

**Converged:** all of the following are true, each from an event after `t0`:

- the new leaf has the MAC as local;
- the other 3 robot leaves have the MAC via the new VTEP;
- leaf5 has the `/32` via the new VTEP (or, with `CTRLER_SUBNET=shared`, the
  MAC via the new VTEP).

The time of the last of these is `convergence_s`, median 0.35 s in
`stress_separate`, and leaf5 is almost always the last.

**Failed:** step 9 was lost, so step 13 never happens and leaf5 has no `/32`.

- **Superseded:** still not converged when the robot's next move starts.
- **Timeout:** the last move, still not converged 30 s later.
- **What's missing:** `unconverged` in `moves.csv` lists the leaves that never
  reached the expected state. In practice it's always `leaf5=None`.
- **Late recovery is possible:** in `stress_separate`, 5 moves lost the race
  but learned the IP later (129 ms to 5.1 s after attach) and converged. What
  triggered those late learns isn't established.

## 6. Metrics computed over the robot's stay

| Metric | Window |
|---|---|
| `reach_gap_s` | `t0` to the first controller ping reply |
| `ping_loss`, `max_silence_s` | `t0` to the robot's next move (or one interval, for the last move) |
| `ip_learn_s` | `t0` to the first kernel-learned ARP entry for the robot on the new leaf |

## Make-before-break differences

Not measured in the current valid runs; this follows from the code paths.

- **Order:** steps 3–4 happen *before* step 2: the robot joins the new leaf
  while still attached to the old one.
- **The old route still exists at step 9.** The old leaf only withdraws after
  it receives the new leaf's MAC route with a higher sequence number, which
  needs the robot's first frame, so the race would be lost whenever the new
  leaf has a remote entry.
- **Sequence numbers:** the new leaf still sees the robot as remote when it
  learns the MAC, so it advertises with a higher mobility sequence number. The
  old leaf then gives the robot up because a higher number arrived, not
  because its port went down.
