`timescale 1ns / 1ps
// bs_edet: energy detector on the AD9364 RX samples (RXB), the stand-in for a real tag's frame detector
// (X5 STENTOR test rig, 2026-11-22; not part of the paper's design).
//
// A real backscatter tag finds the start of the excitation frame with an envelope detector. This block does the
// same on the RX samples: e[n] = sum of |x|^2 over the last 8 samples (182 ns at 44 MS/s); the first sample with
// e[n] above the threshold fires one trigger pulse (the tag starts its buffer). Then it holds off for 5 ms (longer
// than one source frame, so a frame triggers once), and re-arms only after e[n] has stayed below half the
// threshold for 10 us.
//
// Threshold: thr_sel picks the per-sample power (dB below ADC full scale, 2048 for the 12-bit samples):
//   0: -16, 1: -19, 2: -22, 3: -25, 4: -28, 5: -31, 6: -34, 7: -37 dBFS.
// The RX gain is set so that the wanted source's frames sit near -10 dBFS; weaker frames of other devices stay
// below the threshold, as they would for a real detector's sensitivity.
//
// Ports:
//   clk        axi_ad9361/l_clk
//   adc_valid  axi_ad9361/adc_valid_i0 (one strobe per RX sample)
//   adc_i/q    axi_ad9361/adc_data_i0 / adc_data_q0 (12-bit samples, sign-extended to 16)
//   enable     detector on (PS EMIO gpio_o[51]); off: no triggers
//   thr_sel    PS EMIO gpio_o[54:52]
//   trig       one l_clk pulse per detected frame
//   count      triggers so far (wraps), read back on PS EMIO gpio_i[63:55]

module bs_edet (
    input  wire        clk,
    input  wire        adc_valid,
    input  wire [15:0] adc_i,
    input  wire [15:0] adc_q,
    input  wire        enable,
    input  wire [2:0]  thr_sel,
    output reg         trig  = 1'b0,
    output reg  [8:0]  count = 9'd0
);

    localparam integer HOLD  = 220000;   // 5 ms of samples at 44 MS/s
    localparam integer QUIET = 440;      // 10 us

    // pipelined so every stage fits the 4 ns the ADI project allows for l_clk (rx_clk constraint); all stages
    // advance on adc_valid, so the latency is a fixed number of samples
    reg  signed [11:0] si = 12'sd0, sq = 12'sd0;       // stage 1: registered sample
    reg  [23:0] pi = 24'd0, pq = 24'd0;                // stage 2: squares (one DSP each)
    reg  [23:0] p = 24'd0;                             // stage 3: |x|^2 <= 2 * 2^22
    reg  [23:0] ph0 = 0, ph1 = 0, ph2 = 0, ph3 = 0, ph4 = 0, ph5 = 0, ph6 = 0, ph7 = 0;
    reg  signed [25:0] dlt = 26'sd0;                   // stage 4: p - p(8 samples earlier)
    reg  [26:0] e = 27'd0;                             // stage 5: sum of the last 8 values of p
    reg  [26:0] thr = 27'd0;
    reg  [26:0] thr_half = 27'd0;
    reg         above = 1'b0, above_half = 1'b0;       // stage 6: comparisons, registered for timing

    always @(posedge clk) begin
        case (thr_sel)                   // 8 * 2048^2 * 10^(dBFS/10)
            3'd0: thr <= 27'd842866;
            3'd1: thr <= 27'd422438;
            3'd2: thr <= 27'd211716;
            3'd3: thr <= 27'd106109;
            3'd4: thr <= 27'd53181;
            3'd5: thr <= 27'd26653;
            3'd6: thr <= 27'd13358;
            default: thr <= 27'd6695;
        endcase
        thr_half <= thr >> 1;
        if (adc_valid) begin
            si  <= adc_i[11:0];
            sq  <= adc_q[11:0];
            pi  <= si * si;
            pq  <= sq * sq;
            p   <= pi + pq;
            ph0 <= p;   ph1 <= ph0; ph2 <= ph1; ph3 <= ph2;
            ph4 <= ph3; ph5 <= ph4; ph6 <= ph5; ph7 <= ph6;
            dlt <= $signed({2'b00, p}) - $signed({2'b00, ph7});
            e   <= e + {{1{dlt[25]}}, dlt};
            above      <= e > thr;
            above_half <= e > thr_half;
        end
    end

    localparam [1:0] ARM = 2'd0, HOLDS = 2'd1, QUIETS = 2'd2;
    reg [1:0]  st    = ARM;
    reg [17:0] hold  = 18'd0;
    reg [8:0]  quiet = 9'd0;

    always @(posedge clk) begin
        trig <= 1'b0;
        if (adc_valid) begin
            case (st)
                ARM: begin
                    if (enable && above) begin
                        trig  <= 1'b1;
                        count <= count + 9'd1;
                        st    <= HOLDS;
                        hold  <= HOLD[17:0];
                    end
                end
                HOLDS: begin
                    hold <= hold - 18'd1;
                    if (hold == 18'd0) begin
                        st    <= QUIETS;
                        quiet <= QUIET[8:0];
                    end
                end
                default: begin   // QUIETS
                    if (above_half)
                        quiet <= QUIET[8:0];
                    else if (quiet == 9'd0)
                        st <= ARM;
                    else
                        quiet <= quiet - 9'd1;
                end
            endcase
        end
    end

endmodule
