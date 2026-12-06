"""Layer-facing completion interface; lazy import avoids model loading at startup."""


def complete(*args, **kwargs):
    from travelbook.gateway.services import complete as run

    return run(*args, **kwargs)
