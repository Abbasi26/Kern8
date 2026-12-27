"""Shared request error type."""


class Invalid(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status
