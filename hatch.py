import hashlib
import secrets
import hmac

def hash_password(password):
    baba = secrets.token_hex(16)
    hashed = hashlib.pbkdf2_hmac("sha256",password.encode(),baba.encode(),600000)
    return f"{baba}${hashed.hex()}"

def verify_password(password,stored_password):
    baba, old_hash = stored_password.split("$")
    new_hash = hashlib.pbkdf2_hmac("sha256",password.encode(),baba.encode(),600000)
    return hmac.compare_digest(new_hash.hex(), old_hash)