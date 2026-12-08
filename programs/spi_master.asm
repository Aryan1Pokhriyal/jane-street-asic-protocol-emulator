; SPI master mode 0, MSB first. SCK = set pin 1, MOSI = out pin 2, MISO = in pin 3.
    set pins, 0              ; SCK idle low (mode 0)
.wrap_target
    pull block
    set x, 7
bitloop:
    out pins, 1 [1]          ; MOSI setup, MSB first
    set pins, 1 [1]          ; SCK high
    in pins, 1               ; sample MISO while SCK is high
    set pins, 0              ; SCK low
    jmp x--, bitloop
    push block
.wrap
