class ParserError(Exception):
    """Base application error."""


class ConfigurationError(ParserError):
    """Invalid or missing configuration."""


class FetchError(ParserError):
    """Failed to fetch a page."""


class ExtractionError(ParserError):
    """Failed to extract data from a page."""
