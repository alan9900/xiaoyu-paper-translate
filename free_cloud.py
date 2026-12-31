from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from threading import Event, Lock
from time import monotonic

import httpx
from babeldoc.format.pdf.translation_config import (
    TranslationConfig,
    WatermarkOutputMode,
)
from pdf2zh_next.translator.rate_limiter.qps_rate_limiter import QPSRateLimiter
from pdf2zh_next.translator.translator_impl.siliconflowfree import (
    AVAILABLE_SERVER_ENDPOINTS,
    SiliconFlowFreeTranslator,
)


@dataclass(frozen=True)
class RelaySettings:
    url: str
    qps: int
    workers: int


DEFAULT_RELAY = RelaySettings(AVAILABLE_SERVER_ENDPOINTS[0], 4, 12)
REQUEST_TIMEOUT = httpx.Timeout(45, connect=8, pool=8)


def select_relay(client: httpx.Client) -> RelaySettings:
    def probe(url):
        started = monotonic()
        try:
            response = client.get(f"{url}/config", timeout=3)
            response.raise_for_status()
            data = response.json()
            qps, workers = data["qps"], data["max_pool_size"]
            if data["status"] == "ok" and type(qps) is int and qps > 0 and type(workers) is int and workers > 0:
                return monotonic() - started, RelaySettings(url, min(qps, 10), min(workers, 24))
        except (httpx.HTTPError, KeyError, TypeError, ValueError):
            pass
        return None

    with ThreadPoolExecutor(max_workers=len(AVAILABLE_SERVER_ENDPOINTS)) as pool:
        available = [result for result in pool.map(probe, AVAILABLE_SERVER_ENDPOINTS) if result is not None]
    if not available:
        return DEFAULT_RELAY
    return min(available, key=lambda item: item[0])[1]


class FreeCloudTranslator(SiliconFlowFreeTranslator):
    def __init__(self, settings, rate_limiter, on_failure=None):
        self.failed = Event()
        self._failure_lock = Lock()
        self._on_failure = on_failure
        super().__init__(settings, rate_limiter)

    def get_fast_service(self):
        self.relay = select_relay(self.client)
        self.url = self.relay.url
        return self.url

    def fetch_setting(self):
        self.pdf2zh_next_recommended_qps = self.relay.qps
        self.pdf2zh_next_recommended_pool_max_workers = self.relay.workers
        self.rate_limiter.set_max_qps(self.relay.qps)

    def do_llm_translate(self, text, rate_limit_params=None):
        # BabelDOC probes LLM support with None. The upstream implementation
        # retries a 429 up to 100 times, tying up the entire document queue.
        if text is None:
            return None
        payload = {"text": text}
        if self.enable_json_mode and (rate_limit_params or {}).get("request_json_mode"):
            payload["requestJsonMode"] = True
        for attempt in range(2):
            if self.failed.is_set():
                raise RuntimeError("Cloud translation stopped")
            try:
                response = self.client.post(self.url, json=payload, timeout=REQUEST_TIMEOUT)
                response.raise_for_status()
                content = response.json()["content"]
                if not isinstance(content, str) or not (result := self._remove_cot_content(content)).strip():
                    raise ValueError("Missing cloud translation")
                return result
            except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
                transient = isinstance(exc, httpx.TransportError) or (
                    isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code >= 500
                )
                if transient and attempt == 0 and not self.failed.wait(1):
                    self.rate_limiter.wait(rate_limit_params)
                    continue
                # The engine may catch per-paragraph errors and keep going.
                # Notify the supervisor immediately and stop the other requests.
                with self._failure_lock:
                    if not self.failed.is_set():
                        self.failed.set()
                        if self._on_failure:
                            self._on_failure(exc)
                raise


def free_cloud_config(settings, input_pdf, on_failure=None):
    # Reuse the relay adapter and cache keys but skip the upstream factory's test translations.
    translator = FreeCloudTranslator(settings, QPSRateLimiter(DEFAULT_RELAY.qps), on_failure)
    return TranslationConfig(
        translator=translator,
        term_extraction_translator=translator,
        input_file=input_pdf,
        output_dir=settings.translation.output,
        lang_in=settings.translation.lang_in,
        lang_out=settings.translation.lang_out,
        doc_layout_model=None,
        auto_extract_glossary=not settings.translation.no_auto_extract_glossary,
        watermark_output_mode=WatermarkOutputMode.NoWatermark,
        remove_non_formula_lines=True,
        qps=translator.relay.qps,
        pool_max_workers=translator.relay.workers,
    )
