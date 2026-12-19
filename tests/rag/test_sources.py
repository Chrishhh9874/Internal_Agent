import hashlib
import io

import pytest

from src.rag.sources import LocalFolderSource, S3Source, SourceObject, source_from_env


def test_local_folder_lists_files_with_md5_etags_and_skips_manifest(tmp_path):
    (tmp_path / "support").mkdir()
    (tmp_path / "support" / "a.txt").write_bytes(b"hello")
    (tmp_path / "manifest.json").write_text("{}")
    assert LocalFolderSource(tmp_path).list_objects() == [
        SourceObject("support/a.txt", hashlib.md5(b"hello").hexdigest())
    ]


def test_local_folder_reads_bytes_and_raises_for_missing(tmp_path):
    (tmp_path / "a.txt").write_bytes(b"hello")
    source = LocalFolderSource(tmp_path)
    assert source.read("a.txt") == b"hello"
    with pytest.raises(FileNotFoundError):
        source.read("missing.txt")


class StubS3:
    def __init__(self, pages, objects=None):
        self.pages, self.objects, self.list_args = pages, objects or {}, None

    def get_paginator(self, name):
        assert name == "list_objects_v2"
        stub = self

        class Paginator:
            def paginate(self, **kwargs):
                stub.list_args = kwargs
                return iter(stub.pages)

        return Paginator()

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise self.exceptions.NoSuchKey({}, "GetObject")
        return {"Body": io.BytesIO(self.objects[Key])}

    class exceptions:
        class NoSuchKey(Exception):
            pass


def test_s3_source_paginates_strips_quotes_and_skips_manifest_and_folders():
    pages = [
        {"Contents": [{"Key": "all/a.pdf", "ETag": '"e1"'}, {"Key": "all/", "ETag": '"x"'}]},
        {"Contents": [{"Key": "manifest.json", "ETag": '"m"'}, {"Key": "hr/b.docx", "ETag": '"e2"'}]},
    ]
    client = StubS3(pages)
    objects = S3Source("bucket", client=client).list_objects()
    assert objects == [SourceObject("all/a.pdf", "e1"), SourceObject("hr/b.docx", "e2")]
    assert client.list_args == {"Bucket": "bucket", "Prefix": ""}


def test_s3_source_reads_and_maps_missing_to_file_not_found():
    source = S3Source("bucket", client=StubS3([], {"all/a.pdf": b"%PDF"}))
    assert source.read("all/a.pdf") == b"%PDF"
    with pytest.raises(FileNotFoundError):
        source.read("manifest.json")


def test_source_from_env_picks_s3_or_local(tmp_path):
    assert isinstance(source_from_env(str(tmp_path)), LocalFolderSource)
    s3 = source_from_env("s3://internal-agent-raw-docs-5341", client=StubS3([]))
    assert isinstance(s3, S3Source) and s3.bucket == "internal-agent-raw-docs-5341" and s3.prefix == ""
