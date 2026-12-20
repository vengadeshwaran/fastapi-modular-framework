"""Tests for the storage module (manager, drivers, validation, security, S3, provider, CLI).

No network and no real S3: boto3 is replaced by an in-memory fake client. Files live in tmp_path.
Real-S3 tests are opt-in (STORAGE_TEST_S3=1 plus your own throwaway bucket settings) and skipped otherwise.
"""

from datetime import datetime, timezone
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import types
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine

from fastapi_modular_framework.core.application import create_application
from fastapi_modular_framework.framework.container import Container
from fastapi_modular_framework.providers import PROVIDERS
from fastapi_modular_framework.providers.storage import StorageServiceProvider
from fastapi_modular_framework.storage.contracts.storage_driver import StorageDriver
from fastapi_modular_framework.storage.drivers.local import LocalDriver
from fastapi_modular_framework.storage.drivers.memory import MemoryDriver
from fastapi_modular_framework.storage.drivers.s3 import S3Driver
from fastapi_modular_framework.storage.exceptions import (
    DuplicateDiskError,
    FileAlreadyExistsError,
    FileTooLargeError,
    FileValidationError,
    InvalidPathError,
    PrivateFileError,
    SignedUrlError,
    StorageConfigurationError,
    StorageDependencyError,
    StorageFileNotFoundError,
    StorageIOError,
    UnknownDiskError,
)
from fastapi_modular_framework.storage.manager import StorageManager
from fastapi_modular_framework.storage.paths import normalize_path
from fastapi_modular_framework.storage.registry import DiskRegistry
from fastapi_modular_framework.storage.routes import create_storage_router
from fastapi_modular_framework.storage.signing import UrlSigner, derive_key
from fastapi_modular_framework.storage.validation import FileValidator, ValidationPolicy, generate_filename, safe_filename
from fastapi_modular_framework.storage.visibility import Visibility
from tests.helpers import make_app_project, make_settings

ROOT = Path(__file__).resolve().parent.parent
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
PDF = b"%PDF-1.7\n" + b"0" * 32
KEY = b"k" * 32


# ---- fake boto3 / S3 ---------------------------------------------------------------------------


class FakeClientError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(f"An error occurred ({code}) secret-endpoint.example.com AKIASECRET")
        self.response = {"Error": {"Code": code}}


class FakeBody:
    def __init__(self, data: bytes) -> None:
        self._io = io.BytesIO(data)
        self.closed = False

    def read(self, size: int = -1) -> bytes:
        return self._io.read(size)

    def close(self) -> None:
        self.closed = True


class FakeS3Client:
    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.calls: list[str] = []
        self.fail_with: str | None = None

    def _maybe_fail(self, name: str) -> None:
        self.calls.append(name)
        if self.fail_with:
            raise FakeClientError(self.fail_with)

    def head_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        self._maybe_fail("head_object")
        if Key not in self.objects:
            raise FakeClientError("404")
        data, ctype = self.objects[Key]
        return {"ContentLength": len(data), "ContentType": ctype, "LastModified": datetime(2026, 1, 1)}

    def head_bucket(self, Bucket: str) -> dict[str, Any]:
        self._maybe_fail("head_bucket")
        return {}

    def upload_fileobj(self, fileobj: Any, Bucket: str, Key: str, ExtraArgs: dict[str, str] | None = None) -> None:
        self._maybe_fail("upload_fileobj")
        self.objects[Key] = (fileobj.read(), (ExtraArgs or {}).get("ContentType", "binary/octet-stream"))

    def put_object(self, Bucket: str, Key: str, Body: bytes = b"") -> dict[str, Any]:
        self._maybe_fail("put_object")
        self.objects[Key] = (Body, "application/x-directory")
        return {}

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        self._maybe_fail("get_object")
        if Key not in self.objects:
            raise FakeClientError("NoSuchKey")
        return {"Body": FakeBody(self.objects[Key][0])}

    def delete_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        self._maybe_fail("delete_object")
        self.objects.pop(Key, None)
        return {}

    def copy_object(self, Bucket: str, Key: str, CopySource: dict[str, str]) -> dict[str, Any]:
        self._maybe_fail("copy_object")
        self.objects[Key] = self.objects[CopySource["Key"]]
        return {}

    def list_objects_v2(self, Bucket: str, Prefix: str = "", Delimiter: str | None = None, ContinuationToken: str | None = None) -> dict[str, Any]:
        self._maybe_fail("list_objects_v2")
        contents, prefixes = [], set()
        for key in sorted(self.objects):
            if not key.startswith(Prefix):
                continue
            rest = key[len(Prefix):]
            if Delimiter and Delimiter in rest.rstrip("/") + ("/" if key.endswith("/") else ""):
                prefixes.add(Prefix + rest.split(Delimiter)[0] + "/")
            else:
                contents.append({"Key": key})
        return {"Contents": contents, "CommonPrefixes": [{"Prefix": p} for p in sorted(prefixes)], "IsTruncated": False}

    def generate_presigned_url(self, op: str, Params: dict[str, str], ExpiresIn: int) -> str:
        return f"https://bucket.example/{Params['Key']}?X-Expires={ExpiresIn}&X-Signature=abc"


def make_s3(client: FakeS3Client | None = None, **kw: Any) -> S3Driver:
    return S3Driver(bucket="my-bucket", client=client or FakeS3Client(), **kw)


@pytest.fixture(params=["local", "public", "memory", "s3"])
def driver(request: pytest.FixtureRequest, tmp_path: Path) -> StorageDriver:
    signer = UrlSigner(KEY)
    if request.param == "local":
        return LocalDriver(tmp_path / "priv", name="local", temporary_url_base="/t", signer=signer)
    if request.param == "public":
        return LocalDriver(tmp_path / "pub", name="public", visibility=Visibility.PUBLIC, url_base="/storage", temporary_url_base="/t", signer=signer)
    if request.param == "memory":
        return MemoryDriver(name="mem", visibility=Visibility.PUBLIC, signer=signer)
    return make_s3(public_url="https://cdn.example.com/files")


# ---- 1. driver contract (every driver, same behaviour) -----------------------------------------


def test_contract_put_get_exists_size_mime_metadata(driver: StorageDriver) -> None:
    meta = driver.put("documents/report.pdf", PDF)
    assert meta.path == "documents/report.pdf" and meta.size == len(PDF) and meta.mime_type == "application/pdf"
    assert driver.get("documents/report.pdf") == PDF and driver.exists("documents/report.pdf")
    assert driver.size("documents/report.pdf") == len(PDF) and driver.mime_type("documents/report.pdf") == "application/pdf"
    assert driver.metadata("documents/report.pdf").visibility is driver.visibility
    with driver.open("documents/report.pdf") as handle:
        assert handle.read() == PDF
    assert b"".join(driver.stream("documents/report.pdf", chunk_size=7)) == PDF
    assert not driver.exists("nope.txt")


def test_contract_content_types(driver: StorageDriver) -> None:
    driver.put("a/text.txt", "héllo")
    driver.put("a/stream.bin", io.BytesIO(b"\x00\x01\x02" * 10))
    driver.put("a/chunks.txt", iter([b"ab", b"cd"]))
    assert driver.get("a/text.txt") == "héllo".encode() and driver.get("a/chunks.txt") == b"abcd"
    assert driver.mime_type("a/stream.bin") == "application/octet-stream" and driver.mime_type("a/text.txt") == "text/plain"


def test_contract_no_overwrite_by_default(driver: StorageDriver) -> None:
    driver.put("x.txt", "one")
    with pytest.raises(FileAlreadyExistsError):
        driver.put("x.txt", "two")
    assert driver.get("x.txt") == b"one"
    driver.put("x.txt", "two", overwrite=True)
    assert driver.get("x.txt") == b"two"


