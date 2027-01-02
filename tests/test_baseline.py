from collections import Counter
from pathlib import Path

import pytest
from click.testing import CliRunner

from mutmut.__main__ import cli
from mutmut.baseline import FunctionChange
from mutmut.baseline import find_new_survivors
from mutmut.baseline import load_baseline
from mutmut.baseline import read_function_changes
from mutmut.baseline import save_baseline

ADD_TO_SUB = FunctionChange("calc.x_f", "-return a + b\n+return a - b")
ONE_TO_TWO = FunctionChange("calc.xǁBoxǁsize", "-return 1\n+return 2")


def read_only_change(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, body: str, mutated_body: str) -> FunctionChange:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "mutants").mkdir(exist_ok=True)
    (tmp_path / "pyproject.toml").write_text('[tool.mutmut]\nsource_paths = ["calc.py"]\n')
    (tmp_path / "mutants" / "calc.py").write_text(
        f"def x_f__mutmut_orig(a, b):\n{body}\n\ndef x_f__mutmut_7(a, b):\n{mutated_body}\n"
    )
    return read_function_changes([("calc.py", "calc.x_f__mutmut_7")])["calc.x_f__mutmut_7"]


def test_change_is_the_function_and_its_changed_lines(tmp_path, monkeypatch):
    assert read_only_change(monkeypatch, tmp_path, "    return a + b", "    return a - b") == ADD_TO_SUB


def test_change_survives_an_edit_around_its_lines(tmp_path, monkeypatch):
    body = "    if a:\n        print(a)\n        return {}\n    return b"

    change = read_only_change(monkeypatch, tmp_path, body.format("a + b"), body.format("a - b"))

    assert change == ADD_TO_SUB


def test_change_keeps_lines_that_look_like_a_file_header(tmp_path, monkeypatch):
    """A removed line that starts with `--` gives a diff line that starts with `---`."""
    body = '    return """\n-- {}\n"""'

    change = read_only_change(monkeypatch, tmp_path, body.format("sql"), body.format("SQL"))

    assert change.changed_lines == "--- sql\n+-- SQL"


def test_change_that_can_not_be_read_is_an_error(tmp_path, monkeypatch):
    read_only_change(monkeypatch, tmp_path, "    return a + b", "    return a - b")

    with pytest.raises(FileNotFoundError):
        read_function_changes([("calc.py", "calc.x_f__mutmut_8")])


def test_save_and_load_baseline(tmp_path):
    path = tmp_path / "baseline.json"

    save_baseline(path, [ONE_TO_TWO, ADD_TO_SUB, ADD_TO_SUB])

    assert path.read_text(encoding="utf-8") == (
        "{\n"
        '  "calc.x_f": [\n'
        '    "-return a + b\\n+return a - b",\n'
        '    "-return a + b\\n+return a - b"\n'
        "  ],\n"
        '  "calc.xǁBoxǁsize": [\n'
        '    "-return 1\\n+return 2"\n'
        "  ]\n"
        "}\n"
    )
    assert load_baseline(path) == Counter({ADD_TO_SUB: 2, ONE_TO_TWO: 1})


@pytest.mark.parametrize(
    "known, expected",
    [
        ([], ["f_1", "f_2", "size_1"]),
        ([ADD_TO_SUB], ["f_2", "size_1"]),  # the same change twice, and only one of them is known
        ([ADD_TO_SUB, ADD_TO_SUB], ["size_1"]),
        ([ADD_TO_SUB, ADD_TO_SUB, ADD_TO_SUB, ONE_TO_TWO], []),
    ],
)
def test_find_new_survivors(known, expected):
    survivors = {"f_1": ADD_TO_SUB, "f_2": ADD_TO_SUB, "size_1": ONE_TO_TWO}
    known_survivors = Counter(known)

    assert find_new_survivors(survivors, known_survivors) == expected
    assert known_survivors == Counter(known)


def test_changes_of_mutants_in_several_files(tmp_path, monkeypatch):
    read_only_change(monkeypatch, tmp_path, "    return a + b", "    return a - b")
    (tmp_path / "mutants" / "box.py").write_text(
        "def x_g__mutmut_orig():\n    return 1\n\n\ndef x_g__mutmut_1():\n    return 2\n"
    )

    changes = read_function_changes([("calc.py", "calc.x_f__mutmut_7"), ("box.py", "box.x_g__mutmut_1")])

    assert changes == {
        "calc.x_f__mutmut_7": ADD_TO_SUB,
        "box.x_g__mutmut_1": FunctionChange("box.x_g", "-return 1\n+return 2"),
    }


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pyproject.toml").write_text('[tool.mutmut]\nsource_paths = ["calc.py"]\n')
    (tmp_path / "calc.py").write_text("def f():\n    return 1\n")
    (tmp_path / "folder").mkdir()
    return tmp_path


def assert_stops_before_the_run(project: Path, args: list[str], message: str) -> None:
    result = CliRunner().invoke(cli, ["run", *args])

    # 1 is "mutmut failed" for --exit-code. The usage errors of click exit with 2, which is "a mutant survived"
    assert result.exit_code == 1
    assert result.output == f"Error: {message}\n"
    assert not (project / "mutants").exists()


@pytest.mark.parametrize("args", [["--update-baseline"], ["--baseline", "known.json", "--update-baseline", "calc.*"]])
def test_update_baseline_needs_a_file_and_all_mutants(project, args):
    assert_stops_before_the_run(project, args, "--update-baseline needs a --baseline file and a run of all mutants")


def test_missing_baseline(project):
    message = "known.json does not exist, create it with --update-baseline"

    assert_stops_before_the_run(project, ["--baseline", "known.json"], message)


@pytest.mark.parametrize(
    "content, message",
    [
        ("", "does not contain valid JSON"),
        ("<<<<<<< HEAD\n{}\n", "does not contain valid JSON"),
        ("[]", "is not a file written by --update-baseline"),
        ('{"calc.x_f": "-return 1"}', "is not a file written by --update-baseline"),
        ('{"calc.x_f": [1]}', "is not a file written by --update-baseline"),
    ],
)
def test_broken_baseline(project, content, message):
    (project / "known.json").write_text(content)

    assert_stops_before_the_run(project, ["--baseline", "known.json"], f"known.json {message}")


def test_baseline_that_is_not_a_file(project):
    result = CliRunner().invoke(cli, ["run", "--baseline", "folder"])

    assert result.exit_code == 1
    assert "folder can't be read" in result.output  # the reason depends on the operating system
    assert not (project / "mutants").exists()
    update = ["--baseline", "folder", "--update-baseline"]
    assert_stops_before_the_run(project, update, "folder is not a writable file")
