<a id="english"></a>

# LScatter

**Leveraging Ambient LTE Traffic for Ubiquitous Passive Communication**

Zicheng Chi, Xin Liu, Wei Wang, Yao Yao and Ting Zhu · ACM SIGCOMM 2020

Language: [English](#english) | [中文](#chinese)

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

## License

This repository is released under the MIT License. See [LICENSE](LICENSE). The upstream srsRAN and Analog Devices HDL projects retain their respective licenses. This repository includes the project-specific changes, the tag and receiver code, and the offline checks. It omits recorded data, board images and vendor source trees.

---

<a id="chinese"></a>

# LScatter

**Leveraging Ambient LTE Traffic for Ubiquitous Passive Communication**

Zicheng Chi, Xin Liu, Wei Wang, Yao Yao and Ting Zhu · ACM SIGCOMM 2020

语言： [English](#english) | [中文](#chinese)

**[观看硬件演示视频（3:41）](https://xlstacklab.github.io/demo/lscatter/)** · [下载 MP4](https://raw.githubusercontent.com/xlstacklab/20SIGCOMM_LScatter/main/media/demo.mp4) · [英文字幕](media/demo.en.vtt)

低功耗标签能不能随时随地发数据？视频跟着一路 LTE 信号，从基站到标签再到接收机，展示标签怎么找到定时、怎么调制反射信号、接收机怎么恢复比特。最后的测量结果来自另外单独录的一段 100 ms 信号。

LScatter 通过旋转反射的 LTE 下行信号的相位来发送标签数据。本仓库是我们的硬件复现和接收端扩展。原型在 ZedBoard 上用数字同步电路，并加入了干扰消除和低密度奇偶校验（LDPC）编码。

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

| 环节 | 实现 |
| --- | --- |
| LTE 发射 | [srsRAN 补丁](x300/pdsch_enodeb.patch)和 [X300 启动脚本](x300/start.sh) |
| 同步 | [FPGA 检测器](fpga/bs_pss_det.v)、[软件模型](zed/pssdet_model.py)和[显示用波形](zed/envstream.py) |
| 开关控制 | [触发回放](fpga/bs_ctrl_trig.v)、[管脚约束](fpga/bs_ctrl_late.xdc)和 [Vivado 集成](fpga/zed.patch) |
| 标签数据 | [符号定时和开关时隙](lsc_lib.py)、[LDPC 编解码](lsc_fec.py)和[板子控制](zed/lsc_tag.py) |
| 接收端 | [B210 采集](b210/capture.py)、[解调](b210/lsc_rx.py)和[整帧评估](b210/lsc_block_test.py) |
| 实时演示 | [服务器](b210/live/lsc_live.py)和[单屏仪表盘](b210/live/lsc.html) |

## 不接射频，先检查信号处理

在仓库根目录用 Python 3.12 运行下面的命令。第一个生成器产生基准定时元数据，第二个生成演示用的、带保护和编码的波形。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python zed/gen_lsc.py
python lsc_fec.py --protect-sync
python b210/test_lsc_frequency.py -v
```

测试检查输出的控制字、两个前导的位置、子载波乘积，以及这些乘积不受公共相位旋转影响。生成的 `zed/buffers/lsc_sync_30p72Msps_ctrl_iq_int16.bin` 的 SHA-256 是 `a7ede3b36f6f94b7fdc4db1d0c2179ce7cf3700326b5752ae945b1ad9bfaa250`。

## 搭建硬件

主机跑 Linux，装 UHD 及其 Python 绑定、NumPy、SciPy 和 pySerial，所用的 Python 环境要能导入主机的 UHD 包。板子跑 Linux，带 AD9364 驱动、libiio、pyadi-iio 和 NumPy。自定义的 FPGA 设计需要对应版本的 Analog Devices HDL 和 Vivado 工具链。

这些实验台设置请在隔离的射频测试环境里使用，要同时考虑两个反射边带和整个下行带宽。下面的频率和增益参数只是其中一套设置，请按你的设备和允许的测试条件来设。

### 1. X300 上的 LTE 下行

发射端用上游 [srsRAN 4G](https://github.com/srsran/srsRAN_4G) 的示例 `pdsch_enodeb`。先装好它的编译依赖（包括 UHD），再在测试过的提交上打这个小补丁。补丁开放了控制格式指示和 PDSCH 功率偏移，并让子帧 0 和 5 的空闲资源上也发下行数据，包括这两个子帧里同步信号以外的部分。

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

把 `X300_ARGS` 设成你的 X300 的 UHD 设备字符串，`TX_GAIN` 设成你选的发射增益（dB）。启动脚本在前台运行，用 Ctrl+C 停止。

```bash
export LTE_HZ=761e6
bash x300/start.sh
```

测试用的下行是 100 个物理资源块、20 MHz 带宽、MCS 9、CFI 1、P_A 为 −6 dB、数字幅度 0.8。这个示例不需要蜂窝核心网就能生成 LTE 波形。

### 2. ZedBoard 和 FMCOMMS4

把集成补丁打到 [Analog Devices HDL](https://github.com/analogdevicesinc/hdl) 上。它把检测器接到接收采样上，控制 DAC FIFO 的读取，并引出开关输出和调试信号。设计里还例化了 `bs_edet.v` 里的辅助能量检测器。用 `det_sel=1` 选择 LTE 检测器。

```bash
export HDL_DIR="$PWD/../hdl"
git clone https://github.com/analogdevicesinc/hdl.git "$HDL_DIR"
git -C "$HDL_DIR" checkout d146370c10fdd55156de2bafdd9b24292c01b6e1
git -C "$HDL_DIR" apply --check "$PWD/fpga/zed.patch"
git -C "$HDL_DIR" apply "$PWD/fpga/zed.patch"
cp fpga/bs_*.v fpga/bs_ctrl_late.xdc "$HDL_DIR/projects/fmcomms2/zed/"
make -C "$HDL_DIR/projects/fmcomms2/zed"
```

把生成的比特流放进适合你的板子和 Linux 发行版的 ZedBoard 启动镜像。本仓库提供 RTL 和工程改动；bootloader、Linux 镜像和板子专用的设备树来自你自己的板子配置。接射频开关之前，先对照[约束文件](fpga/bs_ctrl_late.xdc)检查 XADC J2 的管脚分配和 2.5 V I/O bank。四个输出是同一路控制信号的副本。

检测器输入接 RX A。AD9364 接收 LTE 频带中间的 1 MHz。FPGA 计算 I² + Q²，用 2,048 个采样的时间常数平滑，并在大约 524,288 个采样上跟踪平均值。上升越过平均值的 12/8 时触发回放，下降门限是 11/8。检测器触发后要等 4.5 ms 才接受下一次触发。

主机通过板子专用的 115200 波特 UART 通信。它需要一个有权限的板上 shell，能访问 GPIO 和寄存器，用 [zed_tag.py](zed/zed_tag.py) 里旧版 sysfs 的 GPIO 编号，并且板子跑的是上面的自定义比特流。如果 Cypress 串口没有出现在 `/dev/serial/by-id` 下，就设置 `ZED_UART`。脚本会传输控制缓冲并核对它的校验和。在录视频用的 761 MHz 设置里，板子没用到的 TX 本振是 749 MHz，RX 偏移是 12 MHz。

```bash
python zed/lsc_tag.py start --buf lsc_sync --k1 0 --g 0 --gain 14 --src-mhz 761 --center-mhz 749
python zed/lsc_tag.py rate --secs 5
```

触发计数器应该每秒增加约 200 次。请在仪表盘占用 UART 之前运行 rate 命令。板上回放进程默认保持 24 小时；停掉实时服务器后，可以用 `python zed/lsc_tag.py stop` 提前结束回放。

### 3. 调制和编码

每次触发从头播放一遍循环缓冲，Q[0] 上的上升标记表示下一遍的开始，FPGA 暂停 FIFO 直到下一次触发。I 的低四位在每个 30.72 MHz 周期里驱动四个控制时隙。演示里比特 0 映射为 `1100`，比特 1 映射为 `0011`，也就是相位旋转 180°。761 MHz 的源对应的上反射在 791.72 MHz。

每 5 ms 有 70 个 OFDM 符号。标签在辅同步信号和主同步信号（SSS 和 PSS）上不放数据，也不做前导的相位旋转。前导 A 在 PSS 之后的符号 7；前导 B 在下一个 SSS 之前的符号 4 结束。中间的 66 个符号各在有用符号的中间部分承载 1,200 个编码比特。定时从 LTE 子帧 0 或 5 的开头算起。演示用的是校准过的触发位置 11,696 个定时单位；改了检测器或射频通路之后要重新检查这个位置。

我们在主机上对一段可重复的负载编码。每个码字有 1,056 个信息比特和 144 个校验比特。标签回放预先算好的控制字。名义负载速率是 66 × 1,056 / 5 ms = **13.9392 Mb/s**。

### 4. 在 B210 上采集和解码

B210 以 61.44 MS/s 采样，中心频率比 LTE 载波高 15.36 MHz，一次采集同时包含直达下行和上反射。用 USB 3 连接，B210 同一时间只给一个进程用。用同样的接收增益另外采一段校准信号。每个文件是 107 ms 的 complex64 IQ。每次运行用新的文件名。

```bash
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
D=$(mktemp -d)
python b210/capture.py "$D/calibration.iq" --fsrc 761e6 --gain 21
python b210/lsc_block_test.py "$D/calibration.iq" --protect-sync --calibrate "$D/profile.npy"
python b210/capture.py "$D/test.iq" --fsrc 761e6 --gain 21
python b210/lsc_block_test.py "$D/test.iq" --protect-sync --ldpc --frequency --profile "$D/profile.npy"
```

接收端用直达下行做定时、信道估计和前向模型。两个已知前导用来定位数据并估计标签时钟速率。频域解码器对反射信号做 FFT，它对子载波 k 和 r 的观测量是 **Yₖ × conj(Yᵣ)**，公共相位旋转在这个乘积里抵消。

求解器近似论文 3.3 节的联合搜索：把这些乘积投影到一组建模的参考上，用正则化最小二乘一起解出全部 1,200 个符号，再用第一次判决更新参考模型。对带小区专用参考信号的 LTE 符号，按单端口、物理小区 ID 0 使用这些参考信号的位置；其他符号在整个活动网格上使用建模的参考。

并行干扰消除减去相邻比特的预测贡献，每个比特都保留。LDPC 解码器用软判决。校验失败时，用解码器对相邻比特的软估计再跑一遍。测试负载只提供计分用的真值，接收端不用它来纠正比特。加 `--no-feedback` 关掉这次重试；去掉 `--frequency` 跑时域的对比。

### 5. 实时仪表盘

保持发射机和标签在运行。在保存了校准文件的那个 shell 里启动服务器。

```bash
python b210/live/lsc_live.py --no-tag --fsrc 761e6 --ant TX/RX --gain 21 \
  --buf lsc_sync --frequency --cancel --profile "$D/profile.npy"
```

在接收主机上打开 http://127.0.0.1:8080/ 。仪表盘在标题下显示 LTE 载波，还显示资源网格、标签定时、开关判决和接收端诊断。检测器波形来自 ZedBoard 的另一次采集和 FPGA 运算的软件模型，触发率来自 FPGA 计数器。实时接收端默认每次采集随机检查六个数据符号。显示的负载速率是名义值；要测实际送达的比特率，请用整帧测试。在别的进程使用 UART 或 B210 之前，先用 Ctrl+C 停掉仪表盘。

## 怎么看接收端输出

整帧测试按排定的发送时间统计送达的负载比特，默认区间覆盖连续 20 个 5 ms 半帧。每个失败的码字在送达速率里损失全部 1,056 个负载比特，但它系统比特的初次硬判决仍计入误码率。缺失的区间送达 0 比特。整帧解码器离线运行。

比特判决之前还有一项独立的功率检查：把每个符号中未调制部分的残余功率，和同一符号位置的中位数参考比较。只要一个值超过参考的 4 倍，或者连续三个值超过各自参考的 1.5 倍，这个包就被标记。这项检查只找出异常值，不判断是哪台发射机造成的。接收端把被排除的和漏掉的分开报告。`delivered_mbps` 包括全部排定的时间，`clean_mbps` 不算被标记的区间。

## 许可证

本仓库使用 MIT License 发布。详见 [LICENSE](LICENSE)。上游的 srsRAN 和 Analog Devices HDL 项目保留各自的许可证。本仓库包含项目专用的改动、标签和接收端代码，以及离线检查；不包含录制的数据、板子镜像和厂商的源代码树。
