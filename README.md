# ⚡ Solana Arbitrage Bot

**An experimental Python bot for developers exploring cryptocurrency markets that watches prices on Solana exchanges and looks for the same token selling at different prices.** Arbitrage means buying where something is cheaper and selling where it is more expensive.

> ⚠️ Experimental. Crypto trading carries substantial risk of loss. Start in dry-run mode (the default), which only logs what it would do.

## 💡 Why it matters

Crypto prices can differ slightly between exchanges for a moment. This bot checks those gaps automatically and shows whether a round trip would have made money after fees, without you watching charts.

## ✅ What it does

- **Scans trading pairs** such as SOL/USDC on a timer.
- **Uses the Jupiter Swap API**, a service that finds routes across Solana exchanges (DEXes, decentralized exchanges) such as Raydium, Orca, and Meteora.
- **Checks a round trip:** prices buying the token, then selling it back, and compares the result with fees and your profit threshold.
- **Applies risk limits:** a cap per trade, a daily loss limit that pauses the bot, and a slippage limit (how far the price may move while a trade fills).
- **Dry-run by default:** logs opportunities without trading until you turn live trading on.

## How to try it

### 1. Install dependencies

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure environment

```bash
cp .env.example .env
# Edit .env — add your private key and RPC URL
```

### 3. Run in dry-run mode first (default)

```bash
python main.py
```

On the public Jupiter Lite API, start with one pair and a slower poll interval to avoid rate limits:

```bash
ARB_PAIRS=SOL/USDC POLL_INTERVAL_S=10 python main.py
```

You'll see logs like:
```
10:23:41 [INFO   ] arb.engine — 🚀 Arb engine started | dry_run=True | pairs=6
10:23:42 [INFO   ] arb.executor — [DRY RUN] SOL/USDC | profit: $0.0812 (45.3 bps) | impact L1=0.021% L2=0.019%
```

### 4. Enable live trading

Once you've watched dry-run for a few hours and are comfortable:

```bash
DRY_RUN=false python main.py
```

## For developers

### How it works

```
For each pair (e.g. SOL/USDC) on the configured poll interval:

  Leg 1: 50 USDC → X SOL   ← Jupiter routes via cheapest DEX
  Leg 2: X SOL  → Y USDC   ← Jupiter routes via most expensive DEX

  If Y > 50 USDC + threshold → execute both legs → profit
```

Jupiter automatically finds the best DEX for each direction, so the spread between venues is captured without you needing to target specific pools.

### Configuration

Edit `config.py` to tune:

| Setting | Default | Description |
|---|---|---|
| `min_profit_bps` | 30 | Min profit (0.30%) after slippage to trigger trade |
| `probe_amount_usdc` | 50 | Quote size used to detect opportunities |
| `max_trade_usdc` | 100 | Hard cap per trade |
| `max_daily_loss_usdc` | 50 | Bot pauses if daily loss hits this |
| `slippage_bps` | 50 | Max slippage per leg (0.50%) |
| `poll_interval_s` | 0.5 | Seconds between full scans |
| `arb_pairs` | 6 pairs | Pairs to scan; override with `ARB_PAIRS=SOL/USDC,USDC/USDT` |

The bot defaults to `https://lite-api.jup.ag/swap/v1`. For authenticated
Jupiter access, set:

```bash
JUPITER_API_BASE=https://api.jup.ag/swap/v1
JUPITER_API_KEY=your_key_here
```

---

## Adding Tokens / Pairs

In `config.py`:

```python
tokens = {
    ...
    "MYTOKEN": "TokenMintAddressHere",
}

arb_pairs = [
    ...
    ("MYTOKEN", "USDC"),
]

token_decimals = {
    ...
    "MYTOKEN": 6,  # check the token's actual decimals
}
```

---

## Architecture

```
main.py
  └── ArbEngine (arb_engine.py)
        ├── JupiterClient (jupiter_client.py)   ← fetches quotes + swap txns
        ├── RiskManager   (risk_manager.py)     ← guards before every trade
        └── Executor      (executor.py)         ← signs + sends transactions
```

---

## Upgrading to Atomic Execution (Jito Bundles)

The default bot executes leg 1 then leg 2 sequentially — there's a small
window where prices can move. For atomic two-leg execution:

1. Install `jito-py`: `pip install jito-searcher-client`
2. Bundle both swap transactions into a single Jito bundle
3. Both land in the same block or neither does

Jito docs: https://jito-labs.gitbook.io/mev/searcher-resources/bundles

---

## Risk Warning

Crypto trading carries substantial risk of loss. Meme coins are especially
volatile and illiquid. Run in dry-run mode extensively before committing real
capital. Never risk funds you can't afford to lose.


---

**Keywords:** Solana, arbitrage, crypto trading bot, DeFi, decentralized exchange, Jupiter API, Python, asyncio, algorithmic trading
