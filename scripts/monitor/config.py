"""Fixed inputs. Every address was confirmed onchain and in the Aave API or aave-address-book on 2026-12-22.

Assets, spokes, reserves and oracles are NOT listed here: they are discovered from the hub on every run.
"""
HUB = "0xd07369fae4a5bb13c9ce446b052c7867b1abdf6e"          # Aave V4 Core Hub, Avalanche
HUB_FIRST_BLOCK = 89735000                                   # first hub config event: block 89735138, 2026-07-07 19:37 UTC
START = "2026-07-15"                                         # first supply on any spoke
LENDING_SPOKES = {                                           # display names; a new lending spoke is picked up by address
    "0x435272ceff93a1e657e8abfdf0a13e95900a3a56": "Main",
    "0xaf22446124e566e54845f65b722e4dcbf12b650a": "Ethena Ecosystem",
    "0x6a37776b5e026dbdf043b4f933c323c84dd1b514": "Forex",
    "0x3b517594277c67307cf2d7cbe6fe1d4399b68c41": "AVAX Correlated",
}
ETHENA_SPOKE = "0xaf22446124e566e54845f65b722e4dcbf12b650a"
USDE = "0x5d3a1ff2b6bab83b63cd9ad0787074081a52ef34"
USDE_FIRST_LISTED = "2026-10-26"                             # USDe price source set on the Ethena spoke

# Contracts operated by the protocol, kept apart from user wallets. Only addresses with a public source belong here.
PROTOCOL = {
    "0xf6b70344b92cab2d23c96ea834bbb45adbdd6c40": {
        "name": "GHO USAT GSM", "source": "https://github.com/bgd-labs/aave-address-book",
        "note": "GHO Stability Module for USAT, listed in aave-address-book"},
    "0x2c4aea1a5f000889c6dffe8f52377afc2cb113a6": {
        "name": "Protocol fee receiver", "source": "https://snowtrace.io/address/0x2c4aea1a5f000889c6dffe8f52377afc2cb113a6",
        "note": "Fee receiver configured on the Core Hub"},
}

V3_POOL = "0x794a61358d6845594f94dc1db02a252b5b4814ad"
V3_ORACLE = "0xebd36016b3ed09d4693ed4251c67bd858c3c7c9c"

RPC = "https://api.avax.network/ext/bc/C/rpc"
ROUTESCAN = "https://api.routescan.io/v2/network/mainnet/evm/43114/etherscan/api"
AAVE_V4 = "https://api.v4.aave.com/graphql"
AAVE_V3 = "https://api.v3.aave.com/graphql"

# Price groups for the stress table. Assets outside both groups are treated as stable; a new asset raises a warning.
CRYPTO = {"WAVAX", "sAVAX", "BTC.b", "WETH.e"}
STABLE = {"USDC", "USDT", "USAT", "USDe", "EURC"}
SYMBOLS = {"USDt": "USDT", "USD₮0": "USDT"}                  # one spelling per token on the page
UNCAPPED = 2 ** 40 - 1                                       # MAX_ALLOWED_SPOKE_CAP in Hub.sol
DUST = 1.0                                                   # USD; an address counts as active from this size
MIN_RESERVE = 100_000.0                                      # USD; smaller reserves get no concentration figures
SHOCKS = [1, 2, 3, 5, 10]
BANDS = [("below 1", 0, 1), ("1 to 1.02", 1, 1.02), ("1.02 to 1.05", 1.02, 1.05), ("1.05 to 1.1", 1.05, 1.1),
         ("1.1 to 1.25", 1.1, 1.25), ("1.25 to 1.5", 1.25, 1.5), ("1.5 to 2", 1.5, 2), ("above 2", 2, float("inf"))]
