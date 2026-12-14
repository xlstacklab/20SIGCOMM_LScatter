# LScatter

**Leveraging Ambient LTE Traffic for Ubiquitous Passive Communication**

Zicheng Chi, Xin Liu, Wei Wang, Yao Yao and Ting Zhu · ACM SIGCOMM 2020

[![LScatter demonstration at 761 MHz](media/demo_teaser.gif)](https://xlstacklab.github.io/demo/lscatter/)

**[Watch the hardware demo (3:41)](https://xlstacklab.github.io/demo/lscatter/)** · [Download MP4](https://raw.githubusercontent.com/xlstacklab/20SIGCOMM_LScatter/main/media/demo.mp4) · [English captions](media/demo.en.vtt)

Can a low-power tag send data anytime, anywhere? The video follows an LTE signal from the base station to the tag and receiver. It shows how the tag finds its timing, how it modulates the reflection and how the receiver recovers the bits. The final measurement comes from a separate 100 ms capture.

LScatter sends a tag's data by rotating the phase of a reflected LTE downlink. This repository contains our hardware reproduction and receiver extensions. The prototype uses a digital synchronization circuit on a ZedBoard and adds interference cancellation and low-density parity-check (LDPC) coding.

```text
USRP X300 ── LTE downlink ──────────────────────────────────► USRP B210
                 │                                               ▲
                 ├──► FMCOMMS4 ──► FPGA detector                 │
                 │                     │ trigger                 │
                 │                     ▼                         │
                 │                switch control                 │
                 │                     │                         │
                 └────────────────► RF switch ── reflection ──────┘
```

| Stage | Implementation |
| --- | --- |
| LTE transmitter | [srsRAN patch](x300/pdsch_enodeb.patch) and [X300 launcher](x300/start.sh) |
| Synchronization | [FPGA detector](fpga/bs_pss_det.v), [software model](zed/pssdet_model.py) and [display traces](zed/envstream.py) |
| Switch control | [Triggered playback](fpga/bs_ctrl_trig.v), [pin constraints](fpga/bs_ctrl_late.xdc) and [Vivado integration](fpga/zed.patch) |
| Tag data | [Symbol timing and switch slots](lsc_lib.py), [LDPC encoder and decoder](lsc_fec.py) and [board control](zed/lsc_tag.py) |
| Receiver | [B210 capture](b210/capture.py), [demodulation](b210/lsc_rx.py) and [full-frame evaluation](b210/lsc_block_test.py) |
| Live demo | [Server](b210/live/lsc_live.py) and [single-screen dashboard](b210/live/lsc.html) |

## Check the signal processing without radios

Run these commands from the repository root with Python 3.12. The first generator creates the baseline timing metadata. The second builds the protected, coded waveform used in the demo.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python zed/gen_lsc.py
python lsc_fec.py --protect-sync
python b210/test_lsc_frequency.py -v
```

The tests check the emitted control words, the locations of the two preambles, the subcarrier products and their invariance to common phase rotation. The generated `zed/buffers/lsc_sync_30p72Msps_ctrl_iq_int16.bin` has SHA-256 `a7ede3b36f6f94b7fdc4db1d0c2179ce7cf3700326b5752ae945b1ad9bfaa250`.

## Build the hardware setup

The host runs Linux with UHD and its Python bindings, NumPy, SciPy and pySerial. Use a Python environment that can import the host's UHD package. The board runs Linux with the AD9364 driver, libiio, pyadi-iio and NumPy. The custom FPGA design requires a matching Analog Devices HDL and Vivado toolchain.

Use an isolated RF test environment for these bench settings. Account for both reflected sidebands as well as the full downlink bandwidth. The frequency and gain parameters below describe one setup. Set them for your equipment and permitted test conditions.

### 1. LTE downlink on the X300

The transmitter uses the upstream [srsRAN 4G](https://github.com/srsran/srsRAN_4G) example `pdsch_enodeb`. Install its build prerequisites including UHD, then apply the small patch against the tested commit. The patch exposes the control format indicator and the PDSCH power offset. It enables downlink data on available resources in subframes 0 and 5, including the parts of those subframes outside the synchronization signals.

```bash
export LSC_ROOT="$PWD"
export SRSRAN_DIR="$PWD/../srsRAN_4G"
git clone https://github.com/srsran/srsRAN_4G.git "$SRSRAN_DIR"
git -C "$SRSRAN_DIR" checkout 9d2aac7dcbc65f3bce8b9f1dd77a6fe631fd477a
git -C "$SRSRAN_DIR" apply --check "$LSC_ROOT/x300/pdsch_enodeb.patch"
git -C "$SRSRAN_DIR" apply "$LSC_ROOT/x300/pdsch_enodeb.patch"
cmake -S "$SRSRAN_DIR" -B "$SRSRAN_DIR/build"
cmake --build "$SRSRAN_DIR/build" --target pdsch_enodeb -j4
```

Set `X300_ARGS` to the UHD device string for your X300 and `TX_GAIN` to your chosen transmit gain in dB. The launcher runs in the foreground. Stop it with Ctrl+C.

```bash
export LTE_HZ=761e6
bash x300/start.sh
```

The test downlink used 100 physical resource blocks, 20 MHz bandwidth, MCS 9, CFI 1, P_A of −6 dB and digital amplitude 0.8. This example generates an LTE waveform without requiring a cellular core.

### 2. ZedBoard and FMCOMMS4

Apply the integration patch to [Analog Devices HDL](https://github.com/analogdevicesinc/hdl). It connects the detector to the receive samples, gates the DAC FIFO reads and exposes the switch outputs and debug signals. The design also instantiates the auxiliary energy detector in `bs_edet.v`. Select the LTE detector with `det_sel=1`.

```bash
export HDL_DIR="$PWD/../hdl"
git clone https://github.com/analogdevicesinc/hdl.git "$HDL_DIR"
git -C "$HDL_DIR" checkout d146370c10fdd55156de2bafdd9b24292c01b6e1
git -C "$HDL_DIR" apply --check "$PWD/fpga/zed.patch"
git -C "$HDL_DIR" apply "$PWD/fpga/zed.patch"
cp fpga/bs_*.v fpga/bs_ctrl_late.xdc "$HDL_DIR/projects/fmcomms2/zed/"
make -C "$HDL_DIR/projects/fmcomms2/zed"
```

Use the generated bitstream in the ZedBoard boot image for your board and Linux distribution. The repository supplies the RTL and project changes. The bootloader, Linux image and board-specific device tree come from your board setup. Check the XADC J2 pin assignments and the 2.5 V I/O bank against [the constraints](fpga/bs_ctrl_late.xdc) before connecting the RF switch. The four outputs carry copies of the same control stream.

Connect the detector input to RX A. The AD9364 receives the center 1 MHz of the LTE band. The FPGA computes I² + Q², smooths it with a time constant of 2,048 samples, and tracks the average over about 524,288 samples. A rising crossing at 12/8 of the average triggers playback. The falling threshold is 11/8. The detector waits 4.5 ms before accepting another trigger.

The host communicates over the board's dedicated 115200 baud UART. It expects an authorized board shell with GPIO and register access, the legacy sysfs GPIO mapping in [zed_tag.py](zed/zed_tag.py) and the custom bitstream above. Set `ZED_UART` if the Cypress port does not appear under `/dev/serial/by-id`. The script transfers the control buffer and verifies its checksum. For the recorded 761 MHz setup, the board's unused TX LO is 749 MHz and the RX offset is 12 MHz.

```bash
python zed/lsc_tag.py start --buf lsc_sync --k1 0 --g 0 --gain 14 --src-mhz 761 --center-mhz 749
python zed/lsc_tag.py rate --secs 5
```

The trigger counter should advance about 200 times per second. Run the rate command before the dashboard takes the UART. The board playback process defaults to a 24-hour hold. Use `python zed/lsc_tag.py stop` after stopping the live server to end playback earlier.

### 3. Modulation and coding

Every trigger starts one pass through a cyclic buffer. A rising marker in Q[0] marks the next pass. The FPGA pauses the FIFO until the next trigger. The low four I bits drive four control slots in each 30.72 MHz cycle. The demo maps bit 0 to `1100` and bit 1 to `0011`, a 180° phase rotation. The upper reflection falls at 791.72 MHz for a 761 MHz source.

A 5 ms interval contains 70 OFDM symbols. The tag leaves the secondary and primary synchronization signals (SSS and PSS) free of data and preamble phase rotations. Preamble A follows the PSS in symbol 7. Preamble B ends in symbol 4 before the next SSS. The 66 intervening symbols each carry 1,200 coded bits in the middle of the useful symbol. Timing is measured from the beginning of LTE subframe 0 or 5. The demo uses a calibrated trigger position of 11,696 timing units. Recheck this position after changing the detector or RF path.

We encode a repeatable payload on the host. Each codeword contains 1,056 information bits and 144 parity bits. The tag replays the precomputed control words. The nominal payload rate is 66 × 1,056 / 5 ms = **13.9392 Mb/s**.

### 4. Capture and decode on the B210

The B210 samples at 61.44 MS/s with its center 15.36 MHz above the LTE carrier. A single capture includes the direct downlink and the upper reflection. Use a USB 3 connection and keep the B210 exclusive to one process. Capture a separate calibration interval at the same receiver gain. Each file holds 107 ms of complex64 IQ. Choose new file names for each run.

```bash
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
D=$(mktemp -d)
python b210/capture.py "$D/calibration.iq" --fsrc 761e6 --gain 21
python b210/lsc_block_test.py "$D/calibration.iq" --protect-sync --calibrate "$D/profile.npy"
python b210/capture.py "$D/test.iq" --fsrc 761e6 --gain 21
python b210/lsc_block_test.py "$D/test.iq" --protect-sync --ldpc --frequency --profile "$D/profile.npy"
```

The receiver uses the direct downlink for timing, channel estimation and the forward model. Two known preambles locate the data and estimate the tag clock rate. The frequency decoder takes the FFT of the reflected signal. Its observation for subcarriers k and r is **Yₖ × conj(Yᵣ)**. A common phase rotation cancels in this product.

The solver approximates the joint search in Section 3.3 of the paper. It projects the products onto a bank of modeled references and solves regularized least squares for all 1,200 signs together. It updates the reference model with the first decision. For LTE symbols with cell-specific reference signals, it uses their positions for a single port and physical cell ID 0. Other symbols use modeled references across the active grid.

Parallel interference cancellation subtracts the predicted contribution from neighboring bits and retains every bit. The LDPC decoder uses soft decisions. A failed parity check triggers one further pass using the decoder's soft neighbor estimates. The test payload supplies the ground truth for scoring. The receiver does not use that ground truth to correct bits. Add `--no-feedback` to disable the retry. Omit `--frequency` to run the time-domain comparison.

### 5. Live dashboard

Keep the transmitter and tag running. Start the server in the shell that holds the calibration file.

```bash
python b210/live/lsc_live.py --no-tag --fsrc 761e6 --ant TX/RX --gain 21 \
  --buf lsc_sync --frequency --cancel --profile "$D/profile.npy"
```

Open http://127.0.0.1:8080/ on the receiver host. The dashboard shows the LTE carrier under the title, the resource grid, tag timing, switch decisions and receiver diagnostics. The detector traces use a separate ZedBoard capture and a software model of the FPGA arithmetic. The trigger rate comes from the FPGA counter. The live receiver randomly checks six data symbols per capture by default. The displayed payload rate is nominal. Use the full-frame test to measure delivered bits per second. Stop the dashboard with Ctrl+C before using the UART or B210 from another process.

## Interpret the receiver output

The full-frame test counts delivered payload bits over the scheduled airtime. Its default interval covers 20 consecutive 5 ms half-frames. Each failed codeword costs all 1,056 payload bits in the delivered rate. Its initial hard decisions on the systematic bits still count toward bit error rate. Missing intervals deliver zero bits. The full-frame decoder runs offline.

A separate power check runs before bit decisions. It compares residual power in the unmodulated parts of each symbol to a median reference at the same symbol position. A packet is flagged when one value exceeds four times the reference or three consecutive values exceed 1.5 times their references. This test identifies outliers without attributing them to a particular transmitter. The receiver reports exclusions and misses separately. `delivered_mbps` includes all scheduled time. `clean_mbps` omits the flagged intervals.

The upstream srsRAN and Analog Devices HDL projects retain their respective licenses. This repository includes the project-specific changes, the tag and receiver code, and the offline checks. It omits recorded data, board images and vendor source trees.