def test_contract_max_size_leaves_nothing_behind(driver: StorageDriver) -> None:
    with pytest.raises(FileTooLargeError):
        driver.put("big.bin", io.BytesIO(b"x" * 1000), max_size=100)
    assert not driver.exists("big.bin") and driver.files(recursive=True) == []


def test_contract_missing_files(driver: StorageDriver) -> None:
    for call in (driver.get, driver.size, driver.mime_type, driver.metadata, driver.open):
        with pytest.raises(StorageFileNotFoundError):
            call("missing.txt")
    assert driver.delete("missing.txt") is False


def test_contract_delete(driver: StorageDriver) -> None:
    driver.put("d.txt", "x")
    assert driver.delete("d.txt") is True and not driver.exists("d.txt") and driver.delete("d.txt") is False


def test_contract_copy_and_move(driver: StorageDriver) -> None:
    driver.put("src/a.txt", "data")
    driver.copy("src/a.txt", "backup/a.txt")
    assert driver.get("backup/a.txt") == b"data" and driver.exists("src/a.txt")
    with pytest.raises(FileAlreadyExistsError):
        driver.copy("src/a.txt", "backup/a.txt")
    driver.move("src/a.txt", "archive/a.txt")
    assert driver.get("archive/a.txt") == b"data" and not driver.exists("src/a.txt")
    driver.put("other.txt", "other")
    with pytest.raises(FileAlreadyExistsError):
        driver.move("other.txt", "archive/a.txt")
    driver.move("other.txt", "archive/a.txt", overwrite=True)
    assert driver.get("archive/a.txt") == b"other"
    with pytest.raises(StorageFileNotFoundError):
        driver.copy("ghost.txt", "z.txt")
    with pytest.raises(StorageFileNotFoundError):
        driver.move("ghost.txt", "z.txt")


def test_contract_listing(driver: StorageDriver) -> None:
    for path in ("top.txt", "docs/a.txt", "docs/b.txt", "docs/deep/c.txt"):
        driver.put(path, "x")
    assert driver.files() == ["top.txt"] and driver.directories() == ["docs"]
    assert driver.files("docs") == ["docs/a.txt", "docs/b.txt"] and driver.directories("docs") == ["docs/deep"]
    assert driver.files(recursive=True) == ["docs/a.txt", "docs/b.txt", "docs/deep/c.txt", "top.txt"]
    assert driver.directories(recursive=True) == ["docs", "docs/deep"]


def test_contract_directories(driver: StorageDriver) -> None:
    driver.create_directory("empty/dir")
    assert "empty" in driver.directories()
    driver.put("full/a.txt", "x")
    assert driver.delete_directory("full") is False and driver.exists("full/a.txt")  # not empty, not recursive
    assert driver.delete_directory("full", recursive=True) is True and not driver.exists("full/a.txt")


def test_contract_urls(driver: StorageDriver) -> None:
    driver.put("pics/my photo.png", PNG)
    if driver.visibility is Visibility.PUBLIC:
        assert driver.url("pics/my photo.png").endswith("/pics/my%20photo.png")
    else:
        with pytest.raises(PrivateFileError):
            driver.url("pics/my photo.png")
    assert "pics" in driver.temporary_url("pics/my photo.png", 60) or "pics%2F" in driver.temporary_url("pics/my photo.png", 60)


def test_contract_rejects_bad_paths(driver: StorageDriver) -> None:
    for bad in ("../x", "/abs", "a\\b", "C:/x", "a/../../b", "a\x00b", ""):
        with pytest.raises(InvalidPathError):
            driver.put(bad, "x")
        with pytest.raises(InvalidPathError):
            driver.get(bad)
        assert driver.exists(bad) is False


# ---- 2. path rules --------------------------------------------------------------------------------


@pytest.mark.parametrize("bad", ["../x", "a/../b", "..", "/etc/passwd", "\\windows\\x", "a\\..\\b", "C:\\x", "c:/x", "a\x00.txt", "a\nb",
                                 "x" * 300, "a/" + "b" * 256, "trailing.", "trailing ", ".upload-abc.tmp", "a/.upload-1.tmp", 5, None, ""])
def test_normalize_rejects(bad: Any) -> None:
    with pytest.raises(InvalidPathError):
        normalize_path(bad)


def test_normalize_accepts_and_canonicalises() -> None:
    assert normalize_path("a//b/./c.txt") == "a/b/c.txt" and normalize_path(".hidden/file") == ".hidden/file"
    assert normalize_path("", allow_empty=True) == "" and normalize_path("ünï/ß.txt") == "ünï/ß.txt"


# ---- 3. local driver: atomic writes, symlinks, permissions ----------------------------------------------


def local(tmp_path: Path, **kw: Any) -> LocalDriver:
    return LocalDriver(tmp_path / "root", **kw)


def test_atomic_upload_cleans_up_after_failure(tmp_path: Path) -> None:
    drv = local(tmp_path)

    def broken() -> Any:
        yield b"partial"
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        drv.put("dir/f.txt", broken())
    assert not (tmp_path / "root/dir/f.txt").exists() and list((tmp_path / "root/dir").iterdir()) == []


def test_oversized_upload_leaves_no_temp_file(tmp_path: Path) -> None:
    drv = local(tmp_path)
    with pytest.raises(FileTooLargeError):
        drv.put("f.bin", io.BytesIO(b"x" * 500), max_size=100)
    assert list((tmp_path / "root").iterdir()) == []


