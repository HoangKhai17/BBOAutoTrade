"""Pancake V2 helpers: multicall getReserves, decimals, symbols, AMM math (identical to pancake-backtest/bt.py)."""
from multicall import encode_aggregate3, decode_aggregate3  # vendored codec, local file
import rpcx

FACTORY = "0xca143ce32fe78f1f7019d7d551a6402fc5350c73"
MC = "0xca11bde05977b3631167028862be2a173976ca11"
ROUTER = "0x10ed43c718714eb63d5aa57b78b54704e256024e"
WBNB = "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"
USDT = "0x55d398326f99059ff775485246999027b3197955"
USDC = "0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d"
USD1 = "0x8d0d000ee44948fc98c9b98a4fa4921476f08b0d"
FDUSD = "0xc5f0f7b66764f6ec8c8dff7ba683102295e16409"
BUSD = "0xe9e7cea3dedca5984780bafc599bd69add087d56"
ETH = "0x2170ed0880ac9a755fd29b2688956bd959f933f8"
BTCB = "0x7130d2a12b9bcbfae4f2634d864a1ee1ce3ead9c"
CAKE = "0x0e09fabb73bd3ade0a17ecc321fd13a19e81ce82"
DAI = "0x1af3f329e8be154074d8769d1ffa4ee058b1dbc3"
WBNB_USDT_PAIR = "0x16b9a82891338f9ba80e2d6970fdda79d1eb0dae"

QUOTES = [WBNB, USDT, USDC, USD1, FDUSD]          # PREREGISTERED: allowed quotes
STABLE_Q = {USDT, USDC, USD1, FDUSD}
MAJORS = {WBNB, USDT, USDC, USD1, FDUSD, BUSD, ETH, BTCB, CAKE, DAI}

PAIR_CREATED = "0x0d3648bd0f6ba80134a33ba9275ac585d9d315f0ad8355cddefde31afa28d0e9"
SWAP = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
SYNC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"

SEL_RES = "0x0902f1ac"
SEL_DEC = "0x313ce567"
SEL_SYM = "0x95d89b41"
SEL_BAL = "0x70a08231"
SEL_TRANSFER = "0xa9059cbb"
SEL_AMOUNTS_OUT = "0xd06ca61f"
FEE = 0.9975


def addr_word(a):
    return "0" * 24 + a.lower().replace("0x", "")


def multicall(calls, chunk=80):
    """calls: list of (target, calldata). Returns list of (ok, hex)."""
    out = []
    for i in range(0, len(calls), chunk):
        part = calls[i:i + chunk]
        raw = rpcx.eth_call(MC, encode_aggregate3([(t, True, d) for t, d in part]))
        dec = decode_aggregate3(raw)
        if len(dec) != len(part):
            raise RuntimeError("multicall length mismatch")
        out.extend(dec)
    return out


def decode_reserves(hx):
    if not hx or len(hx) < 128:
        return None
    return int(hx[0:64], 16), int(hx[64:128], 16)


def reserves_many(pairs):
    res = multicall([(p, SEL_RES) for p in pairs])
    return {p: (decode_reserves(d) if ok else None) for p, (ok, d) in zip(pairs, res)}


def decode_string(hx):
    try:
        b = bytes.fromhex(hx)
        if len(b) >= 64:
            off = int.from_bytes(b[0:32], "big")
            ln = int.from_bytes(b[off:off + 32], "big")
            s = b[off + 32:off + 32 + ln]
        else:
            s = b.rstrip(b"\x00")
        return s.decode("utf-8", "replace").strip("\x00").strip()[:24] or "?"
    except Exception:
        return "?"


def token_meta(tokens):
    calls = []
    for t in tokens:
        calls += [(t, SEL_DEC), (t, SEL_SYM)]
    res = multicall(calls)
    out = {}
    for k, t in enumerate(tokens):
        okd, d = res[2 * k]
        oks, s = res[2 * k + 1]
        dec = int(d[:64], 16) if okd and d and len(d) >= 64 else None
        out[t] = dict(decimals=dec if dec is not None and dec <= 36 else None,
                      sym=decode_string(s) if oks and s else "?")
    return out


def bnb_usd(res=None):
    """WBNB price in USDT from the Pancake V2 WBNB/USDT pair (token0=USDT, token1=WBNB, both 18 dec)."""
    if res is None:
        res = reserves_many([WBNB_USDT_PAIR])[WBNB_USDT_PAIR]
    r0, r1 = res
    return r0 / r1


# ---- AMM math, identical to bt.buy_tokens / bt.sell_quote with tax=0 ----
def buy_tokens(rq, rt, q, btax=0.0):
    if rq <= 0 or rt <= 0 or q <= 0:
        return 0.0
    qi = q * FEE
    return rt * qi / (rq + qi) * (1.0 - btax)


def sell_quote(rq, rt, a, stax=0.0):
    if a <= 0 or rq <= 0 or rt <= 0:
        return 0.0
    ai = a * (1.0 - stax) * FEE
    return rq * ai / (rt + ai)


def amounts_out(amount_in_raw, path):
    data = SEL_AMOUNTS_OUT + hex(amount_in_raw)[2:].rjust(64, "0") + hex(64)[2:].rjust(64, "0") + \
        hex(len(path))[2:].rjust(64, "0") + "".join(addr_word(a) for a in path)
    hx = rpcx.eth_call(ROUTER, data)[2:]
    n = int(hx[64:128], 16)
    return [int(hx[128 + 64 * i:192 + 64 * i], 16) for i in range(n)]


def balance_of(token, holder):
    hx = rpcx.eth_call(token, SEL_BAL + addr_word(holder))
    return int(hx[2:66] or "0", 16)


def sim_transfer(token, frm, to, amount):
    """Static eth_call token.transfer(to, amount) from `frm`. Returns (ok, detail)."""
    data = SEL_TRANSFER + addr_word(to) + hex(amount)[2:].rjust(64, "0")
    try:
        hx = rpcx.eth_call(token, data, frm=frm)
        h = hx[2:]
        if h and len(h) >= 64 and int(h[:64], 16) == 0:
            return False, "returned false"
        return True, "ok"
    except rpcx.RPCError as e:
        return False, str(e)[:160]
