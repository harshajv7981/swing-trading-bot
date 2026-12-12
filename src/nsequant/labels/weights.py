"""Sample weights by average uniqueness (López de Prado, *AFML*, ch. 4).

Labels of one security overlap: a label made on Monday and one made on Tuesday share 19 of their
20 sessions, so they carry nearly the same information. Each label spans the sessions from its
entry (t+1) to its end `t1`. For security i and session s, the concurrency c_i,s is the number of
i's labels whose span covers s. A label's uniqueness is the mean of 1 / c_i,s over its span.

Concurrency is counted per security, as in AFML (one instrument). Labels of different securities
on the same dates are not counted as overlapping; the cross-sectional rank already treats them as
one query group.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def uniqueness(labels: pd.DataFrame, sessions: pd.DatetimeIndex) -> pd.Series:
    """Average uniqueness per row of `labels` (columns date, sid, t1), aligned to its index."""
    sessions = pd.DatetimeIndex(sessions)
    start = sessions.get_indexer(labels["date"]) + 1
    end = sessions.get_indexer(labels["t1"])
    if (start < 1).any() or (end < 0).any():
        raise ValueError("label dates and t1 must be sessions of the panel")
    if (end < start).any():
        raise ValueError("a label ends before its entry session")
    out = np.empty(len(labels))
    n = len(sessions)
    for _, idx in labels.groupby("sid", sort=False).indices.items():
        a, b = start[idx], end[idx]
        diff = np.zeros(n + 1)
        np.add.at(diff, a, 1)
        np.add.at(diff, b + 1, -1)
        conc = np.cumsum(diff)[:n]
        inv = np.where(conc > 0, 1.0 / np.where(conc > 0, conc, 1), 0.0)
        pre = np.concatenate([[0.0], np.cumsum(inv)])
        out[idx] = (pre[b + 1] - pre[a]) / (b - a + 1)
    return pd.Series(out, index=labels.index, name="uniqueness")
