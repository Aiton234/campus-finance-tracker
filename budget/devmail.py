from django.core.mail.backends.console import EmailBackend


class ReadableConsoleBackend(EmailBackend):
    """Prints letters as plain text. The standard console backend shows them as they are sent,
    and Cyrillic text is sent in base64, so the reset link could not be read or clicked."""

    def write_message(self, message):
        text = f"To: {', '.join(message.to)}\nSubject: {message.subject}\n\n{message.body}\n{'-' * 79}\n"
        encoding = getattr(self.stream, "encoding", None) or "utf-8"
        self.stream.write(text.encode(encoding, "backslashreplace").decode(encoding))
