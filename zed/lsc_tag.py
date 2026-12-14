#!/usr/bin/env python3
"""Run the LScatter tag on the ZedBoard from the host (FPGA image with bs_pss_det, 2026-12-11).
  lsc_tag.py start [--buf lsc] [--k1 1] [--g 1] [--gain 24] [--src-mhz 2456]
        board rate 30.72 MS/s; detector input = RX A, 1 MHz wide at the LTE carrier; sync circuit on
        (--k1 0/1: RC 67/133 us; --g 0..3: comparator at 12/8, 13/8, 14/8, 16/8 of the average)
  lsc_tag.py rate [--secs 2]       sync triggers per second (LTE sync signals come 200 times per second)
  lsc_tag.py stop
  lsc_tag.py edet                  back to the energy detector (other projects): only clears the detector choice"""
import argparse, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
import re
import zed_tag as zt
import zed

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('op', choices=['start', 'rate', 'stop', 'edet'])
ap.add_argument('--buf', default='lsc'); ap.add_argument('--k1', type=int, default=1); ap.add_argument('--g', type=int, default=1)
ap.add_argument('--gain', type=int, default=24); ap.add_argument('--src-mhz', type=float, default=2456)
ap.add_argument('--center-mhz', type=float, default=2420, help='board TX LO (TX unused, -89 dB), away from the LTE signal and its copy')
ap.add_argument('--bw', type=int, default=1000000); ap.add_argument('--secs', type=float, default=2)
ap.add_argument('--hold', type=int, default=86400)
a = ap.parse_args()
if not re.fullmatch(r'[A-Za-z0-9_]+', a.buf):
    ap.error('invalid buffer name')
# gpio1016-1018 = the debug word selector: held at 0 so the debug word is the detector's trigger count (2026-12-11: after
# the reboot into the new image it was not 0 and the count read as a racing number)
SEL = ('for g in 1016 1017 1018; do echo out > /sys/class/gpio/gpio$g/direction; echo 0 > /sys/class/gpio/gpio$g/value; done; '
       'echo out > /sys/class/gpio/gpio1019/direction; echo %d > /sys/class/gpio/gpio1019/value; ')
s = zed.open_port(zt.port())
try:
    if a.op == 'stop':
        print(zt.sh(s, zt.STOP)[1])
    elif a.op == 'edet':
        print(zt.sh(s, SEL % 0 + 'echo energy detector selected')[1])
    elif a.op == 'rate':
        zt.need(s, os.path.join(HERE, 'gpio_ro.py'), '/tmp/gpio_ro.py')
        print(zt.sh(s, f'python3 /tmp/gpio_ro.py {a.secs}', a.secs + 20)[1].strip())
    else:
        buf = os.path.join(HERE, 'buffers', f'{a.buf}_30p72Msps_ctrl_iq_int16.bin')
        fs = int(json.load(open(buf[:-4] + '.json'))['fs'])
        zt.need(s, zt.TXPY, '/tmp/tx_iq_capture_rx_local.py')
        zt.need(s, os.path.join(HERE, 'gpio_ro.py'), '/tmp/gpio_ro.py')
        zt.need(s, buf, f'/tmp/{a.buf}.bin')
        thr = ((a.k1 & 1) << 2) | (a.g & 3)
        off = int((a.src_mhz - a.center_mhz) * 1e6)
        cmd = (f'{zt.STOP} >/dev/null; {zt.GPIO} echo 0 > /sys/class/gpio/gpio1011/value; ' + SEL % 1 +
               f'echo {thr & 1} > /sys/class/gpio/gpio1012/value; echo {(thr >> 1) & 1} > /sys/class/gpio/gpio1013/value; '
               f'echo {(thr >> 2) & 1} > /sys/class/gpio/gpio1014/value; '
               f'nohup python3 /tmp/tx_iq_capture_rx_local.py --raw --iq /tmp/{a.buf}.bin '
               f'--out /tmp/x.fc32 --center-freq {int(a.center_mhz * 1e6)} --rx-lo-offset-hz {off} --sample-rate {fs} '
               f'--tx-rf-bandwidth 5000000 --rx-rf-bandwidth {a.bw} --tx-gain -89 --rx-gain {a.gain} --tx-port A '
               f'--rx-port A_BALANCED --rx-buffer-size 65536 --chunks 1 --tx-hold-s {a.hold} --rx-off-hold > /tmp/txlog.txt 2>&1 & '
               'for i in $(seq 1 80); do grep -q TX_ON /tmp/txlog.txt && break; sleep 0.25; done; sleep 0.5; '
               'echo 1 > /sys/class/gpio/gpio1011/value; grep -E "TX_ON|wave_samples|rx_lo_hz|sample_rate_actual|rror" /tmp/txlog.txt; '
               'sleep 1; python3 /tmp/gpio_ro.py 2')
        print(zt.sh(s, cmd, 90)[1])
finally:
    s.close()
