; JTAG / SWD-style bit stream engine. Each TX word carries 8 symbols of 2 bits (LSB first):
; bit0 = TDI, bit1 = TMS. For every symbol: drive TDI/TMS, sample TDO, pulse TCK.
; After 8 symbols the 8 sampled TDO bits are pushed (first sample in bit 8, ISR shifts right).
; Pins: TDI = out pin 0, TMS = out pin 1 (out_base=0, out_cnt=2), TCK = set pin 2, TDO = in pin 3.
    set pins, 0              ; TCK idle low
.wrap_target
    pull block
    set x, 7
symbol:
    out pins, 2 [1]          ; TDI + TMS
    in pins, 1 [1]           ; sample TDO (valid since the last falling edge)
    set pins, 1 [2]          ; TCK high: the TAP samples TMS/TDI
    set pins, 0 [1]          ; TCK low: the TAP updates TDO
    jmp x--, symbol
    push block
.wrap
