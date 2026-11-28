from django.core.exceptions import ValidationError


class MaximumLengthValidator:
    """Long passwords and paste are allowed; cap only to bound hashing cost."""

    def __init__(self, max_length: int = 256):
        self.max_length = max_length

    def validate(self, password, user=None):
        if len(password) > self.max_length:
            raise ValidationError("密碼長度超過上限。", code="password_too_long")

    def get_help_text(self):
        return f"密碼長度上限 {self.max_length} 字元。"
