"""Read the complete photo manifest, including removed assets."""


def photos(trip) -> list[dict]:
    """The editorial read of photos, without storage keys or private file names."""
    return [
        {
            "ref": f"asset:{row.pk}",
            "revision": row.revision.number,
            "ordinal": row.ordinal,
            "content_hash": row.content_hash,
            "width": row.width,
            "height": row.height,
            "format": row.format,
            "active": row.active,
            "status": row.status,
        }
        for row in trip.assets.select_related("revision").order_by("ordinal", "pk")
    ]
