"""A requirement line without an exact version is reported, never hidden."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cli import main  # noqa: E402


def _project(tmp_path, requirements):
    (tmp_path / "app.py").write_text("import os\n")
    (tmp_path / "requirements.txt").write_text(requirements)


def test_unpinned_requirement_is_named_in_a_warning(tmp_path, capsys):
    _project(tmp_path, "pandas\nrequests>=2\n")
    rc = main([str(tmp_path)])
    cap = capsys.readouterr()
    assert rc == 0
    assert "2 requirement line(s)" in cap.err
    assert "pandas" in cap.err and "requests>=2" in cap.err


def test_unpinned_requirements_are_in_the_json_report(tmp_path, capsys):
    _project(tmp_path, "pandas\n")
    main([str(tmp_path), "--json"])
    assert json.loads(capsys.readouterr().out)["unchecked_requirements"] == ["pandas"]


def test_no_warning_when_everything_is_pinned(tmp_path, capsys):
    _project(tmp_path, "# comment\npytest==1.0.0\n")
    main([str(tmp_path)])
    assert "NOT checked" not in capsys.readouterr().err
