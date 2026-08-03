"""End-to-end tests for the plugin, run as pytest sessions inside pytest.

Each test writes a small test suite to a temporary directory, runs pytest against
it in a subprocess, and inspects the snapshots and HTML report that come out.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

APP_SOURCE = """
from textual.app import App, ComposeResult
from textual.widgets import Label


class MyApp(App):
    def compose(self) -> ComposeResult:
        yield Label("{label}")


app = MyApp()
"""

ASYNC_TEST_SOURCE = """
import pytest
from app import MyApp


@pytest.mark.asyncio
async def test_multiple_snapshots(app_snapshot):
    '''A test that snapshots an app several times.'''
    results = []
    app = MyApp()
    async with app.run_test() as pilot:
        results.append(await app_snapshot(app, "before"))
        await pilot.press("tab")
        results.append(await app_snapshot(app, "after"))
    assert all(results)
"""

INI_SOURCE = """
[pytest]
asyncio_mode = auto
"""


def write_suite(pytester: pytest.Pytester, label: str = "hello", tests: str = ASYNC_TEST_SOURCE) -> None:
    pytester.makepyfile(app=APP_SOURCE.format(label=label))
    pytester.makefile(".ini", pytest=INI_SOURCE)
    pytester.makepyfile(test_snapshots=tests)


def snapshot_files(pytester: pytest.Pytester) -> list[str]:
    return sorted(p.name for p in pytester.path.glob("__snapshots__/**/*") if p.is_file())


def report_path(pytester: pytest.Pytester) -> Path:
    return pytester.path / "snapshot_report.html"


def report_entries(pytester: pytest.Pytester) -> int:
    """The number of mismatched snapshots shown in the report."""
    report = report_path(pytester).read_text()
    return len(re.findall(r'data-bs-target="#environmentModal', report))


# --- app_snapshot: several snapshots per test ------------------------------------


def test_app_snapshot_writes_one_svg_per_named_snapshot(pytester: pytest.Pytester) -> None:
    write_suite(pytester)

    result = pytester.runpytest_subprocess("--snapshot-update")

    result.assert_outcomes(passed=1)
    assert snapshot_files(pytester) == [
        "test_multiple_snapshots[after].svg",
        "test_multiple_snapshots[before].svg",
    ]


def test_app_snapshot_passes_against_stored_snapshots(pytester: pytest.Pytester) -> None:
    write_suite(pytester)
    pytester.runpytest_subprocess("--snapshot-update")

    result = pytester.runpytest_subprocess()

    result.assert_outcomes(passed=1)
    assert not report_path(pytester).exists()


def test_app_snapshot_detects_changes(pytester: pytest.Pytester) -> None:
    write_suite(pytester, label="hello")
    pytester.runpytest_subprocess("--snapshot-update")
    write_suite(pytester, label="goodbye")

    result = pytester.runpytest_subprocess()

    result.assert_outcomes(failed=1)
    assert report_entries(pytester) == 2


def test_report_has_an_entry_per_failed_snapshot(pytester: pytest.Pytester) -> None:
    """Each snapshot of a test gets its own entry, named after the snapshot."""
    write_suite(pytester, label="hello")
    pytester.runpytest_subprocess("--snapshot-update")
    write_suite(pytester, label="goodbye")

    pytester.runpytest_subprocess()

    report = report_path(pytester).read_text()
    assert "test_multiple_snapshots : before" in report
    assert "test_multiple_snapshots : after" in report


def test_snapshot_name_is_optional_for_a_single_snapshot(pytester: pytest.Pytester) -> None:
    write_suite(
        pytester,
        tests="""
import pytest
from app import MyApp


@pytest.mark.asyncio
async def test_unnamed(app_snapshot):
    app = MyApp()
    async with app.run_test():
        assert await app_snapshot(app)
""",
    )

    result = pytester.runpytest_subprocess("--snapshot-update")

    result.assert_outcomes(passed=1)
    assert snapshot_files(pytester) == ["test_unnamed.svg"]


# --- snap_compare: upstream behavior still works ---------------------------------


def test_snap_compare_from_path(pytester: pytest.Pytester) -> None:
    write_suite(
        pytester,
        tests="""
def test_from_path(snap_compare):
    assert snap_compare("app.py")
""",
    )

    result = pytester.runpytest_subprocess("--snapshot-update")

    result.assert_outcomes(passed=1)
    assert snapshot_files(pytester) == ["test_from_path.svg"]


def test_snap_compare_from_app_instance(pytester: pytest.Pytester) -> None:
    write_suite(
        pytester,
        tests="""
from app import MyApp


def test_from_instance(snap_compare):
    assert snap_compare(MyApp())
