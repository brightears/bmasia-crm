"""Sealing for record-corrections files: only this installation can read them.

A corrections file holds names, email addresses and remote-access IDs. It reaches
production inside a one-off job's start command, which Render stores and shows, so
it must not travel in clear text. The operator's tool encrypts ("seals") it to a
public key; the private key is derived from SECRET_KEY inside the running process
and is never stored, printed or sent.

    public key   X25519, derived with HKDF from SECRET_KEY. Safe to print.
    sealing      a throw-away X25519 key per file, HKDF-SHA256, ChaCha20-Poly1305.
    journal      the undo values of sensitive changes are sealed the same way before
                 they are stored in the audit log.
    plan hash    HMAC-SHA256 with a key derived from SECRET_KEY, so a hash in a log
                 cannot be used to test guesses of a short ID.

Changing SECRET_KEY makes earlier sealed files and sealed undo values unreadable.
Keys anybody can know are refused: the built-in development key, the samples in this
repository and anything short or repetitive.
"""
import base64
import hashlib
import hmac
import json
import re
import zlib

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.conf import settings

SEALED_FORMAT = 'record-corrections-sealed/v1'
_INFO = b'bmasia-crm/record-corrections/v1/'
_MAX_PLAIN_BYTES = 20_000_000
_MIN_SECRET_CHARS = 32
# .env.example, README.md and similar files show keys such as "your-secret-key-here".
_SAMPLE_KEY = re.compile(r'your.?secret|django.?(insecure|secret)|change.?(me|this)|replace.?(me|this|with)|example',
                         re.IGNORECASE)


class SealError(Exception):
    """A short reason that never contains file content."""


def _derive(material, purpose):
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_INFO + purpose).derive(material)


def _secret():
    secret = settings.SECRET_KEY  # Django itself refuses an empty one
    if secret == getattr(settings, '_BUILTIN_SECRET_KEY', None) or _SAMPLE_KEY.search(secret) \
            or len(secret) < _MIN_SECRET_CHARS or len(set(secret)) < 10:
        raise SealError('SECRET_KEY is not set to a private key (the built-in key, a sample from the repository or '
                        f'fewer than {_MIN_SECRET_CHARS} characters); sealing is not possible')
    return secret.encode()


def _private_key():
    return X25519PrivateKey.from_private_bytes(_derive(_secret(), b'x25519'))


def _raw(public_key):
    return public_key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def _key_id(raw_public):
    return hashlib.sha256(raw_public).hexdigest()[:12]


def public_key():
    """(base64 public key, short key id)."""
    raw = _raw(_private_key().public_key())
    return base64.b64encode(raw).decode(), _key_id(raw)


def _cipher(shared, ephemeral_raw, recipient_raw):
    # One key per throw-away key, so a fixed nonce is never used twice with the same key.
    return ChaCha20Poly1305(_derive(shared + ephemeral_raw + recipient_raw, b'file'))


def seal(payload, public_b64=None):
    """Seal a JSON value to a public key (default: this installation's own)."""
    recipient_raw = base64.b64decode(public_b64 or public_key()[0])
    ephemeral = X25519PrivateKey.generate()
    ephemeral_raw = _raw(ephemeral.public_key())
    shared = ephemeral.exchange(X25519PublicKey.from_public_bytes(recipient_raw))
    plain = zlib.compress(json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode(), 9)
    box = _cipher(shared, ephemeral_raw, recipient_raw).encrypt(b'\0' * 12, plain, SEALED_FORMAT.encode())
    return {'format': SEALED_FORMAT, 'key_id': _key_id(recipient_raw),
            'box': base64.b64encode(ephemeral_raw + box).decode()}


def unseal(sealed):
    """The JSON value inside a sealed object. Raises SealError without quoting any content."""
    if not isinstance(sealed, dict) or set(sealed) != {'format', 'key_id', 'box'} \
            or sealed['format'] != SEALED_FORMAT:
        raise SealError('not a sealed record-corrections file')
    private = _private_key()
    recipient_raw = _raw(private.public_key())
    if sealed['key_id'] != _key_id(recipient_raw):
        raise SealError('sealed for another key; read the public key again and seal the file again')
    try:
        raw = base64.b64decode(sealed['box'], validate=True)
        shared = private.exchange(X25519PublicKey.from_public_bytes(raw[:32]))
        plain = _cipher(shared, raw[:32], recipient_raw).decrypt(b'\0' * 12, raw[32:], SEALED_FORMAT.encode())
        unzip = zlib.decompressobj()
        text = unzip.decompress(plain, _MAX_PLAIN_BYTES)
        if unzip.unconsumed_tail:
            raise SealError('the sealed file is too large')
        return json.loads(text)
    except (InvalidTag, ValueError, TypeError, zlib.error):
        raise SealError('the sealed file is damaged') from None


def keyed_hash(value):
    """HMAC-SHA256 of a JSON value, as hex."""
    canonical = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    return hmac.new(_derive(_secret(), b'plan'), canonical, hashlib.sha256).hexdigest()
