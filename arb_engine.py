"""
arb_engine.py — Main scanning loop.

For every configured pair (A, B) the engine:
  1. Fetches quote:  A → B  (leg 1)
  2. Fetches quote:  B → A  (leg 2, using leg-1's output as input)
  3. Computes round-trip P&L
  4. If profitable → risk check → execute

Jupiter automatically routes each leg through the best available DEX.
Because it routes independently, leg 1 might go through Raydium and
leg 2 through Orca — capturing any price spread between them.
"""

import asyncio
import logging
import time
from typing import Optional

import aiohttp

from config import BotConfig
from executor import Executor
from jupiter_client import JupiterClient, Quote
from risk_manager import ArbOpportunity, RiskManager

log = logging.getLogger("arb.engine")


class ArbEngine:
    def __init__(self, config: BotConfig):
        self.cfg  = config
        self.risk = RiskManager(config=config)

    async def run(self) -> None:
        """Entry point — runs until interrupted."""
        config = self.cfg

        async with aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(limit=20),
            headers={"Accept": "application/json"},
        ) as session:
            jupiter  = JupiterClient(config, session)
            executor = Executor(config, jupiter, session)

            log.info(
                "🚀 Arb engine started | wallet=%s | dry_run=%s | "
                "pairs=%d | min_profit=%d bps",
                executor.public_key,
                config.dry_run,
                len(config.arb_pairs),
                config.min_profit_bps,
            )

            scan_count = 0
            while True:
                t0 = time.perf_counter()

                # Fan out all pair scans concurrently
                tasks = [
                    self._scan_pair(base, quote, jupiter, executor)
                    for base, quote in config.arb_pairs
                ]
                await asyncio.gather(*tasks)

                elapsed = time.perf_counter() - t0
                scan_count += 1

                if scan_count % 60 == 0:
                    log.info(
                        "📊 Stats after %d scans | %s",
                        scan_count,
                        self.risk.stats,
                    )

                # Respect configured poll interval
                sleep = max(0.0, config.poll_interval_s - elapsed)
                await asyncio.sleep(sleep)

    # ── Per-pair logic ────────────────────────────────────────────────────────

    async def _scan_pair(
        self,
        base_name:  str,
        quote_name: str,
        jupiter:    JupiterClient,
        executor:   Executor,
    ) -> None:
        """Scan one pair and execute if an arb opportunity is found."""
        cfg = self.cfg

        base_mint  = cfg.tokens[base_name]
        quote_mint = cfg.tokens[quote_name]

        # Leg-1 input size: probe_amount in quote-token raw units
        quote_decimals = cfg.token_decimals[quote_name]
        probe_raw      = int(cfg.probe_amount_usdc * 10 ** quote_decimals)

        # ── Concurrent quote fetch ────────────────────────────────────────────
        q1_task = jupiter.get_quote(quote_mint, base_mint, probe_raw)
        q1      = await q1_task

        if q1 is None:
            return

        # Leg-2 input = leg-1 output
        q2 = await jupiter.get_quote(base_mint, quote_mint, q1.out_amount)

        if q2 is None:
            return

        # ── P&L calculation ───────────────────────────────────────────────────
        opp = self._evaluate(base_name, quote_name, q1, q2, probe_raw)
        if opp is None:
            return

        # ── Risk check ────────────────────────────────────────────────────────
        if not self.risk.check(opp):
            return

        # ── Execute ───────────────────────────────────────────────────────────
        realised = await executor.execute(opp)

        if realised is not None:
            self.risk.record_trade(realised)
        else:
            self.risk.record_execution_error()

    # ── Opportunity evaluation ────────────────────────────────────────────────

    def _evaluate(
        self,
        base_name:  str,
        quote_name: str,
        q1:         Quote,   # quote_token → base_token
        q2:         Quote,   # base_token → quote_token
        probe_raw:  int,
    ) -> Optional[ArbOpportunity]:
        """
        Compute round-trip profit.

        Example (USDC/SOL pair, probe = 50 USDC):
          q1: 50 USDC → 0.5 SOL   (Raydium, price = 100 USDC/SOL)
          q2: 0.5 SOL → 50.2 USDC (Orca,    price = 100.4 USDC/SOL)
          profit = 50.2 - 50.0 = 0.2 USDC  (40 bps)
        """
        in_raw  = probe_raw
        out_raw = q2.out_amount

        profit_raw = out_raw - in_raw
        if profit_raw <= 0:
            return None

        profit_bps  = (profit_raw / in_raw) * 10_000
        quote_dec   = self.cfg.token_decimals[quote_name]
        profit_usdc = profit_raw / (10 ** quote_dec)

        return ArbOpportunity(
            base_token=base_name,
            quote_token=quote_name,
            quote_leg1=q1,
            quote_leg2=q2,
            in_amount_raw=in_raw,
            out_amount_raw=out_raw,
            profit_raw=profit_raw,
            profit_bps=profit_bps,
            profit_usdc=profit_usdc,
        )