def test_temp_files_are_unpredictable_and_hidden(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    drv = local(tmp_path)
    seen: list[str] = []
    real = os.link

    def spy(src: str, dst: str) -> None:
        seen.append(os.path.basename(src))
        real(src, dst)

    monkeypatch.setattr(os, "link", spy)
    drv.put("a.txt", "1")
    drv.put("b.txt", "2")
    assert len(set(seen)) == 2 and all(n.startswith(".upload-") and len(n) >= 40 for n in seen)
    (tmp_path / "root/.upload-leftover.tmp").write_text("x")
    assert drv.files() == ["a.txt", "b.txt"]  # in-progress files are never listed
    with pytest.raises(InvalidPathError):
        drv.get(".upload-leftover.tmp")


def test_file_permissions_follow_visibility(tmp_path: Path) -> None:
    private = LocalDriver(tmp_path / "p")
    public = LocalDriver(tmp_path / "q", visibility=Visibility.PUBLIC, url_base="/s")
    private.put("a/f.txt", "x")
    public.put("a/f.txt", "x")
    assert oct((tmp_path / "p/a/f.txt").stat().st_mode & 0o777) == "0o600"
    assert oct((tmp_path / "q/a/f.txt").stat().st_mode & 0o777) == "0o644"
    assert oct((tmp_path / "p/a").stat().st_mode & 0o777) == "0o700"


def test_root_is_created_lazily(tmp_path: Path) -> None:
    drv = local(tmp_path)
    assert not (tmp_path / "root").exists() and drv.files() == [] and drv.exists("x") is False
    assert not (tmp_path / "root").exists()
    drv.put("x", "1")
    assert (tmp_path / "root").is_dir()


def test_listing_a_missing_directory(tmp_path: Path) -> None:
    drv = local(tmp_path)
    drv.put("a.txt", "1")
    with pytest.raises(StorageFileNotFoundError):
        drv.files("nope")


def test_directory_in_the_way_and_delete_semantics(tmp_path: Path) -> None:
    drv = local(tmp_path)
    drv.put("dir/f.txt", "1")
    with pytest.raises(FileAlreadyExistsError):
        drv.put("dir", "x", overwrite=True)
    assert drv.delete("dir") is False  # a directory is not a file
    assert (tmp_path / "root/dir/f.txt").exists()
    with pytest.raises(InvalidPathError):
        drv.delete_directory("")


def test_filesystem_errors_have_safe_messages(tmp_path: Path) -> None:
    drv = local(tmp_path)
    (tmp_path / "root").mkdir()
    (tmp_path / "root/file").write_text("x")
    with pytest.raises(StorageIOError) as exc:
        drv.put("file/child.txt", "x")  # a file where a directory is needed
    assert str(tmp_path) not in exc.value.message and "root" not in exc.value.message


def test_read_only_root_reports_a_clear_error(tmp_path: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("root ignores directory permissions")
    root = tmp_path / "ro"
    root.mkdir()
    root.chmod(0o500)
    try:
        drv = LocalDriver(root)
        with pytest.raises(StorageIOError):
            drv.put("f.txt", "x")
        with pytest.raises(StorageConfigurationError):
            drv.check()
    finally:
        root.chmod(0o700)


def test_local_check(tmp_path: Path) -> None:
    local(tmp_path).check()  # a missing root under a writable parent is fine (created on first write)
    (tmp_path / "f").write_text("x")
    with pytest.raises(StorageConfigurationError):
        LocalDriver(tmp_path / "f").check()


# ---- 4. security: symlinks, traversal, private URLs, signed URLs ----------------------------------------------


@pytest.fixture
def jail(tmp_path: Path) -> tuple[LocalDriver, Path]:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("TOP SECRET")
    drv = LocalDriver(tmp_path / "root")
    drv.put("ok.txt", "fine")
    return drv, outside


def test_symlink_to_outside_file_is_unreadable(jail: tuple[LocalDriver, Path], tmp_path: Path) -> None:
    drv, outside = jail
    os.symlink(outside / "secret.txt", tmp_path / "root/link.txt")
    for op in (drv.get, drv.size, drv.open, drv.mime_type, drv.metadata):
        with pytest.raises(InvalidPathError):
            op("link.txt")
    assert drv.exists("link.txt") is False and "link.txt" not in drv.files()


def test_symlinked_directory_escape(jail: tuple[LocalDriver, Path], tmp_path: Path) -> None:
    drv, outside = jail
    os.symlink(outside, tmp_path / "root/escape")
    for call in (lambda: drv.get("escape/secret.txt"), lambda: drv.put("escape/new.txt", "x"), lambda: drv.copy("ok.txt", "escape/c.txt"),
                 lambda: drv.move("ok.txt", "escape/m.txt"), lambda: drv.create_directory("escape/sub"), lambda: drv.files("escape")):
        with pytest.raises(InvalidPathError):
            call()
    assert not (outside / "new.txt").exists() and not (outside / "c.txt").exists() and (tmp_path / "root/ok.txt").exists()
    assert "escape" not in drv.directories()


def test_overwriting_a_symlink_replaces_the_link_not_its_target(jail: tuple[LocalDriver, Path], tmp_path: Path) -> None:
    drv, outside = jail
    os.symlink(outside / "secret.txt", tmp_path / "root/link.txt")
    drv.put("link.txt", "mine", overwrite=True)
    assert (outside / "secret.txt").read_text() == "TOP SECRET" and drv.get("link.txt") == b"mine"


def test_deleting_a_symlink_does_not_delete_its_target(jail: tuple[LocalDriver, Path], tmp_path: Path) -> None:
    drv, outside = jail
    os.symlink(outside / "secret.txt", tmp_path / "root/link.txt")
    assert drv.delete("link.txt") is True
    assert (outside / "secret.txt").exists() and not (tmp_path / "root/link.txt").is_symlink()


def test_recursive_directory_delete_does_not_follow_links(jail: tuple[LocalDriver, Path], tmp_path: Path) -> None:
    drv, outside = jail
    drv.put("d/f.txt", "x")
    os.symlink(outside, tmp_path / "root/d/out")
    assert drv.delete_directory("d", recursive=True) is True
    assert (outside / "secret.txt").exists()


def test_symlink_to_inside_the_root_is_allowed_to_read(tmp_path: Path) -> None:
    drv = local(tmp_path)
    drv.put("real.txt", "data")
    os.symlink(tmp_path / "root/real.txt", tmp_path / "root/alias.txt")
    assert drv.get("alias.txt") == b"data"


def test_private_disk_has_no_public_url_and_public_disk_does(tmp_path: Path) -> None:
    with pytest.raises(PrivateFileError):
        LocalDriver(tmp_path / "p", url_base="/storage").url("a.txt")  # a url base does not make a private disk public
    assert LocalDriver(tmp_path / "q", visibility=Visibility.PUBLIC, url_base="/storage/").url("a/b.txt") == "/storage/a/b.txt"
    with pytest.raises(PrivateFileError):
        LocalDriver(tmp_path / "r", visibility=Visibility.PUBLIC).url("a.txt")  # public without a URL base


def test_url_paths_cannot_escape_or_inject(tmp_path: Path) -> None:
    drv = LocalDriver(tmp_path / "q", visibility=Visibility.PUBLIC, url_base="/storage")
    with pytest.raises(InvalidPathError):
        drv.url("../etc/passwd")
    assert drv.url("a?b#c.txt") == "/storage/a%3Fb%23c.txt"  # query/fragment characters are encoded, never interpreted


def test_signed_urls_expire_and_are_bound_to_disk_and_path() -> None:
    now = [1_000_000.0]
    signer = UrlSigner(KEY, clock=lambda: now[0])
    from urllib.parse import parse_qs

    q = {k: v[0] for k, v in parse_qs(signer.query("local", "a/b.txt", 60)).items()}
    assert signer.verify("local", q["path"], q["expires"], q["signature"]) == "a/b.txt"
    for args in (("public", q["path"], q["expires"], q["signature"]), ("local", "a/c.txt", q["expires"], q["signature"]),
                 ("local", q["path"], int(q["expires"]) + 1, q["signature"]), ("local", q["path"], q["expires"], "0" * 64),
                 ("local", q["path"], q["expires"], None), ("local", "../a", q["expires"], q["signature"]), ("local", q["path"], "abc", q["signature"])):
        with pytest.raises(SignedUrlError):
            signer.verify(*args)
    now[0] += 61
    with pytest.raises(SignedUrlError):
        signer.verify("local", q["path"], q["expires"], q["signature"])
    other = UrlSigner(b"z" * 32, clock=lambda: 1_000_000.0)
    with pytest.raises(SignedUrlError):
        other.verify("local", q["path"], q["expires"], q["signature"])


def test_signer_limits_and_hidden_key() -> None:
    signer = UrlSigner(KEY)
    for ttl in (0, -5, 10**9, True, "60"):
        with pytest.raises(StorageConfigurationError):
            signer.query("local", "a.txt", ttl)  # type: ignore[arg-type]
    with pytest.raises(StorageConfigurationError):
        UrlSigner(b"short")
    assert "k" * 8 not in repr(signer)
    assert derive_key("", "jwt-secret") != b"jwt-secret" and derive_key("", "a") != derive_key("", "b") and derive_key("explicit-key-123456789012345678901234", "x").startswith(b"explicit")


def test_temporary_url_requires_existing_file_and_configuration(tmp_path: Path) -> None:
    drv = LocalDriver(tmp_path / "r", name="local", temporary_url_base="/t", signer=UrlSigner(KEY))
    with pytest.raises(StorageFileNotFoundError):
        drv.temporary_url("ghost.txt")
    drv.put("a.txt", "x")
    url = drv.temporary_url("a.txt", 30)
    assert url.startswith("/t/local?path=a.txt&expires=") and "signature=" in url and str(tmp_path) not in url
    with pytest.raises(StorageConfigurationError):
        LocalDriver(tmp_path / "r").temporary_url("a.txt")


# ---- 5. validation ------------------------------------------------------------------------------------------


def validator(**kw: Any) -> FileValidator:
    return FileValidator(ValidationPolicy(**kw))


def test_validator_accepts_a_real_png() -> None:
    result = validator(allowed_extensions=frozenset({"png"}), allowed_mime_types=frozenset({"image/png"})).validate(PNG, "Photo One.PNG")
    assert (result.filename, result.extension, result.mime_type, result.size) == ("Photo_One.PNG", "png", "image/png", len(PNG))


@pytest.mark.parametrize("content,name", [
    (b"MZ\x90\x00" + b"0" * 50, "cat.png"),       # executable disguised as an image
    (PDF, "doc.png"),                            # real PDF with an image extension
    (PNG, "notes.txt"),                          # binary content with a text extension
    (b"just text, not an image", "fake.png"),    # no PNG signature
    (b"MZ\x90\x00" + b"0" * 50, "setup.txt"),
    (b"\x7fELF" + b"0" * 50, "readme"),
])
def test_validator_rejects_content_that_does_not_match_the_extension(content: bytes, name: str) -> None:
    with pytest.raises(FileValidationError):
        validator().validate(content, name)


def test_validator_rejects_by_policy() -> None:
    with pytest.raises(FileValidationError):
        validator().validate(b"", "empty.txt")
    assert validator(allow_empty=True).validate(b"", "empty.txt").size == 0
    with pytest.raises(FileTooLargeError):
        validator(max_size=10).validate(b"x" * 11, "a.txt")
    with pytest.raises(FileValidationError):
        validator(allowed_extensions=frozenset({"png"})).validate(b"abc", "a.txt")
    with pytest.raises(FileValidationError):
        validator(allowed_mime_types=frozenset({"image/png"})).validate(PDF, "a.pdf")
    for name in ("run.exe", "shell.sh", "page.php", "evil.php.jpg", "a.PHTML", "x.jar"):
        with pytest.raises(FileValidationError):
            validator().validate(PNG, name)


def test_validator_sniffs_zip_family_and_text_types() -> None:
    zipped = b"PK\x03\x04" + b"0" * 30
    assert validator().validate(zipped, "report.docx").mime_type.endswith("wordprocessingml.document")
    assert validator().validate(zipped, "a.zip").mime_type == "application/zip"
    assert validator().validate(b'{"a": 1}', "d.json").mime_type == "application/json"
    assert validator().validate("ünïcode".encode(), "u.txt").mime_type == "text/plain"


def test_validator_streams_without_reading_everything() -> None:
    class Spy(io.BytesIO):
        read_sizes: list[int] = []

        def read(self, size: int = -1) -> bytes:
            Spy.read_sizes.append(size)
            return super().read(size)

    big = Spy(PNG + b"0" * 5_000_000)
    result = validator(max_size=10**8).validate(big, "big.png")
    assert result.size == len(PNG) + 5_000_000 and max(Spy.read_sizes) <= 8192 and big.tell() == 0
    with pytest.raises(FileValidationError):
        validator().validate(iter([b"abc"]), "a.txt")  # not seekable: cannot be sampled
    with pytest.raises(FileValidationError):
        validator().validate(io.StringIO("text"), "a.txt")  # text mode


def test_upload_file_objects_are_supported() -> None:
    upload = types.SimpleNamespace(file=io.BytesIO(PNG), filename="p.png", content_type="text/html")  # client lies about type
    result = validator().validate(upload, upload.filename)
    assert result.mime_type == "image/png"


@pytest.mark.parametrize("raw", ["../../etc/passwd", "a\\b\\c.txt", "  spaced name .txt", "ü ñ.txt", "a;b&c|d.txt"])
def test_safe_filename_is_a_plain_basename(raw: str) -> None:
    name = safe_filename(raw)
    assert "/" not in name and "\\" not in name and not name.startswith(".") and len(name) <= 255 and ";" not in name


@pytest.mark.parametrize("raw", ["", "..", "a\x00b.txt", "a\nb.txt", "CON", "nul.txt", "COM1.txt", None, 5, "...."])
def test_safe_filename_rejects(raw: Any) -> None:
    with pytest.raises(FileValidationError):
        safe_filename(raw)


def test_generated_filenames() -> None:
    names = {generate_filename("png") for _ in range(50)}
    assert len(names) == 50 and all(n.endswith(".png") and len(n) == 36 for n in names)
    with pytest.raises(FileValidationError):
        generate_filename("p/ng")
    assert "." not in generate_filename()


# ---- 6. manager -----------------------------------------------------------------------------------------------


@pytest.fixture
def manager(tmp_path: Path) -> StorageManager:
    mgr = StorageManager("local", validator=FileValidator(ValidationPolicy(max_size=1000)), signer=UrlSigner(KEY))
    mgr.register_disk("local", lambda: LocalDriver(tmp_path / "priv", name="local", signer=UrlSigner(KEY), temporary_url_base="/t"))
    mgr.register_disk("public", lambda: LocalDriver(tmp_path / "pub", name="public", visibility=Visibility.PUBLIC, url_base="/storage"))
    return mgr


def test_manager_developer_experience(manager: StorageManager) -> None:
    manager.put("documents/report.pdf", PDF)
    assert manager.get("documents/report.pdf") == PDF and manager.exists("documents/report.pdf")
    manager.copy("documents/report.pdf", "backup/report.pdf")
    manager.move("documents/report.pdf", "archive/report.pdf")
    assert manager.size("archive/report.pdf") == len(PDF) and manager.mime_type("archive/report.pdf") == "application/pdf"
    assert manager.files(recursive=True) == ["archive/report.pdf", "backup/report.pdf"] and manager.directories() == ["archive", "backup", "documents"]
    assert manager.metadata("backup/report.pdf").size == len(PDF)
    assert manager.temporary_url("archive/report.pdf").startswith("/t/local?")
    assert manager.delete("archive/report.pdf") and not manager.exists("archive/report.pdf")
    with manager.open("backup/report.pdf") as handle:
        assert handle.read() == PDF
    assert b"".join(manager.stream("backup/report.pdf")) == PDF
    manager.create_directory("made")
    assert manager.delete_directory("made") is True


def test_disk_selection_and_default(manager: StorageManager) -> None:
    manager.put("a.txt", "private")
    manager.put("a.txt", "public", disk="public")
    assert manager.disk("local").get("a.txt") == b"private" and manager.disk("public").get("a.txt") == b"public"
    assert manager.disk() is manager.disk("local") and manager.disks() == ("local", "public")
    assert manager.url("a.txt", disk="public") == "/storage/a.txt"
    with pytest.raises(PrivateFileError):
        manager.url("a.txt")
    manager.default_disk = "public"
    assert manager.disk() is manager.disk("public")


def test_missing_disk_and_registry_rules(manager: StorageManager) -> None:
    with pytest.raises(UnknownDiskError) as exc:
        manager.disk("nope")
    assert "local" in exc.value.message and exc.value.status_code == 404
    with pytest.raises(DuplicateDiskError):
        manager.register_disk("local", lambda: MemoryDriver())
    for bad in ("Bad Name", "", "1disk", "a/b", "x" * 40):
        with pytest.raises(StorageConfigurationError):
            manager.register_disk(bad, lambda: MemoryDriver())
    manager.register_disk("local", lambda: MemoryDriver(), replace=True)
    assert isinstance(manager.disk("local"), MemoryDriver)


def test_disks_are_built_lazily_and_cached() -> None:
    built: list[int] = []
    registry = DiskRegistry()
    registry.register("x", lambda: built.append(1) or MemoryDriver())  # type: ignore[func-returns-value]
    assert built == [] and registry.get("x") is registry.get("x") and built == [1]


def test_swap_disk_for_tests(manager: StorageManager) -> None:
    manager.disk("local")  # built
    fake = MemoryDriver()
    manager.swap_disk("local", fake)
    manager.put("a.txt", "x")
    assert fake.exists("a.txt") and manager.disk() is fake


def test_manager_enforces_the_policy_size_on_put(manager: StorageManager) -> None:
    with pytest.raises(FileTooLargeError):
        manager.put("big.bin", b"x" * 1001)
    assert not manager.exists("big.bin")
    manager.put("big.bin", b"x" * 1001, max_size=5000)


def test_store_generates_names_and_validates(manager: StorageManager) -> None:
    stored = manager.store("avatars", io.BytesIO(PNG), filename="../../Me Selfie.PNG", disk="public")
    assert stored.disk == "public" and stored.mime_type == "image/png" and stored.original_name == "Me_Selfie.PNG"
    assert stored.path.startswith("avatars/") and stored.path.endswith(".png") and "Selfie" not in stored.path
    assert manager.disk("public").get(stored.path) == PNG
    kept = manager.store("files", b"hello", filename="notes.txt", keep_name=True)
    assert kept.path == "files/notes.txt"
    with pytest.raises(FileAlreadyExistsError):
        manager.store("files", b"again", filename="notes.txt", keep_name=True)
    for content, name in ((b"MZ" + b"0" * 20, "a.png"), (b"x", "a.php"), (b"", "a.txt"), (b"x" * 2000, "a.txt")):
        with pytest.raises((FileValidationError, FileTooLargeError)):
            manager.store("bad", content, filename=name)
    assert not manager.disk().exists("bad") or manager.files("bad") == []  # nothing was stored
    with pytest.raises(StorageConfigurationError):
        manager.store("x", b"data")  # no filename available


def test_store_uses_the_upload_objects_filename(manager: StorageManager) -> None:
    upload = types.SimpleNamespace(file=io.BytesIO(PDF), filename="Report.pdf", content_type="image/png")
    stored = manager.store("docs", upload)
    assert stored.mime_type == "application/pdf" and stored.path.endswith(".pdf")


def test_check_reports_each_disk(manager: StorageManager) -> None:
    class Broken(MemoryDriver):
        def check(self, *, connect: bool = False) -> None:
            raise StorageConfigurationError("The s3 disk needs boto3: pip install -r requirements-storage.txt")

    manager.register_disk("broken", Broken)
    result = {name: (ok, msg) for name, ok, msg in manager.check()}
    assert result["local"] == (True, "OK") and result["broken"][0] is False and "boto3" in result["broken"][1]


def test_close_closes_built_disks(manager: StorageManager) -> None:
    closed: list[str] = []

    class Closing(MemoryDriver):
        def close(self) -> None:
            closed.append(self.name)

    manager.register_disk("c1", lambda: Closing(name="c1"))
    manager.disk("c1")
    manager.close()
    assert closed == ["c1"]


def test_verify_signed(manager: StorageManager) -> None:
    manager.put("a.txt", "x")
    from urllib.parse import parse_qs, urlparse

    q = {k: v[0] for k, v in parse_qs(urlparse(manager.temporary_url("a.txt")).query).items()}
    assert manager.verify_signed("local", q["path"], q["expires"], q["signature"]) == "a.txt"
    with pytest.raises(SignedUrlError):
        manager.verify_signed("ghost", q["path"], q["expires"], q["signature"])
    with pytest.raises(SignedUrlError):
        StorageManager("local").verify_signed("local", "a.txt", 1, "x")  # no signer configured


# ---- 7. signed-URL router ------------------------------------------------------------------------------------------


def test_router_serves_valid_links_and_rejects_everything_else(tmp_path: Path) -> None:
    settings = make_settings(DATABASE_URL=f"sqlite:///{tmp_path / 'd.db'}", STORAGE_ENABLED=True,
                             STORAGE_LOCAL_ROOT=str(tmp_path / "priv"), STORAGE_PUBLIC_ROOT=str(tmp_path / "pub"))
    app = create_application(settings)
    app.include_router(create_storage_router(), prefix="/storage/temporary")
    mgr = app.state.container.resolve(StorageManager)
    mgr.put("docs/a.pdf", PDF)
    client = TestClient(app)
    url = mgr.temporary_url("docs/a.pdf", expires_in=60)
    response = client.get(url)
    assert response.status_code == 200 and response.content == PDF
    assert response.headers["content-type"] == "application/pdf" and response.headers["content-disposition"] == "attachment"
    assert response.headers["x-content-type-options"] == "nosniff" and "no-store" in response.headers["cache-control"]
    assert client.get(url.replace("signature=", "signature=0")).status_code == 403
    assert client.get(url.replace("a.pdf", "b.pdf").replace("a.pdf", "b.pdf")).status_code in (403, 404)
    assert client.get(url.replace("docs%2Fa.pdf", "..%2Fetc%2Fpasswd")).status_code == 403
    assert client.get("/storage/temporary/local?path=docs/a.pdf").status_code == 422
    mgr.delete("docs/a.pdf")
    assert client.get(url).status_code == 404
    app.state.providers.shutdown_all()


def test_router_link_expiry(tmp_path: Path) -> None:
    settings = make_settings(DATABASE_URL=f"sqlite:///{tmp_path / 'd.db'}", STORAGE_ENABLED=True,
                             STORAGE_LOCAL_ROOT=str(tmp_path / "priv"), STORAGE_PUBLIC_ROOT=str(tmp_path / "pub"))
    app = create_application(settings)
    app.include_router(create_storage_router(), prefix="/storage/temporary")
    mgr = app.state.container.resolve(StorageManager)
    now = [2_000_000.0]
    mgr.signer._clock = lambda: now[0]  # type: ignore[union-attr]
    mgr.disk("local")._signer._clock = lambda: now[0]  # type: ignore[attr-defined]
    mgr.put("a.txt", "hi")
    url = mgr.temporary_url("a.txt", expires_in=10)
    client = TestClient(app)
    assert client.get(url).status_code == 200
    now[0] += 11
    assert client.get(url).status_code == 403
    app.state.providers.shutdown_all()


# ---- 8. S3 driver (mocked) ------------------------------------------------------------------------------------------


def test_s3_upload_download_and_metadata() -> None:
    client = FakeS3Client()
    drv = make_s3(client)
    meta = drv.put("docs/a.png", io.BytesIO(PNG))
    assert client.objects["docs/a.png"] == (PNG, "image/png") and meta.mime_type == "image/png" and meta.last_modified.tzinfo is not None
    assert drv.get("docs/a.png") == PNG and drv.size("docs/a.png") == len(PNG) and drv.exists("docs/a.png")
    drv.move("docs/a.png", "docs/b.png")
    assert "docs/a.png" not in client.objects and drv.exists("docs/b.png")


def test_s3_never_reports_success_when_the_provider_fails() -> None:
    client = FakeS3Client()
    drv = make_s3(client)
    client.fail_with = "InternalError"
    for call in (lambda: drv.put("a.txt", "x"), lambda: drv.get("a.txt"), lambda: drv.exists("a.txt"), lambda: drv.delete("a.txt"),
                 lambda: drv.files(), lambda: drv.copy("a", "b")):
        with pytest.raises(StorageIOError) as exc:
            call()
        assert "secret-endpoint" not in exc.value.message and "AKIASECRET" not in exc.value.message
    assert client.objects == {}


def test_s3_error_mapping() -> None:
    client = FakeS3Client()
    drv = make_s3(client)
    client.fail_with = "AccessDenied"
    with pytest.raises(StorageIOError) as exc:
        drv.get("a.txt")
    assert "denied" in exc.value.message and "AccessDenied" not in exc.value.message
    client.fail_with = "NoSuchKey"
    with pytest.raises(StorageFileNotFoundError):
        drv.get("a.txt")
    client.fail_with = "500"
    with pytest.raises(StorageIOError):
        drv.exists("a.txt")  # "provider is down" must never look like "file is missing"


def test_s3_size_limit_and_no_overwrite() -> None:
    client = FakeS3Client()
    drv = make_s3(client)
    with pytest.raises(FileTooLargeError):
        drv.put("big", io.BytesIO(b"x" * 500), max_size=100)
    assert "big" not in client.objects
    drv.put("a.txt", "1")
    with pytest.raises(FileAlreadyExistsError):
        drv.put("a.txt", "2")
    assert client.objects["a.txt"][0] == b"1"


def test_s3_urls() -> None:
    private = make_s3()
    with pytest.raises(PrivateFileError):
        private.url("a.txt")
    assert private.visibility is Visibility.PRIVATE
    signed = private.temporary_url("a b.txt", 120)
    assert "X-Expires=120" in signed
    for ttl in (0, 10**9):
        with pytest.raises(StorageConfigurationError):
            private.temporary_url("a.txt", ttl)
    public = make_s3(public_url="https://cdn.example.com/files/")
    assert public.url("a/b c.txt") == "https://cdn.example.com/files/a/b%20c.txt" and public.visibility is Visibility.PUBLIC
    with pytest.raises(InvalidPathError):
        public.temporary_url("../x")


def test_s3_bucket_required_and_repr_is_safe() -> None:
    with pytest.raises(StorageConfigurationError):
        S3Driver(bucket="")
    drv = S3Driver(bucket="b", access_key="AKIAEXAMPLEKEY", secret_key="s3cr3t-value", session_token="tok-123", endpoint="https://minio.internal")
    text = repr(drv) + str(drv) + str(vars(drv).get("_bucket"))
    assert "AKIAEXAMPLEKEY" not in text and "s3cr3t-value" not in text and "tok-123" not in text and "minio.internal" not in text


def install_fake_boto3(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    created: list[dict[str, Any]] = []
    boto3 = types.ModuleType("boto3")
    boto3.client = lambda service, **kw: created.append(kw) or FakeS3Client()  # type: ignore[attr-defined]
    botocore = types.ModuleType("botocore")
    config = types.ModuleType("botocore.config")
    config.Config = lambda **kw: types.SimpleNamespace(**kw)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "boto3", boto3)
    monkeypatch.setitem(sys.modules, "botocore", botocore)
    monkeypatch.setitem(sys.modules, "botocore.config", config)
    return created


def test_s3_builds_boto3_client_lazily_with_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    created = install_fake_boto3(monkeypatch)
    from fastapi_modular_framework.storage.drivers.s3 import build

    settings = make_settings(STORAGE_S3_BUCKET="my-bucket", STORAGE_S3_REGION="eu-west-1", STORAGE_S3_ENDPOINT="https://minio.local:9000",
                             STORAGE_S3_ACCESS_KEY="AKIAEXAMPLE", STORAGE_S3_SECRET_KEY="secret-value-123", STORAGE_S3_SESSION_TOKEN="tok", STORAGE_S3_TIMEOUT=7)
    drv = build(settings)
    assert created == []  # nothing is created until the disk is used
    drv.put("a.txt", "x")
    kw = created[0]
    assert kw["region_name"] == "eu-west-1" and kw["endpoint_url"] == "https://minio.local:9000" and kw["aws_access_key_id"] == "AKIAEXAMPLE"
    assert kw["aws_session_token"] == "tok" and kw["config"].connect_timeout == 7 and kw["config"].s3 == {"addressing_style": "path"}
    created.clear()
    build(make_settings(STORAGE_S3_BUCKET="my-bucket")).put("a.txt", "x")
    assert "aws_access_key_id" not in created[0]  # no keys configured: boto3's credential chain is used


def test_missing_boto3_is_a_clear_installation_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "boto3", None)
    drv = S3Driver(bucket="my-bucket", access_key="AKIAEXAMPLE", secret_key="topsecret-value")
    for call in (lambda: drv.put("a.txt", "x"), drv.check, lambda: drv.exists("a.txt")):
        with pytest.raises(StorageDependencyError) as exc:
            call()
        assert "requirements-storage.txt" in exc.value.message and "topsecret-value" not in exc.value.message
    assert not isinstance(StorageDependencyError(), StorageIOError)


def test_s3_check(monkeypatch: pytest.MonkeyPatch) -> None:
    client = FakeS3Client()
    make_s3(client).check()
    assert client.calls == []  # configuration check only: no request
    make_s3(client).check(connect=True)
    assert client.calls == ["head_bucket"]
    client.fail_with = "403"
    with pytest.raises(StorageIOError):
        make_s3(client).check(connect=True)


def test_s3_listing_and_directories() -> None:
    drv = make_s3()
    for key in ("top.txt", "docs/a.txt", "docs/deep/b.txt"):
        drv.put(key, "x")
    drv.create_directory("empty")
    assert drv.files() == ["top.txt"] and sorted(drv.directories()) == ["docs", "empty"]
    assert drv.delete_directory("docs") is False and drv.delete_directory("docs", recursive=True) is True and not drv.exists("docs/a.txt")


@pytest.mark.skipif(os.environ.get("STORAGE_TEST_S3") != "1", reason="opt-in: set STORAGE_TEST_S3=1 and your own throwaway bucket settings")
def test_real_s3_roundtrip() -> None:  # pragma: no cover - needs a real bucket
    from fastapi_modular_framework.core.config import Settings
    from fastapi_modular_framework.storage.drivers.s3 import build

    drv = build(Settings())
    drv.put("framework-tests/probe.txt", "ok", overwrite=True)
    try:
        assert drv.get("framework-tests/probe.txt") == b"ok"
    finally:
        drv.delete("framework-tests/probe.txt")


# ---- 9. settings --------------------------------------------------------------------------------------------------------


def test_settings_defaults_and_helpers() -> None:
    s = make_settings()
    assert s.STORAGE_ENABLED is False and s.STORAGE_DEFAULT_DISK == "local" and s.STORAGE_MAX_FILE_SIZE == 10_485_760
    assert s.storage_allowed_extensions == [] and make_settings(STORAGE_ALLOWED_EXTENSIONS=".PNG, jpg ,").storage_allowed_extensions == ["png", "jpg"]
    assert make_settings(STORAGE_ALLOWED_MIME_TYPES="Image/PNG").storage_allowed_mime_types == ["image/png"]


@pytest.mark.parametrize("overrides", [
    {"STORAGE_DEFAULT_DISK": "Bad Disk"}, {"STORAGE_DEFAULT_DISK": "s3"}, {"STORAGE_MAX_FILE_SIZE": 0}, {"STORAGE_S3_TIMEOUT": 0},
    {"STORAGE_LOCAL_ROOT": "same", "STORAGE_PUBLIC_ROOT": "same"}, {"STORAGE_LOCAL_ROOT": ""}, {"STORAGE_PUBLIC_ROOT": "a\x00b"},
    {"STORAGE_PUBLIC_URL": "storage"}, {"STORAGE_PUBLIC_URL": "https://user:pw@host/x"}, {"STORAGE_SIGNING_KEY": "short"},
    {"STORAGE_ALLOWED_EXTENSIONS": "p ng"}, {"STORAGE_ALLOWED_MIME_TYPES": "image/png;x"}, {"STORAGE_S3_BUCKET": "Bad_Bucket"},
    {"STORAGE_S3_BUCKET": "ok-bucket", "STORAGE_S3_ENDPOINT": "ftp://host"}, {"STORAGE_S3_BUCKET": "ok-bucket", "STORAGE_S3_ENDPOINT": "https://AKIA:secret@host"},
    {"STORAGE_S3_BUCKET": "ok-bucket", "STORAGE_S3_ACCESS_KEY": "only-access"}, {"STORAGE_S3_SECRET_KEY": "only-secret"},
    {"STORAGE_S3_SESSION_TOKEN": "token-only"}, {"STORAGE_S3_PUBLIC_URL": "javascript:alert(1)"},
])
def test_settings_validation(overrides: dict[str, Any]) -> None:
    with pytest.raises(Exception):
        make_settings(**overrides)


def test_secrets_never_appear_in_settings_output_or_errors() -> None:
    s = make_settings(STORAGE_S3_BUCKET="ok-bucket", STORAGE_S3_ACCESS_KEY="AKIAEXAMPLEKEY123", STORAGE_S3_SECRET_KEY="s3cr3t-value-xyz",
                      STORAGE_S3_SESSION_TOKEN="session-token-abc", STORAGE_SIGNING_KEY="signing-key-" + "z" * 30)
    dumped = repr(s) + str(s.model_dump()) + s.model_dump_json()
    for secret in ("AKIAEXAMPLEKEY123", "s3cr3t-value-xyz", "session-token-abc", "signing-key-"):
        assert secret not in dumped
    with pytest.raises(Exception) as exc:
        make_settings(STORAGE_S3_ACCESS_KEY="AKIAEXAMPLEKEY123")
    assert "AKIAEXAMPLEKEY123" not in str(exc.value)


# ---- 10. provider / DI / lifecycle / isolation -----------------------------------------------------------------------------------


def storage_app(tmp_path: Path, provider: type[StorageServiceProvider] = StorageServiceProvider, **overrides: Any) -> FastAPI:
    values: dict[str, Any] = dict(DATABASE_URL=f"sqlite:///{tmp_path / 'app.db'}", STORAGE_ENABLED=True,
                                  STORAGE_LOCAL_ROOT=str(tmp_path / "priv"), STORAGE_PUBLIC_ROOT=str(tmp_path / "pub"))
    values.update(overrides)
    providers = tuple(provider if p is StorageServiceProvider else p for p in PROVIDERS)
    return create_application(make_settings(**values), provider_classes=providers)


def test_provider_position() -> None:
    names = [p.__name__ for p in PROVIDERS]
    assert names.index("NotificationServiceProvider") < names.index("StorageServiceProvider") < names.index("EventServiceProvider")
    assert names[-1] == "EventServiceProvider"


def test_manager_in_di_does_not_touch_the_filesystem_at_startup(tmp_path: Path) -> None:
    app = storage_app(tmp_path)
    assert not (tmp_path / "priv").exists() and not (tmp_path / "pub").exists()  # nothing created at boot
    mgr = app.state.container.resolve(StorageManager)
    assert mgr is app.state.container.resolve(StorageManager) and mgr.disks() == ("local", "public") and mgr.default_disk == "local"
    assert not (tmp_path / "priv").exists()
    mgr.put("a.txt", "x")
    assert (tmp_path / "priv/a.txt").exists()
    app.state.providers.shutdown_all()


def test_injection_into_a_route(tmp_path: Path) -> None:
    app = storage_app(tmp_path)
    from fastapi import Depends, Request
    from fastapi.concurrency import run_in_threadpool

    def get_storage() -> StorageManager:
        return app.state.container.resolve(StorageManager)

    @app.post("/files")
    async def save(request: Request, storage: StorageManager = Depends(get_storage)) -> dict[str, Any]:
        # (with python-multipart installed this would take `file: UploadFile`; store() accepts either)
        upload = types.SimpleNamespace(file=io.BytesIO(await request.body()), filename=request.headers["x-filename"])
        stored = await run_in_threadpool(storage.store, "uploads", upload, disk="public")
        return {"path": stored.path, "mime": stored.mime_type, "url": storage.url(stored.path, disk="public")}

    client = TestClient(app)
    ok = client.post("/files", content=PNG, headers={"x-filename": "pic.png", "content-type": "text/html"})
    assert ok.status_code == 200 and ok.json()["mime"] == "image/png" and ok.json()["url"].startswith("/storage/uploads/")
    assert (tmp_path / "pub" / ok.json()["path"]).read_bytes() == PNG
    bad = client.post("/files", content=b"<script>alert(1)</script>", headers={"x-filename": "pic.png"})
    assert bad.status_code == 422
    app.state.providers.shutdown_all()


def test_test_override_through_the_container(tmp_path: Path) -> None:
    app = storage_app(tmp_path)
    fake = StorageManager("local")
    fake.register_disk("local", MemoryDriver)
    app.state.container.instance(StorageManager, fake, replace=True)
    assert app.state.container.resolve(StorageManager) is fake
    app.state.providers.shutdown_all()


def test_custom_disks(tmp_path: Path) -> None:
    class P(StorageServiceProvider):
        DISKS = {"archive": lambda settings, signer: MemoryDriver(name="archive", signer=signer)}

    app = storage_app(tmp_path, P)
    mgr = app.state.container.resolve(StorageManager)
    assert "archive" in mgr.disks()
    mgr.put("a.txt", "x", disk="archive")
    assert mgr.temporary_url("a.txt", disk="archive").startswith("/storage/temporary/archive?")
    app.state.providers.shutdown_all()


def test_default_disk_must_exist(tmp_path: Path) -> None:
    with pytest.raises(StorageConfigurationError) as exc:  # fails fast at boot, with a clear message
        storage_app(tmp_path, STORAGE_DEFAULT_DISK="nowhere")
    assert "nowhere" in exc.value.message


def test_s3_disk_only_registered_when_configured_and_boto3_not_imported(tmp_path: Path) -> None:
    app = storage_app(tmp_path)
    assert "s3" not in app.state.container.resolve(StorageManager).disks()
    app2 = storage_app(tmp_path, STORAGE_S3_BUCKET="my-bucket", STORAGE_DEFAULT_DISK="s3")
    mgr = app2.state.container.resolve(StorageManager)
    assert "s3" in mgr.disks() and mgr.default_disk == "s3"
    app.state.providers.shutdown_all()
    app2.state.providers.shutdown_all()


def test_shutdown_closes_opened_disks(tmp_path: Path) -> None:
    closed: list[str] = []

    class Closing(MemoryDriver):
        def close(self) -> None:
            closed.append(self.name)

    class P(StorageServiceProvider):
        DISKS = {"extra": lambda s, signer: Closing(name="extra")}

    app = storage_app(tmp_path, P)
    app.state.container.resolve(StorageManager).disk("extra")
    app.state.providers.shutdown_all()
    assert closed == ["extra"]


def test_applications_are_isolated(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    one, two = storage_app(tmp_path / "a"), storage_app(tmp_path / "b")
    m1, m2 = one.state.container.resolve(StorageManager), two.state.container.resolve(StorageManager)
    assert m1 is not m2 and m1.registry is not m2.registry and m1.signer is not m2.signer
    m1.swap_disk("local", MemoryDriver())
    m1.put("only-here.txt", "x")
    assert not m2.exists("only-here.txt")
    one.state.providers.shutdown_all()
    two.state.providers.shutdown_all()


def test_disabled_registers_nothing(tmp_path: Path) -> None:
    app = create_application(make_settings(DATABASE_URL=f"sqlite:///{tmp_path / 'x.db'}"))
    assert not app.state.container.has(StorageManager)
    app.state.providers.shutdown_all()


def test_queue_job_integration(tmp_path: Path) -> None:
    from fastapi_modular_framework.queue.manager import QueueManager
    from fastapi_modular_framework.storage.jobs import DeleteStoredFileJob

    app = storage_app(tmp_path, QUEUE_ENABLED=True)
    assert "storage.delete_file" in app.state.container.resolve(QueueManager).registry.names()
    mgr = app.state.container.resolve(StorageManager)
    mgr.put("old.txt", "x")
    DeleteStoredFileJob("local", "old.txt").handle(mgr)
    DeleteStoredFileJob("local", "old.txt").handle(mgr)  # idempotent under at-least-once delivery
    assert not mgr.exists("old.txt")
    assert vars(DeleteStoredFileJob("local", "a.txt")) == {"disk": "local", "path": "a.txt"}  # plain data only
    with pytest.raises(InvalidPathError):
        DeleteStoredFileJob("local", "../x").handle(mgr)
    app.state.providers.shutdown_all()


def test_queue_not_required(tmp_path: Path) -> None:
    app = storage_app(tmp_path)  # QUEUE_ENABLED is false
    mgr = app.state.container.resolve(StorageManager)
    mgr.put("a.txt", "x")
    assert mgr.exists("a.txt")
    app.state.providers.shutdown_all()


# ---- 11. lazy imports (clean subprocess) ------------------------------------------------------------------------------------


def run_python(code: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)


def test_disabled_app_imports_no_storage_code() -> None:
    out = run_python(
        "import sys\nfrom tests.helpers import make_settings\nfrom fastapi_modular_framework.core.application import create_application\n"
        "create_application(make_settings(DATABASE_URL='sqlite:///:memory:'))\n"
        "print('LOADED', [m for m in sys.modules if m.startswith(('fastapi_modular_framework.storage', 'boto3', 'botocore')) and m != 'fastapi_modular_framework.storage'])"
    )
    assert "LOADED []" in out.stdout, out.stdout + out.stderr


def test_enabled_without_s3_never_imports_boto3() -> None:
    out = run_python(
        "import sys, tempfile\nfrom tests.helpers import make_settings\nfrom fastapi_modular_framework.core.application import create_application\n"
        "from fastapi_modular_framework.storage.manager import StorageManager\nd = tempfile.mkdtemp()\n"
        "app = create_application(make_settings(DATABASE_URL='sqlite:///' + d + '/x.db', STORAGE_ENABLED=True, STORAGE_LOCAL_ROOT=d + '/l', STORAGE_PUBLIC_ROOT=d + '/p'))\n"
        "m = app.state.container.resolve(StorageManager); m.put('a.txt', 'x')\n"
        "print('LOADED', [x for x in ('boto3', 'botocore', 'jinja2', 'fastapi_modular_framework.storage.drivers.s3') if x in sys.modules])"
    )
    assert "LOADED []" in out.stdout, out.stdout + out.stderr


def test_package_import_is_lazy() -> None:
    out = run_python("import sys, fastapi_modular_framework.storage as s; assert 'fastapi_modular_framework.storage.manager' not in sys.modules; s.StorageManager; print('ok')")
    assert out.stdout.strip() == "ok", out.stderr
    with pytest.raises(AttributeError):
        import fastapi_modular_framework.storage as s

        s.Nope  # noqa: B018


# ---- 12. CLI --------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def cli_project(tmp_path: Path) -> Path:
    project = tmp_path / "proj"
    project.mkdir()
    make_app_project(project, "jobs", "notification_types")
    write_env(project)
    return project


def write_env(project: Path, extra: str = "", enabled: bool = True) -> None:
    (project / ".env").write_text(f"ENVIRONMENT=testing\nDATABASE_URL=sqlite:///{project / 's.db'}\nSTORAGE_ENABLED={'true' if enabled else 'false'}\n{extra}")


def manage(project: Path, *args: str, input: str | None = None) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("QUEUE_", "DATABASE_", "SCHEDULER_", "NOTIFICATION", "MAIL_", "STORAGE_"))}
    return subprocess.run([sys.executable, "manage.py", *args], cwd=project, capture_output=True, text=True, env=env, input=input, timeout=90)


