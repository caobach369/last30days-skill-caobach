"""Chrome cookie extraction for macOS and Windows.

Extracts cookies from Chrome's encrypted SQLite database using only stdlib
modules plus platform CLIs/runtime already expected by the skill.

Chrome on macOS uses v10 encryption (AES-128-CBC with Keychain-stored key).
This is NOT affected by Windows App-Bound Encryption (v20).
"""

import base64
import hashlib
import json
import logging
import os
import platform
import shutil
import sqlite3
import subprocess
import tempfile
import ctypes
from ctypes import wintypes
from pathlib import Path
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

# Chrome cookie DB location on macOS
CHROME_COOKIES_DB = Path.home() / "Library" / "Application Support" / "Google" / "Chrome" / "Default" / "Cookies"

# Chrome v10 encryption constants
CHROME_SALT = b"saltysalt"
CHROME_PBKDF2_ITERATIONS = 1003
CHROME_KEY_LENGTH = 16
# IV is 16 space characters (0x20)
CHROME_IV_HEX = "20" * 16

WINDOWS_CHROME_ROOT = Path.home() / "AppData" / "Local" / "Google" / "Chrome" / "User Data"


class DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_byte)),
    ]


def _copy_db_to_temp(db_path: Path) -> Optional[Path]:
    """Copy a browser cookie DB to a temp file for safe querying."""
    tmp_fd = None
    tmp_path = None
    try:
        tmp_fd, tmp_path = tempfile.mkstemp(suffix=".sqlite")
        shutil.copy2(str(db_path), tmp_path)
        return Path(tmp_path)
    except PermissionError:
        logger.info("Chrome cookies DB is locked or in use: %s", db_path)
        if tmp_path:
            Path(tmp_path).unlink(missing_ok=True)
        return None
    except Exception as e:
        logger.info("Failed to copy Chrome cookies database: %s", e)
        if tmp_path:
            Path(tmp_path).unlink(missing_ok=True)
        return None
    finally:
        if tmp_fd is not None:
            os.close(tmp_fd)


def _get_chrome_encryption_key() -> Optional[bytes]:
    """Retrieve Chrome's encryption passphrase from macOS Keychain.

    Calls `security find-generic-password` which may trigger a system dialog
    on first access.

    Returns the raw passphrase bytes, or None on failure.
    """
    try:
        result = subprocess.run(
            ["security", "find-generic-password", "-w", "-s", "Chrome Safe Storage"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode != 0:
            logger.info("Chrome Keychain access denied or Chrome not installed: %s", result.stderr.strip())
            return None
        passphrase = result.stdout.strip()
        if not passphrase:
            logger.info("Chrome Keychain returned empty passphrase")
            return None
        return passphrase.encode("utf-8")
    except FileNotFoundError:
        logger.info("'security' command not found — not on macOS?")
        return None
    except subprocess.TimeoutExpired:
        logger.info("Chrome Keychain access timed out")
        return None
    except Exception as e:
        logger.info("Failed to get Chrome encryption key: %s", e)
        return None


def _derive_aes_key(passphrase: bytes) -> bytes:
    """Derive 16-byte AES key from Chrome's Keychain passphrase via PBKDF2."""
    return hashlib.pbkdf2_hmac(
        "sha1",
        passphrase,
        CHROME_SALT,
        CHROME_PBKDF2_ITERATIONS,
        dklen=CHROME_KEY_LENGTH,
    )


def _build_data_blob(data: bytes) -> tuple[DATA_BLOB, ctypes.Array]:
    """Create a Windows DATA_BLOB from bytes and keep the buffer alive."""
    buffer = ctypes.create_string_buffer(data, len(data))
    blob = DATA_BLOB(
        cbData=len(data),
        pbData=ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)),
    )
    return blob, buffer


def _crypt_unprotect_data_windows(data: bytes) -> Optional[bytes]:
    """Decrypt DPAPI-protected bytes on Windows."""
    if os.name != "nt":
        return None

    in_blob, _in_buffer = _build_data_blob(data)
    out_blob = DATA_BLOB()

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32

    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        0,
        ctypes.byref(out_blob),
    )
    if not ok:
        return None

    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(out_blob.pbData, wintypes.HLOCAL))


def _iter_windows_cookie_dbs(root: Path) -> Iterable[Path]:
    """Yield candidate Chrome profile cookie databases on Windows."""
    candidates = [root / "Default" / "Network" / "Cookies"]
    for profile_dir in sorted(root.glob("Profile *")):
        candidates.append(profile_dir / "Network" / "Cookies")
    for candidate in candidates:
        if candidate.is_file():
            yield candidate


def _get_windows_chrome_master_key(root: Path) -> Optional[bytes]:
    """Read and decrypt Chrome's Windows master key from Local State."""
    local_state = root / "Local State"
    if not local_state.is_file():
        logger.info("Chrome Local State not found at %s", local_state)
        return None

    try:
        data = json.loads(local_state.read_text(encoding="utf-8"))
        encrypted_key_b64 = data.get("os_crypt", {}).get("encrypted_key")
        if not encrypted_key_b64:
            return None
        encrypted_key = base64.b64decode(encrypted_key_b64)
        if encrypted_key.startswith(b"DPAPI"):
            encrypted_key = encrypted_key[5:]
        return _crypt_unprotect_data_windows(encrypted_key)
    except Exception as e:
        logger.info("Failed to read Chrome Local State: %s", e)
        return None


