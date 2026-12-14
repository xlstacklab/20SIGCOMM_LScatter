`timescale 1ns / 1ps
// bs_pss_det: the LScatter sync circuit (SIGCOMM'20, Fig. 7) on the AD9364 RX samples of the ZedBoard tag
// (LScatter reproduction, 2026-12-11). Same ports as bs_edet, so bs_ctrl_trig uses either.
//
// The paper's tag finds the LTE primary sync signal with: matching network -> diode + RC filter (envelope) ->
// averaging circuit -> voltage comparator -> one bit into the tag's FPGA. Here:
//   matching network   the AD9364 front end, set by software to about 1 MHz at the LTE carrier centre
//   diode + RC         p = I^2 + Q^2;  E += (p*256 - E) >>> K1          (time constant 2^K1 samples)
//   averaging circuit  every 64 samples:  S += (E - S) >>> 13           (time constant 2^19 samples)
//   comparator         high when 8*E > G*S, low again when 8*E < (G-1)*S   (G*S by shifts and adds, one add per clk)
//   tag logic          a rising edge of the comparator = sync signal; one trigger pulse, then no trigger for
//                      HOLD samples (the sync signal comes every 5 ms, so the tag ignores the 4.5 ms after one)
//
// thr_sel[2]   K1: 0 -> 11 (66.7 us at 30.72 MS/s), 1 -> 12 (133 us)
// thr_sel[1:0] G:  0 -> 12/8, 1 -> 13/8, 2 -> 14/8, 3 -> 16/8
//
// Bit-exact software model: zed/pssdet_model.py (when adc_valid comes at most every
// second clk cycle, which holds for this board: l_clk = 2 x sample rate).

module bs_pss_det #(
    parameter integer HOLD = 138240      // 4.5 ms at 30.72 MS/s
) (
    input  wire        clk,
    input  wire        adc_valid,
    input  wire [15:0] adc_i,
    input  wire [15:0] adc_q,
    input  wire        enable,
    input  wire [2:0]  thr_sel,
    output reg         trig  = 1'b0,
    output reg  [8:0]  count = 9'd0,
    output reg         cmp   = 1'b0       // comparator output (debug)
);

    reg  signed [11:0] si = 12'sd0, sq = 12'sd0;       // stage 1: registered sample
    reg  [23:0] pi = 24'd0, pq = 24'd0;                // stage 2: squares
    reg  [23:0] p = 24'd0;                             // stage 3: I^2 + Q^2 (at most 2^23)
    reg  v1 = 1'b0;

    reg  signed [33:0] E = 34'sd0;                     // envelope, 8 fractional bits (at most 2^31)
    reg  signed [33:0] dE = 34'sd0;
    reg  signed [33:0] S = 34'sd0;                     // average, same scale
    reg  signed [33:0] dS = 34'sd0;
    reg  [5:0]  div = 6'd0;
    reg         s_upd = 1'b0, s_upd2 = 1'b0;
    reg  [37:0] t12 = 38'd0, addg = 38'd0;             // 12*S and (G-12)*S
    reg  [37:0] thr_hi = 38'd0, thr_lo = 38'd0;        // G*S and (G-1)*S
    reg         s_upd3 = 1'b0, s_upd4 = 1'b0;
    reg         above = 1'b0, below = 1'b0;

    wire        k1_12 = thr_sel[2];
    reg  [1:0]  gsel = 2'd1;                           // G = 12, 13, 14, 16
    always @(posedge clk) gsel <= thr_sel[1:0];

    wire [36:0] e8 = {E[33:0], 3'b000};                // 8*E (E is never negative)

    always @(posedge clk) begin
        v1     <= adc_valid;
        s_upd  <= 1'b0;
        s_upd2 <= s_upd;
        if (adc_valid) begin
            si <= adc_i[11:0];
            sq <= adc_q[11:0];
            pi <= si * si;
            pq <= sq * sq;
            p  <= pi + pq;
            dE <= $signed({2'b00, p, 8'd0}) - E;       // first half of the envelope update
            div <= div + 6'd1;
            above <= e8 > thr_hi[36:0];
            below <= e8 < thr_lo[36:0];
        end
        if (v1) begin                                  // second half, one clk later
            E <= E + (k1_12 ? (dE >>> 12) : (dE >>> 11));
            if (div == 6'd0) begin
                dS    <= E - S;
                s_upd <= 1'b1;
            end
        end
        if (s_upd)
            S <= S + (dS >>> 13);
        s_upd3 <= s_upd2;
        s_upd4 <= s_upd3;
        if (s_upd2) begin                              // every stage of the threshold is one add, so it fits one clk
            t12 <= {1'b0, S[33:0], 3'b000} + {2'b00, S[33:0], 2'b00};
            case (gsel)
                2'd0: addg <= 38'd0;
                2'd1: addg <= {4'b0000, S[33:0]};
                2'd2: addg <= {3'b000, S[33:0], 1'b0};
                default: addg <= {2'b00, S[33:0], 2'b00};
            endcase
        end
        if (s_upd3) thr_hi <= t12 + addg;
        if (s_upd4) thr_lo <= thr_hi - {4'b0000, S[33:0]};
    end

    reg [17:0] hold = 18'd0;
    always @(posedge clk) begin
        trig <= 1'b0;
        if (adc_valid) begin
            if (hold != 18'd0)
                hold <= hold - 18'd1;
            if (!cmp && above) begin
                cmp <= 1'b1;
                if (enable && hold == 18'd0) begin
                    trig  <= 1'b1;
                    count <= count + 9'd1;
                    hold  <= HOLD[17:0];
                end
            end else if (cmp && below) begin
                cmp <= 1'b0;
            end
        end
    end

endmodule
