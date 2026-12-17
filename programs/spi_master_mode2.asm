; SPI master mode 2 (CPOL=1, CPHA=0), MSB first. SCK = set pin 1, MOSI = out pin 2, MISO = in pin 3.
; Data is set up before the leading (falling) edge and sampled on it.
    set pins, 1              ; SCK idle high
.wrap_target
    pull block
    set x, 7
bitloop:
    out pins, 1 [3]          ; MOSI setup
    set pins, 0 [3]          ; leading edge: slave samples MOSI
    in pins, 1               ; master samples MISO
    set pins, 1              ; trailing edge: slave shifts MISO
    jmp x--, bitloop
    push block
.wrap
