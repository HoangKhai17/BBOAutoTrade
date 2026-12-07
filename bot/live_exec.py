"""LIVE executor (bot-side) — Phase 2.

When the SHARED R1 rule fires an entry/exit (same gates as paper), this module computes the
REAL PancakeSwap V2 approve + swap transaction (amounts, amountOutMin, gas, deadline) and logs it.

Safety model:
  * It SENDS a real transaction only when  live_enabled AND NOT live_dry_run  AND no kill-switch.
  * Default config keeps live_dry_run=True, so this phase computes + logs "WOULD …" and never spends.
  * A file `.live_off` in the data dir (or an auto-lock after losses) disables everything.
  * The private key is read from env R1_LIVE_PRIVATE_KEY only. It is NEVER logged, saved, or returned.

web3 / eth_account are imported lazily so the bot runs fine when they are not installed and live is off.
Runs in parallel with paper; keeps its own book in live_state.json + live_trades.jsonl.
"""
import os
import threading
import time

import chain as C

CHAIN_ID = 56                                   # BSC mainnet
SEL_APPROVE = "0x095ea7b3"                      # approve(address,uint256)
SEL_ALLOWANCE = "0xdd62ed3e"                    # allowance(address,address)
SEL_SWAP_FOT = "0x5c11d795"                     # swapExactTokensForTokensSupportingFeeOnTransferTokens
MAX_UINT = (1 << 256) - 1
QUOTE_DECIMALS = 18                             # all registered quotes (WBNB/USDT/USDC/USD1/FDUSD) are 18-dec
ZERO_ADDR = "0x0000000000000000000000000000000000000000"


def _u(n):
    return hex(int(n))[2:].rjust(64, "0")


def _approve_data(spender, amount):
    return SEL_APPROVE + C.addr_word(spender) + _u(amount)


def _allowance_data(owner, spender):
    return SEL_ALLOWANCE + C.addr_word(owner) + C.addr_word(spender)


def _swap_data(amount_in, amount_out_min, path, to, deadline):
    head = _u(amount_in) + _u(amount_out_min) + _u(0xA0) + C.addr_word(to) + _u(deadline)
    tail = _u(len(path)) + "".join(C.addr_word(a) for a in path)
    return SEL_SWAP_FOT + head + tail


