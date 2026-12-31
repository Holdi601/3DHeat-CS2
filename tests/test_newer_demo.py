"""A demo that stores the players' commands in a way the installed parser does not know is refused, in plain words."""

import numpy as np
import pandas as pd
import pytest

from heat3d_cs2 import demo


def ticks(players: int = 10, misread: tuple[int, ...] = (), share: float = 0.05, n: int = 2000) -> pd.DataFrame:
    """Every player turning; for those in `misread`, `share` of the commands repeat one from long before."""
    frames = []
    for k in range(players):
        t = np.arange(n) * demo.COMMAND_EVERY
        yaw = (t * 0.05 + 40.0 * k + 180.0) % 360.0 - 180.0  # over the 180 degrees seam and back
        cmd = yaw.copy()
        if k in misread:
            old = np.arange(100, n, max(1, round(1 / share)))
            cmd[old] = yaw[old - 60]
        frames.append(pd.DataFrame({"tick": t, "steamid": str(1000 + k), "pitch": 1.0, "yaw": yaw,
                                    "usercmd_viewangle_x": 1.0, "usercmd_viewangle_y": cmd, "is_alive": True, "team_num": 2 + k % 2}))
    return pd.concat(frames, ignore_index=True)


class Parser:
    def __init__(self, df):
        self.df = df

    def parse_ticks(self, fields, ticks):
        if self.df is None:
            raise ValueError("no such property")
        return self.df


def test_commands_read_right_pass():
    assert not demo.commands_misread(ticks())
    demo.refuse_newer(Parser(ticks()), "a.dem")


def test_a_parser_older_than_the_demo_is_refused_in_plain_words():
    with pytest.raises(demo.NewerDemo) as e:
        demo.refuse_newer(Parser(ticks(misread=tuple(range(8)))), "folder/a.dem")
    said = str(e.value)
    assert said.startswith("a.dem was recorded by a newer Counter-Strike 2") and "Nothing was written" in said
    assert "Update the tool" in said


def test_players_with_fake_angles_do_not_refuse_the_match():
    assert not demo.commands_misread(ticks(misread=(0, 3), share=0.5))
    assert not demo.commands_misread(ticks(players=2, misread=(0, 1), share=0.5))


def test_the_dead_the_absent_and_unknown_commands_do_not_count():
    df = ticks(misread=tuple(range(10)))
    dead = df.assign(is_alive=False)
    assert not demo.commands_misread(dead)
    assert not demo.commands_misread(df.assign(usercmd_viewangle_y=np.nan))
    assert not demo.commands_misread(df.drop(columns="usercmd_viewangle_x"))
    demo.refuse_newer(Parser(None), "a.dem")  # a demo without commands is read as before


def test_a_demo_is_refused_before_anything_is_read_of_it(monkeypatch, tmp_path):
    import demoparser2

    class Whole(Parser):
        def __init__(self, path):
            super().__init__(ticks(misread=tuple(range(10))))

        def parse_header(self):
            return {"map_name": "de_nuke"}

        def parse_grenades(self):
            raise AssertionError("read on")

    monkeypatch.setattr(demoparser2, "DemoParser", Whole)
    with pytest.raises(demo.NewerDemo):
        demo.read_part(tmp_path / "a.dem")
