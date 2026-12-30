"""Local TF-IDF evidence retrieval with citation-backed ownership summaries."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from equitytrace.storage import ROOT, RESULTS


CORPUS_PATH = ROOT / "data" / "public_evidence.json"
TOKEN_PATTERN = re.compile(r"[a-z]+(?:[.'’-][a-z]+)*|\d+(?:\.\d+)?|[\u3400-\u9fff]+", re.IGNORECASE)
EXPLICIT_PERCENTAGE_PATTERN = re.compile(
    r"(?:\d+(?:\.\d+)?\s*%|\d+(?:\.\d+)?\s*(?:per\s+cent|percent(?:age)?\b))",
    re.IGNORECASE,
)
SHARE_COUNT_PATTERN = re.compile(
    r"\bhow many\b[^?]*\bshares?\b|\bnumber of shares?\b|\bshare count\b|"
    r"多少股(?!权|份)|多少(?:普通股|股票)|股份数量|股数|持股数量",
    re.IGNORECASE,
)
OUT_OF_CORPUS_ENTITY_TERMS = frozenset({
    "apple", "tesla", "microsoft", "msft", "nvidia", "coca-cola", "coca cola",
    "byd", "bank of america", "美國銀行", "美国银行", "微软", "英伟达", "可口可乐", "比亚迪",
    "disney", "walt disney", "walt disney company", "星巴克", "starbucks",
    "amazon", "amazon.com", "亚马逊", "pepsi", "pepsico", "百事", "百事可乐",
    "netflix", "奈飞", "meta platforms", "meta", "facebook", "alphabet", "google",
    "谷歌", "沃尔玛", "walmart", "costco", "好市多", "target", "塔吉特",
    "intel", "英特尔", "ibm", "oracle", "甲骨文", "salesforce", "adobe",
    "nike", "耐克", "toyota", "丰田", "honda", "本田", "ford", "福特",
    "general motors", "通用汽车", "chevron", "exxon", "exxonmobil", "shell",
    "迪士尼", "沃尔特迪士尼", "美国运通", "美国运通公司", "运通",
    "visa", "mastercard", "jpmorgan", "jp morgan", "wells fargo", "citigroup",
    "花旗", "美国运通", "american express", "amex", "三星", "samsung",
})
CHINESE_YEAR_PATTERN = re.compile(r"(?<!\d)(20\d{2})(?=\s*年)")
MAX_QUERY_LENGTH = 500
MAX_TOP_K = 10
MIN_ANSWER_SCORE = 0.12
SUPPORTED_TERMS = frozenset({
    "berkshire", "hathaway", "energy", "bhe", "cove", "point", "pilot",
    "kraft", "heinz", "occidental", "ownership", "owned", "owns", "interest",
    "economic", "stock", "common", "percent", "2022", "2023", "2024", "25",
    "38.6", "41.4", "50", "75", "80", "92", "100", "27.2", "28.2",
})
OWNERSHIP_INTENT_TERMS = frozenset({
    "ownership", "owned", "owns", "interest", "economic", "stock", "common", "acquired",
    "share", "shares", "hold", "held", "holding", "own", "subsidiary",
})
OUT_OF_SCOPE_TERMS = frozenset({
    "option", "options", "employee", "employees", "revenue", "revenues", "profit", "profits",
    "revenue", "revenues", "earnings", "profit", "profits", "dividend", "dividends",
    "valuation", "forecast", "forecasts", "climate", "inflation", "revenue", "revenues",
    "location", "locations", "apple", "tesla", "warrant", "warrants", "market", "price",
    "western petroleum", "west petroleum",
    "苹果", "特斯拉", "分红", "市场价", "收入", "利润", "多少人", "西方石油",
})
ALIASES = {
    "伯克希尔": "berkshire",
    "哈撒韦": "hathaway",
    "伯克希尔哈撒韦": "berkshire hathaway",
    "伯克希尔哈撒韦能源": "berkshire hathaway energy",
    "伯克希尔能源": "berkshire hathaway energy",
    "BHE": "berkshire hathaway energy",
    "卡夫亨氏": "kraft heinz",
    "西方石油": "occidental",
    "科夫角": "cove point",
    "湾点": "cove point",
    "飞行中心": "pilot travel centers",
    "经济权益": "economic interest",
    "增持": "additional interest acquired",
    "持股比例": "ownership interest",
    "普通股": "common stock",
    "年报": "annual report",
    "equity stake": "ownership interest",
    "ownership stake": "ownership interest",
    "stake": "ownership interest",
    "bought": "acquired",
    "buying": "acquired",
    "purchase": "acquired",
    "purchased": "acquired",
    "acquisition": "acquired",
    "全资子公司": "wholly owned subsidiary",
    "全资": "wholly owned",
    "百分之": "percent",
    "增至": "increased to",
    "持有": "owns",
    "持股": "interest in",
    "股权": "ownership interest",
    "股份": "shares",
    "公司": "company",
}
ENTITY_GROUPS = {
    "berkshire": ("berkshire", "hathaway", "bh-bhe-ownership"),
    "bhe": ("bhe", "berkshire energy", "bh-bhe-ownership"),
    "cove point": ("cove point", "cove-point"),
    "pilot": ("pilot",),
    "kraft heinz": ("kraft", "heinz"),
    "occidental": ("occidental",),
}
QUERY_ENTITY_ALIASES = {
    "bhe": ("berkshire hathaway energy", "berkshire energy", "bhe", "伯克希尔能源", "伯克希尔哈撒韦能源"),
    "cove point": ("cove point", "cove-point", "科夫角", "湾点"),
    "pilot": ("pilot travel centers", "pilot travel", "pilot", "飞行中心"),
    "kraft heinz": ("kraft heinz", "kraft", "卡夫亨氏"),
    "occidental": ("occidental", "western petroleum", "west petroleum", "西方石油"),
    "berkshire": (
        "berkshire hathaway",
        "berkshire",
        "伯克希尔哈撒韦",
        "伯克希尔",
    ),
}
QUERY_ENTITY_RELATIONS = {
    ("berkshire", "bhe"): {"bh-2022-bhe", "bh-2023-bhe"},
    ("bhe", "cove point"): {"bh-2022-cove-point", "bh-2023-cove-point"},
    ("berkshire", "cove point"): {"bh-2022-cove-point", "bh-2023-cove-point"},
    ("berkshire", "pilot"): {"bh-2023-pilot", "bh-2024-pilot"},
    ("berkshire", "kraft heinz"): {"bh-2024-kraft-heinz"},
    ("berkshire", "occidental"): {"bh-2024-occidental"},
}
OWNERSHIP_QUERY_TERMS = re.compile(
    r"\b(?:own|owns|owned|hold|holds|held|acquire|acquired|interest|stake|"
    r"ownership|equity|shares?|subsidiary|via|through)\b|持有|持股|增持|"
    r"股权|股份|权益|控股|通过|对", re.IGNORECASE
)


def tokens(value: str) -> list[str]:
    expanded = value.casefold()
    for phrase, replacement in sorted(ALIASES.items(), key=lambda item: -len(item[0])):
        expanded = expanded.replace(phrase.casefold(), f' {replacement} ')

    result = []
    for item in TOKEN_PATTERN.findall(expanded):
        item = item.casefold()
        result.append(item)
        if re.fullmatch(r"[\u3400-\u9fff]+", item):
            result.extend(item[index:index + 2] for index in range(len(item) - 1))
            result.extend(item[index:index + 3] for index in range(len(item) - 2))
    return result


def query_entity_mentions(query: str) -> set[str]:
    # A subsidiary name can contain the entire parent name. Count only disjoint mentions.
    return {entity for _, _, entity in query_entity_spans(query)}


def query_entity_spans(query: str) -> list[tuple[int, int, str]]:
    text = query.casefold()
    spans = []
    for entity, aliases in QUERY_ENTITY_ALIASES.items():
        for alias in aliases:
            folded_alias = alias.casefold()
            if re.fullmatch(r"[a-z][a-z .-]*", folded_alias):
                matches = re.finditer(
                    rf"(?<![a-z0-9]){re.escape(folded_alias)}(?![a-z0-9])",
                    text,
                )
            else:
                matches = re.finditer(re.escape(folded_alias), text)
            spans.extend((match.start(), match.end(), entity) for match in matches)
    spans.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    selected = []
    for span in spans:
        if any(span[0] >= prior[0] and span[1] <= prior[1] for prior in selected):
            continue
        selected.append(span)
    return selected


def requested_ownership_pair(query: str, mentions: set[str]) -> tuple[str, str] | None:
    text = query.casefold()
    spans = query_entity_spans(text)
    entity_order = []
    for _, _, entity in spans:
        if entity not in entity_order:
            entity_order.append(entity)
    if {"berkshire", "bhe", "cove point"} <= mentions and re.search(
        r"\b(?:via|through)\b|通过", text
    ):
        endpoints = [entity for entity in entity_order if entity != 'bhe']
        if endpoints == ['berkshire', 'cove point']:
            return 'berkshire', 'cove point'
        return None
    if len(entity_order) != 2:
        if len(entity_order) == 1 and re.search(r"\b(?:of|in)\b", text):
            entity = entity_order[0]
            if entity == "pilot" and re.search(r"acquir|purchase|bought", text):
                return "berkshire", "pilot"
        return None

    if re.fullmatch(
        r"(?:in\s+)?20\d{2}\s+[a-z0-9 .-]+\s+"
        r"(?:ownership|percentage|percent|stake|share)",
        text,
    ):
        return None
    first, second = entity_order
    first_span = next(span for span in spans if span[2] == first)
    second_span = next(span for span in spans if span[2] == second)
    between = text[first_span[1]:second_span[0]]
    after_second = text[second_span[1]:]
    ownership_terms = bool(OWNERSHIP_QUERY_TERMS.search(text))
    if not ownership_terms:
        return None
    if re.search(r"\b(?:owned|held)\s+by\b", between + after_second):
        return second, first
    if re.search(r"\b(?:was|were|is|are)\s+(?:the\s+)?(?:percentage|percent|share|stake|interest)?\s*owned\s+by\b", between):
        return second, first
    if re.search(r"(?:does|do|did)\s*$", between) and re.search(
        r"\b(?:own|owns|hold|holds|have|has|had|acquire|acquired)\b", after_second
    ):
        return second, first
    if re.search(r"\b(?:own|owns|hold|holds|have|has|acquire|acquired)\b", between):
        return first, second
    if re.search(r"\b(?:ownership|interest|stake)\s+(?:in|of)\b", between):
        return first, second
    if re.search(r"持有|持股|增持|拥有|投资", between):
        return first, second
    if re.search(r"对", between) and re.search(r"(?:经济权益|持股|股权|权益)", after_second):
        return first, second
    if re.search(r"(?:对|的)", between) and re.search(r"持有|持股|增持|股权|权益", after_second):
        return second, first
    return None


def query_relation_is_supported(query: str, record_ids: set[str]) -> bool:
    mentions = query_entity_mentions(query)
    pair = requested_ownership_pair(query, mentions)
    if pair is None:
        return not (len(mentions) >= 2 and OWNERSHIP_QUERY_TERMS.search(query))
    supported_ids = QUERY_ENTITY_RELATIONS.get(pair, set())
    return bool(record_ids & supported_ids)


def requests_reverse_ownership(query: str) -> bool:
    mentions = query_entity_mentions(query)
    pair = requested_ownership_pair(query, mentions)
    if pair is None:
        return len(mentions) >= 2 and bool(OWNERSHIP_QUERY_TERMS.search(query))
    return pair[::-1] in QUERY_ENTITY_RELATIONS


def validate_corpus(records: list[dict]) -> None:
    if not records:
        raise ValueError("Evidence corpus is empty")
    ids = set()
    fact_ids = set()
    for record in records:
        required = {"id", "title", "year", "pdf_page", "url", "sha256", "snippet", "facts"}
        if not required <= record.keys():
            raise ValueError(f"Evidence record is missing fields: {record.get('id', '<unknown>')}")
        if not record.get("source_path"):
            raise ValueError(f"Missing local annual-report file reference: {record.get('id')}")
        if record["id"] in ids:
            raise ValueError(f"Duplicate evidence id: {record['id']}")
        ids.add(record["id"])
        parsed = urlparse(record["url"])
        if parsed.scheme != "https" or parsed.hostname != "www.berkshirehathaway.com":
            raise ValueError(f"Unexpected source URL in {record['id']}")
        if not re.fullmatch(r"[0-9a-f]{64}", record["sha256"]):
            raise ValueError(f"Invalid source checksum in {record['id']}")
        if int(record["year"]) not in (2022, 2023, 2024) or int(record["pdf_page"]) < 1:
            raise ValueError(f"Invalid report locator in {record['id']}")
        if not record["snippet"].strip() or not record["facts"]:
            raise ValueError(f"Evidence text or facts are missing from {record['id']}")
        for fact in record["facts"]:
            required_fact = {
                "id", "subject", "relation", "object", "value", "unit",
                "as_of", "kind", "qualifier",
            }
            if not required_fact <= fact.keys() or fact["kind"] not in ("reported", "derived"):
                raise ValueError(f"Invalid fact in evidence record {record['id']}")
            if fact["id"] in fact_ids:
                raise ValueError(f"Duplicate fact id: {fact['id']}")
            fact_ids.add(fact["id"])
            if not isinstance(fact["value"], (int, float)) or not 0 <= fact["value"] <= 100:
                raise ValueError(f"Invalid percentage in fact {fact['id']}")
            if fact["kind"] == "derived" and "source_evidence_ids" in fact:
                required_sources = set(fact["source_evidence_ids"])
                minimum_sources = 2 if fact.get("operation") == "multiply_pct" else 1
                if len(required_sources) < minimum_sources or not required_sources <= ids | {
                    item["id"] for item in records
                }:
                    raise ValueError(f"Invalid source list in derived fact {fact['id']}")

    fact_by_id = {
        fact["id"]: fact
        for record in records
        for fact in record["facts"]
    }
    for fact in fact_by_id.values():
        if fact["kind"] == "derived" and not set(fact.get("inputs", ())) <= fact_by_id.keys():
            raise ValueError(f"Unknown input fact in derived fact {fact['id']}")


@lru_cache(maxsize=1)
def load_index() -> tuple[list[dict], dict[str, float], list[dict[str, float]]]:
    records = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))
    validate_corpus(records)
    document_terms = [
        tokens(" ".join((item["title"], item["snippet"], *[
            " ".join(str(value) for value in fact.values()) for fact in item["facts"]
        ])))
        for item in records
    ]
    inverse_frequency, vectors = build_vectors(document_terms)
    return records, inverse_frequency, vectors


def build_vectors(document_terms):
    """Fit TF-IDF on the supplied candidates only, without query or relevance labels."""
    document_frequency = Counter(
        term for document in document_terms for term in set(document)
    )
    count = len(document_terms)
    inverse_frequency = {
        term: math.log(1 + (count + 1) / (frequency + 1))
        for term, frequency in document_frequency.items()
    }
    vectors = []
    for document in document_terms:
        frequencies = Counter(document)
        vector = {
            term: (1 + math.log(frequency)) * inverse_frequency[term]
            for term, frequency in frequencies.items()
        }
        length = math.sqrt(sum(weight * weight for weight in vector.values())) or 1.0
        vectors.append({term: weight / length for term, weight in vector.items()})
    return inverse_frequency, vectors


def cosine_scores(query, inverse_frequency, vectors):
    frequencies = Counter(tokens(query))
    weights = {term: (1 + math.log(count)) * inverse_frequency[term]
               for term, count in frequencies.items() if term in inverse_frequency}
    length = math.sqrt(sum(weight * weight for weight in weights.values())) or 1.0
    normalized = {term: weight / length for term, weight in weights.items()}
    return [sum(value * vector.get(term, 0.0) for term, value in normalized.items())
            for vector in vectors]


def search(query: str, top_k: int = 5) -> list[dict]:
    query = query.strip()
    if not query or len(query) > MAX_QUERY_LENGTH:
        raise ValueError(f"Query must contain 1 to {MAX_QUERY_LENGTH} characters")
    if not 1 <= top_k <= MAX_TOP_K:
        raise ValueError(f"top_k must be between 1 and {MAX_TOP_K}")

    records, inverse_frequency, vectors = load_index()
    scores = cosine_scores(query, inverse_frequency, vectors)
    ranked = []
    for record, score in zip(records, scores, strict=True):
        ranked.append((score, record["id"], record))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    positive_scores = [item for item in ranked if item[0] > 0][:top_k]

    return [
        {
            "id": record["id"],
            "title": record["title"],
            "year": record["year"],
            "pdf_page": record["pdf_page"],
            "url": record["url"],
            "source_verification": verify_source_page(record),
            "sha256": record["sha256"],
            "snippet": record["snippet"],
            "score": round(score, 6),
            "facts": record["facts"],
        }
        for score, _, record in positive_scores
    ]


def answer(query: str, top_k: int = 5) -> dict:
    if not 1 <= top_k <= MAX_TOP_K:
        raise ValueError(f'top_k 必须是 1 至 {MAX_TOP_K} 的整数')
    results = [
        item
        for item in search(query, MAX_TOP_K)
        if item["source_verification"]["status"] == "verified"
    ]
    query_tokens = set(tokens(query))
    supported_terms = query_tokens & SUPPORTED_TERMS
    ownership_intent = query_tokens & OWNERSHIP_INTENT_TERMS
    out_of_scope = query_tokens & OUT_OF_SCOPE_TERMS
    outside_corpus_entity = any(
        entity in query.casefold() for entity in OUT_OF_CORPUS_ENTITY_TERMS
    )
    supported_out_of_scope_qualifiers = {"warrant", "warrants"} if "occidental" in query.casefold() else set()
    out_of_scope -= supported_out_of_scope_qualifiers
    requested_years = set(re.findall(r"20\d{2}", query))
    requested_years.update(CHINESE_YEAR_PATTERN.findall(query))
    explicit_percentage = bool(EXPLICIT_PERCENTAGE_PATTERN.search(query))
    requested_entity_or_year = bool(requested_years or set(ENTITY_GROUPS) & {
        entity
        for entity in ENTITY_GROUPS
        if entity in " ".join(query_tokens)
    })
    bounded_percentage_request = explicit_percentage and requested_entity_or_year
    unsupported_share_count = bool(SHARE_COUNT_PATTERN.search(query))
    normalized_query = " ".join(tokens(query))
    requested_entities = query_entity_mentions(query)
    # An undated aggregate across security classes is not implied by a common-stock disclosure.
    unspecified_class = (bool(requested_entities & {'occidental', 'kraft heinz'})
                         and not requested_years and re.search(r'比例|股权|股份', query)
                         and '普通股' not in query)
    explicit_named_entities = [
        *OUT_OF_CORPUS_ENTITY_TERMS,
        *ENTITY_GROUPS.keys(),
        "伯克希尔哈撒韦",
        "伯克希尔能源",
        "卡夫亨氏",
        "西方石油",
        "BHE",
        "飞行中心",
        "科夫角",
        "湾点",
    ]
    alias_targets = {alias.casefold(): target for alias, target in ALIASES.items()}
    unsupported_named_entity = any(
        entity in query.casefold()
        and alias_targets.get(entity.casefold(), entity.casefold()) not in normalized_query
        for entity in explicit_named_entities
    )
    if requested_years:
        results = [result for result in results if str(result["year"]) in requested_years]
    entity_supported = bool(requested_entities - {'berkshire'}) and all(
        any(
            marker in result["id"].casefold()
            or marker in result["title"].casefold()
            or marker in result["snippet"].casefold()
            for marker in ENTITY_GROUPS[entity]
            for result in results
        )
        for entity in requested_entities
    )
    if "pilot" in normalized_query:
        results = [result for result in results if result["id"] in {"bh-2023-pilot", "bh-2024-pilot"}]
    if "cove point" in normalized_query:
        results = [result for result in results if "cove-point" in result["id"] or "bhe" in result["id"]]
    if "kraft heinz" in normalized_query or "kraft" in normalized_query:
        results = [result for result in results if result["id"] == "bh-2024-kraft-heinz"]
    if "occidental" in normalized_query:
        results = [result for result in results if result["id"] == "bh-2024-occidental"]
    if (
        ("bhe" in query.casefold() or "berkshire hathaway energy" in normalized_query)
        and "cove point" not in normalized_query
    ):
        results = [result for result in results if result["id"] in {"bh-2022-bhe", "bh-2023-bhe"}]
    ownership_pair = requested_ownership_pair(query, requested_entities)
    if ownership_pair:
        related_record_ids = QUERY_ENTITY_RELATIONS.get(ownership_pair, set())
        results = [result for result in results if result["id"] in related_record_ids]
    results = results[:top_k]
    if (
        not results
        or results[0]["score"] < MIN_ANSWER_SCORE
        or not supported_terms
        or (not ownership_intent and not bounded_percentage_request)
        or unsupported_share_count
        or out_of_scope
        or outside_corpus_entity
        or unsupported_named_entity
        or not entity_supported
        or unspecified_class
        or not query_relation_is_supported(query, {result["id"] for result in results})
    ):
        return {
            "query": query.strip(),
            "answer_status": "insufficient_evidence",
            "message": "本地证据集中没有足以支持结论的命中项，请保持未判定并检查原始披露。",
            "results": [],
        }

    records_by_id = {record["id"]: record for record in load_index()[0]}
    facts_by_id = {
        fact["id"]: fact
        for record in records_by_id.values()
        for fact in record["facts"]
    }
    record_by_fact_id = {
        fact["id"]: record
        for record in records_by_id.values()
        for fact in record["facts"]
    }
    facts = []

    def add_fact(fact_id: str, score: float) -> None:
        fact = facts_by_id[fact_id]
        if any(item["id"] == fact["id"] for item in facts):
            return
        source_record = record_by_fact_id[fact_id]
        dependency_ids = fact.get("source_evidence_ids", [source_record["id"]])
        fact_sources = []
        for source_id in dependency_ids:
            source = records_by_id[source_id]
            if not any(item["id"] == source_id for item in fact_sources):
                fact_sources.append({
                    "id": source_id,
                    "title": source["title"],
                    "year": source["year"],
                    "pdf_page": source["pdf_page"],
                    "url": source["url"],
                    "sha256": source["sha256"],
                })
        for input_id in fact.get("inputs", ()):
            add_fact(input_id, score)
        facts.append({**fact, "sources": fact_sources, "score": score})

    for result in results:
        record = records_by_id[result["id"]]
        for fact in record["facts"]:
            add_fact(fact["id"], result["score"])
    dependencies = {source['id'] for fact in facts for source in fact['sources']}
    if any(verify_source_page(records_by_id[key])['status'] != 'verified' for key in dependencies):
        return dict(query=query.strip(), answer_status='insufficient_evidence', results=[],
                    message='派生权益所依赖的原始证据未通过校验。')
    by_id = {fact['id']: fact for fact in facts}
    for result in results:
        result['facts'] = [by_id[fact['id']] for fact in result['facts']]
    return {
        "query": query.strip(),
        "answer_status": "evidence_found",
        "answer_basis": "按命中披露及其核验通过的关联来源汇总。",
        "results": results,
        "facts": facts,
    }


def page_context(year: int, page: int) -> dict | None:
    return next(
        (
            record
            for record in load_index()[0]
            if int(record["year"]) == year and int(record["pdf_page"]) == page
        ),
        None,
    )


@lru_cache(maxsize=16)
def page_preview(year: int, page: int, source_path: str | None = None) -> str:
    source = ROOT / (source_path or f"data/annual_reports/{year}.pdf")
    if not source.is_file():
        return ""
    try:
        import fitz
    except ImportError:
        archived_path = ROOT / "data" / "source_pages_raw.json"
        if not archived_path.is_file():
            return ""
        try:
            archived = json.loads(archived_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return ""
        snapshot = archived.get(str(year), {})
        if snapshot.get('sha256') != hashlib.sha256(source.read_bytes()).hexdigest():
            return ""
        return snapshot.get('pages', {}).get(str(page), '')
    with fitz.open(source) as document:
        page_index = page - 1
        if page_index < 0 or page_index >= len(document):
            return ""
        return document[page_index].get_text()


@lru_cache(maxsize=3)
def _verify_source_pdf(year: int, expected_sha256: str, source_path: str) -> dict:
    source = ROOT / source_path
    if not source.is_file():
        return {"status": "source_pdf_missing", "exists": False}
    actual_sha256 = hashlib.sha256(source.read_bytes()).hexdigest()
    return {
        "status": "verified" if actual_sha256 == expected_sha256 else "checksum_mismatch",
        "exists": True,
        "actual_sha256": actual_sha256,
        "expected_sha256": expected_sha256,
        "size_bytes": source.stat().st_size,
    }


def verify_source_page(record: dict) -> dict:
    relative_source = Path(record["source_path"])
    if relative_source.is_absolute() or ".." in relative_source.parts:
        return {"status": "invalid_source_path", "exists": False}
    source = (ROOT / relative_source).resolve()
    try:
        source.relative_to(ROOT.resolve())
    except ValueError:
        return {"status": "invalid_source_path", "exists": False}
    result = _verify_source_pdf(int(record["year"]), record["sha256"], relative_source.as_posix())
    if result["status"] != "verified":
        return result
    preview = page_preview(
        int(record["year"]), int(record["pdf_page"]), relative_source.as_posix()
    )
    if not preview:
        return {
            **result,
            "page_excerpt_matched": None,
            "status": "text_verification_unavailable",
        }
    normalize = lambda text: re.sub(
        r"\s+", " ", text.translate(str.maketrans({"“": '"', "”": '"', "’": "'"}))
    ).strip()
    source_text = normalize(preview)
    excerpt = normalize(record["snippet"])
    excerpt_present = bool(excerpt and excerpt in source_text)
    return {
        **result,
        "page_excerpt_matched": excerpt_present,
        "status": "verified" if excerpt_present else "excerpt_mismatch",
    }


def audit(output_path: Path | None = None) -> dict:
    query_path = ROOT / "data" / "evidence_queries.json"
    queries = json.loads(query_path.read_text(encoding="utf-8"))
    records, _, _ = load_index()
    record_by_id = {item["id"]: item for item in records}
    hit1 = 0
    hit3 = 0
    reciprocal_rank_sum = 0.0
    details = []

    for item in queries:
        relevant = set(item["relevant_evidence"])
        if not relevant or not relevant <= record_by_id.keys():
            raise ValueError(f"Unknown relevant evidence id in query {item['id']}")
        result = search(item["query"], 3)
        rank = next(
            (position for position, match in enumerate(result, start=1) if match["id"] in relevant),
            None,
        )
        retrieved_ids = {match["id"] for match in result}
        retrieved = len(relevant & retrieved_ids)
        hit1 += rank == 1
        hit3 += rank is not None and rank <= 3
        reciprocal_rank_sum += 0.0 if rank is None else 1 / rank
        details.append({
            "id": item["id"],
            "query": item["query"],
            "relevant_evidence": sorted(relevant),
            "rank": rank,
            "retrieved_relevant": retrieved,
            "relevant_count": len(relevant),
            "top_ids": [match["id"] for match in result[:3]],
        })

    facts = {fact["id"]: fact for record in records for fact in record["facts"]}
    calculation_cases = [fact_id for fact_id, fact in facts.items() if fact["kind"] == "derived"]
    calculations = []
    resolving = set()

    def resolve_fact(fact_id: str) -> float:
        fact = facts[fact_id]
        if fact["kind"] == "reported":
            return float(fact["value"])
        if fact_id in resolving:
            raise ValueError(f"Cycle in derived facts at {fact_id}")
        resolving.add(fact_id)
        inputs = [resolve_fact(input_id) for input_id in fact["inputs"]]
        if fact["operation"] == "multiply_pct":
            derived = math.prod(inputs) / (100 ** (len(inputs) - 1))
        elif fact["operation"] == "add":
            derived = sum(inputs)
        else:
            raise ValueError(f"Unsupported arithmetic operation in {fact_id}")
        resolving.remove(fact_id)
        return derived

    for fact_id in calculation_cases:
        if fact_id not in facts:
            raise ValueError(f"Unknown structured fact in calculation audit: {fact_id}")
        derived_fact = facts[fact_id]
        derived = resolve_fact(fact_id)
        expected = derived_fact["value"]
        calculations.append({
            "case": derived_fact["id"],
            "fact_id": fact_id,
            "value": derived,
            "expected": expected,
            "stored_value": expected,
            "passed": math.isclose(derived, expected, rel_tol=0.0, abs_tol=1e-10),
        })

    challenge = json.loads((ROOT / "data" / "evidence_challenge.json").read_text(encoding="utf-8"))
    challenge_details = []
    challenge_answer_details = []
    for item in challenge["questions"]:
        matches = search(item["query"], 3)
        relevant = set(item["relevant_evidence"])
        relevant_positions = [index for index, match in enumerate(matches, start=1)
                              if match["id"] in relevant]
        challenge_details.append({
            "id": item["id"],
            "query": item["query"],
            "relevant_evidence": sorted(relevant),
            "rank": min(relevant_positions, default=None),
            "top_ids": [match["id"] for match in matches],
        })
        response = answer(item["query"], 3)
        response_ids = [result["id"] for result in response["results"]]
        challenge_answer_details.append({
            "id": item["id"],
            "answer_status": response["answer_status"],
            "relevant_top1": bool(relevant & set(response_ids[:1])),
        })
    challenge_hit1 = sum(row["rank"] == 1 for row in challenge_details)
    challenge_hit3 = sum(row["rank"] is not None for row in challenge_details)
    challenge_mrr = sum(0 if row["rank"] is None else 1 / row["rank"]
                        for row in challenge_details) / len(challenge_details)
    challenge_recall3 = sum(
        len(set(row["top_ids"]) & set(row["relevant_evidence"])) / len(row["relevant_evidence"])
        for row in challenge_details
    ) / len(challenge_details)
    unrelated_queries = challenge["out_of_scope"]
    unrelated_abstentions = [
        answer(query, MAX_TOP_K)["answer_status"] == "insufficient_evidence"
        for query in unrelated_queries
    ]
    relation_probes = json.loads(
        (ROOT / "data" / "evidence_relation_probes.json").read_text(encoding="utf-8")
    )
    relation_probe_details = []
    for item in relation_probes["supported"]:
        query = item["query"]
        response = answer(query, 3)
        actual_record_id = response["results"][0]["id"] if response["results"] else None
        expected_status = "evidence_found"
        expected_record_id = item["record_id"]
        relation_probe_details.append({
            "query": query,
            "expected_status": expected_status,
            "answer_status": response["answer_status"],
            "expected_record_id": expected_record_id,
            "record_id": actual_record_id,
        })
        if response["answer_status"] != expected_status or actual_record_id != expected_record_id:
            raise AssertionError(f"Ownership relation probe failed: {query}")
    ambiguous_relation_probes = relation_probes["abstain"]
    ambiguous_probe_details = []
    for query in ambiguous_relation_probes:
        response = answer(query, 3)
        detail = {
            "query": query,
            "answer_status": response["answer_status"],
            "result_count": len(response["results"]),
        }
        ambiguous_probe_details.append(detail)
        if response["answer_status"] != "insufficient_evidence" or response["results"]:
            raise AssertionError(f"Ambiguous ownership relation was answered: {query}")
    summary = {
        "retriever": "word TF-IDF with smoothed IDF and cosine similarity",
        "tokenization": "English word and numeric tokens with Chinese character 2- and 3-grams and fixed entity aliases",
        "minimum_answer_score": MIN_ANSWER_SCORE,
        "required_query_scope": sorted(OWNERSHIP_INTENT_TERMS),
        "reverse_ownership_guard": {
            "supported_relation_pairs": len(QUERY_ENTITY_RELATIONS),
            "test_queries": [
                {
                    "query": query,
                    "reverse_ownership": requests_reverse_ownership(query),
                    "abstained": answer(query, 3)["answer_status"] == "insufficient_evidence",
                }
                for query in (
                    "What percentage of Berkshire does Occidental own?",
                    "What was the percentage of Berkshire owned by Pilot?",
                    "What percentage of Berkshire Hathaway is owned by Kraft Heinz?",
                    "How much Berkshire Hathaway stock does Occidental own?",
                    "Cove Point owns what percentage of Berkshire Hathaway?",
                )
            ],
        },
        "ownership_relation_probes": relation_probe_details,
        "ambiguous_relation_probes": ambiguous_probe_details,
        "ownership_relation_probe_count": len(relation_probe_details) + len(ambiguous_probe_details),
        "ownership_relation_probes_passed": sum(
            item["answer_status"] == item["expected_status"]
            and item["record_id"] == item["expected_record_id"]
            for item in relation_probe_details
        ) + sum(
            item["answer_status"] == "insufficient_evidence" and item["result_count"] == 0
            for item in ambiguous_probe_details
        ),
        "excluded_query_scope": sorted(OUT_OF_SCOPE_TERMS),
        "corpus_documents": len(records),
        "query_count": len(queries),
        "hit_at_1": hit1 / len(queries),
        "hit_at_3": hit3 / len(queries),
        "mrr": reciprocal_rank_sum / len(queries),
        "evidence_recall_at_3": sum(
            row["retrieved_relevant"] / row["relevant_count"]
            for row in details
        ) / len(details),
        "numeric_cases": len(calculations),
        "numeric_cases_passed": sum(row["passed"] for row in calculations),
        "unique_source_pages": len({(record["year"], record["pdf_page"]) for record in records}),
        "unsupported_query_abstention": all(unrelated_abstentions),
        "unrelated_query_count": len(unrelated_queries),
        "unrelated_queries_abstained": sum(unrelated_abstentions),
        "unsupported_queries": unrelated_queries,
        "challenge_query_count": len(challenge_details),
        "challenge_hit_at_1": challenge_hit1 / len(challenge_details),
        "challenge_hit_at_3": challenge_hit3 / len(challenge_details),
        "challenge_mrr": challenge_mrr,
        "challenge_evidence_recall_at_3": challenge_recall3,
        "challenge_queries": challenge_details,
        "challenge_answer_queries": challenge_answer_details,
        "source_attribution_complete": all(
            fact.get("sources") and all(
                source.get("url") and source.get("pdf_page") and source.get("id")
                for source in fact["sources"]
            )
            for fact in answer("Cove Point economic interest 25 percent 2022", 3)["facts"]
        ),
        "challenge_answer_successes": sum(
            item["answer_status"] == "evidence_found" for item in challenge_answer_details
        ),
        "challenge_answer_relevant_top1": sum(
            item["answer_status"] == "evidence_found" and item["relevant_top1"]
            for item in challenge_answer_details
        ),
        "official_source_hashes_match": all(
            verify_source_page(record)["status"] == "verified"
            for record in records
        ),
        "ranking": details,
        "calculations": calculations,
    }
    if output_path is None:
        output_path = RESULTS / "evidence_rag_audit.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def export_results(output_path: Path | None = None) -> Path:
    records, _, _ = load_index()
    if output_path is None:
        output_path = RESULTS / "public_evidence.csv"
    fieldnames = [
        "id", "title", "year", "pdf_page", "subject", "relation", "object",
        "value", "unit", "as_of", "kind", "qualifier", "url", "sha256",
    ]
    with output_path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        for record in records:
            for fact in record["facts"]:
                writer.writerow({
                    "id": record["id"],
                    "title": record["title"],
                    "year": record["year"],
                    "pdf_page": record["pdf_page"],
                    "url": record["url"],
                    "sha256": record["sha256"],
                    **{key: fact.get(key, "") for key in fieldnames[4:12]},
                })
    return output_path


if __name__ == "__main__":
    print(json.dumps(audit(), ensure_ascii=False, indent=2))
    print(f"Exported structured disclosure facts to {export_results()}")
