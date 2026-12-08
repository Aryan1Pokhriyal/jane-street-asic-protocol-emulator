; SPI slave mode 0, MSB first. CS_N pin 4, SCK pin 5, MOSI pin 6 (in_base=6), MISO = out pin 3.
.wrap_target
    pull block           ; reply byte (MSB first, top byte of the word)
    wait 0 pin 4         ; CS_N low
    set x, 7
bitloop:
    out pins, 1          ; present MISO before SCK rises
    wait 1 pin 5         ; SCK high
    in pins, 1           ; sample MOSI
    wait 0 pin 5         ; SCK low
    jmp x--, bitloop
    wait 1 pin 4         ; CS_N high
    push block
.wrap
