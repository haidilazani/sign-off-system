"""The encrypted store. Everything the hub keeps goes through here, and only ciphertext reaches the disk.

    username + password --Argon2id--> key-encryption key --unwraps--> master key --HKDF--> wrap key --> object keys

There is one account, the owner's, made together with the vault. Its name is part of the key, so a wrong name
and a wrong password fail in the same way, and it is on disk only inside the seal around the master key.

One file per object: a fixed header, the sealed meta, the sealed data.
- Each object has its own random key, replaced whenever its data is. Every seal draws a fresh 96-bit nonce.
- Every seal is bound to its object id and its part. The meta is also bound to the seal of the data, so a
  file, a part or an older version of a part cannot stand in for another.
- Lengths and KDF settings read from disk are checked before anything is allocated or computed from them.

One damaged object never blocks the rest: list() leaves it out, damaged() names it, delete() removes it.

Not covered: putting back an older copy of a whole file, or deleting files. Neither can be seen from the
files alone.
"""
import errno
import json
import math
import os
import re
import secrets
import shutil
import stat
import struct
import tempfile
import threading
import time
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MIN_PASSWORD = 10
MAX_PASSWORD = 1024
MAX_USERNAME = 64
NAME_BYTES = 4 * MAX_USERNAME  # the sealed name is filled up to this, so the file does not tell its length
MAX_DATA = 256 * 1024 * 1024
MAX_META = 1024 * 1024
MAX_KEY_FILE = 4096
FREE_ATTEMPTS = 3
MAX_WAIT_S = 300
RESERVED = {"id", "kind", "created"}

MAGIC = b"KHV1"
TAG = 16
# magic, key nonce, sealed key, meta nonce, meta length, data nonce, data length, data tag
HEAD = struct.Struct(">4s12s48s12sI12sQ16s")
OBJECT_ID = re.compile(r"[0-9a-f]{32}")


class VaultError(Exception):
    """Every message is safe to show: no content, no username, no password, no path."""


class WrongPassword(VaultError):
    pass


class Locked(VaultError):
    pass


class Tampered(VaultError):
    pass


class NotFound(VaultError):
    pass


class TooManyAttempts(VaultError):
    def __init__(self, wait_s: float):
        super().__init__(f"Too many wrong attempts. Wait {math.ceil(wait_s)} seconds.")
        self.wait_s = wait_s


@dataclass(frozen=True)
class KdfParams:
    iterations: int = 3
    lanes: int = 4
    memory_kib: int = 131072

    def acceptable(self) -> bool:
        """An upper limit on each, so an altered key file cannot make unlocking eat the computer."""
        whole = all(type(v) is int for v in (self.iterations, self.lanes, self.memory_kib))
        return (whole and 1 <= self.iterations <= 16 and 1 <= self.lanes <= 16
                and 8 * self.lanes <= self.memory_kib <= 1024 * 1024)


def write_atomic(path: Path, *chunks: bytes, replace: bool = True) -> None:
    """All or nothing, readable by this user only. With replace=False an existing file is an error."""
    fd, temp = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)  # created 0600
    try:
        with os.fdopen(fd, "wb") as f:
            for chunk in chunks:
                f.write(chunk)
            f.flush()
            os.fsync(f.fileno())
        if replace:
            os.replace(temp, path)
        elif os.name == "nt":
            os.rename(temp, path)  # refuses to overwrite on Windows, but not elsewhere
        else:
            os.link(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)
    if os.name != "nt":
        folder = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(folder)  # makes the new name survive a power cut
        finally:
            os.close(folder)


def _hkdf(key: bytes, info: bytes) -> bytes:
    return HKDF(algorithm=SHA256(), length=32, salt=None, info=info).derive(key)


def _seal(key: bytes, plain: bytes, aad: bytes) -> tuple[bytes, bytes]:
    nonce = secrets.token_bytes(12)
    return nonce, AESGCM(key).encrypt(nonce, plain, aad)


def _open(key: bytes, nonce: bytes, sealed: bytes, aad: bytes) -> bytes:
    try:
        return AESGCM(key).decrypt(nonce, sealed, aad)
    except InvalidTag:
        raise Tampered("A stored item was altered or damaged") from None


