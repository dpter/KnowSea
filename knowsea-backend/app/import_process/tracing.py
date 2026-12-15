"""Opt-in ingestion tracing without collecting graph state or exceptions."""
from __future__ import annotations

import logging
import ssl
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from functools import cache, wraps
from threading import Lock
from typing import TypeVar
from urllib.parse import urlsplit

import httpx
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.trace import Span, Status, StatusCode, Tracer, set_span_in_context

from app.core.config import settings
from app.db.leases import LeaseLost

logger = logging.getLogger("knowsea.ingest.trace")
_init_lock = Lock()
_TRACE_METADATA = "langfuse.trace.metadata."
_OBSERVATION_METADATA = "langfuse.observation.metadata."
IngestTrace = tuple[Tracer, Context]
T = TypeVar("T")


class _LangfuseExporter(SpanExporter):
    def __init__(self, endpoint: str, public_key: str, secret_key: str, ca_file: str):
        self._endpoint = endpoint
        self._client = httpx.Client(
            auth=(public_key, secret_key), headers={"Content-Type": "application/x-protobuf"},
            trust_env=False, follow_redirects=False, timeout=2.0,
            verify=ssl.create_default_context(cafile=ca_file) if ca_file else True,
        )
        self._failed = False

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        try:
            response = self._client.post(self._endpoint, content=encode_spans(spans).SerializeToString())
            if response.is_success:
                self._failed = False
                return SpanExportResult.SUCCESS
            reason = f"HTTP {response.status_code}"
        except Exception:
            # Do not log response bodies, auth headers, URLs or exception messages.
            reason = "请求失败"
        if not self._failed:
            logger.warning("Langfuse 入库追踪发送失败（%s）；不影响入库", reason)
        self._failed = True
        return SpanExportResult.FAILURE

    def shutdown(self) -> None:
        self._client.close()


def _make_provider() -> TracerProvider:
    base = settings.langfuse_base_url.strip().rstrip("/")
    parsed = urlsplit(base)
    secret = settings.langfuse_secret_key
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None
            or "?" in base or "#" in base or not settings.langfuse_public_key.strip()
            or secret is None or not secret.get_secret_value().strip()):
        raise ValueError("Langfuse requires a base URL and project keys")
    exporter = _LangfuseExporter(
        f"{base}/api/public/otel/v1/traces", settings.langfuse_public_key.strip(),
        secret.get_secret_value().strip(), settings.langfuse_ca_file.strip(),
    )
    # Private provider; no global instrumentation or inherited trace context.
    provider = TracerProvider(resource=Resource({"service.name": "knowsea-backend"}))
    provider.add_span_processor(BatchSpanProcessor(
        exporter, max_queue_size=512, max_export_batch_size=64, schedule_delay_millis=1000,
    ))
    return provider


@cache
def _tracer() -> Tracer | None:
    try:
        return _make_provider().get_tracer("knowsea.ingest")
    except Exception:
        logger.warning("Langfuse 入库追踪未启动；请检查实例地址、项目密钥和 CA 配置")
        return None


@contextmanager
def _span(tracer: Tracer, name: str, context: Context, attributes: dict[str, str],
          failure_code: str) -> Iterator[Span | None]:
    try:
        span = tracer.start_span(name, context=context, attributes=attributes)
    except Exception:
        yield None
        return
    error = None
    try:
        yield span
    except BaseException as exc:
        if isinstance(exc, LeaseLost):
            error = "JOB_LEASE_LOST"
        elif isinstance(exc, (TimeoutError, httpx.TimeoutException)):
            error = "INGEST_TIMEOUT"
        else:
            error = failure_code
        raise
    finally:
        try:
            span.set_attribute(f"{_OBSERVATION_METADATA}result", "error" if error else "success")
            if error:
                span.set_attribute(f"{_OBSERVATION_METADATA}error_code", error)
                span.set_attribute("langfuse.observation.level", "ERROR")
            span.set_status(Status(StatusCode.ERROR if error else StatusCode.OK))
        except Exception:
            pass
        try:
            span.end()
        except Exception:
            pass


@contextmanager
def trace_ingest(job_id: str, attempt: int, execution_id: str) -> Iterator[IngestTrace | None]:
    if not settings.langfuse_enabled:
        yield None
        return
    with _init_lock:
        tracer = _tracer()
    if tracer is None:
        yield None
        return
    with _span(tracer, "knowsea.ingest", Context(), {
        f"{_TRACE_METADATA}job_id": job_id,
        f"{_TRACE_METADATA}attempt": str(attempt),
        f"{_TRACE_METADATA}execution_id": execution_id,
    }, "INGEST_FAILED") as root:
        yield (tracer, set_span_in_context(root, Context())) if root is not None else None


def trace_node(name: str, node: Callable[[T], T], trace: IngestTrace | None) -> Callable[[T], T]:
    if trace is None:
        return node
    tracer, context = trace

    @wraps(node)
    def run(state: T) -> T:
        with _span(tracer, name, context, {}, "INGEST_NODE_FAILED"):
            return node(state)

    return run
