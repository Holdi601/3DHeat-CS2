"""
Which demo files are read, and which matches are skipped as already written.
"""

from __future__ import annotations

from heat3d_cs2.cli import matches_in, written


def test_demos_in_folders_are_found_in_any_case(tmp_path):
    (tmp_path / "event").mkdir()
    for name in ("alpha-vs-bravo-m1-p1.dem", "alpha-vs-bravo-m1-p2.DEM", "alpha-vs-bravo-m2.Dem", "notes.txt"):
        (tmp_path / "event" / name).write_bytes(b"")
    found = matches_in([str(tmp_path)])
    assert sorted(found) == ["alpha-vs-bravo-m1", "alpha-vs-bravo-m2"]
    assert len(found["alpha-vs-bravo-m1"]) == 2


def test_a_match_is_written_when_its_table_and_summary_both_are(tmp_path):
    folder = tmp_path / "de_test"
    folder.mkdir()
    (folder / "done.parquet").write_bytes(b"")
    (folder / "done.match.json").write_text("{}")
    # Stopped between the two: a table without its summary is not done.
    (folder / "stopped.parquet").write_bytes(b"")
    assert written(tmp_path) == {"done"}
    assert written(tmp_path / "nowhere") == set()


def test_a_converted_match_is_named_by_what_it_is_and_known_again(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    from heat3d_cs2 import cli

    name = "2391560-alpha-vs-bravo-m2-test"
    rounds = [SimpleNamespace(score={"CT": 13, "T": 7}, number=1)]
    match = SimpleNamespace(name=name, map="de_test", rounds=rounds, rows=[], incomplete=[])
    monkeypatch.setattr("heat3d_cs2.demo.read_part", lambda f, every: SimpleNamespace(path=str(f)))
    monkeypatch.setattr("heat3d_cs2.match.chains", lambda raws: [raws])
    monkeypatch.setattr("heat3d_cs2.match.build_match", lambda raws, label, levels=None: match)

    def write(m, folder, bulk=True, levels=None, game=None, source2viewer=None):
        folder.mkdir(parents=True, exist_ok=True)
        data, doc = folder / f"{m.name}.parquet", folder / f"{m.name}.match.json"
        data.write_bytes(b"x")
        doc.write_text(json.dumps({"map": m.map, "halfLength": 12, "players": [{}] * 10, "teams": {"CT": {"name": "Bravo"}, "T": {"name": "Alpha"}},
                                   "selfCheck": {"completeness": {"types": {}, "lost": 0}}}), encoding="utf-8")
        return data, doc

    monkeypatch.setattr("heat3d_cs2.output.write", write)
    said = cli.convert(name, [tmp_path / f"{name}.dem"], tmp_path / "out", 8, True, False)
    assert "Test_Competitive_unknown-type_Alpha-vs-Bravo_2391560-m2.parquet" in said
    assert (tmp_path / "out" / "Test" / "Test_Competitive_unknown-type_Alpha-vs-Bravo_2391560-m2.match.json").is_file()
    assert cli.is_held("cs2", name, written(tmp_path / "out"))
    assert not cli.is_held("cs2", "2391560-alpha-vs-bravo-m1-test", written(tmp_path / "out"))


def test_a_skipped_match_with_other_teams_is_told(tmp_path, capsys):
    from types import SimpleNamespace

    from heat3d_cs2 import cli
    from heat3d_cs2.match_name import match_id

    names = ["alpha-vs-bravo-m1-test", "echo-vs-foxtrot-m1-test"]
    for n in names:
        (tmp_path / f"{n}.dem").write_bytes(b"x")
    (tmp_path / "out" / "Test").mkdir(parents=True)
    for teams, n in (("Charlie-vs-Delta", names[0]), ("Echo-vs-Foxtrot", names[1])):
        (tmp_path / "out" / "Test" / f"Test_Competitive_Pro_{teams}_{match_id('cs2', n)}.3dheat").write_bytes(b"x")
    args = SimpleNamespace(paths=[str(tmp_path)], out=str(tmp_path / "out"), force=False, map=None, jobs=1)
    assert cli._demos(args) == 0
    said = capsys.readouterr()
    assert "nothing to do" in said.out
    assert said.err.count("other teams") == 1 and said.err.startswith(names[0]) and "Charlie-vs-Delta" in said.err