class LiveExec:
    def __init__(self, cfg, root, log, jload, jsave, jappend, f7):
        self.cfg = cfg                          # reference to the live CFG dict (read current values)
        self.root = root
        self.log = log
        self._jload, self._jsave, self._jappend, self._f7 = jload, jsave, jappend, f7
        self.state_path = os.path.join(root, "live_state.json")
        self.trades_path = os.path.join(root, "live_trades.jsonl")
        self.equity_path = os.path.join(root, "live_equity.jsonl")
        self.killfile = os.path.join(root, ".live_off")
        self.blacklist_path = os.path.join(root, "honeypot_blacklist.json")
        self.lk = threading.RLock()
        self.st = jload(self.state_path, None) or self._new()
        self._w3 = None
        self._acct = None
        self._addr = None
        self._w3_err = None
        if self.g("live_enabled") and not os.path.exists(self.state_path):
            self._save()                        # initialise the live book so the UI has something to show

    # ---------- state ----------
    def _new(self):
        return dict(open=[], closed=[], n_closed=0, realized_pnl=0.0,
                    day=None, day_loss=0.0, consec_losses=0,
                    locked=False, lock_reason="", last_action=None)

    def _save(self):
        self._jsave(self.state_path, self.st)

    def g(self, k, d=None):
        return self.cfg.get(k, d)

    # ---------- gating ----------
    def active(self):
        """Participate (compute+log, and send when not dry) only if enabled, not killed, not locked."""
        return bool(self.g("live_enabled")) and not os.path.exists(self.killfile) and not self.st.get("locked")

    def _sending(self):
        """True only when a REAL transaction will be broadcast."""
        return self.active() and not self.g("live_dry_run", True)

    def _skip(self, sym, why):
        self.log.info(f"[LIVE] skip {sym}: {why}")

    def _rollover_day(self):
        today = time.strftime("%Y-%m-%d", time.localtime())
        if self.st.get("day") != today:
            self.st["day"] = today
            self.st["day_loss"] = 0.0

    # ---------- wallet / web3 (lazy) ----------
    def _derive_addr(self):
        if self._addr:
            return self._addr
        key = os.environ.get("R1_LIVE_PRIVATE_KEY", "").strip()
        if not key:
            return None
        try:
            from eth_account import Account
            self._addr = Account.from_key(key).address
            return self._addr
        except Exception:
            return None

    def _ensure_w3(self):
        if self._w3 is not None and self._acct is not None:
            return self._w3, self._acct
        key = os.environ.get("R1_LIVE_PRIVATE_KEY", "").strip()
        if not key:
            self._w3_err = "R1_LIVE_PRIVATE_KEY chưa cấu hình"
            return None, None
        try:
            from web3 import Web3
            from eth_account import Account
        except ImportError:
            self._w3_err = "web3 chưa cài (pip install web3)"
            return None, None
        try:
            acct = Account.from_key(key)
            rpc = self.g("live_rpc") or "https://bsc-dataseed.binance.org"
            w3 = Web3(Web3.HTTPProvider(rpc, request_kwargs={"timeout": 10}))
            self._w3, self._acct, self._addr = w3, acct, acct.address
            return w3, acct
        except Exception as e:
            self._w3_err = f"{type(e).__name__}: {e}"
            return None, None

    def _chain_ctx(self):
        """Gather on-chain context (gas price, nonce, BNB). Never applies trading gates."""
        w3, acct = self._ensure_w3()
        if not w3:
            return None, self._w3_err or "web3 unavailable"
        try:
            return dict(w3=w3, acct=acct, addr=acct.address,
                        gas_price=int(w3.eth.gas_price),
                        nonce=int(w3.eth.get_transaction_count(acct.address, "pending")),
                        bnb=int(w3.eth.get_balance(acct.address))), None
        except Exception as e:
            return None, f"{type(e).__name__}: {e}"

    def _allowance(self, w3, token, owner, spender):
        raw = w3.eth.call({"to": w3.to_checksum_address(token), "data": _allowance_data(owner, spender)})
        return int.from_bytes(bytes(raw), "big")

    def _balance_of(self, w3, token, holder):
        raw = w3.eth.call({"to": w3.to_checksum_address(token), "data": C.SEL_BAL + C.addr_word(holder)})
        return int.from_bytes(bytes(raw), "big")

    def _wallet_usd(self, ctx, quote, qu):
        try:
            qbal = self._balance_of(ctx["w3"], quote, ctx["addr"]) / 10 ** QUOTE_DECIMALS
            try:
                bnbp = C.bnb_usd()
            except Exception:
                bnbp = 0.0
            return qbal * qu + (ctx["bnb"] / 1e18) * bnbp
        except Exception:
            return None

    # ---------- tx dispatch ----------
    def _dispatch(self, ctx, label, to, data, value, gas_hint):
        """Dry-run: log the would-send tx and return a marker. Live: sign + send + wait receipt."""
        if not self._sending():
            addr = (ctx and ctx.get("addr")) or self._derive_addr() or "<wallet>"
            gp = f"{ctx['gas_price'] / 1e9:.2f}gwei" if ctx else "?"
            nonce = ctx["nonce"] if ctx else "?"
            gas = int(self.g("live_gas_limit", 0)) or gas_hint
            self.log.info(f"[LIVE][DRY-RUN] WOULD {label}: from={addr} to={to} value={value} "
                          f"gas~{gas} gasPrice={gp} nonce={nonce} calldata={data[:10]}…({len(data) // 2}B)")
            return dict(dry=True, label=label)
        return self._send_real(ctx, label, to, data, value, gas_hint)

    def _send_real(self, ctx, label, to, data, value, gas_hint):
        w3, acct = ctx["w3"], ctx["acct"]
        tx = {"chainId": CHAIN_ID, "to": w3.to_checksum_address(to), "from": acct.address,
              "value": int(value), "data": data, "nonce": ctx["nonce"], "gasPrice": int(ctx["gas_price"])}
        gas = int(self.g("live_gas_limit", 0))
        if gas <= 0:
            try:
                gas = int(w3.eth.estimate_gas(dict(tx)) * 1.25)
            except Exception:
                gas = gas_hint
        tx["gas"] = gas
        signed = acct.sign_transaction(tx)
        raw = getattr(signed, "raw_transaction", None) or getattr(signed, "rawTransaction")
        h = w3.eth.send_raw_transaction(raw)
        ctx["nonce"] += 1                       # keep approve + swap sequential within one trade
        txh = h.hex()
        if not txh.startswith("0x"):
            txh = "0x" + txh
        self.log.info(f"[LIVE] SENT {label} tx={txh} gas={gas} gasPrice={ctx['gas_price'] / 1e9:.2f}gwei")
        try:
            rc = w3.eth.wait_for_transaction_receipt(h, timeout=int(self.g("live_tx_timeout_s", 90)))
            ok = int(rc.get("status", 0)) == 1
            self.log.info(f"[LIVE] {'OK' if ok else 'FAIL'} {label} tx={txh} block={rc.get('blockNumber')}")
            return dict(dry=False, label=label, hash=txh, ok=ok, block=rc.get("blockNumber"), gas=gas)
        except Exception as e:
            self.log.warning(f"[LIVE] receipt wait failed {label} tx={txh}: {e!r}")
            return dict(dry=False, label=label, hash=txh, ok=None, gas=gas)

    # ---------- honeypot blacklist (chia sẻ với paper qua cùng 1 file) ----------
    def _blacklisted(self, addr):
        try:
            cur = self._jload(self.blacklist_path, []) or []
            return addr.lower() in {(e.get("addr") if isinstance(e, dict) else e).lower() for e in cur}
        except Exception:
            return False

    def _blacklist_add(self, addr, reason=""):
        addr = addr.lower()
        try:
            cur = self._jload(self.blacklist_path, []) or []
            if any((e.get("addr") if isinstance(e, dict) else e).lower() == addr for e in cur):
                return
            cur.append(dict(addr=addr, reason=str(reason)[:120], t=time.time(), t7=self._f7(time.time())))
            self._jsave(self.blacklist_path, cur[-5000:])
            self.log.warning(f"[LIVE][BLACKLIST] +{addr} ({reason})")
        except Exception as e:
            self.log.warning(f"[LIVE] blacklist add failed {e!r}")

    # ---------- canary: bán thử THẬT ngay sau khi mua ----------
    def _canary(self, ctx, base, quote, decimals, sym):
        """Bắt honeypot 'blacklist theo ví' — loại cho người khác bán nhưng chặn
        đúng ví vừa mua. Bán thử 1 phần nhỏ bằng CHÍNH ví bot; revert = honeypot.
        Trả (ok, remaining_tokens, canary_amt_raw)."""
        w3 = ctx["w3"]
        try:
            bal = self._balance_of(w3, base, ctx["addr"])
        except Exception as e:
            self.log.warning(f"[LIVE] canary {sym}: không đọc được balance ({e!r}) -> bỏ qua canary")
            return True, None, 0              # không chắc -> không chặn; exit thật sẽ lộ
        if bal <= 0:
            self.log.warning(f"[LIVE] canary {sym}: MUA xong balance=0 -> honeypot")
            return False, 0, 0
        frac = max(0.01, min(0.9, float(self.g("live_canary_frac", 0.1))))
        amt = max(1, int(bal * frac))
        deadline = int(time.time()) + int(self.g("live_deadline_s", 60))
        try:
            if self._allowance(w3, base, ctx["addr"], C.ROUTER) < amt:
                approve_amt = MAX_UINT if self.g("live_approve_mode") == "max" else amt
                self._dispatch(ctx, f"APPROVE {base[:8]}… (canary {sym})", base,
                               _approve_data(C.ROUTER, approve_amt), 0, 60000)
        except Exception:
            pass
        res = self._dispatch(ctx, f"CANARY-SELL {sym} {frac * 100:.0f}%", C.ROUTER,
                             _swap_data(amt, 1, [base, quote], ctx["addr"], deadline), 0, 350000)
        ok = bool(res and res.get("ok"))
        try:
            remaining = self._balance_of(w3, base, ctx["addr"]) / 10 ** decimals
        except Exception:
            remaining = None
        self.log.info(f"[LIVE] canary {sym}: {'BÁN ĐƯỢC' if ok else 'REVERT (honeypot)'} "
                      f"(bán thử {frac * 100:.0f}%, còn lại ~{remaining})")
        return ok, remaining, amt

    # ---------- entry ----------
    def try_buy(self, pair, r, meta, rq_raw, rt_raw, qu, mid, blk):
        if not self.active():
            return
        with self.lk:
            self._rollover_day()
            sym = meta.get("sym", "?")
            if any(o["pair"] == pair for o in self.st["open"]):
                return                          # already holding this pair live
            if len(self.st["open"]) >= int(self.g("live_max_open", 1)):
                return self._skip(sym, f"max_open ({len(self.st['open'])})")
            size_usd = float(self.g("live_size_usd", 10.0))
            in_use = sum(o["size_usd"] for o in self.st["open"])
            if in_use + size_usd > float(self.g("live_max_total_usd", 50.0)) + 1e-9:
                return self._skip(sym, f"max_total_usd (in_use=${in_use:.2f}+{size_usd})")

            quote, base = r["quote"], r["base"]
            if self._blacklisted(base):
                return self._skip(sym, "blacklisted honeypot")
            rq, rt = rq_raw / 1e18, rt_raw / 10 ** meta["decimals"]
            if rq <= 0 or rt <= 0 or qu is None or qu <= 0:
                return self._skip(sym, "giá/thanh khoản không hợp lệ")
            q = size_usd / qu                   # quote-token amount to spend
            expect_tokens = C.buy_tokens(rq, rt, q)
            if expect_tokens <= 0:
                return self._skip(sym, "expected tokens = 0")
            mid_q = rq / rt                     # quote per token (mid)
            eff_q = q / expect_tokens           # quote per token actually paid
            impact = (eff_q / mid_q - 1) if mid_q else 1.0
            if impact > float(self.g("live_max_price_impact", 0.15)):
                return self._skip(sym, f"price impact {impact * 100:.1f}% > max")

            amount_in = int(q * 10 ** QUOTE_DECIMALS)
            min_tokens = expect_tokens * (1 - float(self.g("live_slippage", 0.01)))
            amount_out_min = int(min_tokens * 10 ** meta["decimals"])
            path = [quote, base]

            ctx, reason = self._chain_ctx()
            if ctx:
                cap = float(self.g("live_max_gas_gwei", 5.0)) * 1e9
                if ctx["gas_price"] > cap:
                    return self._skip(sym, f"gas {ctx['gas_price'] / 1e9:.2f}gwei > cap {cap / 1e9:.2f}")
                if ctx["bnb"] < float(self.g("live_min_gas_bnb", 0.01)) * 1e18:
                    return self._skip(sym, f"BNB {ctx['bnb'] / 1e18:.4f} < min_gas")
                wv = self._wallet_usd(ctx, quote, qu)
                if wv is not None and wv < float(self.g("live_min_wallet_usd", 15.0)):
                    return self._skip(sym, f"ví ${wv:.2f} < min_wallet")
            elif self._sending():
                self.log.warning(f"[LIVE] ABORT buy {sym}: {reason}")
                return

            to = (ctx and ctx["addr"]) or self._derive_addr() or ZERO_ADDR
            deadline = int(time.time()) + int(self.g("live_deadline_s", 60))
            buy_res = None
            # approve the QUOTE token for the router if needed
            need_approve = True
            if ctx:
                try:
                    need_approve = self._allowance(ctx["w3"], quote, ctx["addr"], C.ROUTER) < amount_in
                except Exception:
                    need_approve = True
            if need_approve:
                approve_amt = MAX_UINT if self.g("live_approve_mode") == "max" else amount_in
                res = self._dispatch(ctx, f"APPROVE {quote[:8]}… (buy {sym})", quote,
                                     _approve_data(C.ROUTER, approve_amt), 0, 60000)
                if res and res.get("dry") is False and res.get("ok") is False:
                    return self.log.warning(f"[LIVE] approve failed, abort buy {sym}")
            buy_res = self._dispatch(ctx, f"BUY {sym} ${size_usd}", C.ROUTER,
                                     _swap_data(amount_in, amount_out_min, path, to, deadline), 0, 350000)
            if buy_res and buy_res.get("dry") is False and buy_res.get("ok") is False:
                return self.log.warning(f"[LIVE] buy swap FAILED {sym}, not recording position")

            # --- Canary: bán thử THẬT ngay để chắc ví mình bán được (chỉ khi gửi thật) ---
            canary = None
            if self._sending() and bool(self.g("live_canary", True)) and ctx:
                cok, remaining, _camt = self._canary(ctx, base, quote, meta["decimals"], sym)
                canary = dict(ok=cok, remaining=remaining)
                if not cok:                     # honeypot theo ví -> coi như mất, không giữ vị thế mở
                    self._blacklist_add(base, "canary_sell_revert")
                    self.st["n_closed"] = int(self.st.get("n_closed", 0)) + 1
                    self.st["realized_pnl"] = round(float(self.st.get("realized_pnl", 0.0)) - size_usd, 6)
                    self.st["consec_losses"] = int(self.st.get("consec_losses", 0)) + 1
                    self.st["day_loss"] = round(float(self.st.get("day_loss", 0.0)) + size_usd, 6)
                    rec = dict(pair=pair, sym=sym, token=base, quote=quote, size_usd=size_usd,
                               proceeds_usd=0.0, pnl=round(-size_usd, 4), reason="honeypot_canary",
                               t_entry=time.time(), t_exit=time.time(), t_exit_7=self._f7(time.time()),
                               hold_h=0.0, dry=False, buy_hash=(buy_res or {}).get("hash"))
                    self.st.setdefault("closed", []).append(rec)
                    self.st["closed"] = self.st["closed"][-200:]
                    self.st["last_action"] = dict(t=time.time(), kind="canary_fail", sym=sym, dry=False)
                    try:
                        self._jappend(self.trades_path, rec)
                    except Exception:
                        pass
                    self.log.warning(f"[LIVE] CANARY FAIL {sym}: ví KHÔNG bán được -> honeypot, "
                                     f"mất ~${size_usd}, đã blacklist")
                    self._check_autolock()
                    self._save()
                    return
                if remaining and remaining > 0:
                    expect_tokens = remaining   # giữ phần còn lại; định giá exit theo balance thật

            pos = dict(pair=pair, base=base, quote=quote, sym=sym, decimals=meta["decimals"],
                       q_is0=r["q_is0"], size_usd=size_usd, amount_in=amount_in, tokens=expect_tokens,
                       entry_mid=mid, entry_blk=blk, t_entry=time.time(), t_entry_7=self._f7(time.time()),
                       price_impact=round(impact, 4), dry=not self._sending(),
                       buy_hash=(buy_res or {}).get("hash"), canary=canary)
            self.st["open"].append(pos)
            self.st["last_action"] = dict(t=time.time(), kind="buy", sym=sym, dry=pos["dry"])
            self._save()

    # ---------- exit ----------
    def try_sell(self, pair, rr, qu, why):
        """rr = raw (reserve0, reserve1) of the pair at exit. Mirrors the paper exit trigger."""
        if not self.active():
            return
        with self.lk:
            pos = next((o for o in self.st["open"] if o["pair"] == pair and not o.get("exiting")), None)
            if not pos:
                return
            pos["exiting"] = True
            sym = pos["sym"]
            rq_raw, rt_raw = (rr[0], rr[1]) if pos["q_is0"] else (rr[1], rr[0])
            rq, rt = rq_raw / 1e18, rt_raw / 10 ** pos["decimals"]
            if rt <= 0 or qu is None or qu <= 0:
                pos.pop("exiting", None)
                return self.log.warning(f"[LIVE] sell {sym}: reserves không hợp lệ, giữ vị thế")

            tokens = pos["tokens"]
            ctx, reason = self._chain_ctx()
            if self._sending() and not ctx:
                pos.pop("exiting", None)
                return self.log.warning(f"[LIVE] ABORT sell {sym}: {reason} (giữ vị thế)")
            if ctx:                             # real mode: sell the actual on-chain balance
                try:
                    bal = self._balance_of(ctx["w3"], pos["base"], ctx["addr"])
                    if bal > 0:
                        tokens = bal / 10 ** pos["decimals"]
                except Exception:
                    pass

            expect_quote = C.sell_quote(rq, rt, tokens)          # quote-token out
            min_quote = expect_quote * (1 - float(self.g("live_sell_slippage", 0.02)))
            amount_in = int(tokens * 10 ** pos["decimals"])
            amount_out_min = int(min_quote * 10 ** QUOTE_DECIMALS)
            path = [pos["base"], pos["quote"]]
            to = (ctx and ctx["addr"]) or self._derive_addr() or ZERO_ADDR
            deadline = int(time.time()) + int(self.g("live_deadline_s", 60))

            need_approve = True
            if ctx:
                try:
                    need_approve = self._allowance(ctx["w3"], pos["base"], ctx["addr"], C.ROUTER) < amount_in
                except Exception:
                    need_approve = True
            if need_approve:
                approve_amt = MAX_UINT if self.g("live_approve_mode") == "max" else amount_in
                self._dispatch(ctx, f"APPROVE {pos['base'][:8]}… (sell {sym})", pos["base"],
                               _approve_data(C.ROUTER, approve_amt), 0, 60000)
            sell_res = self._dispatch(ctx, f"SELL {sym} ({why})", C.ROUTER,
                                      _swap_data(amount_in, amount_out_min, path, to, deadline), 0, 350000)

            proceeds_usd = expect_quote * qu
            pnl = proceeds_usd - pos["size_usd"]
            self.st["open"] = [o for o in self.st["open"] if o is not pos]
            self.st["n_closed"] = int(self.st.get("n_closed", 0)) + 1
            self.st["realized_pnl"] = round(float(self.st.get("realized_pnl", 0.0)) + pnl, 6)
            if pnl < 0:
                self.st["consec_losses"] = int(self.st.get("consec_losses", 0)) + 1
                self.st["day_loss"] = round(float(self.st.get("day_loss", 0.0)) - pnl, 6)
            else:
                self.st["consec_losses"] = 0
            rec = dict(pair=pair, sym=sym, token=pos["base"], quote=pos["quote"], size_usd=pos["size_usd"],
                       tokens=tokens, entry_mid=pos.get("entry_mid"), exit_mid=(rq / rt * qu if rt else 0),
                       proceeds_usd=round(proceeds_usd, 4), pnl=round(pnl, 4), reason=why,
                       t_entry=pos["t_entry"], t_exit=time.time(), t_exit_7=self._f7(time.time()),
                       hold_h=round((time.time() - pos["t_entry"]) / 3600, 4), dry=not self._sending(),
                       buy_hash=pos.get("buy_hash"), sell_hash=(sell_res or {}).get("hash"))
            self.st.setdefault("closed", []).append(rec)
            self.st["closed"] = self.st["closed"][-200:]
            self.st["last_action"] = dict(t=time.time(), kind="sell", sym=sym, dry=rec["dry"])
            try:
                self._jappend(self.trades_path, rec)
            except Exception as e:
                self.log.warning(f"[LIVE] live_trades.jsonl append failed {e!r}")
            self.log.info(f"[LIVE]{'[DRY]' if rec['dry'] else ''} SELL {sym} reason={why} "
                          f"~proceeds=${proceeds_usd:.3f} pnl=${pnl:+.3f}")
            self._check_autolock()
            self._save()

    def _check_autolock(self):
        reasons = []
        if int(self.st.get("consec_losses", 0)) >= int(self.g("live_max_consec_losses", 3)):
            reasons.append(f"{self.st['consec_losses']} lệnh thua liên tiếp")
        if float(self.st.get("day_loss", 0.0)) >= float(self.g("live_daily_loss_usd", 20.0)):
            reasons.append(f"lỗ trong ngày ${self.st['day_loss']:.2f}")
        if reasons:
            self.st["locked"] = True
            self.st["lock_reason"] = "; ".join(reasons)
            try:
                with open(self.killfile, "w") as f:
                    f.write(self.st["lock_reason"])
            except Exception:
                pass
            self.log.warning(f"[LIVE] AUTO-LOCK: {self.st['lock_reason']} — xoá {self.killfile} để bật lại")

    # ---------- equity curve (realized PnL over time, for the UI chart) ----------
    def snapshot_equity(self):
        with self.lk:
            rec = dict(t=time.time(), t7=self._f7(time.time()),
                       eq={"Live": round(float(self.st.get("realized_pnl", 0.0)), 4)},
                       open=len(self.st.get("open", [])))
        try:
            self._jappend(self.equity_path, rec)
        except Exception as e:
            self.log.warning(f"[LIVE] live_equity.jsonl append failed {e!r}")

    # ---------- status (for the backend/UI) ----------
    def status(self):
        with self.lk:
            return dict(
                enabled=bool(self.g("live_enabled")), dry_run=bool(self.g("live_dry_run", True)),
                locked=bool(self.st.get("locked")), lock_reason=self.st.get("lock_reason", ""),
                kill=os.path.exists(self.killfile), open=len(self.st.get("open", [])),
                n_closed=int(self.st.get("n_closed", 0)), realized_pnl=round(float(self.st.get("realized_pnl", 0.0)), 4),
                day=self.st.get("day"), day_loss=round(float(self.st.get("day_loss", 0.0)), 4),
                consec_losses=int(self.st.get("consec_losses", 0)),
                open_positions=self.st.get("open", []), recent=self.st.get("closed", [])[-20:])
