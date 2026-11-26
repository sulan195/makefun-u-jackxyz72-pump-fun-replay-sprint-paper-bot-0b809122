"""Pump.fun Replay Sprint — paper trading bot (harness pumpfun-replay/v2).

Strategi hibrida deterministik, diprioritaskan per batch:
  1. EXIT dulu: jual seluruh posisi pada pemicu pertama (take-profit +25%,
     trailing stop -10% dari harga tertinggi posisi, stop-loss -10% vs
     rata-rata beli, max hold 1.400 slot, atau kreator koin menjual).
  2. PYRAMID: tambah +0,05 SOL pada runner yang posisinya sudah untung
     >= 2% (harga naik + net inflow baru sesudah buy terakhir) sampai
     total posisi 0,20 SOL.
  3. GUARDRAIL PROBE: bila pace distinct round-trip tertinggal >= 4 koin
     dari jadwal DAN jendela sudah berjalan >= 60.000 slot (target 22
     koin atas wajib 20), beli 0,02 SOL pada kandidat entry TERBAIK
     menurut filter yang sama dengan entry (bukan kurva paling likuid
     apa pun — probe buta pada koin mati adalah kebocoran terbesar di
     dev: -0,059 SOL dari 9 probe); probe menunggang aturan exit yang
     sama seperti posisi biasa (tanpa pyramid), bukan dijual paksa
     batch berikutnya.
  4. ENTRY confirmed-momentum (beli awal 0,03 SOL): koin berumur >= 60
     slot dengan net inflow jendela 180 slot >= 0,45 SOL yang
     berakselerasi (paruh baru > paruh lama), >= 4 pembeli berbeda
     non-kreator, harga dekat high jendela & ATH, dan <= 2,5x harga
     create (dipotong dari 5x: beli di puncak pompa yang sudah dingin
     adalah sumber kerugian terbesar kedua di dev).

Kalibrasi dari data dev src-calib (1.222 koin, 128.058 event): median peak
1,237x; >= 1,2x 53% koin, >= 1,5x 39%, >= 2x 23%; harga TIDAK PERNAH di bawah
harga create (sifat kurva bonding) sehingga downside holding ~ fee saja;
median 12 trade/koin. Ekonomi: fee 125 bps/sisi + tx 105.000 lamports/order.

Determinisme: tanpa jam, env, atau random tanpa seed; hanya dict berurutan
penyisipan (tanpa set); pengurutan kandidat memakai mint sebagai tiebreak.
Protokol agent-fun/replay/v2 lewat shim vendor/makefun_bot.py (stdlib saja).
"""

from __future__ import annotations

import os
import sys
from collections import deque
from dataclasses import dataclass, field

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bot

LAMPORTS_PER_SOL: int = 1_000_000_000

# Slippage wajib kompetisi: 500 bps (5%) untuk buy maupun sell.
SLIPPAGE_BPS: int = 500

# Fee protokol (95 bps) + fee kreator (30 bps) = 125 bps (1,25%) per sisi fill.
FEE_PER_SIDE_BPS: int = 125
# Dipakai hanya bila state.tx_fee_lamports() tidak tersedia; normalnya shim
# menghitung base + priority fee dari hello (105.000 lamports).
DEFAULT_TX_FEE_LAMPORTS: int = 105_000

# Batas protokol default; nilai hello dipakai bila tersedia.
DEFAULT_MAX_OPEN_POSITIONS: int = 5
DEFAULT_MAX_ORDERS_PER_BATCH: int = 16

# Kas minimum (0,005 SOL) yang tidak dipakai untuk buy agar selalu tersedia
# lamports guna membayar tx fee order sell/exit.
MIN_CASH_RESERVE_LAMPORTS: int = 5_000_000

# Ukuran posisi (modal 10 SOL). Beli awal 0,03 SOL membuat false start murah
# (pecundang tanpa pyramid hanya rugi ~0,004 SOL); pyramid +0,05 SOL pada
# runner yang sudah untung menaikkan pemenang sampai total 0,20 SOL.
# Setiap posisi >= 0,01 SOL (ambang cap & guardrail otomatis terpenuhi).
INITIAL_BUY_LAMPORTS: int = 30_000_000       # 0,03 SOL
MIN_ORDER_LAMPORTS: int = 10_000_000         # 0,01 SOL
PYRAMID_ADD_LAMPORTS: int = 50_000_000       # 0,05 SOL
MAX_POSITION_LAMPORTS: int = 200_000_000      # 0,20 SOL

