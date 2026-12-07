"""DTOs del motor de reglas. No contienen porcentajes de confianza inventados:
los niveles son estados cualitativos definidos por reglas auditables.
"""
from dataclasses import dataclass, field
from typing import Literal, Optional

MatchLevel = Literal["exacta", "probable", "ambigua"]
ConfidenceState = Literal["exacta", "probable", "ambigua", "sin_resultados"]


@dataclass(frozen=True)
class SmartSearchInput:
    query: str
    vin: Optional[str] = None
    engine_number: Optional[str] = None
    position: Optional[str] = None
    brand: Optional[str] = None
    model: Optional[str] = None
    user_type: str = "buyer"
    limit: int = 20


@dataclass(frozen=True)
class NormalizedText:
    original: str
    normalized: str
    tokens: tuple[str, ...] = ()
    quantity: Optional[int] = None
    positions: tuple[str, ...] = ()
    is_problem_description: bool = False


@dataclass(frozen=True)
class SynonymMatch:
    term: str
    canonical: str
    category: Optional[str] = None
    reason: str = "sinonimo"


@dataclass(frozen=True)
class CategoryMatch:
    slug: str
    name: str
    reason: str


@dataclass(frozen=True)
class SearchAnalysis:
    original: str
    normalized: str
    tokens: tuple[str, ...]
    synonyms: tuple[SynonymMatch, ...] = ()
    categories: tuple[CategoryMatch, ...] = ()
    oem_codes: tuple[str, ...] = ()
    quantity: Optional[int] = None
    positions: tuple[str, ...] = ()
    alternative_queries: tuple[str, ...] = ()
    is_problem_description: bool = False
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "original": self.original,
            "normalized": self.normalized,
            "tokens": list(self.tokens),
            "synonyms": [
                {"term": s.term, "canonical": s.canonical, "category": s.category, "reason": s.reason}
                for s in self.synonyms
            ],
            "categories": [
                {"slug": c.slug, "nombre": c.name, "motivo": c.reason} for c in self.categories
            ],
            "oemCodes": list(self.oem_codes),
            "quantity": self.quantity,
            "positions": list(self.positions),
            "alternativeQueries": list(self.alternative_queries),
            "isProblemDescription": self.is_problem_description,
            "notes": list(self.notes),
        }


@dataclass(frozen=True)
class ResultMatch:
    index: int
    level: MatchLevel
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class ConfidenceReport:
    state: ConfidenceState
    message: str
    per_result: tuple[ResultMatch, ...] = ()

    @property
    def levels_by_index(self) -> dict[int, str]:
        return {m.index: m.level for m in self.per_result}

    def to_dict(self) -> dict:
        return {
            "state": self.state,
            "mensaje": self.message,
            "perResult": [
                {"indice": m.index, "nivel": m.level, "razones": list(m.reasons)}
                for m in self.per_result
            ],
        }


@dataclass(frozen=True)
class AISuggestion:
    used: bool
    reason: str
    categories: tuple[str, ...] = ()
    terms: tuple[str, ...] = ()
    question: Optional[str] = None
    model: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "used": self.used,
            "motivo": self.reason,
            "categorias": list(self.categories),
            "terminos": list(self.terms),
            "pregunta": self.question,
            "modelo": self.model,
        }


@dataclass(frozen=True)
class SmartSearchResult:
    """Envuelve un resultado del buscador existente con la evaluación de reglas."""
    title: str
    source: str
    image_url: Optional[str]
    oem: Optional[str]
    price: Optional[float]
    currency: Optional[str]
    compatible: str
    catalog_part_id: Optional[str]
    permalink: Optional[str]
    stock: Optional[int]
    match_level: MatchLevel
    match_reasons: tuple[str, ...] = ()
    query_variant: str = ""


@dataclass(frozen=True)
class SmartSearchResponse:
    query: str
    total: int
    vehicle: Optional[dict]
    results: list[SmartSearchResult] = field(default_factory=list)
    analysis: Optional[SearchAnalysis] = None
    confidence: Optional[ConfidenceReport] = None
    ai: Optional[AISuggestion] = None
