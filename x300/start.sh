#!/usr/bin/env bash
# Use an isolated test setup. The caller supplies carrier and gain.
set -eu
: "${SRSRAN_DIR:?Set SRSRAN_DIR to the patched srsRAN_4G checkout}"
: "${X300_ARGS:?Set X300_ARGS to the UHD device arguments for the X300}"
: "${LTE_HZ:?Set LTE_HZ to the test carrier in Hz}"
: "${TX_GAIN:?Set TX_GAIN for the link budget of the test setup}"
export LTE_CFI=1 LTE_DATA_SF05=1 PDSCH_P_A_DB=-6
unset LTE_FIXED_FRAME
cd "$SRSRAN_DIR/build/lib/examples"
exec ./pdsch_enodeb -I uhd -a "$X300_ARGS" -f "$LTE_HZ" -g "$TX_GAIN" -p 100 -m 9 -l 0.8
