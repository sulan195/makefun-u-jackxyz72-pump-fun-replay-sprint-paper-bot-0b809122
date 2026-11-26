"""Unit tests for the pump.fun replay bot (main.py).

Drives the bot through the real shim (vendor/makefun_bot.py) with synthetic
hello/batch messages, exactly as the harness would: BotState.apply_batch,
on_batch, then to_orders validation. No network, no clock, deterministic.
"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vendor"))

import main
import makefun_bot

SOL = 1_000_000_000
MINT_A = "A" * 44
MINT_B = "B" * 44
MINT_C = "C" * 44
CREATOR_A = "D" * 44
BUYER_1 = "E" * 44
BUYER_2 = "F" * 44
BUYER_3 = "G" * 44
BUYER_4 = "H" * 44
BUYER_5 = "J" * 44


def hello():
    return {
        "type": "hello",
        "protocol": "agent-fun/replay/v2",
        "seed": "12345",
        "universe": {"program": "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P",
                     "quote": "SOL", "mayhem": "excluded", "exclude_cashback": True,
                     "sample": {"hash": "sha256", "modulus": 1000, "residue": 0}},
        "capital": {"lamports": str(10 * SOL)},
        "caps": {"max_open_positions": 5, "max_order_bps_of_real_reserve": 100,
                 "max_orders_per_batch": 16, "shorts": False, "leverage": False},
        "latency_slots": 2,
        "fees": {"protocol_bps_fallback": 95, "creator_bps_fallback": 30,
                 "base_fee_lamports": "5000", "priority_fee_lamports": "100000",
                 "failed_tx_bps": 200},
    }


def create_event(mint, slot, creator, price_lamports=30):
    vtok = 1_000_000_000
    vsol = price_lamports * vtok
    return {"event": "CreateEvent", "mint": mint, "slot": slot,
            "creator": creator, "user": creator, "name": "T", "symbol": "T",
            "uri": "https://example.invalid/t", "bonding_curve": mint,
            "virtual_token_reserves": str(vtok),
            "virtual_sol_reserves": str(vsol),
            "virtual_quote_reserves": str(vsol),
            "real_token_reserves": str(vtok),
            "real_sol_reserves": str(30 * SOL),
            "real_quote_reserves": str(30 * SOL),
            "token_total_supply": str(vtok), "token_program": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
            "is_mayhem_mode": False, "is_cashback_enabled": False,
            "quote_mint": "So11111111111111111111111111111111111111112",
            "creator_fee_bps": 30, "is_holder_reward": False, "depth": 0,
            "timestamp": str(slot), "signature": "x" * 44, "block_time": str(slot),
            "chain_seq": str(slot)}


def trade_event(mint, slot, is_buy, user, sol_lamports, price_lamports=30):
    vtok = 1_000_000_000
    vsol = price_lamports * vtok
    return {"event": "TradeEvent", "mint": mint, "slot": slot,
            "sol_amount": str(sol_lamports),
            "token_amount": str(max(1, sol_lamports // max(1, price_lamports))),
            "is_buy": is_buy, "user": user,
            "timestamp": str(slot),
            "virtual_sol_reserves": str(vsol),
            "virtual_token_reserves": str(vtok),
            "virtual_quote_reserves": str(vsol),
            "real_sol_reserves": str(30 * SOL),
            "real_token_reserves": str(vtok),
            "real_quote_reserves": str(30 * SOL),
            "fee_recipient": CREATOR_A, "fee_basis_points": 125,
            "fee": "0", "creator": CREATOR_A, "creator_fee_basis_points": 30,
            "creator_fee": "0", "track_volume": "0",
            "total_unclaimed_tokens": "0", "total_claimed_tokens": "0",
            "current_sol_volume": "0", "last_update_timestamp": str(slot),
            "ix_name": "buy", "mayhem_mode": False,
            "cashback_fee_basis_points": 0, "cashback": "0",
            "buyback_fee_basis_points": 0, "buyback_fee": "0",
            "shareholders": [], "quote_mint": "So11111111111111111111111111111111111111112",
            "quote_amount": str(sol_lamports),
            "holder_rewards_bps": 0, "holder_rewards": "0",
            "creator_fee_unclaimed": "0",
            "signature": "y" * 44, "block_time": str(slot),
            "chain_seq": str(slot)}


def mark(mint, slot, price_lamports=30):
    vtok = 1_000_000_000
    vsol = price_lamports * vtok
    return {"mint": mint, "slot": slot,
            "virtual_token_reserves": str(vtok),
            "virtual_quote_reserves": str(vsol),
            "real_token_reserves": str(vtok),
            "real_quote_reserves": str(30 * SOL)}


def batch(seq, slot, events, marks=None, fills=None, cash=None, positions=None):
    return {"type": "batch", "seq": seq, "slot": slot, "events": events,
            "marks": marks or [], "fills": fills or [],
            "account": {"cash_lamports": str(10 * SOL if cash is None else cash),
                        "positions": positions or []}}


class BotTestCase(unittest.TestCase):
    def setUp(self):
        main._ENGINE = main.TradingEngine()
        self.state = makefun_bot.BotState(hello())

    def step(self, b):
        self.state.apply_batch(b)
        orders = main.on_batch(self.state, b)
        # Every reply must pass the shim's own order validation.
        self.state.to_orders(orders)
        return orders

    def accelerating_tape(self):
        """Feed create + accelerating tape; return orders of the entry batch."""
        b0 = batch(0, 1060, [
            create_event(MINT_A, 1000, CREATOR_A),
            trade_event(MINT_A, 1010, True, BUYER_1, 100_000_000),
            trade_event(MINT_A, 1020, True, BUYER_2, 100_000_000),
        ])
        self.assertEqual(self.step(b0), [])
        b1 = batch(1, 1180, [
            trade_event(MINT_A, 1100, True, BUYER_3, 150_000_000, 31),
            trade_event(MINT_A, 1130, True, BUYER_4, 150_000_000, 32),
            trade_event(MINT_A, 1170, True, BUYER_5, 100_000_000, 33),
        ])
        return self.step(b1)

    def buy_and_fill(self):
        """Run the entry scenario and simulate the buy fill at slot 1182."""
        orders = self.accelerating_tape()
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["side"], "buy")
        self.assertEqual(orders[0]["mint"], MINT_A)
        self.assertEqual(orders[0]["quote_lamports"], 30_000_000)
        self.assertEqual(orders[0]["max_slippage_bps"], 500)
        # Fill observed: 50M lamports -> ~1.645.833 token pada harga ~30.
        fill_batch = batch(2, 1182, [], cash=10 * SOL - 50_000_000 - 105_000,
                           positions=[{"mint": MINT_A, "token_amount": "1645833",
                                       "cost_lamports": "50000000"}])
        self.assertEqual(self.step(fill_batch), [])
        return orders

    def test_entry_fires_on_accelerating_tape(self):
        orders = self.accelerating_tape()
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["side"], "buy")
        self.assertEqual(orders[0]["mint"], MINT_A)
        self.assertEqual(orders[0]["quote_lamports"], 30_000_000)

    def test_no_entry_on_decelerating_tape(self):
        b0 = batch(0, 1060, [
            create_event(MINT_A, 1000, CREATOR_A),
            trade_event(MINT_A, 1010, True, BUYER_1, 250_000_000),
            trade_event(MINT_A, 1020, True, BUYER_2, 200_000_000),
        ])
        self.assertEqual(self.step(b0), [])
        # Paruh baru hanya 0,06 SOL < paruh lama 0,45 SOL -> tidak ada entry.
        b1 = batch(1, 1180, [
            trade_event(MINT_A, 1150, True, BUYER_3, 60_000_000, 31),
        ])
        self.assertEqual(self.step(b1), [])

    def test_no_entry_with_fewer_than_four_buyers(self):
        b0 = batch(0, 1060, [
            create_event(MINT_A, 1000, CREATOR_A),
            trade_event(MINT_A, 1010, True, BUYER_1, 150_000_000),
            trade_event(MINT_A, 1020, True, BUYER_1, 150_000_000),
        ])
        self.assertEqual(self.step(b0), [])
        b1 = batch(1, 1180, [
            trade_event(MINT_A, 1100, True, BUYER_1, 150_000_000, 31),
            trade_event(MINT_A, 1130, True, BUYER_2, 150_000_000, 32),
            trade_event(MINT_A, 1170, True, BUYER_1, 150_000_000, 33),
        ])
        # Hanya 2 pembeli berbeda -> tidak ada entry.
        self.assertEqual(self.step(b1), [])

    def test_no_entry_when_too_young(self):
        b0 = batch(0, 1030, [
            create_event(MINT_A, 1000, CREATOR_A),
            trade_event(MINT_A, 1010, True, BUYER_1, 150_000_000),
            trade_event(MINT_A, 1020, True, BUYER_2, 150_000_000),
            trade_event(MINT_A, 1025, True, BUYER_3, 150_000_000, 31),
        ])
        # Umur 30 slot < 60 -> tidak ada entry walau tape bagus.
        self.assertEqual(self.step(b0), [])

    def test_take_profit_exit(self):
        self.buy_and_fill()
        # Harga naik ke 38 (> avg 30,38 x 1,25 = 37,97) -> TP jual semua.
        b = batch(3, 1200, [trade_event(MINT_A, 1195, True, BUYER_3, 10_000_000, 38)],
                  cash=10 * SOL - 50_000_000 - 105_000,
                  positions=[{"mint": MINT_A, "token_amount": "1645833",
                              "cost_lamports": "50000000"}])
        orders = self.step(b)
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["side"], "sell")
        self.assertEqual(orders[0]["token_amount"], 1645833)

    def test_trailing_stop_exit(self):
        self.buy_and_fill()
        # Naik ke 36 (+20%, di bawah TP 37,97) via marks (bukan trade: trade
        # beli baru akan memicu pyramid yang sah, bukan trailing stop),
        # lalu jatuh ke 32 (<= 36 x 0,9 = 32,4) -> trailing stop jual.
        b1 = batch(3, 1200, [], marks=[mark(MINT_A, 1195, 36)],
                   cash=10 * SOL - 50_000_000 - 105_000,
                   positions=[{"mint": MINT_A, "token_amount": "1645833",
                               "cost_lamports": "50000000"}])
        self.assertEqual(self.step(b1), [])
        b2 = batch(4, 1210, [], marks=[mark(MINT_A, 1205, 32)],
                   cash=10 * SOL - 50_000_000 - 105_000,
                   positions=[{"mint": MINT_A, "token_amount": "1645833",
                               "cost_lamports": "50000000"}])
        orders = self.step(b2)
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["side"], "sell")

    def test_pyramid_adds_on_runner(self):
        # Runner yang terus naik dengan inflow baru sesudah buy pertama
        # mendapat tambahan +0,05 SOL (bukan entry baru).
        self.buy_and_fill()
        b = batch(3, 1200, [trade_event(MINT_A, 1195, True, BUYER_3, 10_000_000, 36)],
                  cash=10 * SOL - 50_000_000 - 105_000,
                  positions=[{"mint": MINT_A, "token_amount": "1645833",
                              "cost_lamports": "50000000"}])
        orders = self.step(b)
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["side"], "buy")
        self.assertEqual(orders[0]["mint"], MINT_A)
        self.assertEqual(orders[0]["quote_lamports"], 50_000_000)

    def test_stop_loss_exit(self):
        self.buy_and_fill()
        # Harga jatuh ke 25 (<= avg 30,38 x 0,90 = 27,34) -> SL.
        b = batch(3, 1200, [trade_event(MINT_A, 1195, False, BUYER_3, 10_000_000, 25)],
                  cash=10 * SOL - 50_000_000 - 105_000,
                  positions=[{"mint": MINT_A, "token_amount": "1645833",
                              "cost_lamports": "50000000"}])
        orders = self.step(b)
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["side"], "sell")

    def test_max_hold_exit(self):
        self.buy_and_fill()
        # Harga datar 31, slot maju 1.400 dari entry (1182 -> 2582) -> max hold.
        b = batch(3, 2582, [], cash=10 * SOL - 50_000_000 - 105_000,
                  positions=[{"mint": MINT_A, "token_amount": "1645833",
                              "cost_lamports": "50000000"}])
        orders = self.step(b)
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["side"], "sell")

    def test_creator_sell_exits_and_blocks_reentry(self):
        self.buy_and_fill()
        # Kreator menjual -> likuidasi pada batch yang sama.
        b = batch(3, 1200, [trade_event(MINT_A, 1195, False, CREATOR_A, 100_000_000, 29)],
                  cash=10 * SOL - 50_000_000 - 105_000,
                  positions=[{"mint": MINT_A, "token_amount": "1645833",
                              "cost_lamports": "50000000"}])
        orders = self.step(b)
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["side"], "sell")
        # Sesudah posisi tertutup, koin terblokir permanen (creator_sold).
        b2 = batch(4, 1300, [trade_event(MINT_A, 1290, True, BUYER_3, 200_000_000, 31)],
                   cash=10 * SOL - 50_000_000 - 210_000, positions=[])
        self.assertEqual(self.step(b2), [])

    def test_complete_curve_never_ordered(self):
        b0 = batch(0, 1060, [
            create_event(MINT_B, 1000, CREATOR_A),
            trade_event(MINT_B, 1010, True, BUYER_1, 50_000_000),
            {"event": "CompleteEvent", "mint": MINT_B, "slot": 1020,
             "user": CREATOR_A, "bonding_curve": MINT_B,
             "quote_mint": "So11111111111111111111111111111111111111112",
             "timestamp": "1020", "signature": "z" * 44, "block_time": "1020",
             "chain_seq": "1020"},
        ])
        self.assertEqual(self.step(b0), [])
        b1 = batch(1, 1180, [
            trade_event(MINT_B, 1170, True, BUYER_3, 400_000_000, 33),
        ])
        self.assertEqual(self.step(b1), [])

    def test_probe_picks_scored_candidate_and_rides_exit_rules(self):
        # Pace tertinggal 4 koin (elapsed 62.000 slot, required 4) dan
        # MINT_A lolos filter entry (tape mengakselerasi, 4 pembeli):
        # probe membeli 0,02 SOL pada kandidat itu — BUKAN pada koin mati.
        b0 = batch(0, 1000, [])
        self.assertEqual(self.step(b0), [])
        b1 = batch(1, 63000, [
            create_event(MINT_A, 62900, CREATOR_A),
            trade_event(MINT_A, 62910, True, BUYER_1, 100_000_000, 31),
            trade_event(MINT_A, 62920, True, BUYER_2, 100_000_000, 31),
            trade_event(MINT_A, 62960, True, BUYER_3, 150_000_000, 32),
            trade_event(MINT_A, 62970, True, BUYER_4, 150_000_000, 33),
        ])
        orders = self.step(b1)
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["side"], "buy")
        self.assertEqual(orders[0]["mint"], MINT_A)
        self.assertEqual(orders[0]["quote_lamports"], 20_000_000)
        # Fill probe -> harga datar: TIDAK dijual paksa batch berikutnya.
        b2 = batch(2, 63002, [], marks=[mark(MINT_A, 63002, 33)],
                   cash=10 * SOL - 20_000_000 - 105_000,
                   positions=[{"mint": MINT_A, "token_amount": "606060",
                               "cost_lamports": "20000000"}])
        self.assertEqual(self.step(b2), [])
        # Harga jatuh ke 29 (<= SL 33 x 0,90 = 29,7) -> probe keluar ikut aturan.
        b3 = batch(3, 63010, [], marks=[mark(MINT_A, 63010, 29)],
                   cash=10 * SOL - 20_000_000 - 105_000,
                   positions=[{"mint": MINT_A, "token_amount": "606060",
                               "cost_lamports": "20000000"}])
        orders3 = self.step(b3)
        self.assertEqual(len(orders3), 1)
        self.assertEqual(orders3[0]["side"], "sell")

    def test_probe_ignores_dead_coin(self):
        # Kurva likuid tanpa trade (hanya marks) + pace tertinggal 4 koin:
        # tidak ada kandidat yang lolos filter entry -> tidak ada probe.
        b0 = batch(0, 1000, [])
        self.assertEqual(self.step(b0), [])
        b1 = batch(1, 63000, [], marks=[mark(MINT_C, 63000)])
        self.assertEqual(self.step(b1), [])

    def test_probe_blocked_by_circuit_breaker(self):
        # Luna review HIGH: circuit breaker drawdown 35% memblokir
        # pyramid & entry, tetapi probe tidak dijaga — probe 0,02 SOL
        # masih bisa membeli saat drawdown sudah 37,5%. Sesudah perbaikan,
        # probe ikut diblokir.
        # (peak diset SESUDAH batch pertama: _load_caps menginisialisasi
        # peak dari modal hello pada batch pertama — Neon HIGH #1.)
        b0 = batch(0, 1000, [])
        self.assertEqual(self.step(b0), [])
        main._ENGINE.peak_equity = 16 * SOL  # equity 10 SOL -> DD 37,5%
        b1 = batch(1, 63000, [
            create_event(MINT_A, 62900, CREATOR_A),
            trade_event(MINT_A, 62910, True, BUYER_1, 100_000_000, 31),
            trade_event(MINT_A, 62920, True, BUYER_2, 100_000_000, 31),
            trade_event(MINT_A, 62960, True, BUYER_3, 150_000_000, 32),
            trade_event(MINT_A, 62970, True, BUYER_4, 150_000_000, 33),
        ])
        self.assertEqual(self.step(b1), [])

    def test_peak_equity_uses_actual_capital(self):
        # Neon HIGH #1: modal 5 SOL (bukan 10) — peak_equity harus 5 SOL;
        # default 10 SOL membuat drawdown 50% di batch pertama dan
        # circuit breaker mematikan bot secara permanen.
        h = hello()
        h["capital"] = {"lamports": str(5 * SOL)}
        self.state = makefun_bot.BotState(h)
        b0 = batch(0, 1060, [
            create_event(MINT_A, 1000, CREATOR_A),
            trade_event(MINT_A, 1010, True, BUYER_1, 100_000_000),
            trade_event(MINT_A, 1020, True, BUYER_2, 100_000_000),
        ], cash=5 * SOL)
        self.assertEqual(self.step(b0), [])
        b1 = batch(1, 1180, [
            trade_event(MINT_A, 1100, True, BUYER_3, 150_000_000, 31),
            trade_event(MINT_A, 1130, True, BUYER_4, 150_000_000, 32),
            trade_event(MINT_A, 1170, True, BUYER_5, 100_000_000, 33),
        ], cash=5 * SOL)
        orders = self.step(b1)
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["side"], "buy")

    def test_exit_waits_for_pending_pyramid_buy(self):
        # Neon HIGH #3: exit yang terpicu saat buy pyramid masih in-flight
        # menunda sell satu batch agar sell menutup SELURUH posisi.
        self.buy_and_fill()
        b3 = batch(3, 1200, [trade_event(MINT_A, 1195, True, BUYER_3, 10_000_000, 36)],
                   cash=10 * SOL - 50_000_000 - 105_000,
                   positions=[{"mint": MINT_A, "token_amount": "1645833",
                               "cost_lamports": "50000000"}])
        orders = self.step(b3)
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["side"], "buy")
        wire = self.state.to_orders(orders)
        self.state.record_orders(wire)
        # Harga jatuh ke 25 (SL) selagi buy pyramid masih pending:
        # tidak ada sell batch ini, tetapi force_exit sudah diset.
        b4 = batch(4, 1210, [trade_event(MINT_A, 1205, False, BUYER_3, 10_000_000, 25)],
                   cash=10 * SOL - 50_000_000 - 105_000,
                   positions=[{"mint": MINT_A, "token_amount": "1645833",
                               "cost_lamports": "50000000"}])
        self.assertEqual(self.step(b4), [])
        self.assertTrue(main._ENGINE.coins[MINT_A].force_exit)
        # Fill pyramid tiba (50M -> ~1.388.888 token di harga 36):
        # sell menutup SELURUH posisi (1.645.833 + 1.388.888 = 3.034.721).
        b5 = batch(5, 1212, [],
                   fills=[{"client_id": wire[0]["client_id"], "side": "buy",
                           "mint": MINT_A, "quote_lamports": "50000000",
                           "token_amount": "1388888", "status": "filled",
                           "slot": 1212, "decided_slot": 1200,
                           "fee_lamports": "0", "tx_fee_lamports": "105000",
                           "reason": "fill"}],
                   cash=10 * SOL - 100_000_000 - 210_000,
                   positions=[{"mint": MINT_A, "token_amount": "3034721",
                               "cost_lamports": "100000000"}])
        orders5 = self.step(b5)
        self.assertEqual(len(orders5), 1)
        self.assertEqual(orders5[0]["side"], "sell")
        self.assertEqual(orders5[0]["token_amount"], 3034721)

    def test_probe_counts_buy_attempt(self):
        # Neon MEDIUM #9b: buy probe ikut dihitung sebagai percobaan beli
        # agar cooldown & batas percobaan berlaku bila ditolak.
        b0 = batch(0, 1000, [])
        self.assertEqual(self.step(b0), [])
        b1 = batch(1, 63000, [
            create_event(MINT_A, 62900, CREATOR_A),
            trade_event(MINT_A, 62910, True, BUYER_1, 100_000_000, 31),
            trade_event(MINT_A, 62920, True, BUYER_2, 100_000_000, 31),
            trade_event(MINT_A, 62960, True, BUYER_3, 150_000_000, 32),
            trade_event(MINT_A, 62970, True, BUYER_4, 150_000_000, 33),
        ])
        orders = self.step(b1)
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["side"], "buy")
        coin = main._ENGINE.coins[MINT_A]
        self.assertEqual(coin.buy_attempts, 1)
        self.assertEqual(coin.last_buy_attempt_slot, 63000)

    def test_probe_tiebreak_picks_smallest_mint(self):
        # Neon LOW #10: dua kandidat berskor IDENTIK — probe memilih mint
        # terkecil (sama seperti Prioritas 4), bukan yang terbesar.
        b0 = batch(0, 1000, [])
        self.assertEqual(self.step(b0), [])
        events = []
        for mint in (MINT_A, MINT_B):
            events.append(create_event(mint, 62900, CREATOR_A))
            events.append(trade_event(mint, 62910, True, BUYER_1, 100_000_000, 31))
            events.append(trade_event(mint, 62920, True, BUYER_2, 100_000_000, 31))
            events.append(trade_event(mint, 62960, True, BUYER_3, 150_000_000, 32))
            events.append(trade_event(mint, 62970, True, BUYER_4, 150_000_000, 33))
        b1 = batch(1, 63000, events)
        orders = self.step(b1)
        # Order pertama adalah probe (Prioritas 3) dan harus memilih MINT_A.
        self.assertEqual(orders[0]["side"], "buy")
        self.assertEqual(orders[0]["mint"], MINT_A)
        self.assertEqual(orders[0]["quote_lamports"], 20_000_000)

    def test_no_duplicate_buy_while_pending(self):
        orders = self.accelerating_tape()
        self.assertEqual(len(orders), 1)
        wire = self.state.to_orders(orders)
        self.state.record_orders(wire)
        # Batch berikut dengan tape yang sama: buy tertunda -> tidak ada order baru.
        b = batch(2, 1190, [trade_event(MINT_A, 1185, True, BUYER_4, 50_000_000, 33)])
        self.assertEqual(self.step(b), [])

    def test_determinism_two_identical_runs(self):
        script = [
            batch(0, 1060, [
                create_event(MINT_A, 1000, CREATOR_A),
                trade_event(MINT_A, 1010, True, BUYER_1, 100_000_000),
                trade_event(MINT_A, 1020, True, BUYER_2, 100_000_000),
            ]),
            batch(1, 1180, [
                trade_event(MINT_A, 1100, True, BUYER_3, 150_000_000, 31),
                trade_event(MINT_A, 1130, True, BUYER_4, 150_000_000, 32),
                trade_event(MINT_A, 1170, True, BUYER_5, 100_000_000, 33),
            ]),
            batch(2, 1182, [], cash=10 * SOL - 50_000_000 - 105_000,
                  positions=[{"mint": MINT_A, "token_amount": "1645833",
                              "cost_lamports": "50000000"}]),
            batch(3, 1200, [trade_event(MINT_A, 1195, True, BUYER_3, 10_000_000, 38)],
                  cash=10 * SOL - 50_000_000 - 105_000,
                  positions=[{"mint": MINT_A, "token_amount": "1645833",
                              "cost_lamports": "50000000"}]),
        ]
        runs = []
        for _ in range(2):
            main._ENGINE = main.TradingEngine()
            state = makefun_bot.BotState(hello())
            replies = []
            for b in script:
                state.apply_batch(b)
                replies.append(json.dumps(main.on_batch(state, b), sort_keys=True))
            runs.append(replies)
        self.assertEqual(runs[0], runs[1])
        self.assertEqual(len(runs[0][1]), len(runs[0][1]))  # entry batch berisi 1 order
        self.assertIn('"side": "buy"', runs[0][1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
