from django.apps import AppConfig


class CatalogConfig(AppConfig):
    """Catalog: the static component registry, requests and component records."""

    name = "travelbook.catalog"
    label = "catalog"

    def ready(self):
        # Read the contracts and the registry now, so that a release whose
        # files are broken does not start, and say who answers for the
        # references this module owns.
        from travelbook.catalog import capabilities, refs, registry
        from travelbook.contracts import loader

        loader.load()
        registry.entries()
        capabilities.entries()
        refs.register_resolvers()
