"""
jupiter_client.py — Async wrapper around the Jupiter Swap API.

Jupiter aggregates prices across every major Solana DEX (Raydium, Orca,
Meteora, OpenBook, Phoenix, Lifinity …) and returns the best route.

Key idea for arb detection:
  • Ask Jupiter: "I have X USDC → how much SOL can I get?"  (quote A)
  • Ask Jupiter: "I have that SOL → how much USDC can I get?"  (quote B)
  • Jupiter routes each direction through whichever DEX gives the best price.
  • If quote_B_out_usdc > quote_A_in_usdc + fees  →  profitable round-trip.
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional

import aiohttp

from config import BotConfig

log = logging.getLogger("arb.jupiter")


@dataclass
class Quote:
    """Parsed response from Jupiter /swap/v1/quote."""
    input_mint:   str
    output_mint:  str
    in_amount:    int   # raw lamports / smallest unit
    out_amount:   int   # raw lamports / smallest unit
    price_impact_pct: float
    route_plan:   list  # list of dex steps Jupiter chose
    raw:          Dict[str, Any]  # full response for /swap call

    @property
    def effective_price(self) -> float:
        """out / in as a float (dimensionless ratio)."""
        return self.out_amount / self.in_amount if self.in_amount else 0.0


class JupiterClient:
    def __init__(self, config: BotConfig, session: aiohttp.ClientSession):
        self.cfg     = config
        self.session = session

    def _headers(self) -> Dict[str, str]:
        if not self.cfg.jupiter_api_key:
            return {}
        return {"x-api-key": self.cfg.jupiter_api_key}

    # ── Public methods ────────────────────────────────────────────────────────

    async def get_quote(
        self,
        input_mint:  str,
        output_mint: str,
        amount:      int,           # raw units (e.g. 1_000_000 = 1 USDC)
        slippage_bps: Optional[int] = None,
    ) -> Optional[Quote]:
        """
        Fetch the best swap quote from Jupiter.
        Returns None if the API is unreachable or returns an error.
        """
        slippage_bps = slippage_bps or self.cfg.slippage_bps
        params = {
            "inputMint":        input_mint,
            "outputMint":       output_mint,
            "amount":           str(amount),
            "slippageBps":      str(slippage_bps),
            "onlyDirectRoutes": "false",   # allow multi-hop for better price
            "asLegacyTransaction": "false",
        }

        try:
            async with self.session.get(
                self.cfg.jupiter_quote_url,
                params=params,
                headers=self._headers(),
                timeout=aiohttp.ClientTimeout(total=self.cfg.quote_timeout_s),
            ) as resp:
                if resp.status != 200:
                    body = await resp.text()
                    log.warning("Jupiter quote HTTP %s: %s", resp.status, body[:200])
                    return None

                data = await resp.json()

                if "error" in data:
                    log.debug("Jupiter quote error: %s", data["error"])
                    return None

                return Quote(
                    input_mint=data["inputMint"],
                    output_mint=data["outputMint"],
                    in_amount=int(data["inAmount"]),
                    out_amount=int(data["outAmount"]),
                    price_impact_pct=float(data.get("priceImpactPct", 0)),
                    route_plan=data.get("routePlan", []),
                    raw=data,
                )

        except asyncio.TimeoutError:
            log.warning("Jupiter quote timed out")
            return None
        except aiohttp.ClientError as exc:
            log.warning("Jupiter quote network error: %s", exc)
            return None

    async def get_swap_transaction(
        self,
        quote: Quote,
        user_public_key: str,
    ) -> Optional[str]:
        """
        Given an accepted quote, ask Jupiter to build the swap transaction.
        Returns the base-64 encoded VersionedTransaction, or None on failure.
        """
        payload = {
            "quoteResponse":              quote.raw,
            "userPublicKey":              user_public_key,
            "wrapAndUnwrapSol":           True,
            "dynamicComputeUnitLimit":    True,
            "prioritizationFeeLamports":  "auto",  # let Jupiter pick priority fee
        }

        try:
            async with self.session.post(
                self.cfg.jupiter_swap_url,
                json=payload,
                headers=self._headers(),
                timeout=aiohttp.ClientTimeout(total=self.cfg.quote_timeout_s),
            ) as resp:
                if resp.status != 200:
                    body = await resp.text()
                    log.warning("Jupiter swap HTTP %s: %s", resp.status, body[:200])
                    return None

                data = await resp.json()
                return data.get("swapTransaction")

        except (asyncio.TimeoutError, aiohttp.ClientError) as exc:
            log.warning("Jupiter swap transaction error: %s", exc)
            return None

    # ── Helpers ───────────────────────────────────────────────────────────────

    def describe_route(self, quote: Quote) -> str:
        """Human-readable route summary, e.g.  USDC → [Raydium] → SOL."""
        steps = []
        for leg in quote.route_plan:
            for swap in leg.get("swapInfo", {}).get("swapInfo", [leg]):
                label = swap.get("ammKey", "?")[:8]
                steps.append(label)
        return " → ".join(steps) if steps else "direct"
