"""
executor.py — Signs and submits Solana transactions via the RPC node.

Leg 1 (buy) is executed first. If it fails, we abort — no exposure taken.
Leg 2 (sell) is submitted immediately after, with retries.

⚠  Non-atomic execution risk:
   There is a window between leg 1 and leg 2 where price can move against you.
   For production, consider Jito bundles to bundle both legs atomically.
   See: https://jito-labs.gitbook.io/mev/searcher-resources/bundles
"""

import asyncio
import base64
import logging
import time
from typing import Optional

import aiohttp

from config import BotConfig
from jupiter_client import JupiterClient, Quote
from risk_manager import ArbOpportunity

log = logging.getLogger("arb.executor")

# Solana confirms in ~400 ms; wait up to 30 s for confirmation
CONFIRMATION_TIMEOUT_S = 30
CONFIRMATION_POLL_S    = 1.0


class Executor:
    def __init__(
        self,
        config: BotConfig,
        jupiter: JupiterClient,
        session: aiohttp.ClientSession,
    ):
        self.cfg     = config
        self.jupiter = jupiter
        self.session = session

        # Lazy-import solders only when live trading is enabled
        self._keypair = None
        self._pubkey  = None
        if not config.dry_run:
            self._load_wallet()

    # ── Public ────────────────────────────────────────────────────────────────

    @property
    def public_key(self) -> str:
        return str(self._pubkey) if self._pubkey else "DRY_RUN_WALLET"

    async def execute(self, opp: ArbOpportunity) -> Optional[float]:
        """
        Execute both legs of an arb opportunity.
        Returns realised profit in USDC, or None if execution failed.
        """
        if self.cfg.dry_run:
            return self._simulate(opp)

        log.info(
            "⚡ Executing arb: %s/%s | expected +$%.4f (%.1f bps)",
            opp.base_token, opp.quote_token,
            opp.profit_usdc, opp.profit_bps,
        )

        # ── Leg 1 ─────────────────────────────────────────────────────────────
        sig1 = await self._execute_leg(opp.quote_leg1, leg=1)
        if sig1 is None:
            log.error("Leg 1 failed — aborting, no position taken")
            return None

        confirmed1 = await self._confirm(sig1)
        if not confirmed1:
            log.error("Leg 1 not confirmed in time — aborting leg 2")
            # Position is open; manual intervention may be needed
            return None

        # ── Leg 2 ─────────────────────────────────────────────────────────────
        sig2 = await self._execute_leg(opp.quote_leg2, leg=2)
        if sig2 is None:
            log.error("Leg 2 FAILED — open position, requires manual close!")
            return None

        confirmed2 = await self._confirm(sig2)
        if not confirmed2:
            log.error("Leg 2 unconfirmed — check wallet manually")
            return None

        log.info("✅ Arb complete | sig1=%s sig2=%s", sig1[:12], sig2[:12])
        return opp.profit_usdc   # approximation; real P&L = wallet delta

    # ── Private ───────────────────────────────────────────────────────────────

    async def _execute_leg(self, quote: Quote, leg: int) -> Optional[str]:
        """Fetch, sign, and send a single swap transaction. Returns signature."""
        swap_tx_b64 = await self.jupiter.get_swap_transaction(
            quote, self.public_key
        )
        if swap_tx_b64 is None:
            log.error("Leg %d: could not get swap transaction from Jupiter", leg)
            return None

        raw_tx = base64.b64decode(swap_tx_b64)

        try:
            from solders.transaction import VersionedTransaction  # type: ignore

            tx      = VersionedTransaction.from_bytes(raw_tx)
            signed  = VersionedTransaction(tx.message, [self._keypair])
            raw_signed = bytes(signed)
        except Exception as exc:
            log.error("Leg %d: signing failed — %s", leg, exc)
            return None

        return await self._send_transaction(raw_signed, leg)

    async def _send_transaction(
        self, raw_signed: bytes, leg: int
    ) -> Optional[str]:
        """Submit a signed transaction to the RPC node."""
        encoded = base64.b64encode(raw_signed).decode()
        payload = {
            "jsonrpc": "2.0",
            "id":      1,
            "method":  "sendTransaction",
            "params":  [
                encoded,
                {
                    "encoding":              "base64",
                    "skipPreflight":         False,
                    "preflightCommitment":   "processed",
                    "maxRetries":            3,
                },
            ],
        }

        try:
            async with self.session.post(
                self.cfg.rpc_url,
                json=payload,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                data = await resp.json()
                if "error" in data:
                    log.error("Leg %d RPC error: %s", leg, data["error"])
                    return None
                sig = data.get("result")
                log.info("Leg %d sent | sig: %s", leg, sig[:16] if sig else "?")
                return sig
        except (asyncio.TimeoutError, aiohttp.ClientError) as exc:
            log.error("Leg %d send failed: %s", leg, exc)
            return None

    async def _confirm(self, signature: str) -> bool:
        """Poll until the transaction is confirmed or timeout."""
        deadline = time.time() + CONFIRMATION_TIMEOUT_S
        payload  = {
            "jsonrpc": "2.0",
            "id":      1,
            "method":  "getSignatureStatuses",
            "params":  [[signature]],
        }

        while time.time() < deadline:
            await asyncio.sleep(CONFIRMATION_POLL_S)
            try:
                async with self.session.post(
                    self.cfg.rpc_url,
                    json=payload,
                    timeout=aiohttp.ClientTimeout(total=5),
                ) as resp:
                    data  = await resp.json()
                    value = data.get("result", {}).get("value", [None])[0]
                    if value is None:
                        continue
                    if value.get("err"):
                        log.error("Transaction error: %s", value["err"])
                        return False
                    commitment = value.get("confirmationStatus", "")
                    if commitment in ("confirmed", "finalized"):
                        return True
            except Exception:
                pass

        log.error("Confirmation timeout for %s", signature)
        return False

    def _load_wallet(self) -> None:
        try:
            from solders.keypair import Keypair  # type: ignore

            self._keypair = Keypair.from_base58_string(self.cfg.private_key_b58)
            self._pubkey  = self._keypair.pubkey()
            log.info("Wallet loaded: %s", str(self._pubkey))
        except Exception as exc:
            raise RuntimeError(f"Failed to load wallet: {exc}") from exc

    def _simulate(self, opp: ArbOpportunity) -> float:
        """Log the opportunity without executing. Returns expected profit."""
        log.info(
            "[DRY RUN] %s/%s | profit: $%.4f (%.1f bps) | "
            "impact L1=%.3f%% L2=%.3f%%",
            opp.base_token, opp.quote_token,
            opp.profit_usdc, opp.profit_bps,
            opp.quote_leg1.price_impact_pct,
            opp.quote_leg2.price_impact_pct,
        )
        return opp.profit_usdc
