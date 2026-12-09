from django.apps import AppConfig


class PublishingConfig(AppConfig):
    """Publishing: template library, slot matcher, page planner, renderer."""

    name = "travelbook.publishing"
    label = "publishing"

    def ready(self):
        # The template library is read, validated and held now, so that a
        # release whose templates or style table are broken does not start,
        # and every later reader gets the library that was validated -- the
        # one cached copy -- and not a fresh read of files that could have
        # moved since. Reading it needs no font file; the fonts are asked
        # for at measurement only.
        from travelbook.publishing import library

        library.templates()
        # The layout of the plan in force is one operation of the job runner
        # (``travelbook.jobs.registry``): the worker asks here for the
        # handler when it claims a job of the operation.
        from travelbook.publishing import jobs

        jobs.register()
