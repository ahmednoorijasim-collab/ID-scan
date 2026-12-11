"""Makes the app's signing key from a passphrase, the same key every time.

The passphrase lives only in the repository secret SIGNING_PASSPHRASE (and with
the owner). Nothing secret is stored in this repository. Same passphrase ->
same RSA key and same certificate -> every new APK installs over the old one.

usage: SIGNING_PASSPHRASE=... python3 derive_key.py <out.p12> <p12-password>
"""
import datetime, hashlib, os, sys
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12, BestAvailableEncryption
from cryptography.x509.oid import NameOID

SALT = b"com.ahmednoori.idscan/signing-key/v1"


class Stream:
    """Deterministic byte stream (SHAKE-256 in counter mode) from a seed."""
    def __init__(self, seed):
        self.seed, self.n, self.buf = seed, 0, b""

    def read(self, k):
        while len(self.buf) < k:
            self.buf += hashlib.shake_256(self.seed + self.n.to_bytes(8, "big")).digest(4096)
            self.n += 1
        out, self.buf = self.buf[:k], self.buf[k:]
        return out

    def int_below(self, lo, hi):
        span = hi - lo
        nb = (span.bit_length() + 7) // 8 + 8
        return lo + int.from_bytes(self.read(nb), "big") % span


SMALL = [p for p in range(3, 2000) if all(p % q for q in range(2, int(p ** 0.5) + 1))]


def is_probable_prime(n, s, rounds=64):
    if n < 2:
        return False
    for p in SMALL:
        if n % p == 0:
            return n == p
    d, r = n - 1, 0
    while d % 2 == 0:
        d //= 2
        r += 1
    for _ in range(rounds):
        a = s.int_below(2, n - 2)
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def gen_prime(bits, s, e):
    while True:
        c = int.from_bytes(s.read(bits // 8), "big")
        c |= (1 << (bits - 1)) | (1 << (bits - 2)) | 1   # full size, odd
        if c % e != 1 and is_probable_prime(c, s):
            return c


def main():
    phrase = os.environ.get("SIGNING_PASSPHRASE", "")
    if len(phrase) < 20:
        sys.exit("SIGNING_PASSPHRASE must be at least 20 characters")
    out, pw = sys.argv[1], sys.argv[2]
    seed = hashlib.scrypt(phrase.encode("utf-8"), salt=SALT, n=2 ** 17, r=8, p=1, maxmem=2 ** 30, dklen=64)
    s = Stream(seed)
    e = 65537
    while True:
        p, q = gen_prime(1536, s, e), gen_prime(1536, s, e)
        if p != q and (p * q).bit_length() == 3072:
            break
    if p < q:
        p, q = q, p
    n, phi = p * q, (p - 1) * (q - 1)
    d = pow(e, -1, phi)
    key = rsa.RSAPrivateNumbers(p, q, d, d % (p - 1), d % (q - 1), pow(q, -1, p),
                                rsa.RSAPublicNumbers(e, n)).private_key()
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "ID Scan"),
                      x509.NameAttribute(NameOID.COUNTRY_NAME, "IQ")])
    start = datetime.datetime(2026, 12, 11, tzinfo=datetime.timezone.utc)
    serial = int.from_bytes(hashlib.sha256(seed + b"serial").digest()[:16], "big") >> 1
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(serial)
            .not_valid_before(start).not_valid_after(start + datetime.timedelta(days=365 * 40))
            .sign(key, hashes.SHA256()))   # RSA PKCS#1 v1.5: the same certificate every time
    open(out, "wb").write(pkcs12.serialize_key_and_certificates(
        b"idscan", key, cert, None, BestAvailableEncryption(pw.encode())))
    print("certificate SHA-256:", hashlib.sha256(cert.public_bytes(__import__("cryptography").hazmat.primitives.serialization.Encoding.DER)).hexdigest())


if __name__ == "__main__":
    main()
