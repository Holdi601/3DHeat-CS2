"""Units carry the tool's version as their source, also in a release executable (no VERSION file there)."""

from __future__ import annotations

from pathlib import Path

from heat3d_cs2 import __version__, cli, gear
from heat3d_cs2.modelpack import Pack

ROOT = Path(__file__).resolve().parents[1]


def test_version_is_the_package_one(monkeypatch, tmp_path):
    assert (ROOT / "VERSION").read_text(encoding="utf-8").strip() == __version__
    # as frozen: the module sits where no VERSION file is
    monkeypatch.setattr(gear, "__file__", str(tmp_path / "x" / "gear.py"))
    monkeypatch.setattr(cli, "__file__", str(tmp_path / "x" / "cli.py"))
    assert gear._version() == __version__ and cli._version() == __version__


def test_unit_of_another_version_is_not_fresh(tmp_path):
    (tmp_path / "ak47.glb").write_bytes(b"glb")
    old = Pack(tmp_path, "cs2", "1", "heat3d-cs2 ?")
    old.index["units"]["ak47"] = {"file": "ak47.glb", "fingerprint": "f", "source": "heat3d-cs2 ?"}
    old.save()
    assert Pack(tmp_path, "cs2", "1", "heat3d-cs2 ?").fresh("ak47", "f")
    assert not Pack(tmp_path, "cs2", "1", f"heat3d-cs2 {gear._version()}").fresh("ak47", "f")
