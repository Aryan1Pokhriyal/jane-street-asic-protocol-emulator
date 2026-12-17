; SPI master mode 3 (CPOL=1, CPHA=1), MSB first. SCK = set pin 1, MOSI = out pin 2, MISO = in pin 3.
; Data changes on the leading (falling) edge and is sampled on the trailing (rising) edge.
    set pins, 1              ; SCK idle high
.wrap_target
    pull block
    set x, 7
bitloop:
    set pins, 0 [3]          ; leading edge
    out pins, 1 [3]          ; MOSI changes
    set pins, 1              ; trailing edge: slave samples MOSI
    in pins, 1 [1]           ; master samples MISO
    jmp x--, bitloop
    push block
.wrap
