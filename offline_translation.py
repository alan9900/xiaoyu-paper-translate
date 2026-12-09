import importlib
import os
import re
import sys
from functools import lru_cache
from pathlib import Path

from babeldoc.format.pdf.translation_config import (
    TranslationConfig,
    WatermarkOutputMode,
)
from babeldoc.translator.translator import BaseTranslator

MODEL_REVISION = "ab1bacf09e2b2666025328d0dbf109503df2cf95"
PROTECTED = re.compile(r"(<\/?b\d+>|\{\s*v\d+\s*\}|\[\d+(?:[\s,–-]+\d+)*\])")
ENGLISH = re.compile(r"[A-Za-z]{2,}")
ABBREVIATIONS = re.compile(
    r"[A-Z][A-Z0-9]+s?(?:\s*[,/]\s*[A-Z][A-Z0-9]+s?)*|[A-Z]{2,}[a-z0-9]*(?:[-–][A-Z][A-Za-z0-9]*)+"
)
NOTATION = re.compile(
    r"(?:(?:[a-z]?[A-Z][a-z]?[0-9]*|[a-z][0-9]*)(?=[\s/·²³°Ωμ\[\]()\-−=×+]|$)|[\s/·²³°Ωμ\[\]()\-−=×+])+"
)
AUTHOR_CITATION = re.compile(r"([\w’'-]+)\s+et (?:al|el)\.")
SENTENCE_GAP = re.compile(r"(?<!\bet al\.)(?<!\be\.g\.)(?<!\bi\.e\.)(?<=[.!?])\s+(?=[A-Za-z0-9])")
MAX_SOURCE_TOKENS = 160
LABELS = {
    "motor type": "电机类型",
    "operating point": "工作点",
    "operating points": "工作点",
    "electric circuit": "电路",
    "thermal resistance": "热阻",
    "magnetomotive force": "磁动势",
    "magnetic flux": "磁通",
    "winding temperature": "绕组温度",
    "resistance": "电阻",
    "reluctance": "磁阻",
    "voltage": "电压",
    "current": "电流",
    "temperature": "温度",
    "heat flux": "热流",
    "reference": "参考文献",
    "model": "模型",
}


class OfflineComponentsError(RuntimeError):
    pass


def is_available(root: Path) -> bool:
    return (root / "model" / "model.bin").is_file() and (root / "libs" / "ctranslate2").is_dir()


class OpusTranslator(BaseTranslator):
    name = "opus-mt-local"
    model = "opus-mt-en-zh"

    def __init__(self, root: Path):
        if not is_available(root):
            raise OfflineComponentsError
        super().__init__("en", "zh-CN", False)
        self.add_cache_impact_parameters("revision", f"{MODEL_REVISION}-preserve-notation")

        libs = str(root / "libs")
        if libs not in sys.path:
            sys.path.append(libs)
        ct2 = importlib.import_module("ctranslate2")
        sentencepiece = importlib.import_module("sentencepiece")
        model_dir = root / "model"
        self.engine = ct2.Translator(
            str(model_dir), device="cpu", compute_type="int8", intra_threads=min(4, os.cpu_count() or 1)
        )
        # Use model bytes so SentencePiece also works in Windows paths with non-ASCII characters.
        self.source = sentencepiece.SentencePieceProcessor(model_proto=(model_dir / "source.spm").read_bytes())
        self.target = sentencepiece.SentencePieceProcessor(model_proto=(model_dir / "target.spm").read_bytes())

    def do_llm_translate(self, text, rate_limit_params=None):
        raise NotImplementedError

    def do_translate(self, text, rate_limit_params=None):
        parts = PROTECTED.split(text)
        indices = []
        batches = []
        translated = {}
        for index in range(0, len(parts), 2):
            fragment = parts[index]
            content = fragment.strip()
            if not ENGLISH.search(content) or ABBREVIATIONS.fullmatch(content) or NOTATION.fullmatch(content):
                continue
            if citation := AUTHOR_CITATION.fullmatch(content):
                translated[index] = [f"{citation[1]}等"]
                continue
            lower = content.lower()
            for label, translation in LABELS.items():
                if not lower.startswith(label):
                    continue
                tail = content[len(label):]
                if not tail or (tail[0].isspace() and NOTATION.fullmatch(tail.strip())):
                    translated[index] = [translation + tail]
                    break
            if index in translated:
                continue
            for sentence in SENTENCE_GAP.split(content):
                tokens = self.source.encode(sentence, out_type=str)
                for start in range(0, len(tokens), MAX_SOURCE_TOKENS):
                    batches.append(tokens[start : start + MAX_SOURCE_TOKENS] + ["</s>"])
                    indices.append(index)

        if batches:
            results = self.engine.translate_batch(
                batches, beam_size=3, max_input_length=512, max_decoding_length=300, repetition_penalty=1.12
            )
            for index, result in zip(indices, results, strict=True):
                translated.setdefault(index, []).append(self.target.decode(result.hypotheses[0]))
        for index, chunks in translated.items():
            fragment = parts[index]
            leading = fragment[: len(fragment) - len(fragment.lstrip())]
            trailing = fragment[len(fragment.rstrip()) :]
            parts[index] = leading + "".join(chunks) + trailing
        return "".join(parts)


@lru_cache(maxsize=1)
def offline_translator(root: Path):
    return OpusTranslator(root)


def local_translation_config(root: Path, input_pdf: Path, output_dir: Path):
    return TranslationConfig(
        translator=offline_translator(root),
        input_file=input_pdf,
        output_dir=output_dir,
        lang_in="en",
        lang_out="zh-CN",
        doc_layout_model=None,
        auto_extract_glossary=False,
        save_auto_extracted_glossary=False,
        remove_non_formula_lines=True,
        watermark_output_mode=WatermarkOutputMode.NoWatermark,
        qps=24,
        pool_max_workers=2,
    )
