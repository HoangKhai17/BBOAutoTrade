"""PancakeSwap V2 router (and SmartRouter V2-style) calldata decoder. Stdlib only.

decode_v2(input_hex, value_wei=0) -> dict or None:
  {fn, sel, kind: 'buy'|'sell'|'t2t', path:[...], amount_in, amount_in_max, amount_out_min, amount_out, to, deadline,
   exact: 'in'|'out', eth_in: bool, eth_out: bool, pairs:[pair addresses for each hop (PCS V2 CREATE2)]}
amount_* are raw integers (wei / token units); None when not part of the call.
"""
from keccak import keccak256, selector

V2_ROUTER = "0x10ed43c718714eb63d5aa57b78b54704e256024e"
V3_ROUTER = "0x13f4ea83d0bd40e75c8222255bc855a974568dd4"   # PCS SmartRouter (V2+V3 via multicall)
V2_FACTORY = "0xca143ce32fe78f1f7019d7d551a6402fc5350c73"
V2_INIT_HASH = bytes.fromhex("00fb7f630766e6a796048ea87d01acd3068e8ff67d078148a3fa3f4a84f69bd5")
WBNB = "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"
QUOTES = {WBNB: "WBNB", "0x55d398326f99059ff775485246999027b3197955": "USDT",
          "0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d": "USDC", "0x8d0d000ee44948fc98c9b98a4fa4921476f08b0d": "USD1",
          "0xc5f0f7b66764f6ec8c8dff7ba683102295e16409": "FDUSD"}

# name -> (signature, arg layout). layout keys: ain, aout_min, aout, ain_max, path, to, deadline
_SIGS = {
    "swapExactETHForTokens": ("swapExactETHForTokens(uint256,address[],address,uint256)", ["aout_min", "path", "to", "deadline"]),
    "swapExactETHForTokensSupportingFeeOnTransferTokens": ("swapExactETHForTokensSupportingFeeOnTransferTokens(uint256,address[],address,uint256)", ["aout_min", "path", "to", "deadline"]),
    "swapETHForExactTokens": ("swapETHForExactTokens(uint256,address[],address,uint256)", ["aout", "path", "to", "deadline"]),
    "swapExactTokensForETH": ("swapExactTokensForETH(uint256,uint256,address[],address,uint256)", ["ain", "aout_min", "path", "to", "deadline"]),
    "swapExactTokensForETHSupportingFeeOnTransferTokens": ("swapExactTokensForETHSupportingFeeOnTransferTokens(uint256,uint256,address[],address,uint256)", ["ain", "aout_min", "path", "to", "deadline"]),
    "swapExactTokensForTokens": ("swapExactTokensForTokens(uint256,uint256,address[],address,uint256)", ["ain", "aout_min", "path", "to", "deadline"]),
    "swapExactTokensForTokensSupportingFeeOnTransferTokens": ("swapExactTokensForTokensSupportingFeeOnTransferTokens(uint256,uint256,address[],address,uint256)", ["ain", "aout_min", "path", "to", "deadline"]),
    "swapTokensForExactETH": ("swapTokensForExactETH(uint256,uint256,address[],address,uint256)", ["aout", "ain_max", "path", "to", "deadline"]),
    "swapTokensForExactTokens": ("swapTokensForExactTokens(uint256,uint256,address[],address,uint256)", ["aout", "ain_max", "path", "to", "deadline"]),
    # PCS SmartRouter V2 legs (no deadline; deadline is on the multicall wrapper)
    "smart_swapExactTokensForTokens": ("swapExactTokensForTokens(uint256,uint256,address[],address)", ["ain", "aout_min", "path", "to"]),
    "smart_swapTokensForExactTokens": ("swapTokensForExactTokens(uint256,uint256,address[],address)", ["aout", "ain_max", "path", "to"]),
}
SEL = {selector(sig): (name, lay) for name, (sig, lay) in _SIGS.items()}
NAME_SEL = {name: selector(sig) for name, (sig, _l) in _SIGS.items()}
SEL_MULTICALL_DL = selector("multicall(uint256,bytes[])")
SEL_MULTICALL = selector("multicall(bytes[])")
SEL_MULTICALL_PREV = selector("multicall(bytes32,bytes[])")
SEL_NAMES = {s: n for s, (n, _l) in SEL.items()}
SEL_NAMES.update({SEL_MULTICALL_DL: "multicall(deadline)", SEL_MULTICALL: "multicall", SEL_MULTICALL_PREV: "multicall(prevBlockhash)",
                  selector("exactInputSingle((address,address,uint24,address,uint256,uint256,uint160))"): "v3_exactInputSingle",
                  selector("exactInput((bytes,address,uint256,uint256))"): "v3_exactInput",
                  selector("exactOutputSingle((address,address,uint24,address,uint256,uint256,uint160))"): "v3_exactOutputSingle",
                  selector("exactOutput((bytes,address,uint256,uint256))"): "v3_exactOutput",
                  selector("addLiquidityETH(address,uint256,uint256,uint256,address,uint256)"): "addLiquidityETH",
                  selector("addLiquidity(address,address,uint256,uint256,uint256,uint256,address,uint256)"): "addLiquidity",
                  selector("removeLiquidityETHWithPermitSupportingFeeOnTransferTokens(address,uint256,uint256,uint256,address,uint256,bool,uint8,bytes32,bytes32)"): "removeLiquidityETHWithPermitSFOT",
                  selector("removeLiquidityETHSupportingFeeOnTransferTokens(address,uint256,uint256,uint256,address,uint256)"): "removeLiquidityETHSFOT",
                  selector("removeLiquidityWithPermit(address,address,uint256,uint256,uint256,address,uint256,bool,uint8,bytes32,bytes32)"): "removeLiquidityWithPermit",
                  selector("removeLiquidityETH(address,uint256,uint256,uint256,address,uint256)"): "removeLiquidityETH",
                  selector("removeLiquidity(address,address,uint256,uint256,uint256,address,uint256)"): "removeLiquidity",
                  selector("unwrapWETH9(uint256,address)"): "unwrapWETH9", selector("refundETH()"): "refundETH"})


