from app.research.package import ResearchPackageBuilder


async def build_research_package(job):
    event_id = job["payload"]["source_event_id"]
    package = ResearchPackageBuilder().build_for_event(event_id)
    # The next stage will persist the package and enqueue script generation.
    # For now this handler validates that the package is buildable.
    if "event" not in package:
        raise RuntimeError("Invalid research package")
