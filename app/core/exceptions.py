class ParserError(Exception):
    """Base application error."""


class ConfigurationError(ParserError):
    """Invalid or missing configuration."""


class FetchError(ParserError):
    """Failed to fetch a page."""


class SourceAuthError(ParserError):
    """Failed to authenticate on a source website."""


class SessionCryptoError(ParserError):
    """Failed to encrypt or decrypt stored session data."""


class ExtractionError(ParserError):
    """Failed to extract data from a page."""
