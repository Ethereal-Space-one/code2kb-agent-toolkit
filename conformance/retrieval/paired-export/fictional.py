"""Synthetic source for two identically labeled Export controls."""


def export(records):
    return tuple(records)


def catalog_export(records, matches_filter):
    return export(record for record in records if matches_filter(record))


def review_export(records, selected_ids):
    return export(record for record in records if record in selected_ids)
