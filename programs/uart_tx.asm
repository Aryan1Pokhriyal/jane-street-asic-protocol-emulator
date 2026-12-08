; UART transmitter, 8N1, 8 clocks per bit. pincfg: out/set base 0, count 1, OSR shifts right.
.wrap_target
    pull block
    set x, 7
    set pins, 0 [7]      ; start bit (8 ticks)
bitloop:
    out pins, 1 [6]      ; data bit, LSB first (7 + 1 ticks)
    jmp x--, bitloop
    set pins, 1 [7]      ; stop bit
.wrap
