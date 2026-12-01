"""Generate a local .env once, without printing secrets."""
import secrets
from pathlib import Path

from cryptography.fernet import Fernet

root = Path(__file__).resolve().parent.parent
target = root / ".env"
content = (root / ".env.example").read_text(encoding="utf-8")
content = content.replace("replace-with-a-long-random-secret", secrets.token_urlsafe(50))
content = content.replace("replace-with-generated-fernet-key", Fernet.generate_key().decode())
content = content.replace("replace-with-database-password", secrets.token_hex(24))
try:
    with target.open("x", encoding="utf-8") as stream:
        stream.write(content)
    print("Created .env with random keys. Keep this file private and back it up.")
except FileExistsError:
    print(".env already exists; preserved existing keys.")
