import os
import chromadb
from app.config import get_settings

_client = None


def get_chroma_client():
    global _client
    if _client is None:
        settings = get_settings()
        os.makedirs(settings.chroma_path, exist_ok=True)
        _client = chromadb.PersistentClient(path=settings.chroma_path)
    return _client


def get_collection(name: str = "documents"):
    client = get_chroma_client()
    return client.get_or_create_collection(
        name=name,
        metadata={"hnsw:space": "cosine"},
    )


def add_chunks(document_id: str, user_id: str, chunks: list[dict], embeddings: list[list[float]]):
    """chunks: list of {text, page}. embeddings: parallel list of float vectors."""
    if not chunks or not embeddings:
        return
    collection = get_collection()
    ids = [f"{document_id}_{i}" for i in range(len(chunks))]
    documents = [c["text"] for c in chunks]
    metadatas = [
        {
            "user_id": user_id,
            "document_id": document_id,
            "page": int(c["page"]),
            "chunk_index": i,
        }
        for i, c in enumerate(chunks)
    ]
    collection.add(ids=ids, embeddings=embeddings, documents=documents, metadatas=metadatas)


def query_chunks(
    document_id: str,
    user_id: str,
    query_embedding: list[float],
    n_results: int = 5,
) -> list[dict]:
    """Returns list of {text, page}."""
    collection = get_collection()
    results = collection.query(
        query_embeddings=[query_embedding],
        n_results=n_results,
        where={"$and": [{"user_id": {"$eq": user_id}}, {"document_id": {"$eq": document_id}}]},
    )
    if not results["documents"] or not results["documents"][0]:
        return []
    return [
        {"text": doc, "page": meta["page"]}
        for doc, meta in zip(results["documents"][0], results["metadatas"][0])
    ]


def _chunk_sort_key(chunk_id: str, meta: dict) -> tuple[int, int]:
    page = int(meta.get("page", 0))
    if "chunk_index" in meta:
        return (page, int(meta["chunk_index"]))
    try:
        idx = int(chunk_id.rsplit("_", 1)[-1])
    except Exception:  # noqa: BLE001
        idx = 0
    return (page, idx)


def get_chunks_by_page_range(
    document_id: str,
    user_id: str,
    start_page: int,
    end_page: int,
    max_chunks: int = 12,
) -> list[dict]:
    """Retrieve stored chunks for a specific inclusive page range of a user's document."""
    start_p = max(1, int(start_page))
    end_p = max(start_p, int(end_page))
    collection = get_collection()
    results = collection.get(
        where={
            "$and": [
                {"user_id": {"$eq": user_id}},
                {"document_id": {"$eq": document_id}},
                {"page": {"$gte": start_p}},
                {"page": {"$lte": end_p}},
            ]
        }
    )
    ids = results.get("ids") or []
    docs = results.get("documents") or []
    metas = results.get("metadatas") or []
    combined = sorted(
        zip(ids, docs, metas),
        key=lambda item: _chunk_sort_key(item[0], item[2]),
    )
    return [
        {"text": doc, "page": int(meta["page"])}
        for _, doc, meta in combined[:max_chunks]
    ]


def get_document_overview_chunks(
    document_id: str,
    user_id: str,
    max_chunks: int = 8,
) -> list[dict]:
    """Retrieve evenly sampled chunks across a document for summaries or quizzes."""
    collection = get_collection()
    results = collection.get(
        where={"$and": [{"user_id": {"$eq": user_id}}, {"document_id": {"$eq": document_id}}]}
    )
    ids = results.get("ids") or []
    docs = results.get("documents") or []
    metas = results.get("metadatas") or []
    if not docs:
        return []

    combined = sorted(
        zip(ids, docs, metas),
        key=lambda item: _chunk_sort_key(item[0], item[2]),
    )
    if len(combined) <= max_chunks:
        selected = combined
    else:
        step = (len(combined) - 1) / (max_chunks - 1)
        indices = sorted({round(i * step) for i in range(max_chunks)})
        selected = [combined[i] for i in indices]

    return [
        {"text": doc, "page": int(meta["page"])}
        for _, doc, meta in selected
    ]


def delete_document_chunks(document_id: str):
    collection = get_collection()
    collection.delete(where={"document_id": {"$eq": document_id}})
