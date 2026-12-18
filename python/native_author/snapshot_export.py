"""Export a selected rule-project snapshot as a reusable material package."""

from . import material_document as md
from . import rules_document as rules


def save_snapshot(project, snapshot, target):
    version = rules._project_version(project)
    if version == rules.GEOMETRY_FORMAT_VERSION:
        # 1.2.0 adds layout geometry to rules projects. Material packages still use 1.1.0.
        version = md.NEW_FORMAT_VERSION
    package = rules._snapshot_as_package(snapshot, version)
    return md.save_material_package(package, target)
