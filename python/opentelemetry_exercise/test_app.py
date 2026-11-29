from __future__ import annotations

import logging
import warnings

import pytest
from opentelemetry.instrumentation.logging.handler import LoggingHandler
from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter, SimpleLogRecordProcessor  # noqa: PLC2701
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)

from opentelemetry_exercise.app import Service1
from opentelemetry_exercise.service_2_process import Service2
from opentelemetry_exercise.utils import (
    DEFAULT_MESSAGES,
    TelemetryBundle,
    configure_telemetry,
)


@pytest.fixture
def service_1() -> Service1:
    service_1 = Service1()
    service_1.telemetry = TelemetryBundle(tracer_provider=TracerProvider())
    return service_1


@pytest.mark.asyncio
async def test_service_1_calls_service_2_via_subprocess(
    service_1: Service1,
) -> None:
    payload = await service_1.send_numbers_to_service_2()

    assert [item["doubled"] for item in payload["results"]] == [2, 4, 6, 8]
    assert [failure["value"] for failure in payload["failures"]] == ["oops"]
    trace_ids = {item["trace_id"] for item in payload["results"]}
    assert len(trace_ids) == len(payload["results"])
    assert payload["results"]
    assert payload["results"][0]["value"] in DEFAULT_MESSAGES


@pytest.mark.asyncio
async def test_subprocess_span_nests_under_caller_trace(
    service_1: Service1,
) -> None:
    """The subprocess has no OTel SDK/propagator wired into its transport,
    so this proves the manually propagated (via `TRACEPARENT`/`TRACESTATE`
    env vars + `opentelemetry.propagate.inject`/`extract`) context still
    produces a child span sharing the parent's trace id."""
    exporter = InMemorySpanExporter()
    assert service_1.telemetry.tracer_provider is not None
    service_1.telemetry.tracer_provider.add_span_processor(SimpleSpanProcessor(exporter))

    payload = await service_1.send_numbers_to_service_2(["3"])

    doubled_result = payload["results"][0]
    parent_spans = [span for span in exporter.get_finished_spans() if span.context is not None]
    assert parent_spans, "expected service_1 to emit at least one span"
    span_context = parent_spans[0].context
    assert span_context is not None
    parent_trace_id = f"{span_context.trace_id:032x}"

    assert doubled_result["trace_id"] == parent_trace_id


@pytest.mark.asyncio
async def test_service_2_rejects_invalid_number() -> None:
    service_2 = Service2()

    with pytest.raises(ValueError, match="value must be numeric"):
        await service_2.double_number("oops")


def test_configure_telemetry_uses_instrumentation_logging_handler() -> None:
    service_name = "test.logging_handler"
    service_log = logging.getLogger(service_name)
    previous_handlers = list(service_log.handlers)
    telemetry: TelemetryBundle | None = None

    try:
        with warnings.catch_warnings(record=True) as caught_warnings:
            warnings.simplefilter("always", DeprecationWarning)
            telemetry = configure_telemetry(service_name)

        assert telemetry is not None, "TelemetryBundle is None"
        assert telemetry.logger_provider is not None, "LoggerProvider is None"
        handler = next(handler for handler in service_log.handlers if handler not in previous_handlers)
        assert isinstance(handler, LoggingHandler)
        assert not any("LoggingHandler" in str(warning.message) for warning in caught_warnings)

        exporter = InMemoryLogRecordExporter()
        telemetry.logger_provider.add_log_record_processor(SimpleLogRecordProcessor(exporter))
        service_log.info("logging handler test")
        telemetry.force_flush()

        finished_logs = exporter.get_finished_logs()
        assert len(finished_logs) == 1
        assert finished_logs[0].log_record.body == "logging handler test"
        assert finished_logs[0].resource.attributes["service.name"] == service_name
        assert finished_logs[0].resource.attributes["service.namespace"] == "python"
    finally:
        for handler in service_log.handlers:
            if handler not in previous_handlers:
                service_log.removeHandler(handler)
        if telemetry is not None:
            telemetry.shutdown()
