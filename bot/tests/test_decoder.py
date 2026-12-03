import os, sys, json, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import decoder as D
from keccak import keccak256, keccak256_pure, selector

SWAP_V2 = "0x" + keccak256(b"Swap(address,uint256,uint256,uint256,uint256,address)").hex()
FIX = os.path.join(HERE, "mp_fixtures")


def w(x):
    return format(x, "064x")


def aw(a):
    return a[2:].rjust(64, "0")


def enc(sel, lay, vals):
    """Minimal ABI encoder for the router layouts (one dynamic address[] arg)."""
    head, tail = [], ""
    n = len(lay)
    for k in lay:
        v = vals[k]
        if k == "path":
            head.append(w(32 * n))
            tail = w(len(v)) + "".join(aw(x) for x in v)
        elif k == "to":
            head.append(aw(v))
        else:
            head.append(w(v))
    return sel + "".join(head) + tail


TOK = "0x3e10342a181dc243810774b2a481cd75974e7777"
TOK2 = "0x8f0528ce5ef7b51152a59745befdd91d97091d2f"
USDT = "0x55d398326f99059ff775485246999027b3197955"
TO = "0x5043a23c65a81e43e224eee3ea21c95b95b0bb84"


class TestKeccak(unittest.TestCase):
    def test_vectors(self):
        self.assertEqual(keccak256_pure(b"").hex(), "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470")
        for n in (0, 1, 135, 136, 137, 272, 300):
            b = bytes(range(256))[:n] * 1 if n <= 256 else os.urandom(n)
            self.assertEqual(keccak256_pure(b), keccak256(b))
        self.assertEqual(SWAP_V2, "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822")

    def test_selectors_known(self):
        known = {"swapExactETHForTokens": "0x7ff36ab5", "swapExactETHForTokensSupportingFeeOnTransferTokens": "0xb6f9de95",
                 "swapETHForExactTokens": "0xfb3bdb41", "swapExactTokensForETH": "0x18cbafe5",
                 "swapExactTokensForETHSupportingFeeOnTransferTokens": "0x791ac947", "swapExactTokensForTokens": "0x38ed1739",
                 "swapExactTokensForTokensSupportingFeeOnTransferTokens": "0x5c11d795", "swapTokensForExactETH": "0x4a25d94a",
                 "swapTokensForExactTokens": "0x8803dbee", "smart_swapExactTokensForTokens": "0x472b43f3"}
        for k, v in known.items():
            self.assertEqual(D.NAME_SEL[k], v, k)

    def test_pair_create2(self):
        self.assertEqual(D.pair_for(D.WBNB, USDT), "0x16b9a82891338f9ba80e2d6970fdda79d1eb0dae")
        self.assertEqual(D.pair_for(USDT, D.WBNB), D.pair_for(D.WBNB, USDT))


class TestDecoderSynthetic(unittest.TestCase):
    def test_roundtrip_all(self):
        for name, (sig, lay) in D._SIGS.items():
            eth_in = "ETHFor" in name
            eth_out = "ForETH" in name or "ForExactETH" in name
            path = [D.WBNB, TOK] if eth_in else ([TOK, D.WBNB] if eth_out else [TOK, D.WBNB, TOK2])
            vals = dict(ain=123456789, aout_min=987, aout=555, ain_max=999999, path=path, to=TO, deadline=1795940671)
            data = enc(D.NAME_SEL[name], lay, vals)
            d = D.decode_v2(data, 10 ** 16 if eth_in else 0)
            self.assertIsNotNone(d, name)
            self.assertEqual(d["path"], path)
            self.assertEqual(d["to"], TO)
            self.assertEqual(d["pairs"], [D.pair_for(path[i], path[i + 1]) for i in range(len(path) - 1)])
            if "aout_min" in lay:
                self.assertEqual(d["amount_out_min"], 987)
            if "aout" in lay:
                self.assertEqual(d["amount_out"], 555); self.assertEqual(d["exact"], "out")
            if "ain" in lay:
                self.assertEqual(d["amount_in"], 123456789)
            if name.startswith("swapExactETH"):
                self.assertEqual(d["amount_in"], 10 ** 16)
            if "deadline" in lay:
                self.assertEqual(d["deadline"], 1795940671)
            self.assertEqual(d["kind"], "buy" if eth_in else ("sell" if eth_out else "t2t"))

    def test_smart_router_multicall(self):
        leg = enc(D.NAME_SEL["smart_swapExactTokensForTokens"], ["ain", "aout_min", "path", "to"],
                  dict(ain=5, aout_min=4, path=[TOK, D.WBNB], to=TO))[2:]
        leg_b = bytes.fromhex(leg)
        pad = leg_b + b"\x00" * ((-len(leg_b)) % 32)
        # multicall(uint256 deadline, bytes[] data) with one element
        body = w(1795940671) + w(64) + w(1) + w(32) + w(len(leg_b)) + pad.hex()
        d = D.decode_v2(D.SEL_MULTICALL_DL + body)
        self.assertEqual(d["fn"], "smart_swapExactTokensForTokens")
        self.assertEqual(d["path"], [TOK, D.WBNB]); self.assertEqual(d["deadline"], 1795940671); self.assertEqual(d["kind"], "sell")

    def test_garbage(self):
        for x in (None, "", "0x", "0x1234", "0x7ff36ab5" + "00" * 10, "0xzz", D.NAME_SEL["swapExactTokensForETH"] + "ff" * 200):
            self.assertIsNone(D.decode_v2(x))


class TestDecoderReal(unittest.TestCase):
    def test_example_mined(self):
        with open(os.path.join(FIX, "example_mined.json")) as fh:
            o = json.load(fh)
        tx, rc = o["tx"], o["receipt"]
        d = D.decode_v2(tx["input"], int(tx["value"], 16))
        self.assertEqual(d["fn"], "swapExactETHForTokensSupportingFeeOnTransferTokens")
        self.assertEqual(d["amount_in"], 10 ** 13)
        self.assertEqual(int(rc["blockNumber"], 16), 136389744)
        sw = [l for l in rc["logs"] if l["topics"][0] == SWAP_V2]
        self.assertEqual([l["address"].lower() for l in sw], d["pairs"])
        self.assertEqual("0x" + sw[-1]["topics"][2][-40:], d["to"])

    def test_recorded_verified(self):
        p = os.path.join(FIX, "verified_v2.json")
        if not os.path.exists(p):
            self.skipTest("no verified fixture")
        with open(p) as fh:
            rows = json.load(fh)
        self.assertGreater(len(rows), 0)
        for r in rows:
            d = D.decode_v2(r["input"], int(r["value"], 16))
            self.assertIsNotNone(d, r["hash"])
            self.assertEqual(d["pairs"], r["swap_log_pairs"], r["hash"])


if __name__ == "__main__":
    unittest.main()
