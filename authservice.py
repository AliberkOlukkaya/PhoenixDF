"""
Authentication Service - Kullanıcı yönetimi
"""

from werkzeug.security import generate_password_hash, check_password_hash
from database import create_user, get_user_by_username, user_exists, get_user_by_id


def hash_password(password: str) -> str:
    """Şifreyi hash'le"""
    return generate_password_hash(password, method="pbkdf2:sha256")


def verify_password(password: str, password_hash: str) -> bool:
    """Şifreyi doğrula"""
    return check_password_hash(password_hash, password)


def register_user(username: str, email: str, password: str) -> dict:
    """
    Yeni kullanıcı kaydı.
    
    Returns:
    {
        "success": bool,
        "message": str,
        "user_id": int (if successful)
    }
    """
    # Validasyon
    if not username or len(username) < 3:
        return {
            "success": False,
            "message": "Kullanıcı adı en az 3 karakter olmalı."
        }

    if not email or "@" not in email:
        return {
            "success": False,
            "message": "Geçerli bir email gir."
        }

    if not password or len(password) < 6:
        return {
            "success": False,
            "message": "Şifre en az 6 karakter olmalı."
        }

    # Kullanıcı var mı kontrol et
    if user_exists(username, email):
        return {
            "success": False,
            "message": "Kullanıcı adı veya email zaten kayıtlı."
        }

    # Kullanıcı oluştur
    try:
        password_hash = hash_password(password)
        user_id = create_user(username, email, password_hash)

        return {
            "success": True,
            "message": "Başarıyla kayıt oldunuz!",
            "user_id": user_id
        }
    except Exception as e:
        return {
            "success": False,
            "message": f"Kayıt sırasında hata oluştu: {e}"
        }


def login_user(username: str, password: str) -> dict:
    """
    Kullanıcı girişi.
    
    Returns:
    {
        "success": bool,
        "message": str,
        "user": dict (if successful)
    }
    """
    # Validasyon
    if not username or not password:
        return {
            "success": False,
            "message": "Kullanıcı adı ve şifreyi gir."
        }

    # Kullanıcıyı bul
    user = get_user_by_username(username)

    if not user:
        return {
            "success": False,
            "message": "Kullanıcı adı veya şifre yanlış."
        }

    # Şifreyi doğrula
    if not verify_password(password, user["password_hash"]):
        return {
            "success": False,
            "message": "Kullanıcı adı veya şifre yanlış."
        }

    return {
        "success": True,
        "message": "Hoş geldiniz!",
        "user": {
            "id": user["id"],
            "username": user["username"],
            "email": user["email"]
        }
    }


def get_user(user_id: int) -> dict:
    """Kullanıcı bilgisini getir"""
    user = get_user_by_id(user_id)

    if not user:
        return None

    return {
        "id": user["id"],
        "username": user["username"],
        "email": user["email"],
        "created_at": user["created_at"]
    }
