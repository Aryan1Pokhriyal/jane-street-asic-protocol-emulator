; I2C master: START, one byte, read ACK, STOP. SDA = pin 8 (out/in), SCL = pin 9 (set), open-drain via pin directions.
    mov pins, null           ; SDA output value = 0 (we only ever pull low)
    set pins, 0              ; SCL output value = 0
.wrap_target
    pull block
    mov osr, !osr            ; inverted data: 1 => drive SDA low
    mov pindirs, !null [3]   ; START: SDA low while SCL high
    set pindirs, 1 [3]       ; SCL low
    set x, 7
bitloop:
    out pindirs, 1 [1]       ; SDA (open-drain), MSB first
    set pindirs, 0 [3]       ; SCL released (high)
    set pindirs, 1 [1]       ; SCL low
    jmp x--, bitloop
    mov pindirs, null [1]    ; release SDA for ACK
    set pindirs, 0 [3]       ; SCL high
    in pins, 1               ; sample SDA (0 = ACK)
    set pindirs, 1 [1]       ; SCL low
    mov pindirs, !null [1]   ; SDA low
    set pindirs, 0 [3]       ; SCL high
    mov pindirs, null [3]    ; SDA released while SCL high = STOP
    push block
.wrap