def _decrypt_windows_aes_gcm_value(encrypted_value: bytes, master_key: bytes) -> Optional[str]:
    """Decrypt a Windows Chrome v10/v11 cookie using Node's AES-GCM."""
    if not shutil.which("node"):
        logger.info("Node.js not found — cannot decrypt Windows Chrome cookies")
        return None

    nonce = encrypted_value[3:15]
    payload = encrypted_value[15:]
    if not nonce or len(payload) <= 16:
        return None

    script = (
        "const crypto=require('crypto');"
        "const [key,nonce,payload]=process.argv.slice(1).map(v=>Buffer.from(v,'base64'));"
        "const tag=payload.subarray(payload.length-16);"
        "const enc=payload.subarray(0,payload.length-16);"
        "const decipher=crypto.createDecipheriv('aes-256-gcm',key,nonce);"
        "decipher.setAuthTag(tag);"
        "const out=Buffer.concat([decipher.update(enc),decipher.final()]);"
        "process.stdout.write(out.toString('utf8'));"
    )

    try:
        result = subprocess.run(
            [
                "node",
                "-e",
                script,
                base64.b64encode(master_key).decode("ascii"),
                base64.b64encode(nonce).decode("ascii"),
                base64.b64encode(payload).decode("ascii"),
            ],
            capture_output=True,
            timeout=10,
        )
        if result.returncode != 0:
            logger.debug("Node AES-GCM decryption failed: %s", result.stderr.decode(errors="replace").strip())
            return None
        return result.stdout.decode("utf-8", errors="replace")
    except Exception as e:
        logger.debug("Windows Chrome cookie decryption error: %s", e)
        return None


def _decrypt_windows_cookie_value(encrypted_value: bytes, master_key: bytes) -> Optional[str]:
    """Decrypt a Windows Chrome cookie value from the encrypted_value column."""
    if not encrypted_value:
        return None

    if encrypted_value[:3] in (b"v10", b"v11"):
        return _decrypt_windows_aes_gcm_value(encrypted_value, master_key)

    decrypted = _crypt_unprotect_data_windows(encrypted_value)
    if decrypted is None:
        return None
    return decrypted.decode("utf-8", errors="replace")


def _decrypt_v10_value(encrypted_value: bytes, aes_key: bytes, db_version: int) -> Optional[str]:
    """Decrypt a Chrome v10-encrypted cookie value.

    Uses system openssl CLI for AES-128-CBC decryption (zero pip deps).
    For Chrome 130+ (db_version >= 24), strips 32-byte SHA-256 prefix after decryption.

    Returns decrypted string or None on failure.
    """
    # Strip the 'v10' prefix
    ciphertext = encrypted_value[3:]
    if not ciphertext:
        return None

    hex_key = aes_key.hex()

    try:
        result = subprocess.run(
            [
                "openssl", "enc", "-aes-128-cbc", "-d",
                "-K", hex_key,
                "-iv", CHROME_IV_HEX,
                "-nopad",
            ],
            input=ciphertext,
            capture_output=True,
            timeout=5,
        )
        if result.returncode != 0:
            logger.debug("openssl decryption failed: %s", result.stderr.decode(errors="replace").strip())
            return None

        decrypted = result.stdout
        if not decrypted:
            return None

        # Remove PKCS7 padding
        decrypted = _remove_pkcs7_padding(decrypted)
        if decrypted is None:
            return None

        # Chrome 130+ (db version >= 24): strip 32-byte SHA-256 prefix
        if db_version >= 24 and len(decrypted) > 32:
            decrypted = decrypted[32:]

        return decrypted.decode("utf-8", errors="replace")

    except FileNotFoundError:
        logger.info("openssl not found — cannot decrypt Chrome cookies")
        return None
    except subprocess.TimeoutExpired:
        logger.info("openssl decryption timed out")
        return None
    except Exception as e:
        logger.debug("Chrome cookie decryption error: %s", e)
        return None


def _remove_pkcs7_padding(data: bytes) -> Optional[bytes]:
    """Remove PKCS7 padding from decrypted data.

    The last byte indicates the number of padding bytes added.
    All padding bytes must have the same value.

    Returns unpadded data or None if padding is invalid.
    """
    if not data:
        return None
    pad_len = data[-1]
    if pad_len < 1 or pad_len > 16:
        return None
    # Verify all padding bytes match
    if data[-pad_len:] != bytes([pad_len]) * pad_len:
        return None
    return data[:-pad_len]


def _get_db_version(cursor: sqlite3.Cursor) -> int:
    """Get Chrome cookie database version from the meta table.

    Returns 0 if meta table doesn't exist or version can't be read.
    """
    try:
        cursor.execute("SELECT value FROM meta WHERE key = 'version'")
        row = cursor.fetchone()
        if row:
            return int(row[0])
    except Exception:
        pass
    return 0


