from __future__ import annotations

from ..core.enums import StageName
from ..models import PackageLoadArtifact, PartDiscoveryArtifact
from ..package import PackageLoader, PartDiscoveryService
from ..storage import document_directory, stage_directory
from .base import BaseStage, StageContext


class DiscoverPartsStage(BaseStage):
    name = StageName.DISCOVER_PARTS
    dependencies = (StageName.LOAD_PACKAGE,)
    description = "Discover relevant OOXML package parts and relationship metadata."

    def run(self, context: StageContext) -> PartDiscoveryArtifact:
        load_artifact = context.dependencies.get(StageName.LOAD_PACKAGE)

        source_docx = context.config.paths.source_docx
        if isinstance(load_artifact, PackageLoadArtifact) and load_artifact.package_snapshot is not None:
            source_docx = load_artifact.package_snapshot.path

        loader = PackageLoader()
        package = loader.open(source_docx)
        context.run_manifest.doc_id = package.doc_id

        discovery_service = PartDiscoveryService()
        document_dir = document_directory(context.working_dir, package.doc_id)
        artifact_dir = stage_directory(document_dir, 2, self.name)
        return discovery_service.build_discovery_artifact(package, artifact_dir)
