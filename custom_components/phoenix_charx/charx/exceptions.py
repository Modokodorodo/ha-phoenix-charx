"""Exceptions raised by the CHARX client."""


class CharxError(Exception):
    """Base class for all CHARX errors."""


class CharxConnectionError(CharxError):
    """The controller cannot be reached."""


class CharxNoResponseError(CharxConnectionError):
    """A request was sent, but the controller did not answer it."""


class CharxRequestError(CharxError):
    """The controller answered a request with a Modbus exception."""


class CharxUnsupportedDeviceError(CharxError):
    """The device speaks Modbus, but does not look like a CHARX SEC-3xxx."""
