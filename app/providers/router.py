from datetime import datetime, timedelta, timezone
from app.providers.registry import ProviderRegistry
from app.providers.base import ProviderError


class ResourceRouter:
    """Quota-aware shared provider pool with atomic reservation and recovery."""

    def __init__(self, registry=None, adapters=None):
        self.registry = registry or ProviderRegistry()
        self.adapters = adapters or {}

    def attach(self, provider_id, adapter):
        self.adapters[provider_id] = adapter

    async def execute(self, capability, payload, *, commercial_only=True):
        candidates = self.registry.available(
            capability, commercial_only=commercial_only
        )
        if not candidates:
            raise ProviderError(
                f"No available provider for capability={capability}",
                retryable=True,
            )

        errors = []
        requested = float(payload.get("_resource_units", 1))

        for provider in candidates:
            pid = provider["id"]
            adapter = self.adapters.get(pid)
            if adapter is None:
                errors.append(f"{pid}: adapter unavailable")
                continue

            reservation = self.registry.reserve(
                pid,
                requested,
                usage_job_id=payload.get("job_id"),
                capability=capability,
                content_id=payload.get("content_id"),
            )
            if not reservation:
                continue

            try:
                result = await adapter.execute(capability, payload)
                # Zero or missing telemetry does not prove that nothing was
                # consumed. Retain the reservation unless the adapter reports
                # positive usage.
                usage = result.usage
                actual = (
                    float(usage)
                    if usage is not None and float(usage) > 0
                    else requested
                )
                self.registry.reconcile(pid, requested, actual, result.reset_at)
                self.registry.finalize_usage(
                    reservation, actual=actual, success=True
                )
                self.registry.mark_success(
                    pid, result.reset_at, result.metadata or {}
                )
                return pid, result

            except ProviderError as exc:
                if not exc.consumed:
                    self.registry.refund(pid, requested)
                self.registry.finalize_usage(
                    reservation,
                    actual=requested if exc.consumed else 0,
                    success=False,
                    error=str(exc),
                )
                cooldown = None
                if exc.cooldown_seconds:
                    cooldown = (
                        datetime.now(timezone.utc)
                        + timedelta(seconds=exc.cooldown_seconds)
                    ).isoformat()
                health = "disabled" if not exc.retryable else "degraded"
                self.registry.mark_failure(
                    pid,
                    exc,
                    cooldown_until=cooldown,
                    health=health,
                    reset_at=exc.reset_at,
                )
                errors.append(f"{pid}: {exc}")

            except Exception as exc:
                # An unclassified transport/runtime error may occur after the
                # provider accepted the request. Keep the reservation consumed:
                # refunding an ambiguous outcome can silently exceed free quotas
                # or a future hard spend cap. ProviderError exposes an explicit
                # consumed flag for cases where a refund is safe.
                self.registry.finalize_usage(
                    reservation,
                    actual=requested,
                    success=False,
                    error=f"unknown provider outcome; reservation retained: {exc}",
                )
                self.registry.mark_failure(pid, exc, health="degraded")
                errors.append(f"{pid}: {exc}")

        raise ProviderError(
            "All currently available providers failed: " + "; ".join(errors),
            retryable=True,
        )
