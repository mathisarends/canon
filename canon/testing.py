from dishka import Provider

from .di.sources import constant

__all__ = ["instance"]


def instance[T](key: type[T], value: T) -> Provider:
    return constant(key, value)
