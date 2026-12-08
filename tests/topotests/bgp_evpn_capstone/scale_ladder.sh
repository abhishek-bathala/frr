#!/bin/bash
# SPDX-License-Identifier: ISC
#
# Push the controller-initiated test (test_evpn_capstone_ctrlr_mv_init.py,
# where the controller sends each robot its move command over the network)
# step by step until mobility falls apart, saving every step. Run inside
# frr-dev, from tests/topotests/bgp_evpn_capstone:
#
#   sudo -E bash scale_ladder.sh stock          # FRR built with the zebra
#                                               # change switched off
#   sudo -E bash scale_ladder.sh zebra          # same steps, change on
#   sudo -E bash scale_ladder.sh stock 2 3      # only steps 2 to 3
#   sudo -E CTRLER_SUBNET=separate bash scale_ladder.sh stock_separate
#
# TEST=move_counts runs the move-counts test instead (moves started by the
# harness). Settings in the environment (CTRLER_SUBNET, for example) reach
# every step. Each step's results go to scale_runs/<step>/ (this folder is in
# the repo checkout, so it's visible from the VM too), with the pytest output
# in scale_runs/<step>.pytest.log and the label, test and settings in
# scale_runs/<step>/run_info.txt. Read scale_runs/<step>/<test>/counts.txt for
# the counts. Raw data isn't kept between runs: whatever the label, a step
# replaces the previous results of that step, so record each run in the docs
# before running the ladder again. Steps run in order of risk; a later step
# can be too heavy for the VM, and a failure only stops that step.

set -u
LABEL=${1:?usage: scale_ladder.sh <label> [first_step] [last_step]}
FIRST=${2:-1}
LAST=${3:-99}
OUT=${OUT:-scale_runs}
TEST=${TEST:-ctrlr_mv_init}
case "$TEST" in
  ctrlr_mv_init|move_counts) ;;
  *) echo "TEST must be ctrlr_mv_init or move_counts" >&2; exit 2 ;;
esac
LOGDIR=/tmp/topotests/bgp_evpn_capstone.test_evpn_capstone_$TEST
mkdir -p "$OUT"

# Settings shared by every step: make-before-break, duplicate detection off,
# the checked-in 5 leaves and 2 spines (not scaled), no slow-motion replay,
# and the realistic move rate: each robot moves every 12 s (GAP=12), staggered
# by 12/ROBOTS, so moves overlap freely.
# The controller is on the robots' subnet (CTRLER_SUBNET=shared, the
# realistic setting and the test's default); CTRLER_SUBNET=separate in the
# environment overrides it.
CTRLER_SUBNET=${CTRLER_SUBNET:-shared}
COMMON=(MODE=mbb DAD=off LEAVES=5 REPLAY_SLOWDOWN=1 CTRLER_SUBNET=$CTRLER_SUBNET GAP=12)

# Robot behaviour stays at its realistic or ideal setting in every step (old
# link silent during the overlap, controller-initiated moves) and its move
# rate fixed at one per 12 s; the steps only add scale: robots and moves per
# robot. Per-move counts barely change between 10 and 100 robots, so the
# steps start at 100: then the test's robot cap (150; addresses run out at
# 155), then a long run at 100 robots to see whether problems build up.
# step name | settings. Without re-ARPs (REARP_COUNT=0) the robot sends only
# its one ARP when it joins the new leaf, which the new leaf ignores while it
# still holds zebra's NOARP copy of the robot's IP (the IP-learning problem).
STEPS=(
  "1_100r|REARP_COUNT=0 ROBOTS=100 MOVES=20 MBB_OLD_TX=off"
  "2_150r|REARP_COUNT=0 ROBOTS=150 MOVES=20 MBB_OLD_TX=off"
  "3_100r_60moves|REARP_COUNT=0 ROBOTS=100 MOVES=60 MBB_OLD_TX=off"
)

n=0
for entry in "${STEPS[@]}"; do
  n=$((n + 1))
  [ "$n" -lt "$FIRST" ] || [ "$n" -gt "$LAST" ] && continue
  name="${entry%%|*}"
  read -r -a settings <<< "${entry#*|}"
  echo "=== $LABEL step $name ($TEST): ${COMMON[*]} ${settings[*]}"
  # Start from an empty log folder: topotest doesn't clear it, so files a
  # step doesn't rewrite (counts.txt and results.json when it fails, or
  # robots beyond this step's count) would otherwise come from an older run.
  rm -rf "$LOGDIR"
  env "${COMMON[@]}" "${settings[@]}" python3 -m pytest -s "test_evpn_capstone_$TEST.py" \
    > "$OUT/$name.pytest.log" 2>&1
  rc=$?
  rm -rf "${OUT:?}/$name"
  if [ -d "$LOGDIR" ]; then
    cp -r "$LOGDIR" "$OUT/$name"
    printf 'label: %s\ntest: %s\nsettings: %s %s\nCTRLER_SUBNET: %s\nexit: %s\n' \
      "$LABEL" "$TEST" "${COMMON[*]}" "${settings[*]}" "$CTRLER_SUBNET" "$rc" \
      > "$OUT/$name/run_info.txt"
  fi
  echo "    exit $rc; counts: $OUT/$name/$TEST/counts.txt"
  if [ -f "$OUT/$name/$TEST/counts.txt" ]; then
    sed -n '/^Moves/,/^$/p' "$OUT/$name/$TEST/counts.txt" | head -4
  fi
done
