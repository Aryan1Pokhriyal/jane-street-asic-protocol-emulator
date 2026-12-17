; I2C master read: START, address byte (R/W bit included, taken from the TX FIFO), read ACK,
; read one data byte, send NACK, STOP. Pushes {ack[8], data[7:0]} (ack=0 means the slave answered).
; SDA = pin 8 (out/in), SCL = pin 9 (set). Open-drain via pin directions. in_base=8, shifts left.
    mov pins, null           ; SDA output value = 0 (we only ever pull low)
    set pins, 0              ; SCL output value = 0
.wrap_target
    pull block
    mov osr, !osr            ; inverted address byte: 1 => drive SDA low
    mov pindirs, !null [3]   ; START: SDA low while SCL high
    set pindirs, 1 [3]       ; SCL low
    set x, 7
addr_bit:
    out pindirs, 1 [1]       ; SDA, MSB first
    set pindirs, 0 [3]       ; SCL high
    set pindirs, 1 [1]       ; SCL low
    jmp x--, addr_bit
    mov pindirs, null [1]    ; release SDA for the ACK clock
    set pindirs, 0 [3]       ; SCL high
    in pins, 1               ; ACK bit
    set pindirs, 1 [2]       ; SCL low (slave now drives data bit 7)
    set x, 7
data_bit:
    set pindirs, 0 [3]       ; SCL high
    in pins, 1               ; sample SDA
    set pindirs, 1 [2]       ; SCL low
    jmp x--, data_bit
    set pindirs, 0 [3]       ; NACK clock (SDA released = high)
    set pindirs, 1 [1]       ; SCL low
    mov pindirs, !null [1]   ; SDA low
    set pindirs, 0 [3]       ; SCL high
    mov pindirs, null [3]    ; SDA released while SCL high = STOP
    push block
.wrap
