import shutil
import subprocess

import pytest

from crypto_backend import LocalCrypto


@pytest.mark.asyncio
async def test_aes_gcm_layout_matches_node_webcrypto():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is required to compare the AES-GCM tag layout")
    key = bytes(range(32))
    iv = bytes(range(12))
    aad = b"owa_v1_layout"
    plaintext = "西浦 canary".encode()
    script = """
const crypto = require('crypto');
const [key, iv, aad, plain] = process.argv.slice(1).map((value, index) => Buffer.from(value, index < 2 ? 'hex' : 'utf8'));
const cipher = crypto.createCipheriv('aes-256-gcm', key, iv);
cipher.setAAD(aad);
const encrypted = Buffer.concat([cipher.update(plain), cipher.final(), cipher.getAuthTag()]);
const decipher = crypto.createDecipheriv('aes-256-gcm', key, iv);
decipher.setAAD(aad);
decipher.setAuthTag(encrypted.subarray(encrypted.length - 16));
const body = encrypted.subarray(0, encrypted.length - 16);
const decoded = Buffer.concat([decipher.update(body), decipher.final()]);
if (!decoded.equals(plain)) process.exit(2);
process.stdout.write(encrypted.toString('hex'));
"""
    encrypted = bytes.fromhex(subprocess.check_output(
        [node, "-e", script, key.hex(), iv.hex(), aad.decode(), plaintext.decode()],
        text=True,
    ))
    assert await LocalCrypto().decrypt(key, iv, aad, encrypted) == plaintext
    produced = await LocalCrypto().encrypt(key, iv, aad, plaintext)
    roundtrip = subprocess.check_output(
        [node, "-e", """
const crypto = require('crypto');
const [key, iv, aad, blob] = process.argv.slice(1);
const encrypted = Buffer.from(blob, 'hex');
const decipher = crypto.createDecipheriv('aes-256-gcm', Buffer.from(key, 'hex'), Buffer.from(iv, 'hex'));
decipher.setAAD(Buffer.from(aad));
decipher.setAuthTag(encrypted.subarray(encrypted.length - 16));
process.stdout.write(Buffer.concat([decipher.update(encrypted.subarray(0, -16)), decipher.final()]).toString('utf8'));
""", key.hex(), iv.hex(), aad.decode(), produced.hex()],
        text=True,
    )
    assert roundtrip == plaintext.decode()
