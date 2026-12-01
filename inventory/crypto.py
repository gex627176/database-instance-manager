import secrets
import string

from cryptography.fernet import Fernet
from django.conf import settings


def encrypt_password(password):
    return Fernet(settings.FERNET_KEY.encode()).encrypt(password.encode()).decode()


def decrypt_password(ciphertext):
    return Fernet(settings.FERNET_KEY.encode()).decrypt(ciphertext.encode()).decode()


def generate_password():
    alphabet = string.ascii_letters + string.digits + "!@#$%^&*-_=+"
    while True:
        password = "".join(secrets.choice(alphabet) for _ in range(32))
        if (any(c.islower() for c in password) and any(c.isupper() for c in password)
                and any(c.isdigit() for c in password) and any(c in "!@#$%^&*-_=+" for c in password)):
            return password
