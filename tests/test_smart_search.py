"""Pruebas unitarias del motor de reglas. Sin red, sin Supabase, sin OpenRouter."""
import asyncio

from src.features.catalog.application.dtos.catalog_dtos import SearchResponse, SearchResultItem
from src.features.smart_search.application.dtos.smart_search_dtos import SmartSearchInput, SmartSearchResult
from src.features.smart_search.application.services.category_classification_service import CategoryClassificationService
from src.features.smart_search.application.services.compatibility_service import CompatibilityService
from src.features.smart_search.application.services.confidence_evaluator_service import ConfidenceEvaluatorService
from src.features.smart_search.application.services.rule_engine_service import RuleEngineService
from src.features.smart_search.application.services.synonym_service import SynonymService
from src.features.smart_search.application.services.text_normalization_service import TextNormalizationService
from src.features.smart_search.application.use_cases.smart_search_use_case import SmartSearchUseCase


class _AIApagada:
    async def sugerir(self, analysis, categorias):
        return None


class _HibridoFalso:
    def __init__(self, titulos):
        self.titulos = titulos
        self.llamadas = []

    async def execute(self, dto):
        self.llamadas.append(dto.query)
        return SearchResponse(
            query=dto.query,
            total=len(self.titulos),
            vehicle=None,
            results=[
                SearchResultItem(
                    title=t, source="mercado_libre", image_url=None, oem=None,
                    price=100.0, currency="ARS", compatible="unknown",
                    catalog_part_id=None, permalink=f"https://ejemplo.test/{i}",
                )
                for i, t in enumerate(self.titulos)
            ],
        )


def test_normalizacion_no_destructe_el_original():
    n = TextNormalizationService().normalizar("  Necesito BALATAS Delanteras!!  ")
    assert n.original == "Necesito BALATAS Delanteras!!"
    assert "balatas" in n.normalized
    assert "delantero" in n.normalized
    assert "delantero" in n.positions
    assert n.is_problem_description is False


def test_normalizacion_detecta_descripcion_de_problema():
    n = TextNormalizationService().normalizar("mi auto hace ruido al frenar")
    assert n.is_problem_description is True
    assert n.normalized == "mi auto hace ruido al frenar"


def test_sinonimo_respeta_contexto_de_posicion():
    svc = SynonymService()
    delanteros = svc.reconocer("amortiguadores delanteros", {"positions": ("delantero",)})
    assert any(m.canonical == "amortiguador delantero" for m in delanteros)
    traseros = svc.reconocer("amortiguadores delanteros", {"positions": ("trasero",)})
    assert all(m.canonical != "amortiguador delantero" for m in traseros)


def test_clasificacion_por_sinonimo_y_por_problema():
    engine = RuleEngineService()
    a = engine.analizar("balatas", {})
    assert any(c.slug == "frenos" for c in a.categories)
    b = engine.analizar("hace ruido al frenar", {})
    assert any(c.slug == "frenos" and c.reason == "descripcion_de_problema" for c in b.categories)
    assert b.is_problem_description is True


def test_diccionario_incluye_ejemplos_del_requerimiento():
    svc = SynonymService()
    pares = {
        "balatas": "pastillas de freno",
        "bomba de nafta": "bomba de combustible",
        "bieletas": "bieleta de suspension",
        "correa dentada": "correa de distribucion",
    }
    for termino, esperado in pares.items():
        assert any(m.canonical == esperado for m in svc.reconocer(termino, {})), termino


def test_confianza_estados_cualitativos():
    analysis = RuleEngineService().analizar("balatas", {})
    evaluador = ConfidenceEvaluatorService()

    probable = SmartSearchResult(
        title="Juego pastillas freno", source="mercado_libre", image_url=None,
        oem=None, price=None, currency="ARS", compatible="unknown",
        catalog_part_id=None, permalink=None, stock=None, match_level="ambigua",
    )
    assert evaluador.evaluar([probable], analysis).state == "probable"

    exacto = SmartSearchResult(
        title="Pastillas de freno", source="vendor_catalog", image_url=None,
        oem=None, price=None, currency="ARS", compatible="unknown",
        catalog_part_id=None, permalink=None, stock=None, match_level="ambigua",
    )
    assert evaluador.evaluar([exacto], analysis).state == "exacta"
    assert evaluador.evaluar([], analysis).state == "sin_resultados"


def test_compatibilidad_solo_respeta_lo_explicito():
    resultado = SmartSearchResult(
        title="Pieza", source="mercado_libre", image_url=None, oem=None,
        price=None, currency="ARS", compatible="no", catalog_part_id=None,
        permalink=None, stock=None, match_level="ambigua",
    )
    assert CompatibilityService().filtrar([resultado]) == []


def test_caso_de_uso_vacia_no_consulta_fuentes():
    hibrido = _HibridoFalso([])
    caso = SmartSearchUseCase(hybrid=hibrido, ai=_AIApagada())
    res = asyncio.run(caso.execute(SmartSearchInput(query="   ")))
    assert res.total == 0
    assert hibrido.llamadas == []


def test_caso_de_uso_expande_sinonimo_y_limita_variantes():
    hibrido = _HibridoFalso(["Pastillas de freno delanteras"])
    caso = SmartSearchUseCase(hybrid=hibrido, ai=_AIApagada())
    res = asyncio.run(caso.execute(SmartSearchInput(query="balatas", limit=5)))
    assert res.total == 1
    assert res.confidence.state in ("exacta", "probable")
    assert res.analysis.synonyms[0].canonical == "pastillas de freno"
    assert 1 <= len(hibrido.llamadas) <= 3
    assert any("pastillas de freno" in q for q in hibrido.llamadas)
