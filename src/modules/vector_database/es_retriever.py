import logging

from elasticsearch import AsyncElasticsearch
from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever

logger = logging.getLogger(__name__)


def build_es_index_body(synonyms: list[str]) -> tuple[dict, dict]:
    """Tạo settings (analyzer tiếng Việt + synonym_graph) và mappings chuẩn cho Elasticsearch."""
    es_settings = {
        "analysis": {
            "filter": {
                "my_synonym_graph": {
                    "type": "synonym_graph",
                    "synonyms": synonyms,
                    "expand": True,
                }
            },
            "analyzer": {
                "vi_search_analyzer": {
                    "tokenizer": "vi_tokenizer",
                    "filter": ["lowercase", "my_synonym_graph"],
                },
                "vi_index_analyzer": {
                    "tokenizer": "vi_tokenizer",
                    "filter": ["lowercase"],
                },
            },
        }
    }
    es_mappings = {
        "properties": {
            "doc_prefix": {"type": "keyword"},
            "text": {
                "type": "text",
                "analyzer": "vi_index_analyzer",
                "search_analyzer": "vi_search_analyzer",
            },
            "metadata": {
                "properties": {
                    "course_name": {"type": "keyword"},
                    "filename": {"type": "keyword"},
                    "fileurl": {"type": "keyword"},
                    "page": {"type": "integer"},
                    "start_index": {"type": "integer"},
                }
            },
        }
    }
    return es_settings, es_mappings


class ElasticsearchBM25Retriever(BaseRetriever):
    """
    Custom Retriever thực hiện tìm kiếm BM25 trực tiếp trên Elasticsearch,
    hỗ trợ lọc cứng (strict_filter) hoặc ưu tiên (boost) theo metadata.
    """

    client: AsyncElasticsearch
    index_name: str
    k: int
    target_course: str | None = None
    metadata_filters: dict | None = None
    strict_filter: bool = False

    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun = None
    ) -> list[Document]:
        raise NotImplementedError("Use ainvoke instead for async support")

    async def _aget_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun = None
    ) -> list[Document]:
        filter_clauses = []
        should_clauses = []

        if self.metadata_filters:
            for key, value in self.metadata_filters.items():
                if value is None:
                    continue
                if self.strict_filter or key != "course_name":
                    filter_clauses.append({"match_phrase": {f"metadata.{key}": value}})

        if not self.strict_filter and self.target_course:
            should_clauses.append(
                {
                    "match_phrase": {
                        "metadata.course_name": {
                            "query": self.target_course,
                            "boost": 2.0,
                        }
                    }
                }
            )

        bool_query: dict = {
            "must": [
                {
                    "match": {
                        "text": {
                            "query": query,
                        }
                    }
                }
            ]
        }
        if filter_clauses:
            bool_query["filter"] = filter_clauses
        if should_clauses:
            bool_query["should"] = should_clauses

        try:
            response = await self.client.search(
                index=self.index_name,
                size=self.k,
                query={"bool": bool_query},
            )
        except Exception as e:
            logger.warning("Elasticsearch search skipped (%s): %s", self.index_name, e)
            return []

        documents = []
        for hit in response.get("hits", {}).get("hits", []):
            source = hit.get("_source", {})
            documents.append(
                Document(
                    page_content=source.get("text", ""),
                    metadata=source.get("metadata", {}),
                )
            )
        return documents
