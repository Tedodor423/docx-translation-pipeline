from __future__ import annotations

from ..core.enums import StageName
from ..models import PackageLoadArtifact
from ..package import PackageLoader
from ..storage import document_directory, stage_directory
from .base import BaseStage, StageContext


class LoadPackageStage(BaseStage):
    name = StageName.LOAD_PACKAGE
    description = "Load the DOCX package container and prepare package-level metadata."

    def run(self, context: StageContext) -> PackageLoadArtifact:
        loader = PackageLoader()
        package = loader.open(context.config.paths.source_docx)
        context.run_manifest.doc_id = package.doc_id

        document_dir = document_directory(context.working_dir, package.doc_id)
        artifact_dir = stage_directory(document_dir, 1, self.name)
        return loader.build_load_artifact(package, artifact_dir)
