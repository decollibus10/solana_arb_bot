"""
config.py — All bot settings loaded from environment variables.
Copy .env.example → .env and fill in your values before running.
"""

import os
from dataclasses import dataclass, field
from typing import Dict, List, Tuple


def _env_float(name: str, default: float) -> float:
    value = os.getenv(name)
    return float(value) if value not in (None, "") else default


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    return int(value) if value not in (None, "") else default


def _jupiter_url(path: str) -> str:
    base = os.getenv("JUPITER_API_BASE", "https://lite-api.jup.ag/swap/v1")
    return f"{base.rstrip('/')}/{path}"


def _env_pairs(default: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    raw = os.getenv("ARB_PAIRS", "")
    if not raw:
        return default

    pairs: List[Tuple[str, str]] = []
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        separator = "/" if "/" in item else ":"
        parts = [part.strip().upper() for part in item.split(separator, 1)]
        if len(parts) != 2 or not all(parts):
            raise ValueError(f"Invalid ARB_PAIRS entry: {item!r}")
        pairs.append((parts[0], parts[1]))
    return pairs


@dataclass
class BotConfig:
    # ── Wallet ────────────────────────────────────────────────────────────────
    # Base-58 encoded private key (64-byte keypair).  NEVER commit this.
    private_key_b58: str = field(
        default_factory=lambda: os.getenv("SOLANA_PRIVATE_KEY", "")
    )

    # ── RPC endpoint ──────────────────────────────────────────────────────────
    # Use a paid RPC (Helius, QuickNode, Triton) for production — public RPC
    # is rate-limited and will kill your latency.
    rpc_url: str = field(
        default_factory=lambda: os.getenv(
            "SOLANA_RPC_URL",
            "https://api.mainnet-beta.solana.com",
        )
    )

    # ── Jupiter Swap API ─────────────────────────────────────────────────────
    # Default to the public Lite API. Set JUPITER_API_BASE=https://api.jup.ag/swap/v1
    # and JUPITER_API_KEY for higher limits / authenticated access.
    jupiter_quote_url: str = field(default_factory=lambda: _jupiter_url("quote"))
    jupiter_swap_url: str  = field(default_factory=lambda: _jupiter_url("swap"))
    jupiter_api_key: str   = field(default_factory=lambda: os.getenv("JUPITER_API_KEY", ""))

    # ── Token mint addresses (mainnet) ────────────────────────────────────────
    tokens: Dict[str, str] = field(default_factory=lambda: {
        "SOL":  "So11111111111111111111111111111111111111112",
        "USDC": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
        "USDT": "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
        "RAY":  "4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6R",
        "BONK": "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
        "WIF":  "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm",
    })

    # Token decimals (used to convert raw amounts ↔ human-readable)
    token_decimals: Dict[str, int] = field(default_factory=lambda: {
        "SOL":  9,
        "USDC": 6,
        "USDT": 6,
        "RAY":  6,
        "BONK": 5,
        "WIF":  6,
    })

    # ── Pairs to scan for arb opportunities ──────────────────────────────────
    # Each tuple = (base_token, quote_token).
    # Bot probes: base→quote then quote→base, looking for a profit cycle.
    arb_pairs: List[Tuple[str, str]] = field(default_factory=lambda: _env_pairs([
        ("SOL",  "USDC"),
        ("SOL",  "USDT"),
        ("USDC", "USDT"),
        ("RAY",  "USDC"),
        ("BONK", "USDC"),
        ("WIF",  "USDC"),
    ]))

    # ── Trade sizing ──────────────────────────────────────────────────────────
    # How much USDC-equivalent to probe per quote request.
    # Keep this low while testing; raise when you're confident.
    probe_amount_usdc: float = field(
        default_factory=lambda: _env_float("PROBE_AMOUNT_USDC", 50.0)
    )   # used for quote calculations
    max_trade_usdc:    float = field(
        default_factory=lambda: _env_float("MAX_TRADE_USDC", 100.0)
    )  # hard cap on executed trade size

    # ── Profit threshold ──────────────────────────────────────────────────────
    # Minimum net profit in basis points (1 bps = 0.01 %) AFTER estimated fees.
    # Solana tx fee ≈ 0.000005 SOL × 2 legs ≈ negligible.
    # Jupiter platform fee ≈ 0.  Main cost = slippage + spread.
    min_profit_bps: int = field(
        default_factory=lambda: _env_int("MIN_PROFIT_BPS", 30)
    )   # 0.30 % minimum

    # ── Slippage ──────────────────────────────────────────────────────────────
    slippage_bps: int = field(
        default_factory=lambda: _env_int("SLIPPAGE_BPS", 50)
    )  # 0.50 % — raise for illiquid meme coins

    # ── Risk guards ───────────────────────────────────────────────────────────
    max_daily_loss_usdc:   float = field(
        default_factory=lambda: _env_float("MAX_DAILY_LOSS_USDC", 50.0)
    )   # bot pauses if daily loss hits this
    max_consecutive_fails: int   = field(
        default_factory=lambda: _env_int("MAX_CONSECUTIVE_FAILS", 5)
    )      # pause after N failed executions
    dry_run:               bool  = field(
        default_factory=lambda: os.getenv("DRY_RUN", "true").lower() == "true"
    )  # DRY_RUN=false to enable live trading

    # ── Timing ────────────────────────────────────────────────────────────────
    poll_interval_s: float = field(
        default_factory=lambda: _env_float("POLL_INTERVAL_S", 0.5)
    )   # seconds between full scans
    quote_timeout_s: float = field(
        default_factory=lambda: _env_float("QUOTE_TIMEOUT_S", 3.0)
    )   # max wait for a Jupiter quote response

    def validate(self) -> None:
        """Raise early if the config is obviously broken."""
        if not self.dry_run and not self.private_key_b58:
            raise ValueError(
                "SOLANA_PRIVATE_KEY must be set when DRY_RUN=false"
            )
        if self.min_profit_bps < 0:
            raise ValueError("min_profit_bps cannot be negative")
        for base, quote in self.arb_pairs:
            if base not in self.tokens:
                raise ValueError(f"Unknown base token in ARB_PAIRS: {base}")
            if quote not in self.tokens:
                raise ValueError(f"Unknown quote token in ARB_PAIRS: {quote}")
            if base not in self.token_decimals:
                raise ValueError(f"Missing decimals for token: {base}")
            if quote not in self.token_decimals:
                raise ValueError(f"Missing decimals for token: {quote}")