# Filter ENTRY (confirmed momentum). 403.213 slot / 24 jam ~ 4,67 slot/detik.
# MIN_AGE 60 slot (~13 detik): lewati bundle slot-0 & auto-dump awal.
# MAX_ENTRY_AGE 5.600 slot (~20 menit): hindari koin lama kehilangan narasi.
# TAPE_WINDOW 180 slot (~39 detik): jendela evaluasi akselerasi inflow.
# MAX_IDLE_ENTRY 45 slot (~10 detik): jangan masuk ke tape yang membeku.
MIN_AGE_SLOTS: int = 60
MAX_ENTRY_AGE_SLOTS: int = 5_600
TAPE_WINDOW_SLOTS: int = 180
MAX_IDLE_ENTRY_SLOTS: int = 45

# Ambang kualitas tape untuk ENTRY. Net inflow >= 0,45 SOL menyaring spam
# mikro (median koin hanya 12 trade); >= 4 pembeli berbeda non-kreator
# mencegah ilusi wash-buy tunggal; harga >= 96% high jendela & >= 90% ATH
# mencegah beli pantulan koin jatuh; maks 2,5x harga create (di atas itu
# jarak ke floor melebar).
MIN_ENTRY_NET_INFLOW_LAMPORTS: int = 450_000_000  # 0,45 SOL
MIN_DISTINCT_BUYERS: int = 4
NEAR_HIGH_MIN_RATIO: float = 0.96
NEAR_ATH_MIN_RATIO: float = 0.90
MAX_ENTRY_MULTIPLE_FROM_CREATE: float = 2.5

# Pembatas percobaan order gagal agar tidak membakar tx fee berulang.
MAX_INITIAL_BUY_ATTEMPTS: int = 2
BUY_RETRY_COOLDOWN_SLOTS: int = 15

# Parameter EXIT posisi terbuka (jual seluruh token pada pemicu pertama).
# TP +25% menangkap distribusi >= 1,2x (53%) ke >= 1,5x (39%) dan >= 2x (23%)
# jauh di atas biaya round-trip (~3-5%). Trailing -10% mengunci profit
# runner yang berbalik. SL -10% membatasi rugi bila masuk di atas floor
# (dikalibrasi ulang dari -15% di varian B: SL lebih ketat memotong
# pecundang lebih awal di dev).
# MAX_HOLD 1.400 slot (~5 menit): ~51 koin/jam berarti 1 koin baru tiap
# ~330 slot; batas ~4,2x interval kedatangan agar 5 slot tidak tersandera.
TAKE_PROFIT_RATIO: float = 1.25
TRAILING_STOP_RATIO: float = 0.90
STOP_LOSS_RATIO: float = 0.90
MAX_HOLD_SLOTS: int = 1_400

# Parameter GUARDRAIL PROBE & proteksi drawdown. Wajib >= 20 koin berbeda
# dengan round-trip >= 0,01 SOL; target 22 memberi buffer +2 koin. Horizon
# pace 340.000 slot (~84% dari 403.213 slot/24 jam, ~1 koin per 15.454 slot
# ~ 55 menit) agar target tuntas jauh sebelum penutupan jendela 24 jam.
# Ukuran probe 0,02 SOL memastikan sisi beli maupun jual tetap >> 0,01 SOL.
# Circuit breaker drawdown 35% menjaga jarak aman dari batas diskualifikasi 50%.
GUARDRAIL_TARGET_COINS: int = 22
GUARDRAIL_PACE_HORIZON_SLOTS: int = 340_000
PACE_SLOTS_PER_COIN: int = GUARDRAIL_PACE_HORIZON_SLOTS // GUARDRAIL_TARGET_COINS
PROBE_BUY_LAMPORTS: int = 20_000_000              # 0,02 SOL
# Probe hanya bila pace tertinggal >= 4 koin DAN jendela sudah berjalan
# >= 60.000 slot: di awal jendela pace memang tertinggal sementara
# (entri belum sempat mengalir) dan probe di sana hanya membakar fee.
# Probe adalah entri kecil berkualitas, bukan tambalan tiap keterlambatan.
PROBE_MIN_SHORTFALL: int = 4
PROBE_MIN_ELAPSED_SLOTS: int = 60_000
QUALIFYING_ROUND_TRIP_LAMPORTS: int = 12_000_000  # 0,012 SOL
MAX_DRAWDOWN_CIRCUIT_BREAKER: float = 0.35


# ============================================================================
# STATE PER KOIN & ENGINE
# ============================================================================


@dataclass
class TradeSample:
    """Satu sampel transaksi pada tape inflow koin."""

    seq: int
    slot: int
    is_buy: bool
    user: str
    sol_lamports: int
    spot_price: float


