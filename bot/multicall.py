"""Multicall3 ABI codec (encode/decode aggregate3). Vendored from pancake-backtest; no RPC, stdlib only."""

def pad32(hx):
    hx = hx.replace("0x", "")
    return hx.rjust(64, "0")

def encode_aggregate3(calls):
    """calls: list of (target, allow_failure, calldata_hex)."""
    sel = "82ad56cb"
    n = len(calls)
    head = pad32(hex(32))
    arr = pad32(hex(n))
    bodies = []
    for target, allow, data in calls:
        data = data.replace("0x", "")
        if len(data) % 2:
            data = "0" + data
        body = pad32(target) + pad32(hex(1 if allow else 0)) + pad32(hex(96))
        blen = len(data) // 2
        body += pad32(hex(blen)) + data + ("0" * ((32 - (blen % 32)) % 32 * 2))
        bodies.append(body)
    off = 32 * n
    offs = []
    for b in bodies:
        offs.append(pad32(hex(off)))
        off += len(b) // 2
    return "0x" + sel + head + arr + "".join(offs) + "".join(bodies)

def decode_aggregate3(raw):
    hx = raw[2:]
    def word(i):
        return int(hx[i * 2:i * 2 + 64], 16)
    def sl(i, n):
        return hx[i * 2:i * 2 + n * 2]
    arr_off = word(0)
    n = word(arr_off)
    # Offsets in this encoding are relative to the first offset slot (arr_off+32),
    # i.e. after the length word — not relative to the length word itself.
    table = arr_off + 32
    out = []
    for i in range(n):
        tup = table + word(table + i * 32)
        success = word(tup)
        data_rel = word(tup + 32)
        data_pos = tup + data_rel
        ln = word(data_pos)
        data = sl(data_pos + 32, ln)
        out.append((success != 0, data))
    return out
