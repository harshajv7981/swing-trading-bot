"""Point-in-time features (blueprint section 4.3, M5).

All seven themes are built. Events (from results filings) lacks shareholding and bulk and block deals,
which wait for data with publication timestamps; fundamentals lacks accruals and debt to equity.
See `registry` for how a feature is added and `inputs` for what it may read.
"""

from . import inputs, registry  # noqa: F401
