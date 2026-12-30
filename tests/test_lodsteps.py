"""Maps get 3DHeat-GameFiles' detail steps by default; `map --no-lod-steps` keeps one mesh."""

from __future__ import annotations

from heat3d_cs2 import cli, mapexport


def test_the_map_command_passes_the_switch(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(mapexport, "export_map", lambda *a, **kw: seen.append(kw["lod_steps"]) or "ok")
    out = str(tmp_path / "de_test.glb")
    assert cli.main(["map", "de_test", "-o", out]) == 0
    assert cli.main(["map", "de_test", "-o", out, "--no-lod-steps"]) == 0
    assert seen == [True, False]


def test_the_shared_step_is_there():
    from heat3d_gamefiles.lodcells import add_lod_steps, LOD_STEPS_VERSION

    assert callable(add_lod_steps) and LOD_STEPS_VERSION >= 1
