"""A Rust panic in the demo parser (pyo3's PanicException derives from BaseException) must not end a match."""

import pytest

from heat3d_cs2 import keep
from heat3d_cs2.demo import _safe


class Panic(BaseException):
    """Stands in for pyo3_runtime.PanicException."""


def test_passes_split_a_batch_the_parser_panics_on():
    bad = {"m_bad"}

    def read(batch):
        if bad & set(batch):
            raise Panic("index out of bounds")
        return {c: 1 for c in batch}

    unread = []
    got = [b for b, _ in keep._passes(read, [["a", "m_bad", "b", "c"]], unread)]
    assert sorted(c for b in got for c in b) == ["a", "b", "c"]
    assert unread == ["m_bad"]


def test_weights_after_a_panic_count_every_property_heavy():
    class Parser:
        def parse_ticks(self, props, ticks):
            raise Panic("index out of bounds")

    assert keep._weights(Parser(), ["a", "b"], [1, 2]) == {}


def test_safe_tables_and_interrupts():
    def panics():
        raise Panic("x")

    assert _safe(panics) is None

    def stop():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _safe(stop)


def test_view_rows_without_the_properties_the_parser_dropped(monkeypatch):
    """On newer demos the parser panics on some properties and leaves their columns out (aim punch first)."""
    from types import SimpleNamespace

    import numpy as np
    import pandas as pd

    from heat3d_cs2 import view

    monkeypatch.setattr(keep, "_times", lambda source, ticks: np.asarray(ticks, dtype=float) / 64.0)
    match = SimpleNamespace(
        players={"7656": {"name": "a"}, "7657": {"name": "b"}},
        rounds=[SimpleNamespace(start=0.0, until=100.0, end=90.0, number=1)],
        sources=[(SimpleNamespace(path="missing.dem"),)],
    )
    ticks = pd.DataFrame({
        "tick": [64, 64, 128], "steamid": ["7656", "7657", "7656"], "x": [1.0, 2.0, 3.0], "y": 0.0, "z": 0.0,
        "alive": True, "team": [2, 3, 2], "pitch": 0.0, "yaw": 10.0, "duck": 0.0,
    })
    df = view.view_frame(match, {0: ticks})
    assert len(df) == 3
    assert (df["punchPitch"] == 0).all() and (df["punchYaw"] == 0).all()
    # Without positions a part has no view rows at all.
    assert not len(view.view_frame(match, {0: ticks.drop(columns=["x"])}))
