from dishka import Provider

from canon.di.sources import constant

__all__ = ["instance"]


def instance[T](key: type[T], value: T) -> Provider:
    return constant(key, value)
