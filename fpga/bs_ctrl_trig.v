`timescale 1ns / 1ps
// 2026-12-11: contains bs_edet (pipelined v3) + bs_pss_det v2 (LScatter sync circuit, chosen by det_sel) + debug readback v2. Vivado IP cache keys on this file only: change this line when bs_edet.v or bs_pss_det.v changes.
// bs_ctrl_trig: switch-control bits from the low 4 bits of the AD9364 TX samples,
// played once per external trigger.
//
// Same data path as bs_ctrl_lsb (4 control bits in I[3:0], packet-start marker in Q[0],
// DDR output on l_clk, 4 slots per TX sample), with one change: the DMA stream only
// advances while a run is active. The block gates the DAC FIFO read strobes
// (axi_ad9361/dac_valid_* -> axi_ad9361_dac_fifo/dout_valid_*):
//
//   idle : no FIFO reads, the switch is held closed (bits 11), the DMA waits.
//   trig : a rising edge on trig_in (async, PMOD JB2) arms a run; the next TX sample
//          slot starts it.
//   run  : FIFO reads pass, the samples play out as in bs_ctrl_lsb, until the FIFO
//          output shows a marker sample (Q[0] = 1) right after a sample without one,
//          i.e. the start of the next cycle of the cyclic buffer. That sample is not
//          played; the run ends and the sample waits on the bus for the next trigger.
//
// So each trigger plays the cyclic buffer exactly once. The marker may span several
// samples (the LoRa->X buffers use 5 us = 220 samples) as long as it starts at
// sample 0 and appears once per buffer.
// The first trigger after the DMA starts plays one stale sample and stops (the bus
// does not hold sample 0 yet); every later trigger plays the full buffer.
//
// Trigger to first played sample: 2-3 l_clk cycles of synchronizer plus at most one
// TX sample period (fixed up to one sample, 22.7 ns at 44 MS/s). Calibrate the rest.
//
// Ports (ADI hdl_2023_r2 projects/fmcomms2/zed):
//   clk           <- axi_ad9361/l_clk
//   dac_valid_*   <- axi_ad9361/dac_valid_{i0,q0,i1,q1}
//   fifo_valid_*  -> axi_ad9361_dac_fifo/dout_valid_{0,1,2,3}
//   dac_enable    <- axi_ad9361/dac_enable_i0
//   dac_data_i/q  <- axi_ad9361_dac_fifo/dout_data_0 / dout_data_1
//   trig_in       <- PMOD JB2 (W11), driven by the Pico (GP15)
//   ctrl_out      -> XADC J2 DIO x4 (2.5 V) -> ADG901 IN
//   marker_out    -> PMOD JB1 (W12), high for the sample that carries the marker (debug)

module bs_ctrl_trig #(
    parameter integer N_OUT = 4
) (
    input  wire             clk,
    input  wire             dac_valid_i0,
    input  wire             dac_valid_q0,
    input  wire             dac_valid_i1,
    input  wire             dac_valid_q1,
    output wire             fifo_valid_0,
    output wire             fifo_valid_1,
    output wire             fifo_valid_2,
    output wire             fifo_valid_3,
    input  wire             dac_enable,
    input  wire [15:0]      dac_data_i,
    input  wire [15:0]      dac_data_q,
    input  wire             trig_in,
    output wire [N_OUT-1:0] ctrl_out,
    output reg              marker_out,
    // 2026-11-22: internal trigger from an energy detector on the RX samples (bs_edet.v), the stand-in for a
    // real tag's frame detector. det_cfg = {thr_sel[2:0], enable} from PS EMIO gpio_o[54:51]; det_cnt (number
    // of detector triggers, wraps) goes back on gpio_i[63:55]. JB2 still works; the two triggers are OR-ed.
    input  wire             adc_valid,
    input  wire [15:0]      adc_i,
    input  wire [15:0]      adc_q,
    input  wire [3:0]       det_cfg,
    // 2026-12-11: det_sel = 0 -> bs_edet (fixed-threshold energy detector), 1 -> bs_pss_det (LTE sync circuit:
    // envelope, RC filter, average, comparator; det_cfg[3:1] then picks its RC constant and comparator ratio)
    input  wire             det_sel,
    output wire [8:0]       det_cnt,
    // debug readback (PS EMIO): dbg_flags = {dac_enable, active, trig_pend, run};
    // dbg_word = 9-bit slice chosen by dbg_sel: 0 detector triggers, 1 runs started, 2/3/4 samples played [8:0]/[17:9]/[26:18],
    // 5/6/7 played samples whose control nibble is not idle (4'hF) [8:0]/[17:9]/[26:18]
    output wire [3:0]       dbg_flags,
    input  wire [2:0]       dbg_sel,
    output reg  [8:0]       dbg_word = 9'd0
);
    reg  [8:0]  run_cnt = 9'd0;
    reg  [26:0] played  = 27'd0;
    reg  [26:0] nonidle = 27'd0;
    (* ASYNC_REG = "TRUE" *) reg [2:0] sel_m1 = 3'd0;
    (* ASYNC_REG = "TRUE" *) reg [2:0] sel_m2 = 3'd0;
    always @(posedge clk) begin
        sel_m1 <= dbg_sel;
        sel_m2 <= sel_m1;
        case (sel_m2)
            3'd0: dbg_word <= det_cnt;
            3'd1: dbg_word <= run_cnt;
            3'd2: dbg_word <= played[8:0];
            3'd3: dbg_word <= played[17:9];
            3'd4: dbg_word <= played[26:18];
            3'd5: dbg_word <= nonidle[8:0];
            3'd6: dbg_word <= nonidle[17:9];
            default: dbg_word <= nonidle[26:18];
        endcase
    end

    (* ASYNC_REG = "TRUE" *) reg [3:0] cfg_m1 = 4'd0;
    (* ASYNC_REG = "TRUE" *) reg [3:0] cfg_m2 = 4'd0;
    always @(posedge clk) begin
        cfg_m1 <= det_cfg;
        cfg_m2 <= cfg_m1;
    end

    (* ASYNC_REG = "TRUE" *) reg sel_d1 = 1'b0;
    (* ASYNC_REG = "TRUE" *) reg sel_d2 = 1'b0;
    always @(posedge clk) begin
        sel_d1 <= det_sel;
        sel_d2 <= sel_d1;
    end

    wire       trig_e, trig_p, cmp_p;
    wire [8:0] cnt_e, cnt_p;
    bs_edet u_edet (
        .clk      (clk),
        .adc_valid(adc_valid),
        .adc_i    (adc_i),
        .adc_q    (adc_q),
        .enable   (cfg_m2[0] & ~sel_d2),
        .thr_sel  (cfg_m2[3:1]),
        .trig     (trig_e),
        .count    (cnt_e)
    );
    bs_pss_det u_pss (
        .clk      (clk),
        .adc_valid(adc_valid),
        .adc_i    (adc_i),
        .adc_q    (adc_q),
        .enable   (cfg_m2[0] & sel_d2),
        .thr_sel  (cfg_m2[3:1]),
        .trig     (trig_p),
        .count    (cnt_p),
        .cmp      (cmp_p)
    );
    wire trig_int = sel_d2 ? trig_p : trig_e;
    assign det_cnt = sel_d2 ? cnt_p : cnt_e;

    (* ASYNC_REG = "TRUE" *) reg trig_m1 = 1'b0;
    (* ASYNC_REG = "TRUE" *) reg trig_m2 = 1'b0;
    reg trig_m3   = 1'b0;
    wire trig_rise = (trig_m2 & ~trig_m3) | trig_int;
    reg trig_pend = 1'b0;
    reg run       = 1'b0;
    reg active    = 1'b0;     // the sample latched last is being played
    reg last_mk   = 1'b0;     // marker bit of the sample latched last

    reg  [3:0] nibble   = 4'b1111;
    reg  [1:0] ddr_bits = 2'b11;

    // take the FIFO head on this TX sample slot?
    wire take = run ? ~(dac_data_q[0] & ~last_mk) : trig_pend;
    assign dbg_flags = {dac_enable, active, trig_pend, run};

    assign fifo_valid_0 = dac_valid_i0 & take;
    assign fifo_valid_1 = dac_valid_q0 & take;
    assign fifo_valid_2 = dac_valid_i1 & take;
    assign fifo_valid_3 = dac_valid_q1 & take;

    always @(posedge clk) begin
        trig_m1 <= trig_in;
        trig_m2 <= trig_m1;
        trig_m3 <= trig_m2;

        if (dac_valid_i0) begin
            if (take) begin
                if (~run) run_cnt <= run_cnt + 9'd1;
                played <= played + 27'd1;
                if (dac_data_i[3:0] != 4'hF) nonidle <= nonidle + 27'd1;
                nibble     <= dac_data_i[3:0];
                ddr_bits   <= dac_enable ? dac_data_i[3:2] : 2'b11;
                marker_out <= dac_enable & dac_data_q[0];
                last_mk    <= dac_data_q[0];
                run        <= 1'b1;
                trig_pend  <= 1'b0;
                active     <= 1'b1;
            end else begin
                nibble     <= 4'b1111;
                ddr_bits   <= 2'b11;
                marker_out <= 1'b0;
                run        <= 1'b0;
                active     <= 1'b0;
                if (trig_rise) trig_pend <= 1'b1;
            end
        end else begin
            ddr_bits <= (active & dac_enable) ? nibble[1:0] : 2'b11;
            if (trig_rise & ~run) trig_pend <= 1'b1;
        end
    end

    // SAME_EDGE: D1 in the high half of clk, D2 in the low half
    genvar k;
    generate
        for (k = 0; k < N_OUT; k = k + 1) begin : g_out
            ODDR #(
                .DDR_CLK_EDGE("SAME_EDGE"),
                .INIT(1'b1),
                .SRTYPE("SYNC")
            ) ctrl_oddr (
                .Q (ctrl_out[k]),
                .C (clk),
                .CE(1'b1),
                .D1(ddr_bits[1]),
                .D2(ddr_bits[0]),
                .R (1'b0),
                .S (1'b0)
            );
        end
    endgenerate

endmodule
