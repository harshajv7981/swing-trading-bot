"""Point-in-time features (blueprint section 4.3, M5).

Built so far: momentum, reversal, risk, liquidity and context. Events and fundamentals wait for
filings data with publication timestamps (results XBRL, shareholding, bulk and block deals).
See `registry` for how a feature is added and `inputs` for what it may read.
"""

from . import inputs, registry  # noqa: F401