def pair_for(a, b):
    a, b = a.lower(), b.lower()
    t0, t1 = (a, b) if a < b else (b, a)
    salt = keccak256(bytes.fromhex(t0[2:]) + bytes.fromhex(t1[2:]))
    h = keccak256(b"\xff" + bytes.fromhex(V2_FACTORY[2:]) + salt + V2_INIT_HASH)
    return "0x" + h[12:].hex()


def _words(data: bytes):
    return lambda i: int.from_bytes(data[32 * i:32 * i + 32], "big")


def _addr(x):
    return "0x" + x.to_bytes(32, "big")[12:].hex()


def _decode_layout(data: bytes, lay):
    w = _words(data)
    out = {}
    for i, k in enumerate(lay):
        v = w(i)
        if k == "path":
            off = v
            if off % 32 or off + 32 > len(data):
                raise ValueError("bad path offset")
            n = int.from_bytes(data[off:off + 32], "big")
            if n < 2 or n > 8 or off + 32 + 32 * n > len(data):
                raise ValueError("bad path len")
            out["path"] = [_addr(int.from_bytes(data[off + 32 + 32 * j:off + 64 + 32 * j], "big")) for j in range(n)]
        elif k == "to":
            out["to"] = _addr(v)
        else:
            out[k] = v
    return out


def _bytes_array(data: bytes, off: int):
    n = int.from_bytes(data[off:off + 32], "big")
    base = off + 32
    res = []
    for j in range(min(n, 32)):
        o = int.from_bytes(data[base + 32 * j:base + 32 * j + 32], "big")
        ln = int.from_bytes(data[base + o:base + o + 32], "big")
        res.append(data[base + o + 32:base + o + 32 + ln])
    return res


def decode_v2(input_hex: str, value_wei: int = 0, router: str = V2_ROUTER):
    """Decode a V2 swap. For SmartRouter multicalls returns the first V2 leg found (fn prefixed with 'smart_')."""
    if not input_hex or len(input_hex) < 10:
        return None
    try:
        raw = bytes.fromhex(input_hex[2:] if input_hex.startswith("0x") else input_hex)
    except ValueError:
        return None
    sel = "0x" + raw[:4].hex()
    body = raw[4:]
    if isinstance(value_wei, str):
        value_wei = int(value_wei, 16) if value_wei.startswith("0x") else int(value_wei)
    deadline = None
    if sel in (SEL_MULTICALL_DL, SEL_MULTICALL, SEL_MULTICALL_PREV):
        try:
            off = int.from_bytes(body[32:64] if sel != SEL_MULTICALL else body[0:32], "big")
            if sel == SEL_MULTICALL_DL:
                deadline = int.from_bytes(body[0:32], "big")
            for call in _bytes_array(body, off):
                d = decode_v2("0x" + call.hex(), value_wei, router)
                if d and d["fn"].startswith("smart_"):
                    d["deadline"] = deadline
                    d["wrapper"] = SEL_NAMES[sel]
                    return d
        except Exception:
            return None
        return None
    if sel not in SEL:
        return None
    name, lay = SEL[sel]
    try:
        a = _decode_layout(body, lay)
    except Exception:
        return None
    path = a["path"]
    eth_in = "ETHFor" in name
    eth_out = "ForETH" in name or "ForExactETH" in name
    if eth_in:
        if path[0] != WBNB:
            return None
    if eth_out and path[-1] != WBNB:
        return None
    ain = a.get("ain")
    if eth_in and "Exact" in name.split("For")[0]:  # swapExactETHFor*: amountIn = msg.value
        ain = value_wei
    d = dict(fn=name, sel=sel, path=path, to=a["to"], deadline=a.get("deadline", deadline),
             amount_in=ain, amount_in_max=a.get("ain_max", value_wei if name == "swapETHForExactTokens" else None),
             amount_out_min=a.get("aout_min"), amount_out=a.get("aout"),
             exact="out" if a.get("aout") is not None else "in", eth_in=eth_in, eth_out=eth_out)
    q0, q1 = path[0] in QUOTES, path[-1] in QUOTES
    d["kind"] = "buy" if q0 and not q1 else "sell" if q1 and not q0 else "t2t"
    d["pairs"] = [pair_for(path[i], path[i + 1]) for i in range(len(path) - 1)]
    return d


def sel_name(sel):
    return SEL_NAMES.get(sel, sel)
