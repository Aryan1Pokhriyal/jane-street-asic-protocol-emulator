; UART receiver, 8N1, 8 clocks per bit. RX on pin 3 (in_base=3), ISR shifts right; byte is in bits [15:8].
.wrap_target
    wait 0 pin 3         ; start bit
    set x, 7 [10]        ; move to the middle of data bit 0
bitloop:
    in pins, 1 [6]       ; sample, 8 ticks per bit
    jmp x--, bitloop
    wait 1 pin 3         ; stop bit / idle
    push block
.wrap