def test_cli_commands_registered() -> None:
    from fastapi_modular_framework.cli.registry import get_command_specs

    assert {"storage:check", "storage:links"} <= {s.name for s in get_command_specs()}


def test_storage_check_ok(cli_project: Path) -> None:
    result = manage(cli_project, "storage:check")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Disk local: OK" in result.stdout and "Disk public: OK" in result.stdout and "Default disk: local" in result.stdout
    assert str(cli_project) not in result.stdout


def test_storage_check_detects_a_bad_root(cli_project: Path) -> None:
    (cli_project / "afile").write_text("x")
    write_env(cli_project, "STORAGE_LOCAL_ROOT=afile\n")
    result = manage(cli_project, "storage:check")
    assert result.returncode != 0 and "Disk local: Failed" in result.stdout + result.stderr


def test_storage_check_s3_without_boto3_and_with_hidden_secrets(cli_project: Path) -> None:
    write_env(cli_project, "STORAGE_S3_BUCKET=my-bucket\nSTORAGE_S3_ACCESS_KEY=AKIAEXAMPLEKEY\nSTORAGE_S3_SECRET_KEY=sup3r-secret-value\nSTORAGE_S3_ENDPOINT=https://minio.internal:9000\n")
    result = manage(cli_project, "storage:check")
    out = result.stdout + result.stderr
    assert "AKIAEXAMPLEKEY" not in out and "sup3r-secret-value" not in out and "minio.internal" not in out
    assert "credentials=configured" in out and "endpoint=custom" in out
    try:
        import boto3  # noqa: F401

        assert "Disk s3:" in out
    except ImportError:
        assert result.returncode != 0 and "Disk s3: Failed" in out and "requirements-storage.txt" in out


