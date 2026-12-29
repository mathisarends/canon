import logging
from contextlib import ExitStack

try:
    import structlog
except ModuleNotFoundError:
    structlog = None


def configure(stack: ExitStack) -> None:
    if structlog is None:
        return
    if structlog.is_configured():
        stack.callback(structlog.configure, **structlog.get_config())
    else:
        stack.callback(structlog.reset_defaults)
    stack.callback(logging.setLoggerClass, logging.getLoggerClass())
    structlog.configure(
        wrapper_class=structlog.stdlib.BoundLogger,
        logger_factory=structlog.stdlib.LoggerFactory(),
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.stdlib.render_to_log_kwargs,
        ],
        cache_logger_on_first_use=False,
    )
