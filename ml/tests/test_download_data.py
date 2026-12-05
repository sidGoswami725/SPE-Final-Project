import zipfile

import pytest

import download_data


def make_zip(path, members):
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in members:
            zf.writestr(name, data)
    return path


def test_contents_digest_ignores_member_order_and_counts_json(tmp_path):
    members = [("1.json", "{}"), ("2.json", '{"a": 1}'), ("README.txt", "readme")]
    a = make_zip(tmp_path / "a.zip", members)
    b = make_zip(tmp_path / "b.zip", list(reversed(members)))
    digest_a, n_json, others = download_data.contents_digest(a)
    assert download_data.contents_digest(b)[0] == digest_a
    assert n_json == 2 and others == ["README.txt"]


def test_contents_digest_changes_when_a_file_changes(tmp_path):
    a = make_zip(tmp_path / "a.zip", [("1.json", "{}")])
    b = make_zip(tmp_path / "b.zip", [("1.json", "{ }")])
    assert download_data.contents_digest(a)[0] != download_data.contents_digest(b)[0]


@pytest.mark.parametrize("name", ["../evil.json", "/abs/evil.json", "dir/../../evil.json"])
def test_unsafe_member_paths_are_rejected(tmp_path, name):
    archive = make_zip(tmp_path / "bad.zip", [(name, "{}")])
    with pytest.raises(RuntimeError, match="unsafe path"):
        download_data.archive_members(archive)


def test_extract_replaces_previous_extraction(tmp_path):
    archive = make_zip(tmp_path / "a.zip", [("1.json", "{}")])
    dest = tmp_path / "out"
    dest.mkdir()
    (dest / "stale.json").write_text("old")
    download_data.extract(archive, dest)
    assert sorted(p.name for p in dest.iterdir()) == ["1.json"]
