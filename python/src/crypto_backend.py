import base64
import hashlib
import hmac
import secrets

from errors import MailError

_RSA_OID = bytes((0x06, 0x09, 0x2A, 0x86, 0x48, 0x86, 0xF7, 0x0D, 0x01, 0x01, 0x01))


def _der_read(data, index):
    if index >= len(data):
        raise MailError("UIM password encryption failed.")
    tag = data[index]
    index += 1
    length = data[index]
    index += 1
    if length & 0x80:
        count = length & 0x7F
        length = int.from_bytes(data[index:index + count], "big")
        index += count
    end = index + length
    return tag, data[index:end], end


def spki_rsa_public(public_key_b64):
    try:
        der = base64.b64decode("".join(public_key_b64.split()), validate=True)
        tag, value, end = _der_read(der, 0)
        if tag != 0x30 or end != len(der):
            raise MailError("UIM password encryption failed.")
        _, algorithm, cursor = _der_read(value, 0)
        if _RSA_OID not in algorithm:
            raise MailError("UIM password encryption failed.")
        bit_tag, bit_string, bit_end = _der_read(value, cursor)
        if bit_tag != 0x03 or bit_end != len(value) or not bit_string or bit_string[0] != 0:
            raise MailError("UIM password encryption failed.")
        key_tag, key, key_end = _der_read(bit_string, 1)
        if key_tag != 0x30 or key_end != len(bit_string):
            raise MailError("UIM password encryption failed.")
        _, modulus, cursor = _der_read(key, 0)
        _, exponent, exp_end = _der_read(key, cursor)
        if exp_end != len(key) or not modulus or not exponent:
            raise MailError("UIM password encryption failed.")
        return int.from_bytes(modulus, "big"), int.from_bytes(exponent, "big")
    except MailError:
        raise
    except Exception as error:
        raise MailError("UIM password encryption failed.") from error


def pkcs1_v15_encrypt(message, modulus, exponent, rng):
    size = (modulus.bit_length() + 7) // 8
    if len(message) > size - 11:
        raise MailError("UIM password encryption failed.")
    padding = bytearray()
    while len(padding) < size - len(message) - 3:
        byte = rng(1)
        if byte != b"\x00":
            padding += byte
    encoded = b"\x00\x02" + bytes(padding) + b"\x00" + message
    encrypted = pow(int.from_bytes(encoded, "big"), exponent, modulus)
    return base64.b64encode(encrypted.to_bytes(size, "big")).decode()


def encrypt_password(password, public_key_b64, rng):
    modulus, exponent = spki_rsa_public(public_key_b64)
    encrypted = pkcs1_v15_encrypt(password.encode(), modulus, exponent, rng)
    if not encrypted:
        raise MailError("UIM password encryption failed.")
    return encrypted


def hotp(secret, counter, algorithm, digits):
    digest = hmac.new(secret, counter.to_bytes(8, "big"), getattr(hashlib, algorithm.lower())).digest()
    offset = digest[-1] & 0x0F
    number = int.from_bytes(digest[offset:offset + 4], "big") & 0x7FFFFFFF
    return str(number % 10**digits).zfill(digits)


class LocalCrypto:
    """CPython AES-GCM. Workers use WebCrypto; both append the 16-byte tag."""

    def random(self, size):
        return secrets.token_bytes(size)

    async def encrypt(self, key, iv, aad, plaintext):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        return AESGCM(key).encrypt(iv, plaintext, aad)

    async def decrypt(self, key, iv, aad, ciphertext):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        return AESGCM(key).decrypt(iv, ciphertext, aad)


class WebCrypto:
    """Workers WebCrypto. PKCS#1 padding uses crypto.getRandomValues, not random()."""

    def random(self, size):
        from js import Uint8Array, crypto
        out = Uint8Array.new(size)
        crypto.getRandomValues(out)
        return bytes(out.to_py())

    async def _key(self, raw, usages):
        from js import Uint8Array, crypto
        return await crypto.subtle.importKey("raw", Uint8Array.new(list(raw)), "AES-GCM", False, usages)

    async def _bytes(self, value):
        from js import Uint8Array
        return bytes(Uint8Array.new(value).to_py())

    async def encrypt(self, key, iv, aad, plaintext):
        from js import Uint8Array, crypto
        imported = await self._key(key, ["encrypt"])
        encrypted = await crypto.subtle.encrypt(
            {"name": "AES-GCM", "iv": Uint8Array.new(list(iv)), "additionalData": Uint8Array.new(list(aad))},
            imported,
            Uint8Array.new(list(plaintext)),
        )
        return await self._bytes(encrypted)

    async def decrypt(self, key, iv, aad, ciphertext):
        from js import Uint8Array, crypto
        imported = await self._key(key, ["decrypt"])
        decrypted = await crypto.subtle.decrypt(
            {"name": "AES-GCM", "iv": Uint8Array.new(list(iv)), "additionalData": Uint8Array.new(list(aad))},
            imported,
            Uint8Array.new(list(ciphertext)),
        )
        return await self._bytes(decrypted)


def default_crypto():
    try:
        from js import crypto
        if crypto is not None and crypto.subtle is not None:
            return WebCrypto()
    except ImportError:
        pass
    return LocalCrypto()
