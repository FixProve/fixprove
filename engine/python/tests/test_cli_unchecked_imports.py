"""Imports that were not looked at are named in a warning, never hidden."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cli import main  # noqa: E402


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_package_missing_from_requirements_is_named(tmp_path, capsys):
    _write(tmp_path / "app.py", "import os\nimport totally_invented_pkg\n")
    _write(tmp_path / "requirements.txt", "")
    rc = main([str(tmp_path), "--json"])
    cap = capsys.readouterr()
    assert rc == 0  # a warning, not a finding
    assert "totally_invented_pkg" in cap.err and "NOT checked" in cap.err
    report = json.loads(cap.out)
    assert report["undeclared_imports"] == ["totally_invented_pkg"]
    assert report["findings"] == []


def test_the_projects_own_modules_are_not_named(tmp_path, capsys):
    _write(tmp_path / "src/shop/__init__.py", "")
    _write(tmp_path / "src/shop/cart.py", "from . import prices\nimport helper\n")
    _write(tmp_path / "src/shop/prices.py", "from shop.cart import x\n")
    _write(tmp_path / "helper.py", "import json\n")
    _write(tmp_path / "requirements.txt", "")
    main([str(tmp_path)])
    assert "match no line" not in capsys.readouterr().err


def test_other_installed_version_says_names_were_not_checked(tmp_path, capsys):
    _write(tmp_path / "app.py", "import pytest\npytest.invented_call()\n")
    _write(tmp_path / "requirements.txt", "pytest==0.0.1\n")
    rc = main([str(tmp_path)])
    cap = capsys.readouterr()
    assert rc == 1
    assert "dependency-version-mismatch" in cap.out
    assert "names used from these were NOT checked: pytest" in cap.err


def test_declared_and_matching_package_gives_no_warning(tmp_path, capsys):
    import pytest

    _write(tmp_path / "app.py", "import pytest\npytest.fixture\n")
    _write(tmp_path / "requirements.txt", f"pytest=={pytest.__version__}\n")
    main([str(tmp_path)])
    assert "NOT checked" not in capsys.readouterr().err
