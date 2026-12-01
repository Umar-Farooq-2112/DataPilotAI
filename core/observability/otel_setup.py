"""Wires the real OpenTelemetry SDK -- tracer and meter providers, OTLP exporters -- behind the
no-op API every other module in this package already calls unconditionally (R6). Call `configure()`
once per process, as early as possible (`apps.api.app:create_app`, `apps.worker.main:main`,
`apps.mcp.main:main`).

With `OTEL_EXPORTER_OTLP_ENDPOINT` empty, this configures an SDK tracer/meter provider with no
exporter attached at all: spans and metrics are still created (so the rest of the code never needs
to branch on whether export is enabled) but are simply dropped, and nothing is attempted over the
network (R6/AC12).
"""

from __future__ import annotations

from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import TraceIdRatioBased

from core.common.settings import Settings

_configured = False


def configure(settings: Settings) -> None:
    """Idempotent: a second call (e.g. a test importing more than one entry point) is a no-op."""
    global _configured
    if _configured:
        return
    _configured = True

    resource = Resource.create({SERVICE_NAME: settings.otel_service_name})

    tracer_provider = TracerProvider(
        resource=resource, sampler=TraceIdRatioBased(settings.otel_sampling_ratio)
    )
    if settings.otel_exporter_otlp_endpoint:
        tracer_provider.add_span_processor(
            BatchSpanProcessor(
                OTLPSpanExporter(endpoint=f"{settings.otel_exporter_otlp_endpoint}/v1/traces")
            )
        )
    trace.set_tracer_provider(tracer_provider)

    readers = []
    if settings.metrics_enabled and settings.otel_exporter_otlp_endpoint:
        readers.append(
            PeriodicExportingMetricReader(
                OTLPMetricExporter(endpoint=f"{settings.otel_exporter_otlp_endpoint}/v1/metrics")
            )
        )
    meter_provider = MeterProvider(resource=resource, metric_readers=readers)
    metrics.set_meter_provider(meter_provider)


def reset_for_tests() -> None:
    """Test-only: lets a test reconfigure (e.g. with a different in-memory exporter) within the
    same process."""
    global _configured
    _configured = False


__all__ = ["configure", "reset_for_tests"]
