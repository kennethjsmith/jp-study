"""The test sandbox (conftest.isolated) covers every file the app writes.

A module that adds a path into data/, work/, library/, logs/ or ~/.config/kikitori without a line in
conftest.isolated would let tests read or change your real files; this test names it.
"""
from __future__ import annotations

import importlib
import pkgutil
from pathlib import Path

import kikitori
from tests.conftest import ROOT

READ_ONLY = {"server.WEB"}  # shipped with the code, only ever read


def test_every_data_path_points_into_the_sandbox(isolated):
    config = Path.home() / ".config" / "kikitori"
    leaks = []
    for m in pkgutil.iter_modules(kikitori.__path__):
        mod = importlib.import_module(f"kikitori.{m.name}")
        for name, value in vars(mod).items():
            where = f"{m.name}.{name}"
            if (isinstance(value, Path) and name != "ROOT" and where not in READ_ONLY
                    and (value.is_relative_to(ROOT) or value.is_relative_to(config))
                    and not value.is_relative_to(isolated)):
                leaks.append(f"{where} = {value}")
    assert not leaks, "point these at tmp_path in conftest.isolated: " + ", ".join(leaks)