def _aad(part: bytes, obj_id: str, *rest: bytes) -> bytes:
    return b"|".join([MAGIC, part, obj_id.encode(), *rest])


def _encode_meta(kind: str, created: float, meta: dict) -> bytes:
    if RESERVED & meta.keys():
        raise VaultError("Meta cannot set id, kind or created")
    try:
        plain = json.dumps({"kind": kind, "created": created, "meta": meta}, allow_nan=False).encode()
    except (TypeError, ValueError, RecursionError):
        raise VaultError("Meta must be plain JSON values") from None
    if len(plain) + TAG > MAX_META:
        raise VaultError("Meta is too large")
    return plain


@dataclass
class _Sealed:
    """An object file whose meta has been opened and checked. `data` stays sealed."""
    key: bytes
    wrapped: tuple[bytes, bytes]
    info: dict
    data_nonce: bytes
    data_tag: bytes
    data: bytes


class Vault:
    """One lock covers every operation, so lock() waits for a running put or get and none can start after it."""

    def __init__(self, folder: Path, kdf: KdfParams = KdfParams(), clock=time.time):
        self._folder = Path(folder)
        self._objects = self._folder / "objects"
        self._key_file = self._folder / "key.json"
        self._attempts_file = self._folder / "attempts.json"
        self._kdf, self._clock = kdf, clock
        self._mutex = threading.RLock()
        self._master = None  # a bytearray while unlocked, so that lock() can overwrite it
        self._wrap = None
        self._owner = None
        self._last_created = 0.0
        self._seen: dict[str, tuple[tuple, bool]] = {}  # id: (file version, readable), as last checked in full

    # --- opening and closing

    @property
    def exists(self) -> bool:
        return self._key_file.exists()

    @property
    def unlocked(self) -> bool:
        return self._master is not None

    @property
    def owner(self) -> str | None:
        """The username as it was typed when the vault was made. Unknown while locked."""
        return self._owner

    def create(self, username: str, password: str) -> None:
        with self._mutex:
            if self.exists:
                raise VaultError("There is already a vault here")
            if self._objects.is_dir() and any(self._objects.iterdir()):  # a new key could never open these
                raise VaultError("There are stored items here, but their key file is missing")
            name = self._clean_name(username)
            if name is None:
                raise VaultError(f"The username needs 1 to {MAX_USERNAME} characters and no control characters")
            secret = self._new_secret(name, password)
            content = secrets.token_bytes(32) + name.encode().ljust(NAME_BYTES, b"\0")
            try:
                self._prepare_folders()
                self._write_key_file(secret, content, replace=False)
            except FileExistsError:
                raise VaultError("There is already a vault here") from None
            except OSError:
                raise VaultError("The vault could not be written") from None
            self._keep(content)

    def unlock(self, username: str, password: str) -> int:
        with self._mutex:
            failed, content = self._open_key_file(username, password)
            try:
                self._prepare_folders()
            except OSError:
                raise VaultError("The vault could not be opened") from None
            self._keep(content)
            return failed

    def change_password(self, current: str, new: str) -> None:
        """Seals the same master key again, so no stored item changes. Older copies of the key file keep working
        with the older password."""
        with self._mutex:
            self._need_unlocked()
            secret = self._new_secret(self._owner, new)
            _, content = self._open_key_file(self._owner, current)
            try:
                self._write_key_file(secret, content, replace=True)
            except OSError:  # it may have failed just after the file was replaced
                raise VaultError("The new password could not be saved. Keep the old one too until you have "
                                 "signed in again") from None

    def lock(self) -> None:
        with self._mutex:
            for key in (self._master, self._wrap):
                if key is not None:
                    key[:] = bytes(len(key))  # best effort: Python and OpenSSL may hold other copies
            self._master = self._wrap = self._owner = None

    def derive_key(self, label: str) -> bytes:
        with self._mutex:
            self._need_unlocked()
            return _hkdf(self._master, b"label|" + label.encode())

    # --- objects

    def put(self, kind: str, data: bytes, meta: dict | None = None) -> str:
        with self._mutex:
            self._need_unlocked()
            obj_id = secrets.token_hex(16)
            # Always later than the one before, so "oldest first" holds even within one clock tick
            created = max(float(self._clock()), math.nextafter(self._last_created, math.inf))
            self._write_new(obj_id, _encode_meta(kind, created, meta or {}), data)
            self._last_created = created
            return obj_id

    def get(self, obj_id: str) -> bytes:
        with self._mutex:
            version = self._version(obj_id)
            try:
                item = self._read(obj_id, with_data=True)
                data = _open(item.key, item.data_nonce, item.data + item.data_tag, _aad(b"data", obj_id))
            except Tampered:
                self._seen[obj_id] = version, False
                raise
            self._seen[obj_id] = version, True
            return data

    def info(self, obj_id: str) -> dict:
        with self._mutex:
            return self._read(obj_id, with_data=False).info

    def list(self, kind: str | None = None) -> list[dict]:
        """Damaged objects are left out; damaged() finds them."""
        found = []
        with self._mutex:
            for obj_id in self._ids():
                if self._seen.get(obj_id) == (self._version(obj_id), False):
                    continue  # its meta may be fine, but its data is not
                try:
                    found.append(self._read(obj_id, with_data=False).info)
                except (Tampered, NotFound):
                    continue
        return sorted((i for i in found if kind is None or i["kind"] == kind), key=lambda i: i["created"])

    def damaged(self) -> list[str]:
        """Ids of objects that can no longer be read, data included. Unchanged files are not read again."""
        with self._mutex:
            ids = self._ids()
        bad = []
        for obj_id in ids:
            with self._mutex:  # taken per object, so a large vault does not hold everyone else up
                self._need_unlocked()
                version, readable = self._seen.get(obj_id, (None, False))
                if version is None or version != self._version(obj_id):
                    try:
                        self.get(obj_id)
                        readable = True
                    except Tampered:
                        readable = False
                    except NotFound:  # deleted meanwhile
                        continue
                if not readable:
                    bad.append(obj_id)
        return sorted(bad)

    def update(self, obj_id: str, *, data: bytes | None = None, meta: dict | None = None) -> None:
        with self._mutex:
            item = self._read(obj_id, with_data=data is None)
            old = {k: v for k, v in item.info.items() if k not in RESERVED}
            plain = _encode_meta(item.info["kind"], item.info["created"], {**old, **(meta or {})})
            if data is not None:
                self._write_new(obj_id, plain, data)
            else:
                self._write(obj_id, item.key, item.wrapped, plain, item.data_nonce, item.data, item.data_tag)

    def delete(self, obj_id: str) -> None:
        with self._mutex:
            self._need_unlocked()
            if not self._valid(obj_id):
                return
            path = self._objects / obj_id
            self._seen.pop(obj_id, None)
            try:
                if path.is_dir() and not path.is_symlink():  # not ours, but it must be removable
                    shutil.rmtree(path)
                else:
                    path.unlink(missing_ok=True)
            except OSError:
                raise VaultError("The item could not be deleted") from None

    # --- object files

    @staticmethod
    def _valid(obj_id) -> bool:
        """Ids come from web requests. Only the exact form can become a file name."""
        return isinstance(obj_id, str) and OBJECT_ID.fullmatch(obj_id) is not None

    def _ids(self) -> list[str]:
        self._need_unlocked()
        try:
            return [n for n in os.listdir(self._objects) if OBJECT_ID.fullmatch(n)]
        except OSError:
            raise VaultError("The vault could not be read") from None

    def _version(self, obj_id: str) -> tuple:
        """Changes whenever the file does: the change time cannot be set back by a program."""
        try:
            s = (self._objects / obj_id).lstat() if self._valid(obj_id) else None
        except OSError:
            s = None
        return (s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns) if s else ()

    def _write_new(self, obj_id: str, meta: bytes, data: bytes) -> None:
        if len(data) > MAX_DATA:
            raise VaultError("The item is too large")
        key = secrets.token_bytes(32)
        wrapped = _seal(self._wrap, key, _aad(b"key", obj_id))
        nonce, sealed = _seal(key, data, _aad(b"data", obj_id))
        self._write(obj_id, key, wrapped, meta, nonce, memoryview(sealed)[:-TAG], sealed[-TAG:])

    def _write(self, obj_id, key, wrapped, meta, data_nonce, data, data_tag) -> None:
        meta_nonce, sealed = _seal(key, meta, _aad(b"meta", obj_id, data_nonce, data_tag))
        head = HEAD.pack(MAGIC, *wrapped, meta_nonce, len(sealed), data_nonce, len(data), data_tag)
        try:
            write_atomic(self._objects / obj_id, head, sealed, data)
        except OSError:
            raise VaultError("The item could not be stored") from None

    def _read(self, obj_id: str, *, with_data: bool) -> _Sealed:
        self._need_unlocked()
        if not self._valid(obj_id):
            raise NotFound("No such item")
        path = self._objects / obj_id
        damaged = Tampered("A stored item was altered or damaged")
        try:
            found = path.lstat()
            if not stat.S_ISREG(found.st_mode):  # a link or a pipe was put in its place
                raise damaged
            with open(path, "rb") as f:
                head = f.read(HEAD.size)
                if len(head) != HEAD.size:
                    raise damaged
                magic, key_nonce, sealed_key, meta_nonce, meta_len, data_nonce, data_len, data_tag = \
                    HEAD.unpack(head)
                if (magic != MAGIC or not TAG <= meta_len <= MAX_META or data_len > MAX_DATA
                        or found.st_size != HEAD.size + meta_len + data_len):
                    raise damaged
                sealed_meta = f.read(meta_len)
                data = f.read(data_len) if with_data else b""
        except FileNotFoundError:
            raise NotFound("No such item") from None
        except OSError as e:
            if e.errno in (errno.EACCES, errno.EPERM, errno.EIO):  # made unreadable, or a bad disk sector
                raise damaged from None
            raise VaultError("The item could not be read") from None  # may pass, so it must not count as damaged
        key = _open(self._wrap, key_nonce, sealed_key, _aad(b"key", obj_id))
        plain = json.loads(_open(key, meta_nonce, sealed_meta, _aad(b"meta", obj_id, data_nonce, data_tag)))
        info = {**plain["meta"], "id": obj_id, "kind": plain["kind"], "created": plain["created"]}
        return _Sealed(key, (key_nonce, sealed_key), info, data_nonce, data_tag, data)

    # --- keys and the account

    def _need_unlocked(self) -> None:
        if self._master is None:
            raise Locked("The vault is locked")

    def _keep(self, content: bytes) -> None:
        self._master = bytearray(content[:32])
        self._wrap = bytearray(_hkdf(content[:32], b"wrap"))
        self._owner = content[32:].rstrip(b"\0").decode()

    def _prepare_folders(self) -> None:
        for folder in (self._folder, self._objects):
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            folder.chmod(0o700)
        for folder in (self._folder, self._objects):
            for leftover in folder.glob(".tmp-*"):  # from a write that was cut off
                leftover.unlink(missing_ok=True)

    @staticmethod
    def _clean_name(username: str) -> str | None:
        """The spelling to show. Invisible characters are refused: the owner could not type them again."""
        name = unicodedata.normalize("NFC", username.strip())
        if not 1 <= len(name) <= MAX_USERNAME or any(unicodedata.category(c) in ("Cc", "Cf", "Cs") for c in name):
            return None
        return name

    @staticmethod
    def _clean_password(password: str) -> bytes | None:
        """The same accents can be typed as different characters on different keyboards."""
        try:
            clean = unicodedata.normalize("NFC", password).encode()
        except UnicodeEncodeError:  # its message would quote the password
            return None
        return clean if len(clean) <= MAX_PASSWORD else None

    @staticmethod
    def _secret(name: str, password: bytes) -> bytes:
        """What the key is made from. The length in front marks where the name ends and the password starts."""
        folded = unicodedata.normalize("NFC", name.casefold()).encode()
        return struct.pack(">I", len(folded)) + folded + password

    def _new_secret(self, name: str, password: str) -> bytes:
        clean = self._clean_password(password)
        if clean is None:
            raise VaultError("The password is too long or has invalid characters")
        if len(clean.decode()) < MIN_PASSWORD:
            raise VaultError(f"The password needs at least {MIN_PASSWORD} characters")
        return self._secret(name, clean)

    @staticmethod
    def _stretch(secret: bytes, salt: bytes, p: KdfParams) -> bytes:
        try:
            return Argon2id(salt=salt, length=32, iterations=p.iterations, lanes=p.lanes,
                            memory_cost=p.memory_kib).derive(secret)
        except MemoryError:
            raise VaultError("Not enough free memory to open the vault") from None

    @staticmethod
    def _key_aad(salt: bytes, p: KdfParams) -> bytes:
        return MAGIC + b"|master|" + salt + struct.pack(">III", p.iterations, p.lanes, p.memory_kib)

    def _open_key_file(self, username: str, password: str) -> tuple[int, bytes]:
        """(failed attempts before this one, the master key and the name). Every guess goes through here."""
        params, salt, nonce, sealed = self._read_key_file()
        failed, last = self._read_attempts()
        wait = self._wait(failed, last)
        if wait > 0:
            raise TooManyAttempts(wait)
        # Counted before the check, so killing the program halfway does not give a free guess
        self._write_attempts(failed + 1)
        name, clean = self._clean_name(username), self._clean_password(password)
        try:
            if name is None or clean is None:
                raise InvalidTag
            content = AESGCM(self._stretch(self._secret(name, clean), salt, params)).decrypt(
                nonce, sealed, self._key_aad(salt, params))
        except InvalidTag:
            raise WrongPassword("Wrong username or password") from None
        self._write_attempts(0)
        return failed, content

    def _write_key_file(self, secret: bytes, content: bytes, *, replace: bool) -> None:
        if not self._kdf.acceptable():
            raise VaultError("The key settings are out of range")
        salt = secrets.token_bytes(16)
        nonce, sealed = _seal(self._stretch(secret, salt, self._kdf), content, self._key_aad(salt, self._kdf))
        fields = {"version": 2, **asdict(self._kdf), "salt": salt.hex(), "nonce": nonce.hex(), "key": sealed.hex()}
        write_atomic(self._key_file, json.dumps(fields).encode(), replace=replace)

    def _read_key_file(self) -> tuple[KdfParams, bytes, bytes, bytes]:
        damaged = Tampered("The vault's key file was altered or damaged")
        try:
            raw = self._read_small(self._key_file)
        except FileNotFoundError:
            raise VaultError("There is no vault here yet") from None
        except OSError:
            raise VaultError("The vault could not be read") from None
        try:
            h = json.loads(raw)
            params = KdfParams(h["iterations"], h["lanes"], h["memory_kib"])
            salt, nonce, sealed = (bytes.fromhex(h[k]) for k in ("salt", "nonce", "key"))
            version = h["version"]
        except (ValueError, KeyError, TypeError, RecursionError):
            raise damaged from None
        lengths = len(salt), len(nonce), len(sealed)
        if version != 2 or not params.acceptable() or lengths != (16, 12, 32 + NAME_BYTES + TAG):
            raise damaged
        return params, salt, nonce, sealed

    @staticmethod
    def _read_small(path: Path) -> bytes:
        with open(path, "rb") as f:
            return f.read(MAX_KEY_FILE)  # a longer file is cut, and then does not parse

    # --- slowing down guesses made through the hub (someone with the files can guess elsewhere)

    def _wait(self, failed: int, last: float) -> float:
        if failed < FREE_ATTEMPTS:
            return 0.0
        delay = min(MAX_WAIT_S, 2.0 ** min(failed - FREE_ATTEMPTS + 1, 30))
        return last + delay - self._clock()

    def _read_attempts(self) -> tuple[int, float]:
        try:
            a = json.loads(self._read_small(self._attempts_file))
            failed, last = a["failed"], float(a["last"])
            if type(failed) is not int or failed < 0 or not math.isfinite(last):
                raise ValueError
            now = float(self._clock())
            if last > now:  # the clock was set back; start the wait again rather than sit it out
                self._write_attempts(failed)
            return failed, min(last, now)
        except FileNotFoundError:
            return 0, 0.0
        except OSError:
            raise VaultError("The vault could not be read") from None
        except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
            failed = FREE_ATTEMPTS + 8  # damaged: assume the worst, once, then count on from there
            self._write_attempts(failed)
            return failed, float(self._clock())

    def _write_attempts(self, failed: int) -> None:
        try:
            write_atomic(self._attempts_file, json.dumps({"failed": failed, "last": self._clock()}).encode())
        except OSError:
            raise VaultError("The vault could not be written") from None
