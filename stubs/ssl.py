"""Stand-in for the ssl module (the tool never uses HTTPS; this keeps OpenSSL out of the build).
Anything that really needs TLS gets a clear error instead of a missing-module crash."""


class SSLError(OSError):
    pass


def _unavailable(*a, **k):
    raise SSLError("TLS is not included in this build")


class SSLContext:
    def __init__(self, *a, **k):
        _unavailable()


create_default_context = _create_default_https_context = _unavailable
