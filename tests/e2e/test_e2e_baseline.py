import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SOURCE = """\
def discount(price):
    total = price
    return total * 2


def untested():
    return 1
"""

TEST = """\
from calc import discount


def test_discount():
    assert discount(10) > 0
"""

BASELINE = {
    "calc.x_discount": ["-return total * 2\n+return total * 3", "-return total * 2\n+return total / 2"],
    "calc.x_untested": ["-return 1\n+return 2"],
}

RUN_STOPPED_BY_CTRL_C = """\
import mutmut.__main__

get_mutant_runner = mutmut.__main__.get_mutant_runner


def get_mutant_runner_stopped_by_ctrl_c(max_children):
    runner = get_mutant_runner(max_children)

    def submit(*args, **kwargs):
        raise KeyboardInterrupt

    runner.submit = submit
    return runner


mutmut.__main__.get_mutant_runner = get_mutant_runner_stopped_by_ctrl_c
mutmut.__main__.cli()
"""


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "pyproject.toml").write_text('[tool.mutmut]\nsource_paths = ["src"]\n')
    (tmp_path / "src" / "calc.py").write_text(SOURCE)
    (tmp_path / "tests" / "test_calc.py").write_text(TEST)
    return tmp_path


def run_mutmut(project: Path, *args: str, python_args: tuple[str, ...] = ("-m", "mutmut")) -> tuple[int, str]:
    """The exit code of a run with the baseline, and what it prints after the line with the mutations per second."""
    result = subprocess.run(
        [sys.executable, *python_args, "run", "--exit-code", "--baseline", "mutmut-baseline.json", *args],
        cwd=project,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        capture_output=True,
        encoding="utf-8",
        timeout=90,
    )
    assert "mutations/second\n" in result.stdout, result.stdout + result.stderr
    return result.returncode, result.stdout.partition("mutations/second\n")[2]


def read_baseline(project: Path) -> dict[str, list[str]]:
    baseline: dict[str, list[str]] = json.loads((project / "mutmut-baseline.json").read_text(encoding="utf-8"))
    return baseline


def write_baseline(project: Path, baseline: dict[str, list[str]]) -> None:
    (project / "mutmut-baseline.json").write_text(json.dumps(baseline), encoding="utf-8")


def set_exit_codes(project: Path, exit_code_by_key: dict[str, int]) -> None:
    """Change the results kept from the last run, which the next run counts again."""
    meta_path = project / "mutants" / "src" / "calc.py.meta"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert exit_code_by_key.keys() <= meta["exit_code_by_key"].keys()
    meta["exit_code_by_key"].update(exit_code_by_key)
    meta_path.write_text(json.dumps(meta), encoding="utf-8")


def test_only_survivors_outside_the_baseline_are_reported(project):
    assert run_mutmut(project, "--update-baseline") == (0, "Saved 3 survivor(s) to mutmut-baseline.json\n")
    assert read_baseline(project) == BASELINE

    assert run_mutmut(project) == (0, "0 new survivor(s)\n")

    # The new line comes first, so its mutants take the numbers of the known survivors
    source = SOURCE.replace("    total = price\n", "    price = price + 5\n    total = price\n")
    (project / "src" / "calc.py").write_text(source)
    assert run_mutmut(project) == (
        2,
        "2 new survivor(s)\n    calc.x_discount__mutmut_2: survived\n    calc.x_discount__mutmut_3: survived\n",
    )

    assert run_mutmut(project, "--update-baseline") == (0, "Saved 5 survivor(s) to mutmut-baseline.json\n")
    assert run_mutmut(project) == (0, "0 new survivor(s)\n")


def test_new_survivors_are_in_the_order_of_the_source(project):
    """mutmut tests the mutants with the fastest tests first, so the mutant without tests comes first there."""
    write_baseline(project, {})

    assert run_mutmut(project) == (
        2,
        "3 new survivor(s)\n"
        "    calc.x_discount__mutmut_2: survived\n"
        "    calc.x_discount__mutmut_3: survived\n"
        "    calc.x_untested__mutmut_1: no tests\n",
    )


def test_named_mutant_is_compared_like_in_a_run_of_all_mutants(project):
    """The two mutants change equal lines and only one of them is known, so naming one must not make it known."""
    source = "def f(a, low=False):  # pragma: no mutate\n    if low:\n        return a + 0\n    return a + 0\n"
    (project / "src" / "calc.py").write_text(source)
    test = "from calc import f\n\n\ndef test_f():\n    assert f(5) > 0\n    assert f(5, low=True) > 0\n"
    (project / "tests" / "test_calc.py").write_text(test)
    write_baseline(project, {"calc.x_f": ["-return a + 0\n+return a - 0", "-return a + 0\n+return a + 1"]})
    new_survivors = "2 new survivor(s)\n    calc.x_f__mutmut_3: survived\n    calc.x_f__mutmut_4: survived\n"

    assert run_mutmut(project) == (2, new_survivors)

    code, output = run_mutmut(project, "calc.x_f__mutmut_1")
    assert code == 0
    assert output.endswith("\n0 new survivor(s)\n")
    code, output = run_mutmut(project, "calc.x_f__mutmut_3")
    assert code == 2
    assert output.endswith("\n1 new survivor(s)\n    calc.x_f__mutmut_3: survived\n")


def test_timeout_counts_in_the_exit_code_with_a_baseline(project):
    run_mutmut(project, "--update-baseline")
    set_exit_codes(project, {"calc.x_discount__mutmut_1": 36})

    assert run_mutmut(project) == (4, "0 new survivor(s)\n")


def test_only_survivors_are_saved(project):
    run_mutmut(project, "--update-baseline")
    timeout, suspicious, segfault = 36, 35, -11
    set_exit_codes(
        project,
        {
            "calc.x_discount__mutmut_1": timeout,
            "calc.x_discount__mutmut_2": suspicious,
            "calc.x_discount__mutmut_3": segfault,
        },
    )

    assert run_mutmut(project, "--update-baseline") == (
        4 | 8 | 16,
        "Saved 1 survivor(s) to mutmut-baseline.json\n",
    )
    assert read_baseline(project) == {"calc.x_untested": BASELINE["calc.x_untested"]}


@pytest.mark.parametrize("old", ['{"calc.x_gone": ["-return 1\\n+return 2"]}', "<<<<<<< HEAD\n"])
def test_update_replaces_the_old_file(project, old):
    (project / "mutmut-baseline.json").write_text(old)

    run_mutmut(project, "--update-baseline")

    assert read_baseline(project) == BASELINE


def test_update_creates_the_folder_of_the_baseline(project):
    code, _ = run_mutmut(project, "--update-baseline", "--baseline", "quality/mutmut/known.json")

    assert code == 0
    assert json.loads((project / "quality" / "mutmut" / "known.json").read_text(encoding="utf-8")) == BASELINE


def test_stopped_run_does_not_update_the_baseline(project):
    write_baseline(project, {})

    code, output = run_mutmut(project, "--update-baseline", python_args=("-c", RUN_STOPPED_BY_CTRL_C))

    # 2 is for the mutant without tests, which gets its result before the first test runs
    assert code == 1 | 2
    assert output == "mutmut-baseline.json was not updated, because the run was stopped\n"
    assert read_baseline(project) == {}
