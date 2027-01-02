"""The file of known survivors for ``mutmut run --baseline``.

An edit of a function can renumber its mutants. So the file does not store the name of a survivor, but its
function and the lines that the mutant changes there.
"""

import json
import os
from collections import Counter
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

import click

from mutmut.mutation.diff_apply import get_diffs_for_mutants
from mutmut.utils.format_utils import mangled_name_from_mutant_name


class FunctionChange(NamedTuple):
    """What a mutant changes, which stays the same when an edit elsewhere in the function renumbers the mutants."""

    function: str
    #: The removed and added lines of the diff, without their indentation
    changed_lines: str


def load_baseline(path: Path) -> Counter[FunctionChange]:
    try:
        changes_by_function = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise click.ClickException(f"{path} does not exist, create it with --update-baseline") from e
    except OSError as e:
        raise click.ClickException(f"{path} can't be read: {e.strerror}") from e
    except ValueError as e:
        raise click.ClickException(f"{path} does not contain valid JSON") from e

    if not isinstance(changes_by_function, dict) or not all(
        isinstance(changes, list) and all(isinstance(change, str) for change in changes)
        for changes in changes_by_function.values()
    ):
        raise click.ClickException(f"{path} is not a file written by --update-baseline")
    return Counter(
        FunctionChange(function, change) for function, changes in changes_by_function.items() for change in changes
    )


def prepare_baseline_update(path: Path) -> None:
    """Find out before the run whether the file can be written after it."""
    if path.exists() and not (path.is_file() and os.access(path, os.W_OK)):
        raise click.ClickException(f"{path} is not a writable file")
    path.parent.mkdir(parents=True, exist_ok=True)


def save_baseline(path: Path, survivors: Iterable[FunctionChange]) -> None:
    changes_by_function = defaultdict(list)
    for function, changed_lines in sorted(survivors):
        changes_by_function[function].append(changed_lines)
    path.write_text(json.dumps(changes_by_function, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def read_function_changes(mutants: Iterable[tuple[Path | str, str]]) -> dict[str, FunctionChange]:
    """The change of each mutant, given as the path of its source file and its name."""
    mutant_names_by_path = defaultdict(list)
    for path, mutant_name in mutants:
        mutant_names_by_path[path].append(mutant_name)

    change_by_mutant = {}
    for path, mutant_names in mutant_names_by_path.items():
        for mutant_name, diff in get_diffs_for_mutants(mutant_names, path).items():
            if isinstance(diff, Exception):
                raise diff
            # the first two lines name the file
            changed_lines = [line for line in diff.split("\n")[2:] if line.startswith(("-", "+"))]
            change_by_mutant[mutant_name] = FunctionChange(
                function=mangled_name_from_mutant_name(mutant_name),
                changed_lines="\n".join(line[0] + line[1:].strip() for line in changed_lines),
            )
    return change_by_mutant


def find_new_survivors(survivors: dict[str, FunctionChange], known: Counter[FunctionChange]) -> list[str]:
    """The names of the survivors that are not known.

    Mutants of equal lines in one function have the same change, so a known one only stands for one survivor."""
    remaining = known.copy()
    new = []
    for mutant_name, change in survivors.items():
        if remaining[change] > 0:
            remaining[change] -= 1
        else:
            new.append(mutant_name)
    return new
