"""Chunked multipart uploads against a running server.

These requests are what jQuery fileupload with ``maxChunkSize`` sends: several
multipart requests, each with one slice of the file and a ``Content-Range``
header. The server has to assemble them into one file, and the assembled file
has to be byte identical to the original.
"""

import secrets

import pytest
import urllib3

pytestmark = pytest.mark.http_api

BOUNDARY = "RandomMultiPartBoundary1234567890"
CRLF = "\r\n"


def _multipart(parts, boundary=BOUNDARY):
    body = b""
    for name, filename, content_type, payload in parts:
        if isinstance(payload, str):
            payload = payload.encode()
        body += f"--{boundary}{CRLF}".encode()
        if filename:
            body += (
                f'Content-Disposition: form-data; name="{name}"; '
                f'filename="{filename}"{CRLF}'
            ).encode()
        else:
            body += f'Content-Disposition: form-data; name="{name}"{CRLF}'.encode()
        if content_type:
            body += f"Content-Type: {content_type}{CRLF}".encode()
        body += CRLF.encode() + payload + CRLF.encode()
    body += f"--{boundary}--{CRLF}".encode()
    return body


def _chunk_headers(content_range=None):
    headers = {"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"}
    if content_range is not None:
        headers["Content-Range"] = content_range
    return headers


def _delete(base_url, headers, name):
    urllib3.request("DELETE", f"{base_url}/api/files/local/{name}", headers=headers)


@pytest.fixture
def headers(user_credentials):
    return {"Authorization": f"Bearer {user_credentials['apikey']}"}


@pytest.fixture
def upload_name(base_url, headers):
    name = f"chunked-upload-test-{secrets.token_hex(4)}.gcode"
    _delete(base_url, headers, name)
    yield name
    _delete(base_url, headers, name)


def test_content_range_chunks_are_assembled(base_url, headers, upload_name):
    payload = b"G1 X10 Y10 E5 F1200\n" * 200
    chunk_size = 512
    chunks = [payload[i : i + chunk_size] for i in range(0, len(payload), chunk_size)]

    for index, chunk in enumerate(chunks):
        start = index * chunk_size
        response = urllib3.request(
            "POST",
            f"{base_url}/api/files/local",
            body=_multipart([("file", upload_name, "text/plain", chunk)]),
            headers={
                **headers,
                **_chunk_headers(
                    f"bytes {start}-{start + len(chunk) - 1}/{len(payload)}"
                ),
            },
        )
        assert response.status == (201 if index == len(chunks) - 1 else 202), (
            response.data
        )

    download = urllib3.request(
        "GET", f"{base_url}/downloads/files/local/{upload_name}", headers=headers
    )
    assert download.status == 200
    assert download.data == payload

    metadata = urllib3.request(
        "GET", f"{base_url}/api/files/local/{upload_name}", headers=headers
    )
    assert metadata.status == 200
    assert metadata.json()["size"] == len(payload)


def test_chunk_and_chunks_fields_are_assembled(base_url, headers, upload_name):
    payload = b"M104 S200\n" * 150
    chunk_size = 400
    chunks = [payload[i : i + chunk_size] for i in range(0, len(payload), chunk_size)]

    for index, chunk in enumerate(chunks):
        response = urllib3.request(
            "POST",
            f"{base_url}/api/files/local",
            body=_multipart(
                [
                    ("file", upload_name, "text/plain", chunk),
                    ("chunk", None, None, str(index)),
                    ("chunks", None, None, str(len(chunks))),
                ]
            ),
            headers={**headers, **_chunk_headers()},
        )
        assert response.status == (201 if index == len(chunks) - 1 else 202), (
            response.data
        )

    download = urllib3.request(
        "GET", f"{base_url}/downloads/files/local/{upload_name}", headers=headers
    )
    assert download.status == 200
    assert download.data == payload


def test_single_chunk_upload_is_a_regular_upload(base_url, headers, upload_name):
    payload = b"M117 single chunk\n"

    response = urllib3.request(
        "POST",
        f"{base_url}/api/files/local",
        body=_multipart([("file", upload_name, "text/plain", payload)]),
        headers={
            **headers,
            **_chunk_headers(f"bytes 0-{len(payload) - 1}/{len(payload)}"),
        },
    )

    assert response.status == 201, response.data
    download = urllib3.request(
        "GET", f"{base_url}/downloads/files/local/{upload_name}", headers=headers
    )
    assert download.data == payload


def test_out_of_order_chunk_is_rejected(base_url, headers, upload_name):
    payload = b"G1 X10 Y10 E5 F1200\n" * 20
    chunk = payload[:100]

    response = urllib3.request(
        "POST",
        f"{base_url}/api/files/local",
        body=_multipart([("file", upload_name, "text/plain", chunk)]),
        headers={**headers, **_chunk_headers(f"bytes 50-149/{len(payload)}")},
    )

    assert response.status == 409, response.data
    missing = urllib3.request(
        "GET", f"{base_url}/api/files/local/{upload_name}", headers=headers
    )
    assert missing.status == 404


def test_final_chunk_without_the_prefix_is_rejected(base_url, headers, upload_name):
    payload = b"G1 X10 Y10 E5 F1200\n" * 10
    chunk = payload[:100]

    response = urllib3.request(
        "POST",
        f"{base_url}/api/files/local",
        body=_multipart([("file", upload_name, "text/plain", chunk)]),
        headers={**headers, **_chunk_headers(f"bytes 100-199/{len(payload)}")},
    )

    assert response.status == 404, response.data
    missing = urllib3.request(
        "GET", f"{base_url}/api/files/local/{upload_name}", headers=headers
    )
    assert missing.status == 404


def test_duplicate_chunk_is_rejected(base_url, headers, upload_name):
    payload = b"G1 X10 Y10 E5 F1200\n" * 10
    chunk = payload[:100]
    body = _multipart([("file", upload_name, "text/plain", chunk)])
    chunk_headers = {**headers, **_chunk_headers(f"bytes 0-99/{len(payload)}")}

    first = urllib3.request(
        "POST", f"{base_url}/api/files/local", body=body, headers=chunk_headers
    )
    assert first.status == 202, first.data

    duplicate = urllib3.request(
        "POST", f"{base_url}/api/files/local", body=body, headers=chunk_headers
    )
    assert duplicate.status == 409, duplicate.data
