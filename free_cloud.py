from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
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


RELAY_CACHE_SECONDS = 300
DEFAULT_RELAY = RelaySettings(AVAILABLE_SERVER_ENDPOINTS[0], 4, 12)
relay_cache: tuple[float, RelaySettings] | None = None


def select_relay(client: httpx.Client) -> RelaySettings:
    global relay_cache
    cached = relay_cache
    if cached and monotonic() < cached[0]:
        return cached[1]

    def probe(url):
        started = monotonic()
        try:
            response = client.get(f"{url}/config", timeout=3)
            response.raise_for_status()
            data = response.json()
            qps, workers = data["qps"], data["max_pool_size"]
            if data["status"] == "ok" and type(qps) is int and qps > 0 and type(workers) is int and workers > 0:
                return monotonic() - started, RelaySettings(url, qps, workers)
        except (httpx.HTTPError, KeyError, TypeError, ValueError):
            pass
        return None

    with ThreadPoolExecutor(max_workers=len(AVAILABLE_SERVER_ENDPOINTS)) as pool:
        available = [result for result in pool.map(probe, AVAILABLE_SERVER_ENDPOINTS) if result is not None]
    if not available:
        return DEFAULT_RELAY
    _, selected = min(available, key=lambda item: item[0])
    relay_cache = (monotonic() + RELAY_CACHE_SECONDS, selected)
    return selected


class FreeCloudTranslator(SiliconFlowFreeTranslator):
    def get_fast_service(self):
        self.relay = select_relay(self.client)
        self.url = self.relay.url
        return self.url

    def fetch_setting(self):
        self.pdf2zh_next_recommended_qps = self.relay.qps
        self.pdf2zh_next_recommended_pool_max_workers = self.relay.workers
        self.rate_limiter.set_max_qps(self.relay.qps)


def free_cloud_config(settings, input_pdf):
    # Reuse the relay adapter and cache keys but skip the upstream factory's test translations.
    translator = FreeCloudTranslator(settings, QPSRateLimiter(DEFAULT_RELAY.qps))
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
