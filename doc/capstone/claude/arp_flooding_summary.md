# ARP Flooding in the Capstone EVPN Fabric: Summary

What we measured about ARP flooding in an FRR BGP EVPN fabric used for
warehouse robots. Two fabric sizes were tested, with one run each. Details
and raw numbers are in
[mobility_reproduction_findings.md](mobility_reproduction_findings.md#arp-flooding-test_evpn_capstone_arp_floodingpy).

## Bottom line

ARP suppression is off and the flood list is built by ingress replication,
as in our project fabric. Every ARP request a robot sends is replicated to
every other leaf in the VNI and delivered to every other robot, whatever
its target. At two fabric sizes, the cost of one request matched these
formulas exactly:

- **Underlay copies per request:** robot leaves − 1.
- **Robots receiving each request:** robots − 1.
- **Gateway replies per gateway request:** robot leaves. Every leaf's
  anycast SVI answers.

With a fixed per-robot ARP rate, the total number of ARP frames delivered
to robots grows about with the square of the robot count. ARP flooding is
therefore a scaling problem in this design, not a constant cost.

## Fabric under test

| | Small (original) | Scaled |
|---|---|---|
| Spines (eBGP underlay, EVPN transit) | 2 | 2 |
| Robot leaves (L2VNI 1000, 45.0.0.0/24) | 4 | 10 |
| Robots | 8 (2 per leaf) | 50 (5 per leaf) |
| Controller leaf (L2VNI 2000) | 1 | 1 |

Common to both:

- **Routing:** eBGP unnumbered underlay, with EVPN carried on the same
  sessions. Symmetric IRB over L3VNI 500. Distributed anycast gateway: the
  same SVI IP and MAC (45.0.0.1, 00:00:5e:00:01:01) on every robot leaf.
- **Dataplane:** Linux bridge plus VXLAN in network namespaces (FRR
  topotest), on one 8-vCPU VM.
- **Configs:** the scaled fabric's FRR configs are generated from the
  original leaf and spine configs, changing only per-router values. The
  test checks that the generator reproduces the original configs byte for
  byte.
- **BUM handling: FRR defaults.**
  - Zebra installs one head-end replication (HER) entry per remote VTEP:
    an all-zeros-MAC fdb entry, `00:00:00:00:00:00 dst <vtep>`
    (`zebra/zebra_evpn.c:1294-1309`, `zebra/rt_netlink.c:4064-4080`).
  - The default is to flood BUM to all VTEPs in the EVPN instance
    (`doc/user/bgp.rst:4108-4116`).
  - Zebra supports HER, PIM-SM or disabled flooding
    (`zebra/zebra_evpn.c:51-54`). Only HER was tested.
- **ARP/ND suppression is off.** FRR's docs say this is a kernel bridge-port
  flag, `neigh_suppress`, that FRR does not manage
  (`doc/user/evpn.rst:567-569`).
- **Bridge learning is on.** On every VXLAN bridge port `learning` is
  on, although FRR's docs say it should be off in EVPN
  (`doc/user/evpn.rst:572-575`). This doesn't affect broadcast flooding,
  but it is a deviation from the documented setup.

## Method

- **Counters:** `tc` clsact/flower counters (`action continue`, so they
  count only) for ARP requests, replies and gateway-sourced ARP, in both
  directions:
  - on each leaf's L2VNI VXLAN device, for traffic to and from the fabric;
  - on each access port, for traffic to and from each robot.
- **Traffic generator:** a raw `AF_PACKET` sender in each robot's
  namespace emits an exact number of broadcast ARP frames. It doesn't use
  the kernel's resolver, so the counts don't depend on retries.
- **Validity check:** each scenario asserts that the leaves counted at
  least as many requests as the generator sent. It held in every scenario.
  A rerun of the small fabric after a code refactor matched the first run
  in every flooding metric.
- **Scenarios:**
  - idle;
  - every robot ARPs every other robot once;
  - every robot ARPs the gateway once;
  - one gratuitous ARP per robot, as after a move;
  - one request for an unused IP per robot;
  - one kernel-driven failed resolution;
  - a sustained run with every robot at about 10 requests/s for 10 s.

## Results

| Metric | 4 leaves / 8 robots | 10 leaves / 50 robots | Formula that fits both |
|---|---|---|---|
| HER flood list per robot leaf | 3 | 9 | leaves − 1 |
| Underlay copies per request | 3.0 | 9.0 | leaves − 1 |
| Robots receiving each request | 7.0 | 49.0 | robots − 1 |
| Unneeded deliveries per robot-to-robot request | 6.0 | 48.0 | robots − 2 |
| Gateway replies per gateway request (over the fabric) | 4.0 (3) | 10.0 (9) | leaves (leaves − 1) |
| Requests from one failed kernel resolution | 3 | 3 | `mcast_solicit` = 3 |
| ARP frames reaching the controller VNI | 0 | 0 | 0 |
| Sustained run: requests/s reaching the busiest robot | 70 | 472 | ≈ (robots − 1) × per-robot rate |
| Sustained run: requests/s to all robots | 561 | 23,618 | ≈ robots × (robots − 1) × rate |
| Sustained run: frames/s into robot leaves from the fabric | 309 | 4,567 | |
| Sustained run: VXLAN ARP bytes (estimate) | 278 kB | 4.27 MB | |

How the counts break down:

- **Replication happens after the leaf's egress counter.** In the small
  fabric, 56 requests left the leaves and 168 arrived (3 each), as expected
  for head-end replication in the VXLAN driver.
- **Requests whose target was on the sender's own leaf still went into the
  fabric.** This is ordinary bridge flooding: nothing on the leaf answers
  locally.
- **Unicast replies are not replicated.** 48 replies left the leaves and
  48 arrived. Only broadcasts are multiplied.
- **Gateway multiplication is from the anycast gateway.** Every leaf's SVI
  owns 45.0.0.1. Each SVI receives the flooded request and answers with a
  unicast reply, which remote leaves send back over VXLAN. The robot gets
  one reply per robot leaf, all but one of them redundant.

## What this does and does not show

Shown:
- the per-request flooding behavior of this fabric with FRR defaults;
- the scaling of that behavior across two sizes, where it fit the formulas
  exactly.

Limitations:

- **Software dataplane only:** Linux bridge and VXLAN in namespaces on one
  VM. There is no ASIC, no hardware replication and no BUM storm control.
  Absolute rates say nothing about hardware switches. The per-request
  counts are what transfer.
- **Two sizes, one run each.** The formulas fit both points exactly, but
  a third size hasn't been run.
- **The traffic is synthetic.** The 10 requests/s per robot is a test
  setting, not a measurement of real robot ARP behavior. Idle background
  was 0–1 ARP per 10 s, because the lab robots generate no traffic of their
  own.
- **No robot moves** happened during these runs. ARP cost per move hasn't
  been measured yet.
- **Underlay bytes are estimated:** inner frames plus 50 bytes of IPv4
  VXLAN encapsulation per copy. Nothing was captured.
- **Unexplained loss of replies at the larger size.**
  - Robots answered only 39% (robot to robot) and 51% (sustained run) of
    the requests for their own IP. In the small fabric they answered 100%.
  - The leaf counters show every request was delivered to the robot's
    port, so the loss is on the robot side of the access port.
  - `/proc/net/softnet_stat` shows 0 backlog drops on all CPUs, which
    rules out the per-CPU backlog.
  - The cause hasn't been found. It doesn't affect the flooding counts,
    which are taken on the leaves.

## Questions to expect

- **"Why not just turn on ARP suppression?"** That's the planned next
  comparison, not yet measured. Two things to check:
  - It is a kernel function that FRR doesn't manage
    (`doc/user/evpn.rst:567-569`).
  - Whether the kernel's suppression answers from the remote neighbor
    entries zebra installs (NOARP, externally learned) hasn't been verified
    in this fabric.
  - The relevant standard is RFC 9161 (Operational Aspects of Proxy ARP/ND
    in EVPN Networks: leaves answer ARP/ND locally from EVPN-learned
    bindings instead of flooding them).
- **"Is this specific to ingress replication?"** The replication count is.
  Only HER was tested, and zebra also supports a PIM-SM flood mode
  (`zebra/zebra_evpn.c:51-54`), which wasn't tested. The delivery count to
  robots doesn't depend on how the underlay replicates: every robot in the
  VNI gets every broadcast.
- **"Does the controller VNI see any of it?"** No. 0 frames in every
  scenario at both sizes.
- **"How does this relate to the mobility problem?"** A robot that moves
  sends ARP from its new leaf, for example a gratuitous ARP. Each of those
  costs the same: robot leaves − 1 underlay copies and robots − 1
  deliveries. More robots moving more often increases the ARP load at the
  same squared rate.

## Next steps (each to be agreed first)

1. Run the same test with `neigh_suppress on`, to measure suppression
   against this baseline.
2. Rerun the larger fabric with counters inside the robots, to find where
   the replies are lost.
3. Run a third fabric size, to confirm the formulas.
