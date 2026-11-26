from __future__ import annotations

import os
from pathlib import Path

import pytest

from mailblaze_transactional import MAX_ATTACHMENT_ENCODED_BYTES, Attachment, ValidationError

EXACT = 7_864_320  # 4 * ceil(n / 3) == 10 MiB


def test_from_bytes_encodes_once() -> None:
    attachment = Attachment.from_bytes("hello.txt", b"hello")
    assert attachment.name == "hello.txt"
    assert attachment.data == "aGVsbG8="
    assert attachment.encoded_size == 8


def test_bytearray_and_memoryview_are_accepted() -> None:
    assert Attachment.from_bytes("a", bytearray(b"hi")).data == "aGk="
    assert Attachment.from_bytes("a", memoryview(b"hi")).data == "aGk="


def test_zero_byte_file() -> None:
    assert Attachment.from_bytes("empty.txt", b"").data == ""


def test_non_bytes_data_is_rejected() -> None:
    with pytest.raises(ValidationError, match="must be bytes"):
        Attachment.from_bytes("a.txt", "text")  # type: ignore[arg-type]


def test_ten_mebibytes_encoded_is_accepted() -> None:
    attachment = Attachment.from_bytes("exact.bin", b"a" * EXACT)
    assert attachment.encoded_size == MAX_ATTACHMENT_ENCODED_BYTES == 10 * 1024 * 1024


def test_one_byte_more_is_rejected() -> None:
    with pytest.raises(ValidationError) as caught:
        Attachment.from_bytes("large.bin", b"a" * (EXACT + 1))
    assert caught.value.error_code == "150.005"
    assert caught.value.http_status is None
    assert str(caught.value) == "Attachment exceeds the 10MB size limit"


def test_from_path(tmp_path: Path) -> None:
    file = tmp_path / "invoice.pdf"
    file.write_bytes(b"%PDF-1.7")
    attachment = Attachment.from_path(file)
    assert attachment.name == "invoice.pdf"
    assert attachment.data == "JVBERi0xLjc="
    assert Attachment.from_path(str(file)) == attachment


def test_from_path_at_the_limit_and_over(tmp_path: Path) -> None:
    exact = tmp_path / "exact.bin"
    exact.write_bytes(b"\0" * EXACT)
    assert Attachment.from_path(exact).encoded_size == MAX_ATTACHMENT_ENCODED_BYTES
    large = tmp_path / "large.bin"
    with large.open("wb") as handle:
        handle.truncate(EXACT + 1)
    with pytest.raises(ValidationError) as caught:
        Attachment.from_path(large)
    assert caught.value.error_code == "150.005"


def test_from_path_checks_the_size_before_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    huge = tmp_path / "huge.bin"
    with huge.open("wb") as handle:
        handle.truncate(10 * 1024 * 1024 * 1024)  # sparse, 10 GiB

    def no_open(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("the file must not be opened")

    monkeypatch.setattr("builtins.open", no_open)
    with pytest.raises(ValidationError, match="10MB"):
        Attachment.from_path(huge)


def test_from_path_reads_no_more_than_the_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tmp_path / "grows.bin"
    file.write_bytes(b"small")
    real_stat = os.stat

    def stale_stat(path: str) -> os.stat_result:
        r = real_stat(path)
        # Report the size seen before the file grew.
        return os.stat_result(
            (
                r.st_mode,
                r.st_ino,
                r.st_dev,
                r.st_nlink,
                r.st_uid,
                r.st_gid,
                5,
                int(r.st_atime),
                int(r.st_mtime),
                int(r.st_ctime),
            )
        )

    file.write_bytes(b"a" * (EXACT + 10))
    monkeypatch.setattr(os, "stat", stale_stat)
    with pytest.raises(ValidationError, match="10MB"):
        Attachment.from_path(file)


@pytest.mark.parametrize("bad", ["a\nb.txt", "a\rb.txt", "a\0b.txt"])
def test_from_path_rejects_control_characters_in_the_path(bad: str) -> None:
    with pytest.raises(ValidationError, match="Attachment path must not contain line breaks"):
        Attachment.from_path(bad)


def test_from_path_rejects_missing_files_and_directories(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="not a readable file"):
        Attachment.from_path(tmp_path / "missing.txt")
    with pytest.raises(ValidationError, match="not a readable file"):
        Attachment.from_path(tmp_path)


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="needs file permissions")
def test_from_path_rejects_unreadable_files(tmp_path: Path) -> None:
    file = tmp_path / "secret.txt"
    file.write_bytes(b"x")
    file.chmod(0)
    try:
        with pytest.raises(ValidationError, match="not a readable file"):
            Attachment.from_path(file)
    finally:
        file.chmod(0o600)


def test_from_path_uses_the_base_name_and_validates_it(tmp_path: Path) -> None:
    file = tmp_path / "re\u0301sume\u0301 2026.pdf"
    file.write_bytes(b"x")
    assert Attachment.from_path(file).name == "re\u0301sume\u0301 2026.pdf"
    bidi = tmp_path / "invoice\u202efdp.exe"
    bidi.write_bytes(b"x")
    with pytest.raises(ValidationError, match="hidden or formatting"):
        Attachment.from_path(bidi)


def test_from_path_treats_backslashes_as_separators(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "dir\\report.txt").write_bytes(b"x")
    assert Attachment.from_path("dir\\report.txt").name == "report.txt"


def test_direct_construction_is_not_allowed() -> None:
    with pytest.raises(TypeError, match="from_bytes"):
        Attachment()


def test_repr_hides_the_content() -> None:
    text = repr(Attachment.from_bytes("a.txt", b"secret"))
    assert "a.txt" in text
    assert "c2VjcmV0" not in text


def test_from_path_rejects_bytes_paths(tmp_path: Path) -> None:
    file = tmp_path / "a.txt"
    file.write_bytes(b"x")
    with pytest.raises(ValidationError, match="must be a string"):
        Attachment.from_path(os.fsencode(file))  # type: ignore[arg-type]


def test_from_path_reports_read_failures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = tmp_path / "a.txt"
    file.write_bytes(b"x")

    def broken(*_args: object, **_kwargs: object) -> None:
        raise OSError("I/O error")

    monkeypatch.setattr("builtins.open", broken)
    with pytest.raises(ValidationError, match="not a readable file"):
        Attachment.from_path(file)
