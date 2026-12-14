set_property -dict {PACKAGE_PIN V10 IOSTANDARD LVCMOS33} [get_ports {gpio_bd[27]}]
set_property -dict {PACKAGE_PIN W8  IOSTANDARD LVCMOS33} [get_ports {gpio_bd[28]}]
set_property -dict {PACKAGE_PIN V12 IOSTANDARD LVCMOS33} [get_ports {gpio_bd[29]}]
set_property -dict {PACKAGE_PIN W10 IOSTANDARD LVCMOS33} [get_ports {gpio_bd[30]}]

set_property -dict {PACKAGE_PIN H15 IOSTANDARD LVCMOS25 SLEW FAST DRIVE 8} [get_ports {bs_ctrl_out[0]}]
set_property -dict {PACKAGE_PIN R15 IOSTANDARD LVCMOS25 SLEW FAST DRIVE 8} [get_ports {bs_ctrl_out[1]}]
set_property -dict {PACKAGE_PIN K15 IOSTANDARD LVCMOS25 SLEW FAST DRIVE 8} [get_ports {bs_ctrl_out[2]}]
set_property -dict {PACKAGE_PIN J15 IOSTANDARD LVCMOS25 SLEW FAST DRIVE 8} [get_ports {bs_ctrl_out[3]}]

# packet-start marker (debug): PMOD JB1 (W12; Y11 is JA1, taken by spi_udc_csn_tx)
set_property -dict {PACKAGE_PIN W12 IOSTANDARD LVCMOS33} [get_ports bs_marker_out]
# trigger input from the Pico (GP15): PMOD JB2, pulled down when nothing drives it
set_property -dict {PACKAGE_PIN W11 IOSTANDARD LVCMOS33 PULLDOWN true} [get_ports bs_trig_in]
set_false_path -from [get_ports bs_trig_in]
