from django.apps import AppConfig


class PublishingConfig(AppConfig):
    """Publishing: template library, slot matcher, page planner, renderer."""

    name = "travelbook.publishing"
    label = "publishing"

    def ready(self):
        # The template library is read and validated now, so that a release
        # whose templates or style table are broken does not start. Reading
        # it needs no font file; the fonts are asked for at measurement only.
        from travelbook.publishing import library

        library.load()
