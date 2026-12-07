"""Quét mã (bytecode) hợp đồng token để bắt cờ đỏ ở LÚC VÀO — không cần API key.

Mục tiêu: chặn loại "lịch sử sạch nhưng logic có thể biến thành honeypot sau":
  - PROXY / UPGRADEABLE: owner có thể thay toàn bộ logic -> biến token thành honeypot
    bất cứ lúc nào. Rất hiếm gặp ở token cố định bình thường => CHẶN CỨNG.
  - Các cờ mềm (blacklist / bật-tắt giao dịch / đổi phí / giới hạn tx / mint):
    nhiều token thường cũng có, nên chỉ GHI NHẬN để chấm điểm rủi ro + để canary/
    giám sát thoát lo phần còn lại. KHÔNG chặn cứng (tránh chặn nhầm cả token tốt).

Cách bắt: đọc runtime bytecode (eth_getCode). Hàm public lộ 4-byte selector trong
bảng dispatch (PUSH4) -> tìm chuỗi selector trong hex. Proxy: khe EIP-1967 /
mẫu EIP-1167 / opcode DELEGATECALL.
"""
import rpcx
from web3 import Web3

# EIP-1967: bytes32(uint256(keccak256('eip1967.proxy.implementation')) - 1)
EIP1967_IMPL = "0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc"
EIP1967_BEACON = "0xa3f0ad74e5423aebfd80d3ef4346578335a9a72aeaee59ff6cb3582b35133d50"
# EIP-1167 minimal proxy prefix (clone)
EIP1167 = "363d3d373d3d3d363d73"


def _sel(sig):
    h = Web3.keccak(text=sig).hex()           # web3 ở đây trả hex KHÔNG có '0x'
    h = h[2:] if h.startswith("0x") else h
    return h[:8]                               # 4-byte selector


# Cờ MỀM (ghi nhận, không chặn): các hàm owner hay dùng để gài sau khi launch.
SOFT = {
    "blacklist": ["blacklist(address)", "setBlacklist(address,bool)", "addBlacklist(address)",
                  "setBlackList(address,bool)", "blacklistBot(address)", "setBot(address,bool)",
                  "setBots(address[])", "manage_blacklist(address[])", "isBlacklisted(address)",
                  "isBot(address)", "addBot(address)", "setBlacklistBatch(address[],bool)",
                  "setExcludedFromFees(address,bool)"],
    "trading_toggle": ["enableTrading()", "openTrading()", "startTrading()", "setTradingEnabled(bool)",
                       "setTrading(bool)", "enableTrade()", "activateTrading()", "tradingEnable()",
                       "goLive()", "setTradingStatus(bool)", "launch()"],
    "pause": ["pause()", "unpause()", "setPause(bool)", "setPaused(bool)"],
    "fee_setter": ["setFee(uint256)", "setFees(uint256,uint256)", "setBuyFee(uint256)",
                   "setSellFee(uint256)", "setTaxes(uint256,uint256)", "updateFees(uint256,uint256)",
                   "setBuyTax(uint256)", "setSellTax(uint256)", "setTotalFee(uint256)"],
    "maxtx": ["setMaxTxAmount(uint256)", "setMaxTx(uint256)", "setMaxWallet(uint256)",
              "setMaxWalletAmount(uint256)", "setMaxTxPercent(uint256)"],
    "mint": ["mint(address,uint256)", "mint(uint256)"],
}
_SOFT_SEL = {cat: {_sel(s): s for s in sigs} for cat, sigs in SOFT.items()}


def get_code(token):
    hx = rpcx.call("eth_getCode", [Web3.to_checksum_address(token), "latest"])
    return (hx or "0x")[2:].lower()


def is_proxy(token, code=None):
    """True nếu là proxy/upgradeable (EIP-1967 slot đặt, EIP-1167 clone)."""
    try:
        for slot in (EIP1967_IMPL, EIP1967_BEACON):
            v = rpcx.call("eth_getStorageAt", [Web3.to_checksum_address(token), slot, "latest"])
            if v and int(v, 16) != 0:
                return True, "eip1967"
    except Exception:
        pass
    code = code if code is not None else get_code(token)
    if code.startswith(EIP1167) or EIP1167 in code[:120]:
        return True, "eip1167_clone"
    return False, None


def scan(token):
    """Trả về dict: hard_block, reasons, flags{cat:[sig...]}, score, codelen."""
    out = dict(hard_block=False, reasons=[], flags={}, score=0)
    try:
        code = get_code(token)
    except Exception as e:
        out["err"] = str(e)[:100]
        return out                      # không đọc được -> không chặn (để bộ lọc khác lo)
    out["codelen"] = len(code) // 2
    if out["codelen"] == 0:
        out["reasons"].append("no_code")  # EOA / self-destruct -> bất thường nhưng để gate khác lo
        return out
    px, pk = is_proxy(token, code)
    if px:
        out["hard_block"] = True
        out["reasons"].append(f"proxy_{pk}")
    found = {}
    for cat, sels in _SOFT_SEL.items():
        hit = [sig for sel, sig in sels.items() if sel in code]
        if hit:
            found[cat] = sorted(set(hit))
    out["flags"].update(found)
    out["score"] = sum(len(v) for v in found.values() if isinstance(v, list))
    return out


if __name__ == "__main__":
    import sys
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    import chain as C
    cases = [
        ("小水滴 (honeypot)", "0x76a50343c3da7f87ca3ca499d9a7096bd433a968"),
        ("CAKE", "0x0e09fabb73bd3ade0a17ecc321fd13a19e81ce82"),
        ("USDT", C.USDT),
        ("WBNB", C.WBNB),
    ]
    for name, tok in cases:
        r = scan(tok)
        cats = ",".join(f"{k}({len(v) if isinstance(v,list) else v})" for k, v in r.get("flags", {}).items())
        print(f"{name}: hard_block={r['hard_block']} reasons={r['reasons']} "
              f"score={r['score']} codelen={r.get('codelen')} flags=[{cats}]")