def extract_chrome_cookies_macos(domain: str, cookie_names: list[str]) -> Optional[dict[str, str]]:
    """Extract cookies from Chrome on macOS.

    Copies the locked Cookies database to a temp file, reads specified cookies,
    and decrypts v10-encrypted values using the Keychain-stored key.

    Args:
        domain: Cookie domain to match (e.g., ".twitter.com", ".x.com")
        cookie_names: List of cookie names to extract

    Returns:
        Dict mapping cookie name to decrypted value, or None on failure.
        Only includes cookies that were successfully found and decrypted.
    """
    if not CHROME_COOKIES_DB.exists():
        logger.info("Chrome cookies database not found at %s", CHROME_COOKIES_DB)
        return None

    # Get encryption key from Keychain
    passphrase = _get_chrome_encryption_key()
    aes_key = _derive_aes_key(passphrase) if passphrase else None

    # Copy DB to temp file (Chrome locks the original)
    tmp_db_path = _copy_db_to_temp(CHROME_COOKIES_DB)
    if tmp_db_path is None:
        return None

    try:
        conn = sqlite3.connect(str(tmp_db_path))
        cursor = conn.cursor()

        db_version = _get_db_version(cursor)
        logger.debug("Chrome cookie DB version: %d", db_version)

        # Build query with placeholders for cookie names
        placeholders = ",".join("?" for _ in cookie_names)
        query = (
            f"SELECT name, value, encrypted_value FROM cookies "
            f"WHERE host_key LIKE ? AND name IN ({placeholders})"
        )
        # Use LIKE for domain matching (e.g., %.twitter.com matches .twitter.com)
        params = [f"%{domain}"] + list(cookie_names)
        cursor.execute(query, params)

        results: dict[str, str] = {}
        for name, value, encrypted_value in cursor.fetchall():
            # Prefer unencrypted value if present
            if value:
                results[name] = value
                continue

            # Handle encrypted value
            if encrypted_value and encrypted_value[:3] == b"v10":
                if aes_key is None:
                    logger.debug("Skipping encrypted cookie %s — no Keychain access", name)
                    continue
                decrypted = _decrypt_v10_value(encrypted_value, aes_key, db_version)
                if decrypted:
                    results[name] = decrypted
                else:
                    logger.debug("Failed to decrypt cookie %s", name)
            elif encrypted_value:
                # Unknown encryption version
                logger.debug("Unknown encryption for cookie %s (prefix: %r)", name, encrypted_value[:3])

        conn.close()

        if not results:
            logger.info("No matching cookies found in Chrome for domain %s", domain)
            return None

        return results

    except sqlite3.Error as e:
        logger.info("Failed to read Chrome cookies database: %s", e)
        return None
    except Exception as e:
        logger.info("Unexpected error reading Chrome cookies: %s", e)
        return None
    finally:
        try:
            tmp_db_path.unlink(missing_ok=True)
        except Exception:
            pass


def extract_chrome_cookies_windows(domain: str, cookie_names: list[str]) -> Optional[dict[str, str]]:
    """Extract cookies from Chrome on Windows.

    Chrome stores encrypted cookie values in the Cookies SQLite database and the
    master key in Local State. The DB is often locked while Chrome is running,
    so this works best when Chrome is fully closed.
    """
    if platform.system() != "Windows":
        return None
    if not WINDOWS_CHROME_ROOT.is_dir():
        logger.info("Chrome user data directory not found at %s", WINDOWS_CHROME_ROOT)
        return None

    master_key = _get_windows_chrome_master_key(WINDOWS_CHROME_ROOT)
    if master_key is None:
        logger.info("Failed to obtain Chrome Windows master key")
        return None

    placeholders = ",".join("?" for _ in cookie_names)
    query = (
        f"SELECT name, value, encrypted_value FROM cookies "
        f"WHERE host_key LIKE ? AND name IN ({placeholders})"
    )
    params = [f"%{domain}"] + list(cookie_names)

    for db_path in _iter_windows_cookie_dbs(WINDOWS_CHROME_ROOT):
        tmp_db_path = _copy_db_to_temp(db_path)
        if tmp_db_path is None:
            continue

        try:
            conn = sqlite3.connect(str(tmp_db_path))
            cursor = conn.cursor()
            cursor.execute(query, params)

            results: dict[str, str] = {}
            for name, value, encrypted_value in cursor.fetchall():
                if value:
                    results[name] = value
                    continue
                decrypted = _decrypt_windows_cookie_value(encrypted_value, master_key)
                if decrypted:
                    results[name] = decrypted

            conn.close()

            if results:
                return results
        except sqlite3.Error as e:
            logger.info("Failed to read Chrome cookies database: %s", e)
        except Exception as e:
            logger.info("Unexpected error reading Chrome cookies: %s", e)
        finally:
            try:
                tmp_db_path.unlink(missing_ok=True)
            except Exception:
                pass

    return None
