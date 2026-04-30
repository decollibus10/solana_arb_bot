"""
risk_manager.py — Guards that protect capital before any trade is executed.

All checks must pass (return True) for the executor to proceed.
The manager is stateful: it tracks daily P&L and consecutive failures.
"""

import logging
import time
from dataclasses import dataclass, field
from typing import Optional

from config import BotConfig
from jupiter_client import Quote

log = logging.getLogger("arb.risk")


@dataclass
class ArbOpportunity:
    """Fully-evaluated arb opportunity ready for risk review."""
    base_token:   str
    quote_token:  str
    quote_leg1:   Quote   # e.g. USDC → SOL
    quote_leg2:   Quote   # e.g. SOL → USDC
    in_amount_raw:  int   # raw units of quote_token invested
    out_amount_raw: int   # raw units of quote_token returned
    profit_raw:     int   # out - in (raw units of quote_token)
    profit_bps:     float # profit as basis points of capital
    profit_usdc:    float # estimated profit in USDC


@dataclass
class RiskManager:
    config: BotConfig

    # ── Internal state ────────────────────────────────────────────────────────
    _daily_pnl_usdc:        float = field(default=0.0, init=False)
    _consecutive_failures:  int   = field(default=0, init=False)
    _trades_today:          int   = field(default=0, init=False)
    _day_start_ts:          float = field(default_factory=time.time, init=False)
    _paused:                bool  = field(default=False, init=False)
    _pause_reason:          str   = field(default="", init=False)

    def check(self, opp: ArbOpportunity) -> bool:
        """
        Return True if this opportunity is safe to execute.
        Logs the reason for any rejection.
        """
        self._maybe_reset_daily_counters()

        if self._paused:
            log.warning("Bot paused: %s", self._pause_reason)
            return False

        checks = [
            self._check_profit_threshold(opp),
            self._check_position_size(opp),
            self._check_daily_loss(opp),
            self._check_price_impact(opp),
        ]
        return all(checks)

    def record_trade(self, profit_usdc: float) -> None:
        """Call after each executed trade (win or loss)."""
        self._daily_pnl_usdc += profit_usdc
        self._trades_today   += 1

        if profit_usdc < 0:
            self._consecutive_failures += 1
            log.warning(
                "Trade loss: $%.4f | Consecutive failures: %d",
                profit_usdc,
                self._consecutive_failures,
            )
            if self._consecutive_failures >= self.config.max_consecutive_fails:
                self._pause(
                    f"{self._consecutive_failures} consecutive losses — manual review needed"
                )
        else:
            self._consecutive_failures = 0

        if self._daily_pnl_usdc <= -self.config.max_daily_loss_usdc:
            self._pause(
                f"Daily loss limit hit (${self._daily_pnl_usdc:.2f})"
            )

    def record_execution_error(self) -> None:
        """Call when a transaction fails to land (not a loss, just an error)."""
        self._consecutive_failures += 1
        if self._consecutive_failures >= self.config.max_consecutive_fails:
            self._pause(
                f"{self._consecutive_failures} consecutive execution errors"
            )

    def reset_pause(self) -> None:
        """Manually resume the bot after reviewing the situation."""
        log.info("Pause lifted — resuming")
        self._paused       = False
        self._pause_reason = ""
        self._consecutive_failures = 0

    @property
    def stats(self) -> dict:
        return {
            "daily_pnl_usdc":       round(self._daily_pnl_usdc, 4),
            "trades_today":         self._trades_today,
            "consecutive_failures": self._consecutive_failures,
            "paused":               self._paused,
            "pause_reason":         self._pause_reason,
        }

    # ── Private checks ────────────────────────────────────────────────────────

    def _check_profit_threshold(self, opp: ArbOpportunity) -> bool:
        if opp.profit_bps < self.config.min_profit_bps:
            log.debug(
                "Skip: profit %.1f bps < threshold %d bps",
                opp.profit_bps, self.config.min_profit_bps,
            )
            return False
        return True

    def _check_position_size(self, opp: ArbOpportunity) -> bool:
        if opp.profit_usdc == 0:
            return True  # detection-only, no trade size check needed
        # Use profit_usdc as a proxy for approximate trade size
        if opp.profit_usdc > self.config.max_trade_usdc:
            log.warning(
                "Skip: implied trade too large ($%.2f > $%.2f)",
                opp.profit_usdc, self.config.max_trade_usdc,
            )
            return False
        return True

    def _check_daily_loss(self, opp: ArbOpportunity) -> bool:
        projected_loss = self._daily_pnl_usdc - abs(opp.profit_usdc)
        if projected_loss < -self.config.max_daily_loss_usdc:
            log.warning(
                "Skip: would breach daily loss limit ($%.2f projected)",
                projected_loss,
            )
            return False
        return True

    def _check_price_impact(self, opp: ArbOpportunity) -> bool:
        max_impact = 1.0  # percent
        leg1_impact = opp.quote_leg1.price_impact_pct
        leg2_impact = opp.quote_leg2.price_impact_pct
        if leg1_impact > max_impact or leg2_impact > max_impact:
            log.warning(
                "Skip: price impact too high (leg1=%.2f%%, leg2=%.2f%%)",
                leg1_impact, leg2_impact,
            )
            return False
        return True

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _pause(self, reason: str) -> None:
        log.error("⛔  BOT PAUSED — %s", reason)
        self._paused       = True
        self._pause_reason = reason

    def _maybe_reset_daily_counters(self) -> None:
        """Reset P&L and trade count once per calendar day."""
        now = time.time()
        if now - self._day_start_ts >= 86_400:
            log.info(
                "Daily reset | P&L: $%.4f | Trades: %d",
                self._daily_pnl_usdc, self._trades_today,
            )
            self._daily_pnl_usdc = 0.0
            self._trades_today   = 0
            self._day_start_ts   = now
