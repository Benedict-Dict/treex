"""Public read-only interface for Treex filesystem indexes."""

from . import index_metadata, index_search, index_tree
from .index_connection import APIError, IndexConnection, IndexDatabase, MAX_INTEGER
from .index_metadata import node_json, raw_path

__all__ = ["APIError", "Index", "IndexConnection", "MAX_INTEGER", "node_json", "raw_path"]


class Index(IndexDatabase):
    """Keep the same query interface for open connections and existing callers."""

    meta = staticmethod(index_metadata.read_meta)
    storage_roots = staticmethod(index_metadata.storage_roots)
    overview = staticmethod(index_metadata.overview)
    node = staticmethod(index_metadata.node)
    change_path = staticmethod(index_metadata.change_path)
    entry_identity = staticmethod(index_metadata.entry_identity)
    retry_node = staticmethod(index_metadata.retry_node)

    path_to = staticmethod(index_tree.path_to)
    path_at = staticmethod(index_tree.path_at)
    find_path = staticmethod(index_tree.find_path)
    children = staticmethod(index_tree.children)

    discovery = staticmethod(index_search.discovery)
    generated = staticmethod(index_search.generated)