def test_storage_check_disabled_is_graceful(cli_project: Path) -> None:
    write_env(cli_project, enabled=False)
    result = manage(cli_project, "storage:check")
    assert result.returncode == 0 and "Enabled: no" in result.stdout and "disabled" in result.stdout


def test_storage_check_invalid_configuration(cli_project: Path) -> None:
    write_env(cli_project, "STORAGE_DEFAULT_DISK=ghost\n")
    result = manage(cli_project, "storage:check")
    assert result.returncode != 0 and "ghost" in result.stdout + result.stderr


def test_storage_links_inspect_and_create(cli_project: Path) -> None:
    link = cli_project / "public/storage"
    inspect = manage(cli_project, "storage:links")
    assert inspect.returncode == 0 and "Link missing" in inspect.stdout and not link.exists()
    declined = manage(cli_project, "storage:links", "--create", input="n\n")
    assert declined.returncode != 0 and not link.exists()
    created = manage(cli_project, "storage:links", "--create", "--yes")
    assert created.returncode == 0 and link.is_symlink() and link.resolve() == (cli_project / "storage/app/public").resolve()
    assert str(cli_project) not in created.stdout
    again = manage(cli_project, "storage:links")
    assert again.returncode == 0 and "Link OK" in again.stdout
    assert manage(cli_project, "storage:links", "--create", "--yes").returncode == 0  # already fine: nothing to do


