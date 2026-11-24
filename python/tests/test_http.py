import pytest

from errors import MailError
from http_util import collect_chunks


def test_chunks_keep_strings_buffers_and_views_with_a_byte_limit():
    chunks = ["西浦", "mail".encode(), memoryview(bytes([0, 33, 0]))[1:2]]
    assert collect_chunks(chunks, 11) == "西浦mail!".encode()
    with pytest.raises(MailError, match="size limit"):
        collect_chunks(chunks, 10)