""",
    )

    result = pytester.runpytest_subprocess("--snapshot-update")

    result.assert_outcomes(passed=1)
    assert snapshot_files(pytester) == ["test_from_instance.svg"]


def test_snap_compare_and_app_snapshot_report_together(pytester: pytest.Pytester) -> None:
    """Both fixtures feed the same report, and neither overwrites the other."""
    write_suite(
        pytester,
        label="hello",
        tests=ASYNC_TEST_SOURCE
        + """

def test_from_path(snap_compare):
    assert snap_compare("app.py")
""",
    )
    pytester.runpytest_subprocess("--snapshot-update")
    write_suite(
        pytester,
        label="goodbye",
        tests=ASYNC_TEST_SOURCE
        + """

def test_from_path(snap_compare):
    assert snap_compare("app.py")
""",
    )

    result = pytester.runpytest_subprocess()

    result.assert_outcomes(failed=2)
    assert report_entries(pytester) == 3


# --- normalization ---------------------------------------------------------------


def test_stored_snapshots_have_no_terminal_ids(pytester: pytest.Pytester) -> None:
    """Rich's random per-export id must not reach disk, or every run would differ."""
    write_suite(pytester)
    pytester.runpytest_subprocess("--snapshot-update")

    for path in pytester.path.glob("__snapshots__/**/*.svg"):
        assert not re.search(r"\bterminal-\d+-", path.read_text())


def test_report_svgs_are_individualized(pytester: pytest.Pytester) -> None:
    """The report holds many SVGs in one document, so their CSS must not collide."""
    write_suite(pytester, label="hello")
    pytester.runpytest_subprocess("--snapshot-update")
    write_suite(pytester, label="goodbye")
    pytester.runpytest_subprocess()

    report = report_path(pytester).read_text()
    ids = set(re.findall(r"\bterminal-(\d+)-", report))
    assert len(ids) == 4  # expected + actual, for each of the two snapshots


# --- report file names -----------------------------------------------------------


class FakeNode:
    """Enough of a pytest item for `node_to_report_path`."""

    def __init__(self, name: str) -> None:
        self.name = name

    def reportinfo(self) -> tuple[Path, int, str]:
        return Path("tests") / "functional_tests" / "test_app.py", 10, self.name


ILLEGAL_ON_WINDOWS = set('<>:"/\\|?*')


def test_report_paths_are_legal_file_names(tmp_path: Path, monkeypatch) -> None:
    """Test ids reach the file system, and may hold anything a parameter can."""
    from pytest_textual_snapshot import node_to_report_path

    monkeypatch.setenv("TEXTUAL_SNAPSHOT_TEMPDIR", str(tmp_path))
    node = FakeNode("test_query_errors[sqlite-select 0::struct(id int); select 1]")

    path = node_to_report_path(node, "Error visible")

    assert not set(path.name) & ILLEGAL_ON_WINDOWS
    path.write_bytes(b"")  # the name is usable on this platform


def test_report_paths_are_unique_per_snapshot(tmp_path: Path, monkeypatch) -> None:
    from pytest_textual_snapshot import node_to_report_path

    monkeypatch.setenv("TEXTUAL_SNAPSHOT_TEMPDIR", str(tmp_path))
    node = FakeNode("test_query_errors[sqlite-select 0]")
    other = FakeNode("test_query_errors[sqlite-select 0::struct(id int)]")

    paths = {
        node_to_report_path(node, "Error visible"),
        node_to_report_path(node, "After dismissing error"),
        node_to_report_path(other, "Error visible"),
        # Long ids get truncated, so they must not collide either.
        node_to_report_path(FakeNode(f"test_x[{'a' * 300}1]"), ""),
        node_to_report_path(FakeNode(f"test_x[{'a' * 300}2]"), ""),
    }

    assert len(paths) == 5


# --- pytest-xdist ----------------------------------------------------------------


def test_works_under_xdist(pytester: pytest.Pytester) -> None:
    write_suite(
        pytester,
        label="hello",
        tests=ASYNC_TEST_SOURCE
        + """

def test_from_path(snap_compare):
    assert snap_compare("app.py")
""",
    )
    pytester.runpytest_subprocess("--snapshot-update", "-n", "2")
    assert len(snapshot_files(pytester)) == 3

    passing = pytester.runpytest_subprocess("-n", "2")
    passing.assert_outcomes(passed=2)

    write_suite(
        pytester,
        label="goodbye",
        tests=ASYNC_TEST_SOURCE
        + """

def test_from_path(snap_compare):
    assert snap_compare("app.py")
""",
    )
    failing = pytester.runpytest_subprocess("-n", "2")

    failing.assert_outcomes(failed=2)
    assert report_entries(pytester) == 3
    report = report_path(pytester).read_text()
    assert "test_multiple_snapshots : before" in report
    assert "test_multiple_snapshots : after" in report
    assert "test_from_path" in report
