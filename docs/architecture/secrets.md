---
status: implemented
owner: core/common
last_reviewed: 2026-11-28
purpose: The secrets store interface, the local encrypted-file implementation, key generation and rotation notes.
---
# Secrets store

Tables never hold a password, API key or token directly — only a `secret://<namespace>/<name>`
reference (`core/common/secrets.py`). Values live in the secrets store, encrypted at rest, and
are never written to logs, error messages or test fixtures in plaintext.

## Reference format
`secret://<namespace>/<name>`, where both parts are lowercase letters, digits, `-`, `_` or `/`
(validated by `validate_ref`). Examples: `secret://llm/openai`, `secret://connections/conn_.../read`.

## `SecretsStore` protocol
All methods are async:
```python
class SecretsStore(Protocol):
    async def put(self, ref: str, value: str) -> None: ...
    async def get(self, ref: str) -> Secret: ...
    async def delete(self, ref: str) -> None: ...
    async def exists(self, ref: str) -> bool: ...
```
`get` of an unknown reference raises `SecretNotFound`. Values are wrapped in `Secret`, whose
`__repr__`/`__str__` always print `***`; the raw value is reachable only through `.reveal()`.
Reading a secret registers its value with `core/observability/logging.py`'s redaction filter, so
any later log line containing that exact string — however it got there — is masked to `***`.

## `LocalFileSecretsStore` (v1)
One JSON file at `SECRETS_FILE`, holding `{ref: fernet_ciphertext}`. Values are encrypted with
[Fernet](https://cryptography.io/en/latest/fernet/) using `SECRETS_MASTER_KEY`. A wrong master
key raises `SecretsDecryptError` with a message that never contains the key or the ciphertext.

- Writes are atomic: a temp file is written in the same directory, then renamed over the target
  (`os.replace`), so a crash mid-write never leaves a corrupt or partial file.
- Writes are serialized by an in-process `asyncio.Lock`, so concurrent `put`s from the same
  process don't race on the read-modify-write cycle.
- The file is created with mode `0600` on POSIX (not meaningful on Windows).

v2 replaces this with AWS Secrets Manager behind the same `SecretsStore` protocol; nothing above
the store changes.

## Generating `SECRETS_MASTER_KEY`
A Fernet key is 32 random bytes, URL-safe base64 encoded:
```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```
Put the output in `.env` as `SECRETS_MASTER_KEY=...`. Losing this key makes every stored secret
permanently unrecoverable; back it up outside the repository (it is never committed — `.env` is
git-ignored).

## Rotation (not implemented in v1)
Rotating `SECRETS_MASTER_KEY` requires decrypting every value with the old key and re-encrypting
with the new one before the old key is discarded — there is no partial-rotation state in this
design (every value is encrypted with exactly one, current, key). A future spec adds a
`rotate(old_key, new_key)` operation that does this as one atomic file rewrite, reusing the same
atomic-write mechanism `put` already uses.