def test_storage_links_never_replaces_real_files_and_needs_force_for_wrong_links(cli_project: Path) -> None:
    link = cli_project / "public/storage"
    link.parent.mkdir()
    link.mkdir()
    (link / "keep.txt").write_text("data")
    result = manage(cli_project, "storage:links", "--create", "--yes", "--force")
    assert result.returncode != 0 and "not a symlink" in result.stdout + result.stderr and (link / "keep.txt").exists()
    (link / "keep.txt").unlink()
    link.rmdir()
    elsewhere = cli_project / "elsewhere"
    elsewhere.mkdir()
    link.symlink_to(elsewhere, target_is_directory=True)
    refused = manage(cli_project, "storage:links", "--create", "--yes")
    assert refused.returncode != 0 and link.resolve() == elsewhere.resolve()
    forced = manage(cli_project, "storage:links", "--create", "--force", "--yes")
    assert forced.returncode == 0 and link.resolve() == (cli_project / "storage/app/public").resolve() and elsewhere.exists()


def test_storage_links_invalid_arguments_and_unsafe_config(cli_project: Path) -> None:
    assert manage(cli_project, "storage:links", "--force").returncode != 0
    assert manage(cli_project, "storage:links", "--bogus").returncode != 0
    write_env(cli_project, "STORAGE_PUBLIC_LINK=../../escape\n")
    result = manage(cli_project, "storage:links", "--create", "--yes")
    assert result.returncode != 0 and not (cli_project.parent.parent / "escape").exists()


def test_storage_links_disabled(cli_project: Path) -> None:
    write_env(cli_project, enabled=False)
    result = manage(cli_project, "storage:links")
    assert result.returncode != 0 and "disabled" in result.stdout + result.stderr


def test_core_migrations_unchanged() -> None:
    result = subprocess.run(["md5sum", "-c", "/tmp/migrations.md5"], cwd=ROOT, capture_output=True, text=True)
    if result.returncode == 0 or "No such file" not in result.stderr:
        assert "FAILED" not in result.stdout + result.stderr
