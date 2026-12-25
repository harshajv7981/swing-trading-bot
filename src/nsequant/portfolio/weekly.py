"""Run B's weekly decision (docs/research/nsq-p5-portfolio-prereg.md): the scores, the risk model, the
optimiser and the exposure rules put together as a `decide` function for `sim.simulate`.

`Data` holds what every path shares, by session and stock, each value known at that session's close.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..labels.forward import sigma
from ..sim import ETA
from . import exposure as exposure_mod, optimise, risk
from .costs import CostModel
from .tax import Ledger

KAPPA = 0.03 * 12 ** 0.5 * 20 ** 0.5       # expected 20-session return per unit of (score − 0.5)·σ: an IC of 0.03
STOCK, DAY_VALUE = 0.06, 0.02
MIN_INVESTED = 0.05


@dataclass
class Data:
    """Frames are sessions × stocks."""
    ret: pd.DataFrame               # daily returns, corporate actions taken out
    sigma: pd.DataFrame             # 60-session daily volatility
    half_spread: pd.DataFrame
    sigma20: pd.DataFrame
    adv: pd.DataFrame               # median value traded a day
    upper: pd.DataFrame
    lower: pd.DataFrame
    priced: pd.DataFrame            # has a row that day
    eq: pd.DataFrame                # trades in the EQ series (true where there is no row)
    sector: pd.Series               # integer code by stock
    market: pd.Series               # index closes
    models: dict = field(default_factory=dict, repr=False)

    @classmethod
    def build(cls, rows: pd.DataFrame, adjusted: pd.DataFrame, market: pd.Series, sectors: pd.Series) -> Data:
        """`rows`: the simulator's (unadjusted, with locks and frictions); `adjusted`: price-adjusted closes
        (sid, date, close); `sectors`: name by sid."""
        dates, sids = pd.DatetimeIndex(sorted(rows["date"].unique())), pd.Index(sorted(rows["sid"].unique()))

        def wide(df, col):
            return df.pivot(index="date", columns="sid", values=col).reindex(index=dates, columns=sids)
        close, series = wide(adjusted, "close").astype(float), wide(rows, "series")
        flag = {c: wide(rows, c).fillna(False).astype(bool) for c in ("upper_lock", "lower_lock")}
        code = pd.Series(pd.factorize(sectors.reindex(sids).fillna("Unclassified"), sort=True)[0], index=sids)
        return cls(ret=close / close.shift(1) - 1, sigma=sigma(np.log(close / close.shift(1))),
                   half_spread=wide(rows, "half_spread"), sigma20=wide(rows, "sigma"), adv=wide(rows, "adv"),
                   upper=flag["upper_lock"], lower=flag["lower_lock"], priced=close.notna(),
                   eq=series.isna() | (series == "EQ"), sector=code, market=market)

    def risk(self, d: pd.Timestamp, core: pd.Index, held: list[str]) -> tuple[pd.Index, risk.Risk]:
        """(stocks, risk model) on the last 252 sessions; the same scored stocks and holdings are fitted once."""
        extra = tuple(sorted(set(held) - set(core)))
        if self.models.get("day") != d:
            self.models = {"day": d}
        if extra not in self.models:
            names = core.append(pd.Index(extra, dtype=core.dtype))
            i = self.ret.index.get_loc(d) + 1
            m = self.market.pct_change(fill_method=None).reindex(self.ret.index[i - risk.SESSIONS:i])
            r = self.ret[names].iloc[i - risk.SESSIONS:i].to_numpy()
            self.models[extra] = names, risk.fit(r, m.to_numpy(), np.arange(len(names)) < len(core))
        return self.models[extra]


class Weekly:
    """`scores`: date, sid, s for one path. Decides on the scores' dates, and on every other close only sells
    out of stocks that must go."""

    def __init__(self, data: Data, scores: pd.DataFrame, costs: CostModel, book: Ledger | None = None, times: float = 1.0):
        self.data, self.costs, self.book, self.times = data, costs, book, times
        self.scores = {d: g.set_index("sid")["s"].sort_index() for d, g in scores.dropna(subset=["s"]).groupby("date")}
        self.nav = self.invested = None
        self.returns: dict = {}          # the invested part's own daily return
        self.log: list[dict] = []

    def __call__(self, d, nav, shares, last):
        if self.nav is not None and self.invested >= MIN_INVESTED:
            self.returns[d] = (nav / self.nav - 1) / self.invested
        now = {s: q * last[s] / nav for s, q in shares.items()}
        self.nav, self.invested = nav, sum(now.values())
        out_of = [s for s in now if self.must_go(d, s)]
        if d not in self.scores:
            return None, out_of
        e = float(exposure_mod.exposure(pd.Series(self.returns, dtype=float), self.data.market, [d]).iloc[0])
        w, vol, status = self.weights(d, nav, now, set(out_of), e)
        self.log.append({"date": d, "exposure": e, "invested": sum(w.values()), "names": len(w), "vol": vol, "solver": status})
        return w, out_of

    def must_go(self, d, sid) -> bool:
        i = self.data.lower.index.get_loc(d)
        return not self.data.eq.at[d, sid] or bool(self.data.lower[sid].iloc[max(i - 1, 0):i + 1].sum() == 2)

    def weights(self, d, nav, now, out_of, e):
        data, s = self.data, self.scores[d]
        names, model = data.risk(d, s.index, list(now))
        at = lambda f: f.loc[d].reindex(names)        # noqa: E731
        held = pd.Series(now, dtype=float).reindex(names).fillna(0.0).to_numpy()
        score = s.reindex(names)
        gone = names.isin(list(out_of))
        fixed = (held > 0) & (at(data.lower) | ~at(data.priced)).to_numpy() & ~gone
        cap = np.minimum(STOCK, DAY_VALUE * at(data.adv).fillna(0.0).to_numpy() / nav)
        no_buy = score.isna().to_numpy() | at(data.upper).to_numpy() | ~at(data.priced).to_numpy()
        half, vol = at(data.half_spread).fillna(0.0).to_numpy(), at(data.sigma20).fillna(0.0).to_numpy()
        adv = at(data.adv).to_numpy()
        value = optimise.SMALLEST * nav
        rate = {side: self.costs.charges(side, value, d.date()).total / value for side in ("buy", "sell")}
        wait = np.zeros(len(names))
        if self.book is not None:
            for i in np.flatnonzero(held > 0):
                lots = self.book.lots[names[i]]
                wait[i] = self.book.waiting_saves(names[i], held[i] * nav / sum(n for _, n, _ in lots), d)
        p = optimise.Problem(
            alpha=(KAPPA * (score - 0.5) * at(data.sigma)).fillna(0.0).to_numpy(), held=held,
            limit=np.where(gone, 0.0, np.where(no_buy, np.minimum(cap, held), cap)), fixed=fixed,
            sector=data.sector.reindex(names).to_numpy(),
            buy=self.times * (rate["buy"] + half), sell=self.times * (rate["sell"] + half) + wait,
            impact=self.times * ETA * vol * np.sqrt(np.divide(nav, adv, out=np.zeros(len(adv)), where=adv > 0)),
            risk=model, exposure=e)
        w, found = optimise.solve(p)
        w = optimise.tidy(p, w)
        return {n: float(x) for n, x in zip(names, w) if x > 0}, model.vol(w), found.get("status", "nothing to trade")
