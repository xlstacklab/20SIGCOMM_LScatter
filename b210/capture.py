"""Receive one uninterrupted 107 ms capture and save complex64 samples."""
import argparse
from pathlib import Path
import numpy as np

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('out', type=Path)
    p.add_argument('--fsrc', type=float, required=True)
    p.add_argument('--gain', type=float, required=True)
    p.add_argument('--ant', default='TX/RX', choices=['TX/RX','RX2'])
    a = p.parse_args()
    import uhd
    dev = uhd.usrp.MultiUSRP('type=b200,master_clock_rate=61.44e6,num_recv_frames=1024')
    dev.set_rx_subdev_spec(uhd.usrp.SubdevSpec('A:A'), 0)
    dev.set_rx_rate(61.44e6, 0)
    dev.set_rx_freq(uhd.types.TuneRequest(a.fsrc + 15.36e6), 0)
    dev.set_rx_gain(a.gain, 0)
    dev.set_rx_antenna(a.ant, 0)
    dev.set_rx_bandwidth(56e6, 0)
    import time
    time.sleep(.5)
    args = uhd.usrp.StreamArgs('fc32', 'sc16')
    args.channels = [0]
    rx = dev.get_rx_stream(args)
    md = uhd.types.RXMetadata()
    pre = 61440
    count = 107*pre
    buf = np.zeros((1,count+pre),np.complex64)
    cmd = uhd.types.StreamCMD(uhd.types.StreamMode.num_done)
    cmd.num_samps = count+pre
    cmd.stream_now = True
    rx.issue_stream_cmd(cmd)
    i = 0
    while i < count+pre:
        n = rx.recv(buf[:,i:],md,1.0)
        if n <= 0 or md.error_code != uhd.types.RXMetadataErrorCode.none:
            raise RuntimeError('Capture interrupted. Check the USB link and retry. '+str(md.error_code))
        i += n
    with a.out.open('xb') as f:
        buf[0,pre:].tofile(f)
    print(count, 'complex64 samples')

if __name__ == '__main__':
    main()
