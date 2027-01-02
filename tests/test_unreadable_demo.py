"""A demo that cannot be read: the line names the file and the reason, the other demos go on."""

from __future__ import annotations

import pytest

from heat3d_cs2 import cli

pytest.importorskip("demoparser2")


def test_an_unreadable_demo_says_why(tmp_path, capfd):
    (tmp_path / "cut.dem").write_bytes(b"PBDEMS2\0" + bytes(range(7, 207)) * 20)
    (tmp_path / "empty.dem").write_bytes(b"")
    code = cli.main(["demos", str(tmp_path), "-o", str(tmp_path / "out"), "--jobs", "1"])
    out = capfd.readouterr().out
    assert code == 1
    assert "pickle" not in out.lower(), out
    for name in ("cut", "empty"):
        line = next(x for x in out.splitlines() if x.startswith(f"{name}: failed"))
        assert f"{name}.dem could not be read" in line


def test_a_relative_game_folder_is_made_whole(tmp_path, monkeypatch):
    got = []
    monkeypatch.setattr(cli, "_layouts", lambda args: got.append(args.game) or 0)
    monkeypatch.chdir(tmp_path)
    assert cli.main(["layouts", "de_x", "-o", "out", "--game", "My CS2"]) == 0
    assert got == [str(tmp_path / "My CS2")]
