import numpy as np
import pyarrow as pa
import pytest

from codesearch import config, store
from codesearch.tokens import build_fts_text, identifier_words, split_identifiers

DIM = 8


def test_identifier_words_split_and_keep_single_words():
    assert identifier_words("OrderService.GetAccessTokenAsync dbo.Update_Status") == [
        "order", "service", "get", "access", "token", "async", "dbo", "update", "status"]
    assert identifier_words("") == []


def test_splits_pascal_camel_and_snake():
    assert split_identifiers("GetActiveJobsAsync") == "get active jobs async"
    assert split_identifiers("userId") == "user id"
    assert split_identifiers("max_retry_count") == "max retry count"


def test_acronyms_and_digits():
    assert split_identifiers("HTTPServer") == "http server"
    assert split_identifiers("Utf8Encoder") == "utf 8 encoder"


def test_single_words_add_nothing_and_duplicates_dropped():
    assert split_identifiers("retry Retry") == ""
    assert split_identifiers("GetJobs GetJobs") == "get jobs"


def test_fts_text_has_original_and_split_forms_but_no_header():
    t = build_fts_text("AzureRepository.GetActiveJobsAsync", "Repo/AzureRepository.cs", "return jobs;")
    assert "AzureRepository.GetActiveJobsAsync" in t
    assert "active" in t and "azure" in t
    assert "repo:" not in t and "language:" not in t


def test_old_table_without_fts_text_is_migrated_in_place(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "LANCEDB_DIR", tmp_path / "lancedb")
    store.write_global_meta("m", DIM)

    old_schema = pa.schema([f for f in store._schema(DIM) if f.name != "fts_text"])
    vec = np.ones(DIM, dtype="float32").tolist()
    store._db().create_table(config.TABLE_NAME, data=[{
        "id": "A:x.cs:1", "repo": "A", "path": "x.cs", "language": "csharp",
        "symbol": "Jobs.GetActiveJobs", "kind": "method", "start_line": 1, "end_line": 2,
        "code": "return active;", "embed_text": "header\nreturn active;",
        "file_hash": "h", "commit_sha": "c", "vector": vec,
    }], schema=old_schema)

    table = store.open_table("m", DIM)

    assert "fts_text" in table.schema.names
    assert store.get_file_hashes(table, "A") == {"x.cs": "h"}        # row kept
    hits = store.keyword_search(table, "active", 5)                   # found via split words
    assert [h["symbol"] for h in hits] == ["Jobs.GetActiveJobs"]
