"""Antigravity ``conversation_summaries.db`` reader, built on the real table schema."""

import sqlite3
from pathlib import Path

import pytest

from twicc.providers.antigravity import summaries
from twicc.providers.antigravity.summaries import SummariesReader, uri_to_path

SCHEMA = (Path(__file__).parent / "fixtures" / "antigravity" / "conversation_summaries.schema.sql").read_text(
    encoding="utf8"
)


def make_db(path: Path, rows: dict[str, dict]) -> None:
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute(SCHEMA)
    for conversation_id, values in rows.items():
        connection.execute(
            "INSERT INTO conversation_summaries (conversation_id, title, step_count, last_modified_time,"
            " workspace_uris, status, parent_conversation_id, nesting_depth, last_user_input_time)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                conversation_id,
                values.get("title", ""),
                values.get("step_count", 2),
                "2026-12-18T06:09:03Z",
                values.get("workspace_uris", "[]"),
                values.get("status", "CASCADE_RUN_STATUS_IDLE"),
                values.get("parent", ""),
                values.get("depth", 0),
                "2026-12-18T06:09:03Z",
            ),
        )
    connection.commit()
    connection.close()


class TestUriToPath:
    @pytest.mark.parametrize(
        ("uri", "expected"),
        [
            ("file:///tmp/agy-cwd-test", "/tmp/agy-cwd-test"),
            ("file:///home/user/my%20project", "/home/user/my project"),
            ("file:///home/user/p/", "/home/user/p"),
            ("file:///", "/"),
            ("file://localhost/home/u", "/home/u"),
            ("file:///C:/Users/u/proj", "C:/Users/u/proj"),
            ("file:///C:/", "C:/"),
            ("file:///C:", "C:/"),
            ("file://LOCALHOST/home/u/p", "/home/u/p"),
            ("file://server/share/x", None),
            ("https://example.com/x", None),
            ("not a uri", None),
            ("file://", None),
        ],
    )
    def test_conversion(self, uri, expected):
        assert uri_to_path(uri) == expected


class TestReader:
    def test_row_with_a_workspace(self, tmp_path):
        db = tmp_path / "conversation_summaries.db"
        make_db(db, {"c1": {"title": "T", "workspace_uris": '["file:///tmp/agy-cwd-test"]', "step_count": 4}})
        with SummariesReader(db) as reader:
            assert reader.available
            summary = reader.get("c1")
        assert summary.cwd == "/tmp/agy-cwd-test"
        assert summary.workspace_uris == ("file:///tmp/agy-cwd-test",)
        assert (summary.title, summary.step_count, summary.status) == ("T", 4, "CASCADE_RUN_STATUS_IDLE")
        assert summary.parent_conversation_id is None and summary.nesting_depth == 0

    def test_first_workspace_wins(self, tmp_path):
        db = tmp_path / "s.db"
        make_db(db, {"c1": {"workspace_uris": '["file:///a", "file:///b"]'}})
        with SummariesReader(db) as reader:
            assert reader.get("c1").cwd == "/a"
            assert reader.get("c1").workspace_uris == ("file:///a", "file:///b")

    @pytest.mark.parametrize("raw", ["[]", "", "not json", '{"a": 1}', '[5, null]', '["https://x"]'])
    def test_no_usable_workspace_means_no_cwd(self, tmp_path, raw):
        db = tmp_path / "s.db"
        make_db(db, {"c1": {"workspace_uris": raw}})
        with SummariesReader(db) as reader:
            assert reader.get("c1").cwd is None

    def test_missing_row_is_none(self, tmp_path):
        db = tmp_path / "s.db"
        make_db(db, {"c1": {}})
        with SummariesReader(db) as reader:
            assert reader.get("nope") is None

    def test_subagent_fields(self, tmp_path):
        db = tmp_path / "s.db"
        make_db(db, {"child": {"parent": "root", "depth": 1}})
        with SummariesReader(db) as reader:
            child = reader.get("child")
        assert (child.parent_conversation_id, child.nesting_depth) == ("root", 1)

    def test_missing_database_is_unavailable_and_not_created(self, tmp_path):
        db = tmp_path / "absent.db"
        with SummariesReader(db) as reader:
            assert not reader.available
            assert reader.get("c1") is None
            assert reader.get_many(["a", "b"]) == {}
        assert not db.exists()

    def test_unknown_schema_is_unknown_not_a_crash(self, tmp_path):
        db = tmp_path / "other.db"
        connection = sqlite3.connect(db)
        connection.execute("CREATE TABLE something_else (x)")
        connection.commit()
        connection.close()
        with SummariesReader(db) as reader:
            assert reader.available
            assert reader.get("c1") is None

    def test_get_many_is_chunked_and_deduplicated(self, tmp_path, monkeypatch):
        monkeypatch.setattr(summaries, "_CHUNK", 2)
        db = tmp_path / "s.db"
        make_db(db, {f"c{i}": {"workspace_uris": f'["file:///w{i}"]'} for i in range(5)})
        with SummariesReader(db) as reader:
            found = reader.get_many(["c4", "c0", "c0", "missing", "c2", "c3", "c1"])
        assert sorted(found) == ["c0", "c1", "c2", "c3", "c4"]
        assert found["c3"].cwd == "/w3"

    def test_reads_rows_committed_by_a_live_writer(self, tmp_path):
        """WAL: another connection still open (as a running ``agy`` is) must not hide or block its rows."""
        db = tmp_path / "s.db"
        make_db(db, {})
        writer = sqlite3.connect(db)
        writer.execute("PRAGMA journal_mode = WAL")
        writer.execute(
            "INSERT INTO conversation_summaries (conversation_id, last_modified_time, workspace_uris,"
            " last_user_input_time) VALUES ('live', 'x', '[\"file:///live\"]', 'x')"
        )
        writer.commit()
        try:
            with SummariesReader(db) as reader:
                assert reader.get("live").cwd == "/live"
        finally:
            writer.close()

    def test_the_connection_cannot_write(self, tmp_path):
        db = tmp_path / "s.db"
        make_db(db, {"c1": {}})
        with SummariesReader(db) as reader:
            with pytest.raises(sqlite3.Error):
                reader._connection.execute("DELETE FROM conversation_summaries")

    def test_a_relative_path_works_and_never_crashes(self, tmp_path, monkeypatch):
        make_db(tmp_path / "s.db", {"c1": {"workspace_uris": '["file:///w"]'}})
        monkeypatch.chdir(tmp_path)
        with SummariesReader(Path("s.db")) as reader:
            assert reader.get("c1").cwd == "/w"

    def test_close_is_idempotent(self, tmp_path):
        db = tmp_path / "s.db"
        make_db(db, {})
        reader = SummariesReader(db)
        reader.close()
        reader.close()
        assert not reader.available