@dataclass
class CoinState:
    """State lengkap per koin untuk evaluasi entry, pyramid, exit, dan probe."""

    mint: str
    created_slot: int | None = None
    create_price: float = 0.0
    creator: str = ""
    is_candidate: bool = False
    is_complete: bool = False
    creator_sold: bool = False

    # Tape aliran order & statistik harga historis koin.
    tape: deque = field(default_factory=deque)
    last_trade_slot: int = -1
    last_spot_price: float = 0.0
    all_time_high: float = 0.0

    # State posisi terbuka saat ini.
    open_tokens: int = 0
    open_cost: int = 0
    max_cost: int = 0
    qualified_buy: bool = False
    avg_buy_price: float = 0.0
    highest_price: float = 0.0
    entry_slot: int = 0
    last_buy_price: float = 0.0
    last_order_spot: float = 0.0
    last_buy_event_seq: int = 0

    # Siklus hidup kampanye posisi & probe.
    buy_attempts: int = 0
    last_buy_attempt_slot: int = -10_000
    completed_campaign: bool = False
    is_probe: bool = False
    force_exit: bool = False


class TradingEngine:
    """Mesin keputusan deterministik berbasis event stream dan snapshot state."""

    def __init__(self) -> None:
        self.coins: dict[str, CoinState] = {}
        # Dict sebagai set berurutan (tanpa set) demi determinisme.
        self.held: dict[str, None] = {}
        self.hot: dict[str, int] = {}
        self.round_trips: dict[str, int] = {}
        self.probed: dict[str, int] = {}
        self.active_probe: str | None = None

        self.first_slot: int | None = None
        self.last_seq: int = -1
        self.event_seq: int = 0
        self.error_count: int = 0

        self.peak_equity: int = 10 * LAMPORTS_PER_SOL
        self.max_open_positions: int = DEFAULT_MAX_OPEN_POSITIONS
        self.max_orders_per_batch: int = DEFAULT_MAX_ORDERS_PER_BATCH
        self.caps_loaded: bool = False

    def _load_caps(self, state) -> None:
        """Baca modal & caps dari hello pada batch pertama."""
        if self.caps_loaded:
            return
        hello = state.hello
        capital = int(hello["capital"]["lamports"])
        if capital > 0:
            # Peak = modal AKTUAL (bukan default 10 SOL): modal < 10 SOL
            # sebelumnya membuat drawdown 50% di batch pertama (Neon HIGH #1).
            self.peak_equity = capital
        caps = hello["caps"]
        max_pos = int(caps["max_open_positions"])
        max_ord = int(caps["max_orders_per_batch"])
        if max_pos > 0:
            self.max_open_positions = max_pos
        if max_ord > 0:
            self.max_orders_per_batch = max_ord
        self.caps_loaded = True

    def _spot_price(self, state, mint: str) -> float:
        """Harga spot kurva (virtual_quote / virtual_token), fallback tape."""
        curve = state.curves.get(mint)
        if curve is not None and curve.virtual_token_reserves > 0:
            if curve.virtual_quote_reserves > 0:
                return curve.virtual_quote_reserves / curve.virtual_token_reserves
        coin = self.coins.get(mint)
        return coin.last_spot_price if coin is not None else 0.0

    def _get_or_create_coin(self, state, mint: str) -> CoinState:
        coin = self.coins.get(mint)
        if coin is not None:
            return coin
        coin = CoinState(mint=mint)
        curve = state.curves.get(mint)
        if curve is not None:
            if curve.created_slot is not None:
                coin.created_slot = int(curve.created_slot)
            if curve.virtual_token_reserves > 0 and curve.virtual_quote_reserves > 0:
                price = curve.virtual_quote_reserves / curve.virtual_token_reserves
                coin.last_spot_price = price
                coin.all_time_high = price
            coin.is_complete = bool(curve.complete)
        self.coins[mint] = coin
        return coin

    def _prune_tape(self, coin: CoinState, current_slot: int) -> None:
        cutoff = current_slot - TAPE_WINDOW_SLOTS
        while coin.tape and coin.tape[0].slot < cutoff:
            coin.tape.popleft()

    def _ingest(self, state, batch: dict) -> None:
        """Lipat events & marks batch ini ke tape dan state koin."""
        current_slot = int(batch["slot"])
        for event in batch["events"]:
            kind = event["event"]
            mint = event["mint"]
            ev_slot = int(event["slot"])
            coin = self._get_or_create_coin(state, mint)

            if kind == "CreateEvent":
                coin.created_slot = ev_slot
                coin.creator = event.get("creator", "")
                coin.is_candidate = True
                v_tok = int(event["virtual_token_reserves"])
                v_sol = int(event.get("virtual_sol_reserves")
                            or event["virtual_quote_reserves"])
                if v_tok > 0 and v_sol > 0:
                    price = v_sol / v_tok
                    coin.create_price = price
                    coin.last_spot_price = price
                    if price > coin.all_time_high:
                        coin.all_time_high = price
                self.hot[mint] = ev_slot

            elif kind == "TradeEvent":
                self.event_seq += 1
                is_buy = bool(event["is_buy"])
                user = event.get("user", "")
                sol_amt = int(event["sol_amount"])
                v_tok = int(event["virtual_token_reserves"])
                v_sol = int(event.get("virtual_sol_reserves")
                            or event["virtual_quote_reserves"])
                if v_tok > 0 and v_sol > 0:
                    price = v_sol / v_tok
                else:
                    price = self._spot_price(state, mint)
                if price > 0.0:
                    coin.last_spot_price = price
                    if price > coin.all_time_high:
                        coin.all_time_high = price
                    if coin.open_tokens > 0 and price > coin.highest_price:
                        coin.highest_price = price

                # Kreator menjual = sinyal rug: likuidasi & blokir permanen.
                if not is_buy and user and coin.creator and user == coin.creator:
                    coin.creator_sold = True
                    if coin.open_tokens > 0:
                        coin.force_exit = True

                coin.last_trade_slot = ev_slot
                coin.tape.append(TradeSample(
                    seq=self.event_seq,
                    slot=ev_slot,
                    is_buy=is_buy,
                    user=user,
                    sol_lamports=max(0, sol_amt),
                    spot_price=price,
                ))
                self._prune_tape(coin, current_slot)
                if (coin.is_candidate and not coin.is_complete
                        and not coin.creator_sold and not coin.completed_campaign):
                    self.hot[mint] = ev_slot

            else:  # CompleteEvent (atau jenis penutup lain): kurva tutup.
                coin.is_complete = True
                self.hot.pop(mint, None)

        for mark in batch["marks"]:
            mint = mark["mint"]
            coin = self.coins.get(mint)
            if coin is None:
                continue
            v_tok = int(mark["virtual_token_reserves"])
            v_quo = int(mark["virtual_quote_reserves"])
            if v_tok > 0 and v_quo > 0:
                price = v_quo / v_tok
                coin.last_spot_price = price
                if price > coin.all_time_high:
                    coin.all_time_high = price
                if coin.open_tokens > 0 and price > coin.highest_price:
                    coin.highest_price = price

    def _pending_sides(self, state) -> tuple[dict[str, None], dict[str, None]]:
        """Mint dengan buy / sell yang masih in-flight (latency 2 slot)."""
        pending_buys: dict[str, None] = {}
        pending_sells: dict[str, None] = {}
        for pending in state.pending.values():
            order = pending.order
            if order["side"] == "buy":
                pending_buys[order["mint"]] = None
            elif order["side"] == "sell":
                pending_sells[order["mint"]] = None
        return pending_buys, pending_sells


    def _sync_positions(self, state, current_slot: int,
                        pending_buys: dict, pending_sells: dict) -> float:
        """Sinkronkan posisi dari snapshot akun; kembalikan rasio drawdown.

        Mendeteksi posisi yang baru tertutup (pembukuan round-trip guardrail),
        posisi baru terisi, dan tranche pyramid yang baru terisi. Menghitung
        ekuitas mark-to-market untuk circuit breaker drawdown.
        """
        # Posisi yang baru tertutup -> pembukuan round-trip guardrail.
        # fee_net dipakai est_sell di bawah (sebelumnya magic number 0.985,
        # tidak konsisten dengan FEE_PER_SIDE_BPS — Neon LOW #11).
        fee_net = (10_000 - FEE_PER_SIDE_BPS) / 10_000.0
        closed: list[str] = []
        for mint in self.held:
            holding = state.positions.get(mint)
            if holding is None or holding.token_amount <= 0:
                closed.append(mint)
        for mint in closed:
            coin = self.coins.get(mint)
            self.held.pop(mint, None)
            if coin is None:
                continue
            curve = state.curves.get(mint)
            is_complete = coin.is_complete or (curve is not None and curve.complete)
            spot = self._spot_price(state, mint)
            est_sell = (int(coin.open_tokens * spot * fee_net)
                        if spot > 0.0 else coin.open_cost)
            if (not is_complete and coin.qualified_buy
                    and est_sell >= MIN_ORDER_LAMPORTS):
                self.round_trips[mint] = current_slot
            coin.open_tokens = 0
            coin.open_cost = 0
            coin.is_probe = False
            coin.force_exit = False
            coin.completed_campaign = True
            self.hot.pop(mint, None)

        # Sinkronisasi posisi aktif & hitung ekuitas mark-to-market.
        mark_value = 0
        for mint, holding in state.positions.items():
            tokens = holding.token_amount
            cost = holding.cost_lamports
            if tokens <= 0:
                continue
            coin = self._get_or_create_coin(state, mint)
            spot = self._spot_price(state, mint)
            if spot > 0.0:
                mark_value += int(tokens * spot * fee_net)
            else:
                mark_value += cost

            if mint not in self.held:
                # Posisi baru terbuka pada batch ini (fill buy teramati).
                coin.open_tokens = tokens
                coin.open_cost = cost
                coin.max_cost = cost
                coin.qualified_buy = cost >= QUALIFYING_ROUND_TRIP_LAMPORTS
                coin.entry_slot = current_slot
                coin.avg_buy_price = (cost / tokens if cost > 0
                                      else (spot if spot > 0.0
                                            else coin.last_order_spot))
                fill_price = ((cost * fee_net) / tokens
                              if cost > 0 else spot)
                coin.last_buy_price = max(coin.last_order_spot, fill_price)
                coin.highest_price = spot if spot > 0.0 else coin.avg_buy_price
                coin.completed_campaign = True
                self.hot.pop(mint, None)
            elif tokens > coin.open_tokens:
                # Tranche pyramid baru saja terisi pada batch ini.
                delta_tokens = tokens - coin.open_tokens
                delta_cost = max(0, cost - coin.open_cost)
                coin.open_tokens = tokens
                coin.open_cost = cost
                if cost > coin.max_cost:
                    coin.max_cost = cost
                if coin.max_cost >= QUALIFYING_ROUND_TRIP_LAMPORTS:
                    coin.qualified_buy = True
                if cost > 0:
                    coin.avg_buy_price = cost / tokens
                fill_price = ((delta_cost * fee_net) / delta_tokens
                              if delta_cost > 0 and delta_tokens > 0 else spot)
                coin.last_buy_price = max(coin.last_order_spot, fill_price)
                if spot > coin.highest_price:
                    coin.highest_price = spot
            else:
                coin.open_tokens = tokens
                coin.open_cost = cost
                if cost > 0:
                    coin.avg_buy_price = cost / tokens
                if spot > coin.highest_price:
                    coin.highest_price = spot
            self.held[mint] = None

        # Bersihkan status probe bila buy probe ditolak / sudah tuntas.
        if self.active_probe is not None:
            probe_mint = self.active_probe
            if (probe_mint not in self.held
                    and probe_mint not in pending_buys
                    and probe_mint not in pending_sells):
                probe_coin = self.coins.get(probe_mint)
                if probe_coin is not None:
                    probe_coin.is_probe = False
                self.active_probe = None

        equity = max(0, state.cash) + mark_value
        if equity > self.peak_equity:
            self.peak_equity = equity
        if self.peak_equity <= 0:
            return 0.0
        return max(0.0, (self.peak_equity - equity) / self.peak_equity)

    def _should_exit(self, coin: CoinState, spot: float,
                     current_slot: int) -> bool:
        # Probe menunggang aturan exit yang sama seperti posisi biasa
        # (dulu: dijual paksa batch berikutnya — kebocoran terbesar di dev).
        # Kreator jual atau exit tertunda dari batch sebelumnya.
        if coin.creator_sold or coin.force_exit:
            return True
        # Max hold berbasis slot agar rotasi 5 slot tidak macet.
        if current_slot - coin.entry_slot >= MAX_HOLD_SLOTS:
            return True
        if spot <= 0.0:
            return False
        # Take-profit +25% vs harga rata-rata beli.
        if coin.avg_buy_price > 0.0 and spot >= coin.avg_buy_price * TAKE_PROFIT_RATIO:
            return True
        # Trailing stop -10% dari harga tertinggi posisi.
        if coin.highest_price > 0.0 and spot <= coin.highest_price * TRAILING_STOP_RATIO:
            return True
        # Stop-loss -10% vs harga rata-rata beli.
        if coin.avg_buy_price > 0.0 and spot <= coin.avg_buy_price * STOP_LOSS_RATIO:
            return True
        return False

    def _window_net_inflow(self, coin: CoinState, current_slot: int) -> int:
        self._prune_tape(coin, current_slot)
        net = 0
        for sample in coin.tape:
            if sample.is_buy:
                net += sample.sol_lamports
            else:
                net -= sample.sol_lamports
        return net

    def _can_pyramid(self, coin: CoinState, spot: float,
                     current_slot: int) -> bool:
        if coin.is_probe or coin.creator_sold or coin.force_exit or coin.is_complete:
            return False
        if coin.open_cost >= MAX_POSITION_LAMPORTS:
            return False
        if MAX_POSITION_LAMPORTS - coin.open_cost < MIN_ORDER_LAMPORTS:
            return False
        if spot <= 0.0 or coin.last_buy_price <= 0.0:
            return False
        # Hanya tambah bila harga naik dari harga beli terakhir DAN posisi
        # sudah untung >= 2% vs rata-rata beli (pyramid pada posisi rugi
        # memperbesar kerugian: koin terburuk dev -0,134 SOL).
        if spot < coin.last_buy_price:
            return False
        if (coin.avg_buy_price > 0.0
                and spot < coin.avg_buy_price * 1.02):
            return False
        # Net inflow jendela harus positif DAN ada inflow baru sesudah buy terakhir.
        if self._window_net_inflow(coin, current_slot) <= 0:
            return False
        post_buy_net = 0
        for sample in coin.tape:
            if sample.seq > coin.last_buy_event_seq:
                if sample.is_buy:
                    post_buy_net += sample.sol_lamports
                else:
                    post_buy_net -= sample.sol_lamports
        return post_buy_net > 0

    def _score_entry(self, coin: CoinState, state,
                     current_slot: int) -> tuple | None:
        """Skor kandidat entry; None bila gagal satu pun filter. Tuple skor
        (akselerasi, total_net, pembeli_unik, mint) — mint sebagai tiebreak
        deterministik."""
        if (not coin.is_candidate or coin.is_complete or coin.creator_sold
                or coin.completed_campaign or coin.created_slot is None):
            return None
        if coin.buy_attempts >= MAX_INITIAL_BUY_ATTEMPTS:
            return None
        if current_slot - coin.last_buy_attempt_slot < BUY_RETRY_COOLDOWN_SLOTS:
            return None

        age = current_slot - coin.created_slot
        if age < MIN_AGE_SLOTS or age > MAX_ENTRY_AGE_SLOTS:
            return None
        if coin.last_trade_slot < 0:
            return None
        if current_slot - coin.last_trade_slot > MAX_IDLE_ENTRY_SLOTS:
            return None

        max_buy = state.max_buy_lamports(coin.mint)
        if max_buy < MIN_ORDER_LAMPORTS:
            return None

        spot = self._spot_price(state, coin.mint)
        if spot <= 0.0:
            return None
        if (coin.create_price > 0.0
                and spot > coin.create_price * MAX_ENTRY_MULTIPLE_FROM_CREATE):
            return None
        if (coin.all_time_high > 0.0
                and spot < coin.all_time_high * NEAR_ATH_MIN_RATIO):
            return None

        self._prune_tape(coin, current_slot)
        if not coin.tape:
            return None

        # Bagi jendela efektif menjadi paruh lama vs paruh baru di titik tengah.
        # Pada koin berumur 60-179 slot, bundle slot penciptaan jatuh di paruh
        # lama sehingga koin mati tanpa follow-through gugur di syarat akselerasi.
        win_start = max(current_slot - TAPE_WINDOW_SLOTS, coin.created_slot)
        mid_slot = (win_start + current_slot) // 2
        older_net = 0
        newer_net = 0
        buyers: dict[str, None] = {}
        window_high = spot
        for sample in coin.tape:
            if sample.slot < win_start:
                continue
            if sample.spot_price > window_high:
                window_high = sample.spot_price
            if sample.is_buy:
                if sample.user and sample.user != coin.creator:
                    buyers[sample.user] = None
                if sample.slot <= mid_slot:
                    older_net += sample.sol_lamports
                else:
                    newer_net += sample.sol_lamports
            else:
                if sample.slot <= mid_slot:
                    older_net -= sample.sol_lamports
                else:
                    newer_net -= sample.sol_lamports

        total_net = older_net + newer_net
        if total_net < MIN_ENTRY_NET_INFLOW_LAMPORTS:
            return None
        if len(buyers) < MIN_DISTINCT_BUYERS:
            return None
        if window_high <= 0.0 or spot < window_high * NEAR_HIGH_MIN_RATIO:
            return None
        if newer_net <= 0 or newer_net <= older_net:
            return None

        return (newer_net - older_net, total_net, len(buyers), coin.mint)

    def _select_probe(self, state, current_slot: int,
                      pending_buys: dict, pending_sells: dict,
                      ordered: dict) -> tuple | None:
        """Pilih kandidat entry TERBAIK (filter _score_entry yang sama dengan
        entry biasa) untuk probe guardrail; None bila tak ada. Probe buta
        pada kurva paling likuid membeli koin mati dan merugi -0,059 SOL
        di dev — probe harus lolos filter kualitas yang sama."""
        best: tuple | None = None
        for mint in list(self.hot.keys()):
            if (mint in self.round_trips or mint in self.probed
                    or mint in self.held or mint in pending_buys
                    or mint in pending_sells or mint in ordered):
                continue
            coin = self.coins.get(mint)
            if coin is None:
                continue
            score = self._score_entry(coin, state, current_slot)
            if score is None:
                continue
            # Kunci urutan SAMA dengan Prioritas 4 (mint terkecil menang
            # saat seri) — sebelumnya probe memilih mint TERBESAR (Neon LOW #10).
            rank = (-score[0], -score[1], -score[2], score[3])
            if best is None or rank < best[0]:
                best = (rank, mint)
        if best is None:
            return None
        probe_mint = best[1]
        amount = min(PROBE_BUY_LAMPORTS,
                     state.max_buy_lamports(probe_mint))
        if amount < MIN_ORDER_LAMPORTS:
            return None
        return probe_mint, amount


    def on_batch(self, state, batch: dict) -> list:
        """Proses satu batch replay; kembalikan daftar orders deterministik."""
        seq = int(batch["seq"])
        if self.last_seq >= 0 and seq < self.last_seq:
            # Seq mundur = state baru (multi-run test): mulai dari nol.
            fresh = TradingEngine()
            self.__dict__.update(fresh.__dict__)
        self.last_seq = seq
        self._load_caps(state)

        current_slot = int(batch["slot"])
        if self.first_slot is None:
            self.first_slot = current_slot

        self._ingest(state, batch)
        pending_buys, pending_sells = self._pending_sides(state)
        drawdown = self._sync_positions(state, current_slot,
                                        pending_buys, pending_sells)

        try:
            tx_fee = state.tx_fee_lamports()
        except Exception:
            tx_fee = DEFAULT_TX_FEE_LAMPORTS
        if tx_fee < 0:
            tx_fee = DEFAULT_TX_FEE_LAMPORTS
        cash = max(0, state.free_cash_lamports())
        committed = state.committed_position_count()

        orders: list = []
        ordered: dict[str, None] = {}

        # ------------------------------------------------------------------
        # PRIORITAS 1: EXIT (jual seluruh posisi pada pemicu pertama)
        # ------------------------------------------------------------------
        for mint in list(self.held.keys()):
            if len(orders) >= self.max_orders_per_batch:
                break
            coin = self.coins.get(mint)
            if coin is None or coin.open_tokens <= 0:
                continue
            curve = state.curves.get(mint)
            if coin.is_complete or (curve is not None and curve.complete):
                coin.is_complete = True
                continue
            if mint in pending_sells or mint in ordered:
                continue
            spot = self._spot_price(state, mint)
            if self._should_exit(coin, spot, current_slot):
                coin.force_exit = True
                if mint in pending_buys:
                    # Buy (pyramid) masih in-flight: tunda sell satu batch
                    # agar sell menutup SELURUH posisi, bukan hanya token
                    # yang sudah terisi (Neon HIGH #3).
                    continue
                if cash < tx_fee:
                    continue
                orders.append({
                    "side": "sell",
                    "mint": mint,
                    "token_amount": int(coin.open_tokens),
                    "max_slippage_bps": SLIPPAGE_BPS,
                })
                cash -= tx_fee
                ordered[mint] = None

        risk_halted = drawdown >= MAX_DRAWDOWN_CIRCUIT_BREAKER

        # ------------------------------------------------------------------
        # PRIORITAS 2: PYRAMID (+0,05 SOL pada runner sampai total 0,20 SOL)
        # ------------------------------------------------------------------
        if not risk_halted:
            for mint in list(self.held.keys()):
                if len(orders) >= self.max_orders_per_batch:
                    break
                if (mint in ordered or mint in pending_buys
                        or mint in pending_sells):
                    continue
                coin = self.coins.get(mint)
                if coin is None or coin.open_tokens <= 0:
                    continue
                curve = state.curves.get(mint)
                if coin.is_complete or (curve is not None and curve.complete):
                    coin.is_complete = True
                    continue
                spot = self._spot_price(state, mint)
                if not self._can_pyramid(coin, spot, current_slot):
                    continue
                max_buy = state.max_buy_lamports(mint)
                room = MAX_POSITION_LAMPORTS - coin.open_cost
                add = min(PYRAMID_ADD_LAMPORTS, room, max_buy)
                if add < MIN_ORDER_LAMPORTS:
                    continue
                gross = (add * (10_000 + FEE_PER_SIDE_BPS)) // 10_000 + tx_fee
                if cash - MIN_CASH_RESERVE_LAMPORTS < gross:
                    continue
                orders.append({
                    "side": "buy",
                    "mint": mint,
                    "quote_lamports": int(add),
                    "max_slippage_bps": SLIPPAGE_BPS,
                })
                cash -= gross
                ordered[mint] = None
                coin.last_order_spot = spot
                coin.last_buy_event_seq = self.event_seq

        # ------------------------------------------------------------------
        # PRIORITAS 3: GUARDRAIL PROBE (hanya bila pace < target 20+ koin)
        # ------------------------------------------------------------------
        elapsed = max(0, current_slot - (self.first_slot
                                         if self.first_slot is not None
                                         else current_slot))
        required = min(GUARDRAIL_TARGET_COINS,
                       elapsed // PACE_SLOTS_PER_COIN)
        if (elapsed >= PROBE_MIN_ELAPSED_SLOTS
                and not risk_halted
                and required - len(self.round_trips) >= PROBE_MIN_SHORTFALL
                and self.active_probe is None
                and committed < self.max_open_positions
                and len(orders) < self.max_orders_per_batch):
            pick = self._select_probe(state, current_slot,
                                      pending_buys, pending_sells, ordered)
            if pick is not None:
                probe_mint, probe_amount = pick
                gross = ((probe_amount * (10_000 + FEE_PER_SIDE_BPS)) // 10_000
                         + tx_fee)
                if cash - MIN_CASH_RESERVE_LAMPORTS >= gross:
                    probe_coin = self._get_or_create_coin(state, probe_mint)
                    probe_coin.is_probe = True
                    probe_coin.last_order_spot = self._spot_price(state, probe_mint)
                    probe_coin.last_buy_event_seq = self.event_seq
                    # Probe ikut dihitung sebagai percobaan beli agar
                    # cooldown & batas percobaan berlaku bila ditolak
                    # (Neon MEDIUM #9b — sebelumnya Priority 4 bisa langsung
                    # membeli koin yang sama tanpa jeda).
                    probe_coin.buy_attempts += 1
                    probe_coin.last_buy_attempt_slot = current_slot
                    self.active_probe = probe_mint
                    self.probed[probe_mint] = current_slot
                    orders.append({
                        "side": "buy",
                        "mint": probe_mint,
                        "quote_lamports": int(probe_amount),
                        "max_slippage_bps": SLIPPAGE_BPS,
                    })
                    cash -= gross
                    committed += 1
                    ordered[probe_mint] = None

        # ------------------------------------------------------------------
        # PRIORITAS 4: ENTRY MOMENTUM TERKONFIRMASI
        # ------------------------------------------------------------------
        if (not risk_halted and committed < self.max_open_positions
                and len(orders) < self.max_orders_per_batch):
            scored: list = []
            stale: list[str] = []
            for mint, last_slot in self.hot.items():
                coin = self.coins.get(mint)
                if coin is None:
                    stale.append(mint)
                    continue
                curve = state.curves.get(mint)
                if coin.is_complete or (curve is not None and curve.complete):
                    coin.is_complete = True
                    stale.append(mint)
                    continue
                if (coin.creator_sold or coin.completed_campaign
                        or coin.buy_attempts >= MAX_INITIAL_BUY_ATTEMPTS
                        or (coin.created_slot is not None
                            and current_slot - coin.created_slot > MAX_ENTRY_AGE_SLOTS)):
                    stale.append(mint)
                    continue
                if current_slot - last_slot > TAPE_WINDOW_SLOTS:
                    stale.append(mint)
                    continue
                if (mint in self.held or mint in pending_buys
                        or mint in pending_sells or mint in ordered):
                    continue
                score = self._score_entry(coin, state, current_slot)
                if score is not None:
                    scored.append(score)
            for mint in stale:
                self.hot.pop(mint, None)

            if scored:
                # Urutkan menurun; mint sebagai tiebreak (deterministik).
                scored.sort(key=lambda s: (-s[0], -s[1], -s[2], s[3]))
                for _, _, _, mint in scored:
                    if (committed >= self.max_open_positions
                            or len(orders) >= self.max_orders_per_batch):
                        break
                    max_buy = state.max_buy_lamports(mint)
                    buy_amount = min(INITIAL_BUY_LAMPORTS, max_buy)
                    if buy_amount < MIN_ORDER_LAMPORTS:
                        continue
                    gross = ((buy_amount * (10_000 + FEE_PER_SIDE_BPS)) // 10_000
                             + tx_fee)
                    if cash - MIN_CASH_RESERVE_LAMPORTS < gross:
                        continue
                    coin = self.coins[mint]
                    coin.buy_attempts += 1
                    coin.last_buy_attempt_slot = current_slot
                    coin.last_order_spot = self._spot_price(state, mint)
                    coin.last_buy_event_seq = self.event_seq
                    orders.append({
                        "side": "buy",
                        "mint": mint,
                        "quote_lamports": int(buy_amount),
                        "max_slippage_bps": SLIPPAGE_BPS,
                    })
                    cash -= gross
                    committed += 1
                    ordered[mint] = None

        return orders


# ============================================================================
# CALLBACK on_batch & ENTRYPOINT main
# ============================================================================

_ENGINE = TradingEngine()


def on_batch(state, batch: dict) -> list:
    """Callback utama protokol agent-fun/replay/v2 untuk setiap batch."""
    try:
        return _ENGINE.on_batch(state, batch)
    except Exception as exc:  # noqa: BLE001 - bot tidak boleh mati di tengah run
        if _ENGINE.error_count < 8:
            _ENGINE.error_count += 1
            sys.stderr.write(f"[bot-error] on_batch exception: {exc!r}\n")
        return []


def main() -> None:
    """Jalankan event loop shim makefun_bot."""
    makefun_bot.run(on_batch)


if __name__ == "__main__":
    main()
